# ドメイン境界

Miyabe Tools は、同じ自治体識別子を使う二つの独立領域を同一リポジトリで運用します。

## 1. 自治体文書

会議録 `minutes` と例規集 `reiki` を収集・正規化し、OpenSearch alias、
`/api/search`、`/api/document`、MCPから読み取り専用で提供します。

主な配置:

- `tools/gijiroku/`, `tools/reiki/`, `tools/search/`
- `app/gijiroku/`, `app/reiki/`, `app/search/`, `app/api/`
- `lib/opensearch_search.php`
- `data/reiki/`, `work/gijiroku/`, `work/reiki/`

## 2. 選挙ポスター掲示場

位置情報、作業進捗、LINE認証、ユーザー管理を扱う更新可能なアプリケーションです。
自治体文書の検索・収集処理には参加しません。

主な配置:

- 正式実装: `domains/election_poster_boards/`
- 公開URLアダプター: `app/boards/`, `app/line/`
- 静的公開アセット: `app/boards/assets/`
- 実行時データ: `data/boards/`
- 入力TSV: `dev/boards/data/`

## 3. グループと署名マップ

団体ごとのメンバー（グループ）と、そのメンバーだけで使う署名マップ。私人の個人情報を扱うので、
公開の画面・API・MCP・検索・GA には出さない。仕様は `doc/groups.md` と `doc/canvass.md`。

主な配置:

- グループ: `domains/groups/`、公開URLアダプター `app/groups/`、実行時データ `data/groups/`
- 署名マップ: `domains/canvass/`（グループを使う）、公開URLアダプター `app/canvass/`、実行時データ `data/canvass/`
- 選挙ポスター掲示場のグループの記録: `domains/election_poster_boards/php/records.php`（グループを使う）、画面 `/boards/records.php`、
  実行時データ `data/boards/records/<記録>/tasks.sqlite`（配備で同期しない・2770）。地図と一覧は `?r=` のときだけ記録を使う
- 招待の QR: `lib/qr.php`（外の QR サービスは使わない）。招待の欄は `domains/groups/php/invite_share.php` で、グループの画面と名簿の管理者の画面が使う
- 案内の頁: `app/team/`（ログインなし・検索に載せる。道具のコードは読み込まない）

選挙ポスター掲示場はグループを使う（`doc/groups.md` の 2.8）。グループから掲示場・署名マップへの依存は持たない
（グループの画面からは入口の URL へリンクするだけ）。道具は自分のデータ（名簿など）をグループの DB の items に登録し、
グループはその登録だけを見て「グループを消せるか」を決める（`groups_item_create`・`groups_item_delete`）。

## 共有してよいもの

- 全国自治体コード、自治体名、都道府県
- canonical slug とそのalias解決
- 共通のサイトブランド・静的アセットURL生成
- LINE ログインと管理者の判定（`ADMIN_LINE_IDS`）。ログインの入口とログイン後のポータル `/login/`
  （全ページのヘッダーの右端からリンク）と、管理者だけが開ける画面に限る（議会中継の録音
  `/gikai-live/recordings/`。`lib/gikai_live_admin.php` から使う）と、管理者にだけ見せる調査メモの下書き（`lib/notes.php` の `notes_show_drafts`）と、
  署名マップとポスター貼りツールの利用状況（`/login/usage.php`。`lib/site_usage.php` が各道具の数え上げの関数だけを呼ぶ。doc/groups.md 2.9）。掲示場のユーザー DB には触らない（人数を数えるのは掲示場の `boards_login_usage`）。
  ログインのあとに戻る先（`runtime.php` の `poster_boards_after_login_location`。LINE の `callback.php` とスマホでのログインで同じ）は、これらと、署名マップ（`canvass_is_return_path`）と
  グループ（`groups_is_return_path`）と掲示場の記録（`boards_is_return_path`）と、スマホでの確認の画面（`/login/qr.php?t=`）の決まった形だけを許す。
  スマホでパソコンにログインする（2026-12-15）: パソコンでは `line/login.php` が先に `/login/` を出し、そこに使い捨ての番号の QR コードを出す。
  ログインしたスマホで読み取って「パソコンでログインする」を押すと、パソコンがその人としてログインする（`php/qr_login.php` に仕組みと注意。番号は 10 分・1 回きり、DB は `data/login/qr_login.sqlite` にハッシュだけ）。ポータルには、入っているグループと署名マップへの入口を出す

トップページから掲示場への独立リンクは置けますが、`/api/home.php` の自治体一覧には
掲示場の機能・状態・集計を含めません。掲示場の一覧と操作は `/boards/` 以下で完結させます。

## 禁止する依存

- 掲示場から会議録・例規集スクレイパ、OpenSearch、MCPへの依存
- `/api/home.php` と自治体文書マップへの掲示場機能・状態・集計の追加
- `/api/search` または `/api/document` への掲示場フィールド追加
- 会議録・例規集のデータディレクトリへの掲示場SQLite配置
- 文書収集ジョブによる掲示場タスク・ユーザーDBの更新

## 互換性

- `/boards/*` と `/line/*` は維持する
- `/api/search` と `/api/document` の契約は変更しない
