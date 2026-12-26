# 会議録ツール

会議録はスクレイパが `work/gijiroku/{slug}` に落とした成果物から OpenSearch index を作ります。公開検索で SQLite FTS は使いません。

## 画面と API

- 統合検索 UI: `/search/?doc_type=minutes`
- 旧会議録入口: `/gijiroku/?slug={slug}` は統合検索へリダイレクト
- 統合検索 API: `GET /api/search?q={query}&doc_type=minutes`

自治体別に絞る場合は `slug` を渡します。

```bash
curl "http://localhost/api/search?q=補正予算&doc_type=minutes&slug=14130-kawasaki-shi"
```

## データ配置

`data/config.json` に自治体別の検索 DB 設定は不要です。保存先は全国マスタと slug から導出します。

- ダウンロード済み会議録: `work/gijiroku/{slug}/downloads`
- 収集結果一覧: `work/gijiroku/{slug}/meetings_index.json`
- レジューム状態: `work/gijiroku/{slug}/scrape_state.json`
- 調査用ページ/CSV: `work/gijiroku/{slug}/pages`, `work/gijiroku/{slug}/run_result_*.csv`

## スクレイピング

```bash
python tools/gijiroku/scrape_all_minutes.py --parallel 8 --per-host-parallel 1 --per-host-start-interval 2
```

`assembly_minutes_system_urls.tsv` で `crawl_status=enabled` の自治体だけを実行します。`enabled` は運用者による明示許可です。robots.txt は取得可否の根拠にしません（`tools/gijiroku/crawl_policy.py` の冒頭）。取得対象外とその根拠は次で確認できます。

`crawl_status=enabled` の行は、TSVの `url` または `system_type` が変わっても取得対象のままです。それ以外の行は、フィンガープリント不一致をリモートの取得 worker が検出して、確認日と変更検出値を記録し直します（`tools/gijiroku/audit_minutes_registry.py`）。

```bash
python tools/gijiroku/scrape_all_minutes.py --list-excluded
```

スクレイパは既存ダウンロードと `scrape_state.json` を見て再開します。完全に取り直す場合だけ `--no-resume` を使います。

### 一覧から本文へ降りるときの見分け方

会議録の入口から本文まで降りられるかは、リンクの書き方ひとつで決まる。
2026-09-06 の点検では、次の 4 つの形で 1 件も取れていなかった。

| 形 | 例 | 直し方 |
| --- | --- | --- |
| 年を西暦で書く | 岐南町「2026年」 | 年だけのリンクの判定に西暦を足す |
| 元号を略記する | 東峰村「R8年度」 | 同じ判定に `R8` `H30` の形を足す |
| 「会議記録」と書く | 浦幌町「令和8年浦幌町議会会議記録」 | 会議録らしい語に「会議記録」を足す |
| 案内ページを登録している | ときがわ町 `/info/156` | 登録簿を本体の入口へ直す |

年だけのリンク（`YEAR_ONLY_ANCHOR_RE`）は、**入口ページの直下か、会議録の
ページから辿るときにしか使わない**。どこでも通すと、年で分かれているだけの
無関係なページへ広がる。

静的ディレクトリ型（`static-kaigiroku-dir`）では、年別一覧を本文と
取り違えないようにしている。一覧にも会議名と日付が並ぶので語だけでは
区別が付かない。**短くて中身がほぼリンク文字**なら一覧とみなす
（`INDEX_PAGE_LINK_TEXT_RATIO`）。長い文書は割合に関係なく本文として通す。

題名が空の取得元では、`/gijiroku/r08/01230101.htm` のような元号の略記
ディレクトリから年を読む。ここを読まないと年が「不明」のままになり、
並び順も鮮度も出せない。

### 文字情報のない PDF（OCR）

紙をスキャンしただけで文字情報を持たない PDF がある。`extract_pdf_text` は
空文字を返し、その会議は `empty_pdf_text` として除外される。2026-09-06 時点で
144 自治体・3,860 件。OCR が無い限り、何周回しても同じように除外される。

使うのは国立国会図書館の **NDLOCR-Lite**（CC BY 4.0）。GPU を必要とせず、
モデル（2.0.0 で ONNX 5 本・178MB）を同梱しているので、実行時のダウンロードも
API キーも要らない。実測 0.7 秒/ページ。PDF を渡すと 1.3.0 からは頁ごとに
`.txt` を分けて出すので、`pdf_ocr.py` は名前の順（=頁の順）につなぐ。
2.0.0 の CLI は表の構造（markdown-it-py）を使わないので、像の部品は前のまま。

- リポジトリには入れない。サーバーの `vendor/ndlocr-lite` へ直接置く
  （`python deploy/sync_ocr_tool.py deploy.json`）。スクレイパは `.` を
  `/workspace` へ mount しているので、そのまま見える
- **通常の巡回では動かさない。** 1 件に数十秒かかるので、取得の周期に混ぜると
  一巡が数日延びる。`MIYABE_MINUTES_OCR=1` のときだけ働く
- 進めるのは掃き取り `tools/tasks/ocr_backfill.py`（beat の `sweep-pdf-ocr`、
  既定 3 時間ごと）。対象の自治体を選び、OCR を有効にして既存のスクレイパを
  もう一度走らせる。保存も題名の補正も会議録判定も、通常の経路がそのまま効く。
  **掃き取りは 1 本ずつ**で、前の回が続いていれば次の回は何もせずに終わる
  （`work/gijiroku/.ocr-backfill.lock`。2026-12-26 まで、3 時間おきの回が重なって
  同じ自治体を二重に読んでいた）
- 待っている件数は、最後まで走った結果（`run_result_*.csv` の `empty_pdf_text` の行と `pdf` の列）と
  読んだ記録を、PDF 1 本ずつ突き合わせて数える（`unread_count`）。2026-12-26 までは「文字の無い PDF の
  数 − 読めた数」の引き算で、読めて保存した会議を二重に引いていた。0 以下になった自治体は一覧から消え、
  一度も試していない PDF も、時間切れで試し直すはずの PDF も残ったままだった（八雲町・長野原町など）
- PDF の名前の頭は一覧の何番目かなので、会議が 1 件足されると後ろがずれる。読んだかどうかは名前でなく
  中身の印で見る（`is_unread(renamed=True)`。印の控えは `ocr_digests.json`）
- 1 件に許す時間は頁数に比例させる（1 頁 30 秒、短くても 30 分）。一律 30 分だったころは、
  GPU の枠がふさがっていて CPU（1 頁 12 秒）で読む回に、150 頁ほどの会議録が必ず時間切れになり、
  2 回で打ち切られていた（2026-12-26 時点で 19 自治体・57 本。`READER_GENERATION` を上げて読み直す）
- 取れない PDF を毎周回やり直さないよう、試した回数と元 PDF の指紋を
  `work/gijiroku/<slug>/ocr_attempts.json` に残す。2 回で打ち切り、
  取得元が差し替えたら（指紋が変われば）また試す
- OCR で本文になった会議は次から既存扱いになるので、**毎周回の再取得も止まる**
- **GPU（2026-12-19 から）**: サーバーの Docker に nvidia の runtime があれば（NVIDIA
  Container Toolkit）、配備が索引 worker（`scraper-gijiroku-index`）に GPU を渡し、
  `MIYABE_NDLOCR_DEVICE=cuda` で読む。risu の RTX 2070 SUPER で、CPU 1 つに絞った
  この worker の条件では 5.5 倍の速さ（事務事業評価の 10 頁が 118 秒→21 秒）、CPU を
  好きなだけ使える条件でも 1.3〜1.5 倍で CPU の使用は 1/3。読んだ文字は CPU と同じだった。
  1 本で GPU のメモリを 3.3GB 使うので、同時に GPU で読むのは
  `MIYABE_NDLOCR_GPU_SLOTS` 本（既定 2）まで。数えるのは `work/ocr-gpu/slot-<番号>.lock`
  の flock で、容器をまたいで効く。空きが無いときは CPU で読むのにかかる時間（1 頁 12 秒、
  長くても 30 分）だけ空きを待ち、それでも空かないときと GPU で落ちたときは CPU で読む。
  像の onnxruntime は GPU 版（像は 3.6GB → 6.8GB）で、CUDA・cuDNN の場所を
  Dockerfile で ld.so に登録している（登録が無いと何も言わずに CPU で動く）

```powershell
python tools/tasks/ocr_backfill.py --list        # 待ち行列を見る
python tools/tasks/ocr_backfill.py --limit 3     # 3 自治体だけ進める
```

### 会議録の置き場が 2 か所に分かれている自治体

会議録検索を入れたあとも、古い会議録（常陸太田市・古殿町・大木町）や委員会の記録（米子市）を
市町村のサイトに残していることがある。通常の巡回は 1 自治体に 1 つの入口しか見ないので、
2 つ目の入口は別の登録簿に書く。2026-12-25 の時点で 74 自治体。

- 登録簿は `data/municipalities/assembly_minutes_second_sources.tsv`。`system_type` は通常の登録簿と同じ。
  一覧が何枚かに分かれていれば、`url` に空白で区切って並べる（`独自` のときだけ）
- 頁の歩き方と題名の決まりは `tools/gijiroku/scrapers/second_source_rules.py`（書き方は `gikai_pdf_sites.py` と同じ）。
  自治体ごとの決まりが無ければ `DEFAULT_RULE` を使う。入口には、議会のトップではなく会議録の一覧の頁を書く
- 取得器はそのまま使う。環境変数 `MIYABE_MINUTES_SECOND_SOURCE=1` のときだけ、入口と保存先が入れ替わる
- 一覧・PDF・走査の状態は `work/gijiroku/<自治体>/second_source/`、本文は `downloads/_second/<年>/`。
  索引は `downloads` の下を全部読むので、そのまま検索に出る。同じ日の本会議どうし・委員会どうしが
  両方にあるときは、1 つ目の置き場の方だけを載せる
- 見て回るのは `tools/tasks/second_sources_sweep.py`（beat の `sweep-second-sources`、12 時間ごと）。
  同じ自治体は 30 日に 1 回、失敗したら次の日。いくつか並べて動かしても、同じ自治体は 1 つしか動かない
- 文字の無い PDF は、1 つ目の置き場と同じく `ocr_backfill.py` が読む（一覧には `<自治体>/second_source` と出る）

```
python tools/tasks/second_sources_sweep.py --list         # 登録と前に見た時刻
python tools/tasks/second_sources_sweep.py --slug 31202   # 1 自治体だけ今すぐ見る
```

### 字の化けた会議録の読み直し

文字の対応表が無い PDF は、フォントの中の番号やよその国の文字のまま保存されていた。取得器は
pdfium で読めるようにしたが、保存した本文があれば読み直さないので、前の分は
`tools/gijiroku/reread_saved_text.py` で、残してある PDF から読み直す（取得し直しはしない）。
前の本文は `_archive` に残る。PDF からも読めないものは本文を退け、OCR の掃き取りに回す。

```
python tools/gijiroku/reread_saved_text.py --dry-run      # 数えるだけ
```

### 取得元の事情で取れない候補（PDF 系）

`gikai_pdf`・`kami_city_pdf`（site-gikai-pdf）・`static_kaigiroku_dir` は、
取れなかった候補を理由で分ける。こちらの取得エラーに数えるのは `error` だけ。

| 状態 | 意味 | 数え方 |
| --- | --- | --- |
| `source_missing` | 取得元でリンクが切れている（404・410） | 除外。ただし 1 件も取れていなければ失敗（入口が古い合図） |
| `external_unavailable` | 自治体が張った外部の保存先に断られた | 除外 |
| `error` | 切断・時間切れ・その他 | 失敗。切断と時間切れはその場で 2 回までやり直す |

- 国立国会図書館 WARP（飯塚市の 225 件）は、保存した PDF を枠の中に出す頁を返す。枠の
  `src` を読んで PDF を取る（`linked_pdf_url`）
- 一覧のページも同じで、入口より下の 404・410 は `dead_pages` として走査記録に残し、
  取りこぼし（`missed_pages`）には数えない。入口が 404 なら取りこぼしのまま
- 本文として保存しなかった候補（会議録でない・文字情報のない PDF）は、手元の PDF の
  写しが 30 日以内なら取得元へ取り直さない（`LOCAL_PDF_REUSE_DAYS`）
- 一覧の置き換えを拒む「縮み」は、**本文を取れていた会議録を今回も見つけられたか**で
  判断する。件数で比べると、前の版が一覧に入れた議会だより・政務活動費の報告書などの
  分だけ毎回縮んで見え、永久に「エラー停止」になる
- ページ数の上限（gikai_pdf 600・kami_city_pdf 120・static 250）に当たったら、次の実行で
  倍にし、走査記録の `page_limit` に覚える（上限 2,400）。当たったまま同じ上限で
  走らせると「取得上限に達した部分データ」から永久に抜けない

## OpenSearch 反映

```bash
python tools/search/build_opensearch_index.py --mode update --doc-type minutes --slug 14130-kawasaki-shi
```

通常のスクレイピング後は自治体 slug だけを current alias 上で差し替え、全量再構築（`--mode rebuild`）のときだけ versioned index を作って alias を切り替えます。仕組みはリポジトリ直下の [README.md](../README.md)「検索基盤」にまとめています。OpenSearch がない環境では検索 API は 503 を返し、SQLite へフォールバックしません。

## メモ

- `enabled` の明示許可、アクセス間隔、ホスト単位の同時実行制御を維持します。
