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

## 共有してよいもの

- 全国自治体コード、自治体名、都道府県
- canonical slug とそのalias解決
- 共通のサイトブランド・静的アセットURL生成
- LINE ログインと管理者の判定（`ADMIN_LINE_IDS`）。ログインの入口とログイン後のポータル `/login/`
  （全ページのヘッダーの右端からリンク）と、管理者だけが開ける画面に限る（議会中継の録音
  `/gikai-live/recordings/`。`lib/gikai_live_admin.php` から使う）と、管理者にだけ見せる調査メモの下書き（`lib/notes.php` の `notes_show_drafts`）。掲示場のユーザー DB には触らない。
  LINE から戻る先（`callback.php` の `login_return_path`）は、この二つだけを許す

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
