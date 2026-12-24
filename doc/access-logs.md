# アクセスログの置き場所と保存期間

プライバシーポリシー（`/privacy/`）で「アクセスログとエラー記録は記録から30日以内に削除」と約束している。
この約束は、次の仕組みが守っている。どちらかを変えるときは、ポリシーの記述も合わせて直す。

## 仕組み

- web（nginx）はアクセスログを `nginx-logs` ボリュームの `access-YYYY-MM-DD.log`（UTC の日付）へ日ごとに書く。
  エラーログは同じボリュームの `error.log`。設定は `nginx/default.conf`。
- log-pruner（`nginx/prune-logs.sh`）が10分おきに見て、次の2つを行う。
  - 日付が変わったら、`error.log` の中身を `error-YYYY-MM-DD.log` へ移して空にする。
  - 最後の書き込みから29日を過ぎたファイルを消す。1日分のファイルの先頭は、最後の書き込みより最大1日古いので、どの記録も30日以内に消える。
- 以前はアクセスログを標準出力へ流していたため、Docker のログに期限なく残っていた。標準出力に残るのは、nginx の起動などの通知だけになった。

本番の compose は `deploy/deploy.py` が生成する。開発用の `docker-compose.yml` にも同じ web と log-pruner の設定がある。

## 読み方（本番）

```sh
cd ~/services/miyabe-tools
docker compose exec web ls -l /var/log/nginx/site
docker compose exec web tail -n 50 /var/log/nginx/site/access-$(date -u +%F).log
docker compose exec web tail -n 50 /var/log/nginx/site/error.log
```

## ほかに残るもの

- 検索語の解析結果のキャッシュ（`data/background_tasks/japanese_search_query_cache/`）。利用者と結び付かない。1日を過ぎたものは、検索のついでに消える（`lib/japanese_search.php`）。
- php-fpm と MCP の標準出力。php-fpm のアクセス記録（公式イメージの既定の書式）に入るのは、前段のプロキシのアドレスと、クエリ文字列を除いたスクリプトのパスだけ。利用者の IP や検索語は入らない。MCP が出すのは起動とエラーだけ。

## Google アナリティクス（2026-12-11〜）

ページの閲覧数は GA4 で数える。プロパティは示現舎の Google アカウント（tm@jigensha.info）の GA アカウント「示現舎」の下の「自治体マップ（tools.miya.be）」（プロパティ 569171193、ウェブストリーム 16526362514、測定 ID G-PGZ5REPCZB）。

- タグは `lib/site_assets.php` の `site_render_analytics()` が、`site_render_favicon_links()` と一緒に全ページの head に出す。
  測定 ID は同じファイルの `SITE_GA_MEASUREMENT_ID`。空のあいだはタグを出さない。試験は `php tests/site_analytics_test.php`。
- 本番のホスト（tools.miya.be）のときだけ読み込む。自動のページビューは止め、URL の引数を `SITE_GA_ALLOWED_PARAMS` に絞って 1 回だけ送る。
  検索語（`q`）、ログインの `state`・`code`、掲示場の位置は送らない。`/login`・`/boards`・`/line` と、落とす引数（`q` など）が付いた URL で開いたページでは、GA も AdSense も読み込まない（2026-12-11。管理画面で履歴イベントを切っても、配られる gtag.js が読み込み直後のページビューに実際の URL を載せていたため）。
  ほかのサイトからの参照元は、ドメインだけにして送る。
- プライバシーポリシーの「アクセス解析（Google アナリティクス）と外部送信」は、上の決まりが前提。送る引数や数えないページを変えるときは、ポリシーも直す。
- GA の管理画面で揃えておく設定（ポリシーに書いたこと。2026-12-11 に設定済み）:
  - データ保持: イベントデータ・ユーザーデータとも 2 か月
  - Google シグナル: 無効
  - 拡張計測機能のうち「サイト内検索」と「ブラウザの履歴イベントに基づくページの変更」: 無効
    （有効のままだと、検索ページが書き換える URL の `q` を GA が自分で拾う）

## Google AdSense（2026-12-11〜）

- 示現舎のアカウント（pub-2010141249258384）のサイト `miya.be`。自動広告は 1 ページ 6 枚より減らせず、「詳細を見る」とだけ書いた広告がヘッダーのすぐ下に出ていたので、2026-12-24 に管理画面で切った。
- 広告は `app/assets/js/site-ads.js` が、1 ページに 2 枚まで置く。本文の終わり（フッターの前）に 1 枚、本文が長く、頭からも終わりからも 1200px 以上離れた区切り（調査メモの見出し・`main` 直下の `section`）があるときだけ途中に 1 枚。ページの一番上には置かない。
- 広告枠は管理画面の「自治体マップ_本文の途中」「自治体マップ_本文の終わり」。番号は `lib/site_assets.php` の `SITE_ADSENSE_SLOT_MIDDLE`・`SITE_ADSENSE_SLOT_END`。
- 出さないページ: GA を読み込まないページ（上の節）、`SITE_ADS_SKIPPED_PATH_PREFIXES`（規約・お問い合わせ・資料の送信など）、本文が 600 字より短いページ。
