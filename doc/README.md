# ドキュメント索引

## ツール別ガイド

- [poster-tool.md](poster-tool.md) — 選挙ポスター掲示場ドメイン。マップ、作業進捗、LINE ログイン、入力TSV
- [gijiroku.md](gijiroku.md) — 会議録ツール。スクレイプ成果物から OpenSearch index を作る流れと画面・API
- [reiki.md](reiki.md) — 例規集ツール。保存済み HTML / Markdown / JSON からの index 作成と画面・API
- [hyoka-search.md](hyoka-search.md) — 事務事業評価の全文検索。頁・出典、索引の作成と本番実行、OCR・項目抽出との境界
- [hyoka-projects.md](hyoka-projects.md) — 事務事業評価の事業ごとの索引。費用・方向性・評価・目標割れで探す、金額を集計する（二重に数えない仕組み）、MCP の 3 つの道具
- [news.md](news.md) — 自治体の新着情報。フィードの台帳 `news_feed_urls.tsv`、3 時間おきの取得と保存（項目は消さない・版の付け方）、本文と添付の PDF、一覧と 1 件の API・MCP の道具（`/api/news.php`・`list_municipal_news`）、全文検索（`/api/news-search.php`・`search_municipal_news`）、本番の worker
- [gyosei.md](gyosei.md) — 行政文書（`/gyosei/`）。情報公開請求で得た文書を I:\行政文書 から選んで、PDF を画像にして作り直し、頁ごとの文字と一緒に置く。台帳 `tools/gyosei/publish.json`、本番への送り方、残り（検索・受付）
- [gikai-live.md](gikai-live.md) — 議会中継の録音と書き起こし。JFIT の生中継から部屋ごとに音声だけを録る常駐の容器 `gikai-live`、録っている途中から gpt-transcribe で書き起こし gpt-6-luna で要約する `gikai-live-transcribe`（区間の切り方・費用・歯止め）、置き場の形、管理者だけが聞ける `/gikai-live/recordings/`
- [mcp.md](mcp.md) — MCP 連携。`/mcp` エンドポイント、ツール定義、設定項目
- [writing-style.md](writing-style.md) — 画面・調査メモ・入札の分析の日本語の書き方。使わない和語と言い換え、英作文の型、翻訳調、変えないもの（引用・タイトル・数字）、調査メモの見出し
- [notes.md](notes.md) — 調査メモ（`/notes/`）。会議録などを調べて分かったことを短くまとめる記事。記事の置き場 `lib/notes/`、頭の欄、下書き、書き方の決まり（事実と指摘を分ける・実名は公人だけ）、公開の手順
- [nyusatsu.md](nyusatsu.md) — 入札の分析（`/nyusatsu/`）。自治体ごとの入札結果の分析。頁の元 `lib/nyusatsu/` はリポジトリの外の台本で作る、判定の値、必ずそろえる項目、確率の意味
- [alerts.md](alerts.md) — 議会中継の新着通知（`/alerts/`）。自治体を選んで購読し、議会中継の要約がそろった日の夕方にプッシュ通知を 1 つ送る（メール・位置は使わない）。中身の無いプッシュと VAPID の署名、送ってよい窓口、預かる情報、購読の状態、API、cron、iPhone の手順、公職選挙法

## 設計・運用

- [search-ranking.md](search-ranking.md) — 検索の並び順。日付順での近接優先、しきい値の根拠、速度への影響
- [multi-municipality.md](multi-municipality.md) — 複数自治体対応の共通設計。slug 正規化、URL ルール、自治体追加手順
- [domain-boundaries.md](domain-boundaries.md) — 自治体文書と選挙ポスター掲示場の所有範囲、許可する共有、互換入口
- [site-design.md](site-design.md) — 画面の作りと言葉。だれのために作るか、共通のヘッダーと 6 つの行き先、資料の色、検索の箱、手元で画面を確かめる方法
- [home-page.md](home-page.md) — トップページ（自治体マップ）の描画方式と表示ルール
- [system-review-2026-11-14.md](system-review-2026-11-14.md) — システム全体のレビュー（公開面・収集と運用・構造）。直したものと、残っている指摘
- [municipalities-page.md](municipalities-page.md) — 自治体一覧。原典（自治体サイト）への入口を地方別・都道府県別の表で見せる画面
- [status-architecture.md](status-architecture.md) — 実行状態管理。PostgreSQL 正本のテーブル構成、表示ルール、JSON 控えの扱いと経緯
- [remote-scraping.md](remote-scraping.md) — リモートスクレイピング運用。事前同期、Celery 巡回、再起動・停止手順
- [access-logs.md](access-logs.md) — アクセスログの置き場所と、プライバシーポリシーで約束した30日以内の削除の仕組み
- [virtual-development-team.md](virtual-development-team.md) — AI エージェントと人間で共同開発するときの役割分担

## 自治体マスタ・URL 調査

- [municipality-master.md](municipality-master.md) — 全国自治体マスタ `municipality_master.tsv` の作成方法
- [local-government-homepages.md](local-government-homepages.md) — 自治体公式ホームページ URL 一覧 `municipality_homepages.csv` の作成方法
- [assembly-minutes-url-survey.md](assembly-minutes-url-survey.md) — 地方議会会議録システム URL 一覧 `assembly_minutes_system_urls.tsv` の調査手順
- [reiki-url-survey.md](reiki-url-survey.md) — 自治体例規集システム URL 一覧 `reiki_system_urls.tsv` の調査手順
- [hyoka-url-survey.md](hyoka-url-survey.md) — 事務事業評価の公開先 `hyoka_system_urls.tsv` の調査手順と全国調査の結果、評価表の取得
- [hyoka-survey.md](hyoka-survey.md) — 事務事業評価の実地調査。総務省の個票を土台に、公式サイトの実物を開いて台帳を作り直す
- [hyoka-common-format.md](hyoka-common-format.md) — 事務事業評価の共通形式1.2.0（形 2.0 に置き換え。機械の抽出の 37 自治体で残っている）。95自治体の専用欄と文中記載の割合、出典付きSchema、6自治体の記録例
- [hyoka-extraction.md](hyoka-extraction.md) — 事務事業評価の機械抽出。38自治体の様式、チェック印・原典照合、対象外頁、再開と本番実行の案
- [hyoka-ai-extraction.md](hyoka-ai-extraction.md) — 事務事業評価の AI による書き写し。構造化していない自治体の PDF を升目の一覧にして gpt-6-luna に書き写させ、原典と機械で照合する。凡例と自動の比べ、一括処理、本番での流し方
- [hyoka-forms.md](hyoka-forms.md) — 事務事業評価の様式ごとの読み取り。Codex が自治体の様式に合わせた読み取りプログラムを書き、同じ様式の文書を AI なしで読む。番地の照合、検算、正解との突き合わせ、川崎市の結果
- [hyoka-display.md](hyoka-display.md) — 事務事業評価の画面。詳細画面の事業の一覧、収集・公開状況と自治体一覧の取り込みの数、控え `data/hyoka` の作り方
- [hyoka-verification-review.md](hyoka-verification-review.md) — 事務事業評価の設計の見直し（案）。目的は税金の無駄遣いの検証。取り違え、検証の問い、実物を読んだ頻出項目の調査
- [hyoka-format-2.md](hyoka-format-2.md) — 事務事業評価の形 2.0（共通形式、2026-11-05 採用）。全欄の層と検証の層、体系の道筋と事業の階層、金額の段階と円、評価のそろえ方、文章の項目、値の状態、検算、実装の状況
- [kansa-url-survey.md](kansa-url-survey.md) — 包括外部監査の報告書の公開先 `gaibu_kansa_system_urls.tsv` の調査と、報告書の取得
- [news-feed-survey.md](news-feed-survey.md) — 自治体の新着情報の RSS・新着一覧ページの全国調査（2026-11-13）と、作るときの案
- [collection-gap-survey.md](collection-gap-survey.md) — 会議録・例規集の収集取りこぼしの現況。取りこぼしの型、直したもの、残っている課題、調査の再現手順
- [collection-gap-survey-history.md](collection-gap-survey-history.md) — 収集取りこぼしの調査と修正の記録。ラウンドごとの時系列の全記録
- [collection-design-issues.md](collection-design-issues.md) — 収集の不具合が繰り返し出る原因の分類と、直す順序
