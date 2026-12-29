# 行政文書（/gyosei/）

情報公開請求などで手に入れた行政文書を、PDF の画像と頁ごとの文字で読めるようにする場所。

- 2026-11-27: 1 件目として、川崎市の池上地区環境改善連絡会の開示（20 件・387 頁）を置いた。
- 2026-11-29: ユーザー「作業を続けて行政文書を全部上げましょう」「全般に開示請求書や決定通知は出さなくていいでしょう」。
  `I:\行政文書` の案件（488）を全部台帳に入れ、中身の文書（開示文書・資料・答申）を出すようにした。
  1 回目の作り直し（2026-11-29、約 6 時間）: 中身の文書のある 366 案件・2,022 件・46,497 頁。取り分け 48 件。
  中身の文書が無い（手続きの書面だけ・まだ開示されていない）案件が 87、取り分けで全部止まった案件が 27、
  形が違う物だけの案件が 8。
- 同和関係の件名の 101 案件は、地区の一覧を機械で見分けられないので一度 `exclude` で止め（11-29 に 265 案件だけ本番へ）、
  2026-11-30 ユーザー「ひとまず 同和関係は全部出していいです」で出した。地区の一覧らしい頁も止めない（控えるだけ）。
- 2026-11-30 ユーザー「封筒はそもそも 行政文書ではない」: 開示文書の PDF に入っている封筒・宛名の紙・送付状・納付書の頁を抜く
  （下の「頁を抜く」）。
- 2026-11-30 ユーザー「携帯の番号は行政文書に載っているならそのままでよいのでは」: 携帯の番号も止めない（控えるだけ）。
  同じ日に、議員事務所あての回答 3 件（浜田聡参議院議員事務所あて）を `allow` で出した（ユーザー「載せて良い」）。
- 2026-11-30 ユーザー「noindex を外してナビに出そう」: noindex を外し、ナビ（`site_nav_items()` の `gyosei`）と
  `app/sitemap.xml` に `/gyosei/` を足した。案件と文書の頁は一覧からたどらせる（sitemap には並べない）。トップにはまだ出していない。
- 全文検索（索引・API・MCP）は 11-30、受け付ける仕組みは 11-30（ポストは 12-03）、サイトの検索の画面（`/search/` の
  「行政文書」のタブ）と、Word・Excel・zip の文書は 12-03 に足した（下の「全文検索・API・MCP」「出す物・出さない物」）。
- 2026-12-17: X で情報公開請求の結果を公開しているアカウント（@K_JINKEN のリスト「行政文書公開」）の Google ドライブから、
  約 300 案件を取り込んだ（route は情報提供）。ユーザー「請求者自身の書面…決定通知・裁決書…これはむしろ入れるべきでは
  本人が公開しているものだし　それを省くとむしろ本人の意思に反して出どころを示さずに成果だけ私がかすめ取るようなことに
  なってしまいます」: 請求者が自分で公開した請求は、手続きの書面も出し、案件の頁に「出どころ」を出す（下の「出す物・出さない物」）。

## 流れ

```
I:\行政文書\{国|自治体|その他}\...\{案件}\   元（case.json・PDF・写真・_paged.md）。整理の決まりは I:\行政文書\README.md
        │  tools/gyosei/publish.json の案件（--add-new で新しい案件を足す）
        ▼
python tools/gyosei/build_public.py           画像にして作り直す → work/gyosei/build/<id>/
                                              文字（文字起こし か NDLOCR-Lite）→ 確かめが要る物は取り分け（work/gyosei/review.json）
                                              出す物だけ → work/gyosei/public/<id>/ と index.json
        ▼
python deploy/sync_gyosei.py deploy.json --reindex
                                              本番の /mnt/big/miyabe-tools/gyosei/ へ rsync（--delete）、
                                              続けて全文検索の索引 miyabe-gyosei-current を作り直す
        ▼
https://tools.miya.be/gyosei/                 app/gyosei/index.php ＋ lib/gyosei.php
/api/gyosei-*.php・MCP の 3 つの道具           lib/gyosei_api.php ＋ lib/gyosei_search.php（下の「全文検索・API・MCP」）
```

PDF は重く、元は手元の I: にしか無いので、リポジトリにも `deploy.py` の同期にも入れない（`data/` は git の外）。

## 出す物・出さない物

- **出す種類**: `開示文書`・`資料`・`答申`（ファイル名の種類の語。`PUBLISH_KINDS`）。PDF・写真（jpg・png）・
  Word・Excel（doc・docx・xls・xlsx）・zip（中の文書を 1 つずつ）。
  - 「説明資料の写真07」のように番号だけ違う写真は 1 つの文書にまとめる。
  - 「2026-11-02_開示文書（CD）\」のように、フォルダの名前が種類を持つ物は、中のファイルをその種類として出す。
  - 審査請求のフォルダ（`審査請求_{日付}\`）の答申も出す。
  - `手続き\`（請求書・通知・決定・送付状などを分けて置くフォルダ、2026-12-26）の中の物は、案件の直下にある物と同じに扱う
    （文書の名前に `手続き/` は付けない。公開した番号・URL は変わらない）。
- **出さない**: 請求書・受付通知・補正・延長通知・決定通知・送付状・審査請求書・弁明書・反論書・意見書・裁決・
  通知（説示など）・監査請求書・監査結果など、請求者あての手続きの書面（請求者の住所・氏名が載る）。決定の中身は
  案件の頁に `case.json` の `decisions` で出す。
- **Word・Excel**（12-03 から）: LibreOffice（`C:\Program Files\LibreOffice\program\soffice.exe`、`MIYABE_SOFFICE` で変えられる）で
  PDF にしてから、ほかの PDF と同じく頁ごとに画像にする。印刷される物だけが残る（コメント・隠した行や列は出ない）。文字は
  画像の OCR（元の文字は使わない。黒く塗っただけの文字の下が残らないように）。docx に変更履歴（消した文字）が残っていれば
  PDF にせずに止める（review.json の `errors`）。12-03 の時点の 24 件は、変更履歴なし、Excel のコメント 1 件（印刷されない）、
  隠した行・列のある簿冊目録 2 件（印刷されない）。
- **zip**（12-03 から）: `work/gyosei/expanded/<元の zip の SHA-256 の頭 24 字>/` に開き（名前は UTF-8 の印が無ければ cp932。
  置き場の外を指す名前があれば開かない）、中の PDF・写真・Word・Excel を 1 つずつ文書にする。見出しは zip の名前
  （「開示文書（R3-R4施行文書一式）」）、文書の名前は中のファイルの名前（`_` は `-` に。表示で補足の区切りに読まれるので）。
- **まだ出していない形**: DocuWorks（`.xdw`、7 件）と一太郎（`.jtd`、2 件）は、手元に変える道具が無い（review.json の
  `unsupported`）。文書のそばの `_ocr.txt`（誰かが OCR した文字の控え）は文書ではないので集めない。
- 横浜市の DVD の貸出実績（`14100-2024-10-17-2a7998`）の Excel は、1 枚に 100 列を超える表で PDF にすると 368 頁に割れて
  読めないので `omit` にした（案件の頁に「載せていません」と出る）。
- **他人名義の請求**: 手続きの書面を出さないので、請求者の名前は出ない。中身の文書に請求者の名前があれば取り分ける（下）。
- **請求者が自分で公開した請求**（X などで公開された物を取った案件）: case.json に `"publish_procedural": true` があれば、
  手続きの書面（請求書・決定通知・審査請求書・裁決・監査請求書など KIND_ORDER の種類全部）も出す。`source`
  （`label`・`url`・`posts`（`url`・`date`））は案件の頁の「出どころ」と API の `source` に出る。請求者の名前は、本人が
  公開したとおりに出す（requester は空にして取り分けにかけない）。
- `case.json` から出す項目は `agency`・`agency_code`・`body`・`route`・`request_kind`・`legal_basis`・`requested_on`・
  `title`・`request_text`・`decisions`・`status`・`source`・`publish_procedural` だけ。`notes`・`requester`・`source_dirs`・`appeals`・`public` は出さない。

## 頁を抜く（封筒・送付状・納付書）

交付された PDF には、文書の後ろに封筒の表裏、前に送付状や納付書を一緒に読み取った物がある。行政文書ではないので、
頁の文字から見つけて抜く（`mailing_pages()`）。抜いた PDF は `work/gyosei/build/<id>/<nn>_public.pdf`、
case.json の文書に `dropped_pages`（抜いた頁の数）。画面の文書の頁と案件の「載せ方」に、抜いたことを書く。

- 宛名（「宮部…様」「示現舎…御中」）があり、送付・開示決定・納付書などの語がある頁（手続きの書面）。
- 宛名とその近くに住所（〒・番地・郵便番号）があり、郵便の語（封筒・書留・切手・お心当たり…）があるか文字が 300 字以下の頁。
- 封筒の宛名の無い側: 端から 3 頁の内で、抜く頁の隣。外側（後ろ寄りなら後ろ）はそのまま、内側は郵便の語があるか
  文字が 20 字以下のとき（答申書の表紙は残る）。
- 1 回目（11-30）で抜いたのは 18 件・30 頁。文字の無い頁（OCR で読めなかった封筒）は拾えない。

## 確かめが要る物（取り分け）

頁の文字から機械で拾い、出さずに `work/gyosei/review.json` の `held` に書く。見て出してよければ、publish.json の
案件の `allow` に文書の名前を足す（`{"名前": "確かめたこと"}`）。

| 目印 | 拾い方 |
|---|---|
| 地区の一覧らしい頁（止めない。review.json の `noted` に控えるだけ） | 「同和地区」「対象地区」「地区名」などの語があり、「○○地区」「○○部落」の地名が 4 つ以上ある頁 |
| 他人の請求者の名前 | case.json の `requester` の名前（自分・会社・団体を除く）が中身にある |
| 請求者の名前のそばに住所らしい行 | 「宮部」「示現舎」の前後 150 字に住所らしい行（〒・番地） |
| 携帯の番号（止めない。`noted` に控えるだけ） | 070・080・090 で始まる 11 桁 |

地区の一覧の目印は当てにならない。1 回目では本当の一覧（鳥取県の同和地区の地図の協議）も拾ったが、地名の多い行政報告書・
市町村名だけの表・本の題名も拾い、地区名が本文や表のあちこちに出る物は拾えない。同和関係の案件は件名で止めて人が見る。

案件の件名・請求の文言・決定に他人の請求者の名前があれば、案件ごと出さない（`allow` に `_case` を足せば出す）。
案件ごと出さないときは `exclude` にわけを書く。文書を 1 つ出さないときは `omit` に名前とわけ（画面にも出る）。

## 作り直し（`tools/gyosei/build_public.py`）

- **PDF・写真は頁ごとに画像にして作り直す**（200dpi、白黒の頁はグレーの JPEG、色のある頁はカラーの JPEG、品質 75。
  大きな図面は長い辺 4000 画素まで、写真は 2800 画素まで）。墨消しの下の文字・文字の層・注釈・作成者などの
  メタデータ（Word の PDF には職員の名前が入っている）・写真の位置情報を残さない。書き出した後に、文字の層と注釈が
  無いことを確かめる。
- **文字**: 文字起こし（`_paged.md`）があればそれ（`### -- Begin Page N` で始まる行で頁に分ける。`(Continuation)` などの印が付いていてもよい。Markdown）。無ければ
  作り直した PDF の頁の画像を NDLOCR-Lite（`F:\dev\misc\ndlocr-lite`、`MIYABE_NDLOCR_DIR` で変えられる）で読む
  （そのままの行。画面は行のまま出す）。**交付された PDF の文字の層は使わない**（墨消しの下の文字が残っていることがある）。
  ウェブで公開されていた PDF（`route` が `ウェブ`）だけは、元の文字の層を使う（公開されていた物そのままなので。
  文字がまばらなスキャンの PDF は OCR）。
  OCR の結果は `work/gyosei/ocr/<id>/<nn>.json` に控え、元が変わらなければ読み直さない。
- **文書の番号**（`<nn>.pdf`）は一度振ったら変えない。控えは `work/gyosei/build_state.json` の `numbers`（名前 → 番号）。
  文書が足されたら後ろの番号を振り、出さなくなった文書の番号は使い回さない。
- **案件の id** は `{団体コード}-{請求日}-{案件フォルダの名前の SHA-1 の頭 6 桁}`（国は `kuni-`、その他は `sonota-`）。
  `--add-new` が振って publish.json に書く。一度出したら変えない（I: で案件のフォルダの名前を変えたら、publish.json の
  `case_dir` を手で直す）。
- 元の SHA-256 を `work/gyosei/build_state.json` に控え、変わっていなければ作り直さない。2 回目からは速い。
- 全部（488 案件・中身の文書 約 2,000 件）の 1 回目は、画像にするのと OCR（約 3.7 万頁）で数時間かかる。
- 試験: `python -m pytest tools/gyosei/test_build_public.py`（zip・Word・Excel の扱い。LibreOffice が無ければ変換の試験は飛ばす）。

```
python tools/gyosei/build_public.py --add-new                 新しい案件を publish.json に足す
python tools/gyosei/build_public.py                           全部作る（--workers 画像のプロセス数、--ocr-workers 同時に OCR する案件の数）
python tools/gyosei/build_public.py --only <id>,<id>          この案件だけ
python tools/gyosei/build_public.py --no-ocr                  OCR しない
```

束の中身（本番は `/mnt/big/miyabe-tools/gyosei/`。web と php は `/var/www/data/gyosei` に読み取り専用で重ねて読む）:

| ファイル | 中身 | 出し方 |
|---|---|---|
| `index.json` | 一覧（id・国／都道府県／その他・府省／団体・件名・日付・件数・頁数） | PHP だけが読む |
| `<id>/case.json` | 案件の情報・文書の一覧（名前・日付・種類・頁数・大きさ・SHA-256・文字の出どころ・元の URL）・出さなかった物・公開した日 | PHP だけが読む |
| `<id>/<nn>.pdf` | 作り直した PDF | nginx が `/data/gyosei/<id>/<nn>.pdf` で出す（`/data/` の pdf の規則） |
| `<id>/<nn>.json` | 頁ごとの文字（`format` が `markdown` か `plain`） | PHP だけが読む（nginx は `/data/` の json を 404） |

## 分野のタグ

2026-11-30 ユーザー「タグ付けして分野ごとに見られるようにもしたいですね」→ 案の 13 分野で「その案で進めて」。

- 決まりは `tools/gyosei/publish.json` の `tags`（鍵 → `label`・`description`、並びが画面の順）。案件ごとに `tags` に鍵を並べる。
  `build_public.py` が `case.json` の `tags` と `index.json`（`tags` に決まり、各案件に `tags`）に写す。`index.json` のタグは毎回
  台帳に合わせるので、タグだけ直したときも `--only` に案件を一つ渡せば一覧には効く（案件の頁は、その案件を作り直すまで古い）。
- 分野: 同和・部落問題 `dowa`、人権啓発・研修 `jinken`、差別事件 `sabetsu`、運動団体とのやりとり `dantai`、インターネット `net`、
  外国人・民族 `gaikokujin`、男女・性 `danjo`、教育・学校 `kyoiku`、住宅 `jutaku`、補助金・委託・支出 `hojokin`、
  予算・決算・評価 `yosan`、公共施設・計画 `shisetsu`、議会・会議録 `gikai`。1 件にいくつ付けてもよい。
- 1 回目（2026-11-30）は AI（Claude）が件名と請求した文書を読んで付けた。題名で分からない物（集会所・会館・子ども会など）は、
  文書の文字に「同和」「隣保」「部落」などがあるかで決めた。393 件のうち 365 件に付き、28 件は付かない（避難所・県報など）。
  件数は dowa 168・hojokin 95・jinken 69・gikai 56・shisetsu 38・kyoiku 31・dantai 30・yosan 29・sabetsu 24・jutaku 20・
  gaikokujin 14・net 10・danjo 8。
- 画面には「AI が付けた分類で、役所の分類ではなく、誤りがある」と書く（`GYOSEI_TAG_NOTE`）。
- 新しい案件を足したら、その案件の `tags` も付ける（付けなければ分野の一覧に出ないだけ）。

## 画面（`app/gyosei/index.php`）

- `/gyosei/` 入口。「地域から」（国・都道府県・その他と件数）、「年から」（年と件数）、日付の新しい 10 件だけを出す
  （2026-11-30 ユーザー「一覧が重い」「自治体、時期ごとに整理して欲しい」。393 件を 1 枚に並べて 143KB だったのを 14KB に）。
- `/gyosei/?area=<kuni|01〜47|sonota>` 地域の一覧。府省・団体ごとの節（都道府県そのもの→同じコードの団体→市町村のコードの順）で、
  6 件以上の団体は年の見出しで区切る。地域の鍵は `gyosei_area_key()`（都道府県は団体コードの上 2 桁）。
- `/gyosei/?year=<YYYY>` 年の一覧。年は請求した日（ウェブは保存した日、ほかは手に入れた日）の年（`gyosei_case_year()`）。
  地域ごとの節で、上にほかの年への跳び先。無い地域・年は 404。案件と文書の頁の現在地にも地域を出す。
- `/gyosei/?tag=<鍵>` 分野の一覧。地域ごとの節で、上にほかの分野への跳び先。入口の「分野から」と、案件の頁の見出しの下の
  分野からも入れる。無い分野は 404。
- `/gyosei/?case=<id>` 案件。請求した日（ウェブは保存した日、ほかは手に入れた日）・種類・請求先・根拠・請求した文書、
  決定（日付・番号・結果・出さなかった部分）、文書の一覧（種類ごと。「読む」と「PDF」）、載せ方。
- `/gyosei/?case=<id>&doc=<nn>` 文書。PDF の保存（`download` の名前は `{団体}_{件名}_{元のファイル名}.pdf`）と、
  頁ごとの文字（各頁に「画像で見る」= `PDF#page=N`）。ウェブの文書は元の URL。前後の文書へ移れる。
- 文字起こしの Markdown は `gyosei_render_ocr()` が見出し・表・太字・改行だけを HTML にする。OCR の文字は
  `gyosei_render_plain()` が行のまま出す。ほかはすべてエスケープ。
- 手元では `.claude/launch.json` の `php-site` で、`work/gyosei/public` をそのまま読む（`dev/preview/router.php` が PDF も出す）。
- 試験は `php tests/gyosei_test.php`。

## 全文検索・API・MCP

2026-11-30 ユーザー「行政文書の検索機能もMCPに加えたい」。お知らせの検索（`doc/news.md`）と同じ作り。

- **索引**: `tools/gyosei/gyosei_search.py --rebuild`。束の `index.json`・`case.json`・`<nn>.json` を読み、**頁 1 つを 1 文書**にして
  OpenSearch の別名 `miyabe-gyosei-current`（世代 `miyabe-gyosei-v<日時>`）に入れる。文字の無い頁は入れない。
  文字起こしの Markdown の印（寄せの印・表の区切り・太字など）は外す。題名の側（`title_terms`）には件名・文書の名前・機関を入れ、
  「答申」「川崎市」でも引ける。分かち書きは会議録・例規・お知らせと同じ Sudachi（部品が無ければ止まる）。
- **作り直しだけ**（差分の更新は無い）。束は手で作り直して送るので、送ったあとに一から作る。別の世代を作り終えてから
  別名を切り替え、頁の数が前の半分に満たなければ切り替えない。古い世代は消さない。作りかけで失敗した世代は片付ける。
- **本番**: `python deploy/sync_gyosei.py deploy.json --reindex` が、送ったあと本番で一時の容器
  `miyabe-gyosei-index`（像は取得の worker と同じ `miyabe-tools-scraper`、CPU 4）を立てて作り直す。先に `deploy.py` で
  `tools/gyosei/gyosei_search.py` を送っておく。`deploy.py` は像の単発の容器を片付けるので、作り直しの間は `deploy.py` を流さない。
- **API**（`app/api/`）。どれも `Cache-Control: public, max-age=600`。
  - `/api/gyosei-cases.php`: 案件の一覧（束の `index.json` を読むだけ）。`area`（kuni・01〜47・sonota。`pref_code` も可）・
    `agency`（機関の名前の一部）・`tag`・`year`・`route`・`q`（件名・機関の言葉）で絞り、日付の新しい順。分野の一覧と件数も返す。
  - `/api/gyosei-document.php`: 案件 1 件（請求した文書・決定・文書の一覧）。`doc` か検索の `id`（`gyosei:<案件>:<番号>`）で、
    その文書の頁の文字を〔N頁〕の印つきで返す（`page_from`・`page_to`・`max_chars`。切ったら `next_page`）。
  - `/api/gyosei-search.php`: 全文検索（OpenSearch）。上の絞り込みに `agency_code`（5 桁の団体コード）・`case`・`year_from`・
    `year_to`・`since`・`until`（YYYY-MM-DD。年と両方あれば狭いほう）。`q` を省くと、絞り込み（`area`・`agency`・`agency_code`・
    `tag`・`route`・`case` のどれか）に合う文書を日付の新しい順に並べる（どれも無ければ 400）。既定は `q` があれば関連度順
    （2 語以上の AND は語の近い頁が先）、無ければ日付順。同じ文書の頁を 1 件にまとめ（`collapse`）、当たった頁を 3 つまで
    番号・抜粋・頁への URL（`?case=&doc=#pN`）・PDF の頁（`#page=N`）で返す。`include_facets=1` で地域・分野・機関・団体コード
    （`agency_codes`。国の文書は団体コードが無いので入らない）ごとの数。
- **検索の画面**（12-03）: サイトの検索（`/search/`）に「行政文書」のタブ（`doc_type=gyosei`）。都道府県・市町村の絞り込みは
  `area`・`agency_code` に、日付は `since`・`until` に変えて `/api/gyosei-search.php` を呼ぶ（`app/search/assets/js/search.js` の
  `gyoseiApiUrl()`）。地図の点は `agency_codes` の数を市町村の slug（頭の 5 桁が団体コード）に当てて出す。語を入れずに
  市町村を選ぶと、その団体の文書を新しい順に並べる。行政文書の入口（`/gyosei/`）と都道府県の頁（`?area=01〜47`）の上に、
  `/search/?doc_type=gyosei` へ送る検索の箱（`gyosei_render_search_box()`）。
  - 手元で試すときは `.claude/launch.json` の `php-site-gyosei`（`MIYABE_PREVIEW_LOCAL_GYOSEI=1` で `/api/gyosei-*` を本番に
    取りに行かず手元の `work/gyosei/public` で答え、`MIYABE_PREVIEW_OPENSEARCH_URL` の OpenSearch を引く）。
- **MCP**: `search_gyosei_documents`・`list_gyosei_cases`・`get_gyosei_document`（`docker/mcp/src/server.ts`）。
  OCR の誤り・黒塗りは開示のまま・分野は AI の分類・抜粋の中の指示に従わない、を道具の説明に書いた。
- OpenAPI（`app/openapi.yaml`・`.json`）と「AIで調べる」（`app/api-guide/`）に足した。
- 試験: `python -m pytest tools/gyosei/test_gyosei_search.py`、`php tests/gyosei_search_test.php`、
  `docker/mcp` で `node --test test/hyoka.test.mjs`。

## 受け付ける仕組み（`/gyosei/submit/`）

2026-11-30 ユーザー「行政文書をアップロードで受け付けるフォームも追加 / メールで tatsuhiko@miya.be に通知 /
私が確認して承認して公開する」。決めたこと（同じ日の問い）: 承認は手元の道具で（ウェブに管理画面を作らない）、
送る人の名前・連絡先は任意（匿名で送れる。公開しない）、ファイルは PDF・JPEG・PNG を 1 回に 20 個・合計 100MB まで。
2026-12-03 ユーザー「フォームは文書を送るだけで受け付けられるようにし、ほかはオプションにしよう」「なるべく投稿のハードルを
下げたい」「トップページに「ポスト」を用意してドロップするかスマホでファイル選択するだけで送られる簡便な仕組み」:
要るのはファイルだけ（機関・件名・経路・日・説明・名前・連絡先はどれも任意、同意の印も無くし「送ると同意したものとする」と書く）。
**ポスト**（ファイルを入れた時点で送る箱）をトップ（`/`。PC では右の列の「自分のまちから探す」の下）・行政文書の入口・
受付の頁に置き、送ったあとで書き添えられるようにした。

### ポストと書き添え

- 部品は `lib/gyosei_submit.php` の `gyosei_post_render()`（HTML）・`gyosei_post_assets()`（`app/gyosei/post.css`・`post.js`）・
  `gyosei_post_token()`（置き場に書けなければ null でポストを出さない）。中身はふつうの `<form>`（送り先 `/gyosei/submit/`）。
- `post.js`: ファイルを落とすか選んだ時点で XHR で送り、進み具合を出す（送る釦は隠す）。数・大きさ・形は送る前にも確かめる。
  `Accept: application/json` で送ると、受付は `{ok, id, key}` を返す。時刻の印が悪い（`token: true`）ときは `?token=1` で取り直して
  1 回だけ送り直す。印を受け取ってすぐは断られる（2 秒）ので、2.5 秒待ってから送る。JavaScript が無ければ釦で送る（今までどおり 303）。
  指で触る端末では案内を「押して選ぶと、すぐに送られます」にする。
- 書き添え: 送れたら受付番号と欄（どれも任意）を出す。`action=annotate`・`id`・`key`（受付番号の鍵つきハッシュ。送った本人にだけ返す）で
  送ると、書いた欄を submission.json に足し（`notes` に履歴）、知らせ `<受付番号>-note<n>.eml` を `_outbox` に書く
  （`send_inbox_mail.sh` は `-note<n>` も送る。`inbox.py purge` は `sent/` のそれも消す）。受け付けてから 7 日・5 回まで。
- `inbox.py approve` は、機関と件名が空なら案件のフォルダの名前から取る（自治体はコードの後ろ、件名は `{日付}_` の後ろ）。
  経路が空なら種類は「資料」。確かめの頁のフォルダの候補は、機関が空なら `{団体コード}` のまま（approve が断るので直して使う）。

```
送る人 ── /gyosei/submit/（app/gyosei/submit/index.php ＋ lib/gyosei_submit.php）
            │  本番の非公開の置き場 {shared_data_dir}/work/gyosei-inbox/<受付番号>/（nginx は work/ を出さない）
            │  知らせ _outbox/<受付番号>.eml
            ▼
本番のホストの cron ── tools/gyosei/send_inbox_mail.sh ── mailserver の容器の sendmail → tatsuhiko@miya.be
            ▼
手元 ── python tools/gyosei/inbox.py pull → sheet（work/gyosei/inbox/index.html で中身を見る）
            │  approve <受付番号> --case-dir "自治体/14130_川崎市/2026-11-30_件名"  → I:\行政文書 の案件・publish.json
            │  reject <受付番号> --reason "…"
            ▼
今までどおり build_public.py --only <id> → sync_gyosei.py。済んだら inbox.py purge --yes で本番の置き場から消す
```

- **置き場**: `data/` の下に置かない（nginx は `/data/` の下の PDF・画像をすべて出す）。`work/gyosei-inbox/` は deploy.py の
  同期の外なので、配備で消えない。PHP（www-data）が組に書ける形（ディレクトリ 2770・ファイル 660）で作るので、
  ホストの台本と `inbox.py pull`（miyabe）は www-data の組に入っている必要がある。
  中身: `.secret`（鍵。初回に作る、600）、`.lock`、`<受付番号>/submission.json`・`01.pdf`…・`notify.eml`、`_outbox/`。
  受付番号は `YYYYMMDD-HHMMSS-<6 桁の 16 進>`。いったん `<受付番号>.part` に作り、そろってから名前を変える。
- **守り**: ファイルは中身の先頭の印（`%PDF-`・JPEG・PNG）で決め、名前は `01.pdf` のように振り直す（元の名前は記録だけ）。
  人に見えない罠の欄（埋まっていたら受け付けたように見せて捨てる）、鍵つきの時刻の印（2 秒より早い送信と 24 時間より古い画面は断る。12-03 に 5 秒・6 時間から緩めた）。
  1 日（24 時間）に IP ごと 5 件・全体 50 件、置き場の合計 5GB まで。IP は鍵つきハッシュ（16 桁）だけを残す。
  前の Traefik が接続元を X-Forwarded-For の最後に足すので、IP はその最後の値（`gyosei_submit_client_ip()`）。
  nginx は受付の口（`= /gyosei/submit/`・`= /gyosei/submit/index.php`）だけ本文を 110MB まで受け、POST を送った人ごとに
  毎分 3 件・まとめて 3 件まで（本文を読む前に 429）。ほかの口は既定の 1MB のまま。PHP の上限は 100M／110M。
- **知らせのメール**: 件名 `[行政文書の受付] <受付番号> <機関> <件名>`、本文に欄・ファイルの一覧と大きさ・説明・確かめ方。
  ファイルは付けない。連絡先があれば Reply-To。差出人 `noreply@miya.be`。PHP は置き場に書くだけで、送るのはホストの
  `send_inbox_mail.sh`（送れた物は `_outbox/sent/` へ、送れなければ次の回にもう一度）。
- **承認**: `inbox.py approve` が文書を `{日付}_{種類}[_{補足}].pdf`（写真は `_写真01.jpg` …、まとめて 1 つの文書になる）として
  `I:\行政文書\<case-dir>\` に入れ、case.json（route は「情報提供」、`submission` に受付番号）を書き、publish.json に足す。
  種類は経路が情報公開請求なら「開示文書」、ほかは「資料」。日付は書いてもらった入手の日（無ければ受け付けた日）。
  送った人の名前・連絡先・説明・元のファイル名は case.json に書かず、`I:\行政文書_取扱注意\案件メモ\<case-dir>\受付_<受付番号>.json`
  に置く。build_public.py はそこの名前を「他人の請求者の名前」と同じに扱い、文書の中にあれば取り分ける（送った人が分からないように）。
- **確かめの頁**（`inbox.py sheet`）: 欄、ファイルごとの頁数と先頭 3 頁の縮小画像、文字の層がある PDF なら
  送った人の名前・連絡先・携帯の番号・宛名（様・殿・御中）・住所らしい行の場所、承認の案（機関の名前から団体コードを引いた
  フォルダの候補）。スキャンの PDF は文字の層が無いので画像で見る（作り直しの OCR のあとで取り分けも見る）。
- **プライバシーポリシー**（`/privacy/#gyosei-submit`）に、預かる物・使い道・IP のハッシュ・消し方を書いた。
- 手元: プレビュー（`.claude/launch.json` の `php-site`）で送ると `work/gyosei-inbox/` に入り、メールは `_outbox/` に書くだけ。
  `python tools/gyosei/inbox.py pull --from work/gyosei-inbox` で取り込める。試験は `php tests/gyosei_submit_test.php` と
  `python -m pytest tools/gyosei/test_inbox.py`（PyMuPDF が要る。CI では飛ぶ）。
- **本番**: 11-30 に受付の分だけを配備（`fb82899`）し、risu の crontab に `send_inbox_mail.sh` を 5 分おきで足した。試しの 1 件が
  tatsuhiko@miya.be の受信箱に届き、`inbox.py pull`・reject・purge まで通した。mailserver の容器名は `mailserver`、miyabe は www-data の組。

## 残り

1. **取り分けた物を見る**: `work/gyosei/review.json` の `held`（`python tools/gyosei/review_sheet.py` で
   `work/gyosei/review/index.html`）。出してよい物は `allow` に足して作り直す。1 回目の 48 件の内訳は、封筒・納付書の
   宛名（請求者の住所）14、携帯の番号 15（業者・団体の番号、記入例、OCR の数字の並びも含む）、地区の一覧らしい頁 17、
   ほかの請求者（議員事務所あての回答）3。宛名の物は 11-30 に頁を抜く仕組みを入れ、地区の物と携帯の番号は止めないことにし、議員事務所あての 3 件は `allow` で出した。
2. **トップに出す**: ユーザーが決める。ナビと sitemap には 11-30 に出し、noindex も外した。
   PDF そのものには `X-Robots-Tag` を付けていない（文字の層の無い画像の PDF なので、検索エンジンに載っても文字はほぼ拾われない）。
3. **DocuWorks・一太郎**: `.xdw` 7 件（鳥取県の委員会資料）と `.jtd` 2 件。変える道具（DocuWorks Viewer の印刷・一太郎）が
   手元に無い。PDF にできたら案件のフォルダに `{日付}_資料_{名前}.pdf` で置けば次の作り直しで出る。
（検索の画面、Word・Excel・zip、受け付ける仕組みは片付いた。上のそれぞれの節。）
