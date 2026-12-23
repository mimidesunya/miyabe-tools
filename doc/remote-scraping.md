# リモートスクレイピング

リモートサーバー上で会議録・例規集のスクレイピングを回すためのメモです。

## 事前同期

`tools/` のスクレイパ本体、`deploy/scraper_runtime/` のCelery実行系、`data/municipalities/` の自治体一覧、スクレイパ用 Dockerfile をリモートへ同期します。

```bash
python deploy/prepare_remote_scraping.py deploy.json --build-image
```

このコマンドは既定で `docker-compose.scraping.yml` をリモートに配置し、Redis・Celery beat・会議録 worker・例規集 worker・索引 worker（`scraper-gijiroku-index` / `scraper-reiki-index`）を `up -d --force-recreate` します。`tools/` と `lib/python/` もまとめて同期するので、fresh remote でも Celery task から必要な補助モジュールまで揃います。コードだけ同期して自動再起動したくない場合は `--no-restart-services` を付けます。

既定では、スクレイパ image が未作成か、`docker/scraper/Dockerfile` / `docker/scraper/requirements.txt` の内容が前回 build 時から変わっている場合だけ自動で rebuild します。`--build-image` を付けると差分有無に関係なく強制 rebuild します。

## 実行状態の保存先

スクレイパの実行状態は PostgreSQL の `management_task_statuses` と `processing_task_items` に保存します。スクレイパは同じ内容を `data/background_tasks/*.json` にも書いています（詳しくは `doc/status-architecture.md`）。

## リモートでの議事録取得

`assembly_minutes_system_urls.tsv` のうち、`crawl_status=enabled` かつ実装済みの system_type を対象にします。URLが登録済みでも `excluded`（録画のみ・公開なしなど、運用者が理由を書いた除外）や `review_required`（URL・系統の変更後で確認待ち）の行はCelery巡回へ投入しません。robots.txt は取得可否の根拠にしません（`tools/gijiroku/crawl_policy.py` の冒頭）。

TSVをデプロイすると、会議録 worker は URL・system_type が変わった行を検出し（`tools/gijiroku/audit_minutes_registry.py`）、確認日と変更検出値を TSV に記録し直します。除外の理由が書かれた行はそのまま残し、理由の無い行は `enabled` にします。新しく取得してよくなった対象があれば、通常の6時間周期を待たずに会議録サイクルを投入します。状態は `work/gijiroku/registry_policy_cache.json` にも保持します。この自動処理は `SCRAPER_GIJIROKU_AUTO_AUDIT=1`（既定）で有効です。

この検出は取得 worker（`scraper-gijiroku`）の中で動くので、コードを直したら取得 worker を作り直すまで古いまま動きます。TSVだけの更新なら、稼働中の worker がマウント済みの TSV を読み直すので再起動は要りません。

同一ホストには既定で 1 自治体ずつしか当てません。

既定ではデプロイ時に自動起動・再起動されます。状態確認:

```bash
cd ~/services/miyabe-tools
docker compose -f docker-compose.scraping.yml ps
docker compose -f docker-compose.scraping.yml logs -f scraper-gijiroku
docker compose -f docker-compose.scraping.yml logs -f scraper-beat
```

手動で再起動したい場合:

```bash
docker compose -f docker-compose.scraping.yml restart scraper-gijiroku scraper-beat
```

ローカルから `deploy.sh --restart-scraping` を実行すると、通常デプロイ後に scraper compose を再作成したうえで、既存ファイルから `gijiroku_snapshot` / `reiki_snapshot` を再集計し、会議録・例規集の通常サイクルを 1 回ずつ即時投入します。再起動前に worker / beat / scraper 用 Redis コンテナを破棄するため、古い Celery キューは持ち越しません。単なるコンテナ再起動だけでは、直近の `finished_at` / `heartbeat_at` / `updated_at` によって dispatcher が `not_due` と判断し、次の 6 時間周期まで実作業を積まないことがあります。

スクレイパだけを再起動したい場合は、Web/PHP の同期やキャッシュ prewarm を巻き込まない次の形を使います。

```bash
./deploy.sh --restart-scraping-only
```

スクレイパを止め切るだけの場合は、次を使います。この操作は worker / beat だけでなく scraper 用 Redis コンテナも破棄するため、未処理の Celery キューも残りません。

```bash
./deploy.sh --stop-scraping-only
```

再集計は既定で最大 30 分で打ち切ります。必要なら `--reconcile-timeout-seconds` で調整します。

ローカルから単発のリモートコマンドを打ちたい場合は、`deploy.json` の鍵設定を使うヘルパーを使えます。
このヘルパーは `wsl_key_path` / `key_path` を読み、一時鍵へコピーして権限を絞ってから SSH 実行します。

```bash
python3 deploy/remote_exec.py deploy.json -- "cd ~/services/miyabe-tools && docker compose -p miyabe-tools-scraping -f docker-compose.scraping.yml ps"
```

`scraper-beat` は 1 分ごとに dispatcher task を投げます。会議録 worker は最初にTSVの変更検出を行い、新たに許可された対象があれば即時に、それ以外は前回の全体の周回から `CELERY_GIJIROKU_SCHEDULE_SECONDS`（本番は 24 時間）たったときに `run_gijiroku_cycle` を queue へ積みます。例規も同じです。

「前回の全体の周回」は、自治体を絞らない周回を積んだ・始めた・終えた時刻で、`data/background_tasks/celery_full_cycles/<task>.json` に記録します。本文が空の自治体の取り直し（`sweep_empty_body`）など、自治体を絞った周回は数えません。以前は `data/background_tasks/<task>.json`（絞った周回でも書き換わる）で測っていたので、6 時間おきの取り直しが待ちを起き直し続け、会議録の全体の周回が 2026-11-03 から 1 か月走りませんでした。収集状況の頁（`/status/`）と `/api/task-status.php` の `full_cycle` に「全体の巡回」を出し、終わってから 3 日（始めて 7 日終わらない）なら警告にします。

`run_gijiroku_cycle` は各自治体のスクレイプ完了後に `tools/search/build_opensearch_index.py --mode update --doc-type minutes --slug ...` を実行し、その自治体分だけ OpenSearch alias 上で差し替えます。

即時に 1 サイクル走らせたい場合:

```bash
docker compose -p miyabe-tools-scraping -f docker-compose.scraping.yml exec -T scraper-gijiroku \
  sh -lc 'cd /workspace && PYTHONPATH=/workspace python3 deploy/scraper_runtime/celery/enqueue.py gijiroku-cycle'
```

前回の実エラーで通常巡回から除外されている会議録対象を、一度だけすべて再試行する場合:

```bash
docker compose -p miyabe-tools-scraping -f docker-compose.scraping.yml exec -T scraper-gijiroku \
  sh -lc 'cd /workspace && PYTHONPATH=/workspace python3 deploy/scraper_runtime/celery/enqueue.py gijiroku-cycle --retry-failed'
```

このオプションは取得済み成果物や失敗ログを削除しません。投入されたサイクルに限って
`previous_failed` の対象を優先度キューへ戻し、次回以降は通常の失敗抑制へ戻ります。

会議録の OpenSearch index を明示的に再構築したい場合:

```bash
docker compose -f docker-compose.scraping.yml exec scraper-gijiroku \
  python3 deploy/scraper_runtime/celery/enqueue.py gijiroku-rebuild
```

対象確認だけしたい場合:

```bash
python3 tools/gijiroku/scrape_all_minutes.py --list-targets --max-targets 20
```

## リモートでの例規取得

`reiki_system_urls.tsv` のうち、実装済みの system_type（`tools/reiki/scrape_all_reiki.py` の `SUPPORTED_SYSTEMS`）を対象にします。  
`--check-updates` を付けると既存条例も再取得して更新確認します。  
各サイクルでは自治体のスクレイプ完了後に `tools/search/build_opensearch_index.py --mode update --doc-type reiki --slug ...` を実行し、保存済み HTML / Markdown / JSON からその自治体分だけ OpenSearch alias 上で差し替えます。

状態確認:

```bash
cd ~/services/miyabe-tools
docker compose -f docker-compose.scraping.yml logs -f scraper-reiki
docker compose -f docker-compose.scraping.yml logs -f scraper-beat
```

手動で再起動したい場合:

```bash
docker compose -f docker-compose.scraping.yml restart scraper-reiki scraper-beat
```

即時に 1 サイクル走らせたい場合:

```bash
docker compose -p miyabe-tools-scraping -f docker-compose.scraping.yml exec -T scraper-reiki \
  sh -lc 'cd /workspace && PYTHONPATH=/workspace python3 deploy/scraper_runtime/celery/enqueue.py reiki-cycle'
```

例規集の OpenSearch index を明示的に再構築したい場合:

```bash
docker compose -f docker-compose.scraping.yml exec scraper-reiki \
  python3 deploy/scraper_runtime/celery/enqueue.py reiki-rebuild
```

対象確認だけしたい場合:

```bash
python3 tools/reiki/scrape_all_reiki.py --list-targets --max-targets 20
```

## 投入するかの判定と、取得の待ち行列

`scraper-beat` は 1 分ごとに `dispatch_gijiroku_cycle` / `dispatch_reiki_cycle` を投げます。
この判定は共有の状態を読んで `run_*_cycle` を送るだけなので、**maintenance キュー
（索引 worker）で動かします**（2026-09-20 から）。取得 worker は concurrency 1 で
1 自治体を何日も掴むことがあり、判定を取得キューへ送っていた頃は、その間ずっと
荷物が溜まりました（同日の例規キューは 25,360 件。ほぼ期限切れの判定で、手で
投入した取得もその後ろに並びました）。取得そのものは今までどおり取得キューで動きます。

待ち行列を見るには:

```bash
python3 deploy/remote_exec.py deploy.json -- "cd ~/services/miyabe-tools && docker compose -p miyabe-tools-scraping -f docker-compose.scraping.yml exec -T scraper-redis sh -lc 'for q in gijiroku reiki maintenance gijiroku-index reiki-index; do printf \"%s \" \$q; redis-cli llen \$q; done'"
```

自治体を絞って取得を投入するには `--filter` を使います。部分一致で、`system_type`
にも当たります（例: `--filter reiki-pdf` で PDF 1 本の例規集だけ）。

```bash
python3 deploy/scraper_runtime/celery/enqueue.py reiki-cycle --filter reiki-pdf
```

## 新着情報のフィード

自治体の新着情報のフィードは、専用の worker `scraper-news`（`news` キュー）が 3 時間おきに読みます（`CELERY_NEWS_FETCH_SECONDS`）。同じタスクの中で、続けて新しい項目のリンク先の本文と、その添付の PDF も読みます（PDF は 1 回 60 分まで）。置き場所は共有領域の `news` と `work/news` です。詳しくは `doc/news.md`。

```bash
docker compose -p miyabe-tools-scraping -f docker-compose.scraping.yml logs -f scraper-news
docker compose -p miyabe-tools-scraping -f docker-compose.scraping.yml exec -T scraper-news   sh -lc 'cd /workspace && PYTHONPATH=/workspace python3 deploy/scraper_runtime/celery/enqueue.py news-fetch'
```

## 索引 worker の数

会議録の索引 worker（`scraper-gijiroku-index`）は既定で 5 replica 動きます（`deploy/scraping_stack.py` の `DEFAULT_GIJIROKU_INDEX_REPLICAS`、`prepare_remote_scraping.py --gijiroku-index-replicas N` で変更）。1 自治体の再索引に 13〜28 分かかり、世代の追いつきや取り直しで 1,000 自治体単位の待ち行列ができるためです。同じ自治体が同時に走らないことは、broker の Redis に置く印（`deploy/scraper_runtime/celery/index_enqueue.py`）が保証します。印は「積んだか実行中」を意味し、終わると消えます。

索引 worker だけを入れ替えたい場合（取得中の worker を止めない）:

```bash
python deploy/prepare_remote_scraping.py deploy.json --no-restart-services
python3 deploy/remote_exec.py deploy.json -- "cd ~/services/miyabe-tools && docker compose -p miyabe-tools-scraping -f docker-compose.scraping.yml up -d scraper-gijiroku-index scraper-reiki-index"
```

## 補足

- スクレイパ本体は `miyabe-tools-scraper` イメージ内で動かします。
- 公開データの書き込み先は `deploy.json` の `shared_data_dir`（既定: `/mnt/big/miyabe-tools`）を `data/reiki` / `data/gijiroku` に重ねて、`boards` と分離したまま共有領域へ保存します。
- 一時ファイル（PDF の OCR の頁の画像など）は、作業用の SSD の `/mnt/scratch/miyabe-tools/tmp` を容器の `/scratch-tmp` に重ねて `TMPDIR` で使います（`deploy/scratch_tmp.py`）。常駐の worker は `create_host_path: false` の bind なので、SSD が外れていると起動に失敗します（下の `/mnt/scratch` には書きません）。一時の容器（索引の作り直し・自治体の文書の取得・GPU の OCR）は、`mountpoint -q /mnt/scratch` を見てから起こします。置き場は 14 日より古い物が毎日消えます。用意は HQ の台本（`管理/risu-scratch-tmp-setup.sh`）です。
- `--full` のデプロイ時の正規化（`tools/normalize_municipality_storage.py`）では、旧 `name-only` ディレクトリも `自治体コード-ローマ字名称` へ移動し、背景タスク JSON の slug も同じ正規形に揃えます。
- 会議録・例規とも、ホスト単位の同時実行数と起動間隔で負荷を抑えます。
- サービスは `unless-stopped` で起動し、Celery beat の dispatcher が既定 6 時間ごとに次の巡回を queue へ積みます。
