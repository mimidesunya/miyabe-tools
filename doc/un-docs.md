# 国連の人権文書（日本・差別がらみ）の収集

国連の人権の仕組みが日本について出した文書と、日本政府・NGO がそこへ出した文書を集め、差別の主題ごとに引けるようにする。2026-12-20 に始めた。集めた原文は手元（`work/un_docs/`、リポジトリの外）にあり、公開用の束にしてサイト（`/un/`）・API・MCP に載せる（下の「サイト・API・MCP」）。

## 集めるもの

| 出どころ | 中身 | 道具 |
|---|---|---|
| 条約機関データベース（tbinternet.ohchr.org）の日本の頁 | 人種差別撤廃委員会（CERD）・自由権規約委員会（CCPR）・社会権規約委員会（CESCR）・女性差別撤廃委員会（CEDAW）・子どもの権利委員会（CRC）・拷問禁止委員会（CAT）・障害者権利委員会（CRPD）・強制失踪委員会（CED）の、日本の審査の文書すべて。政府報告、事前の質問と回答、総括所見、審査の記録（summary records）、NGO などの市民社会の資料、フォローアップ。773 本（2026-12-20） | `tools/un_docs/collect_treaty_bodies.py --country JPN` |
| 同じデータベースの検索 | 5 委員会の一般的勧告・一般的意見（CERD 44・CEDAW 42・CRPD 19・CCPR 37・CESCR 29）。データベースにファイルの無い国連文書（CERD の第 40 号など）は ODS から取る。CERD の第 29 号（世系による差別＝部落差別に当たる）・第 35 号（ヘイトスピーチ）・第 30 号（市民でない者）など | `collect_treaty_bodies.py --search "TreatyID=6&DocTypeID=11" --name GENERAL-CERD`（3 CEDAW・4 CRPD・8 CCPR・9 CESCR） |
| 普遍的定期的審査（UPR）の日本の頁 | 第 1〜4 回の政府報告・国連の資料のまとめ・関係者の情報のまとめ・作業部会の報告・政府の回答（国連文書）、OHCHR に置いた事前質問・勧告の一覧、第 3・4 回の関係者（NGO・国内人権機関）の提出物（uprdoc.ohchr.org） | `tools/un_docs/collect_un_documents.py upr --country JPN --index-file …` |
| 特別手続の訪日報告 | 人種主義（2005 ディエン）・人身取引・移住者・水と衛生・健康（福島）・児童の売買・表現の自由（2016 ケイ、政府の意見を含む）・ハンセン病（2020）・ビジネスと人権（2023）、女性に対する暴力（1996 クマラスワミ）・人権小委の性奴隷制（1998 マクドゥーガル）。記号の一覧は `tools/un_docs/sources_jpn.json` | `collect_un_documents.py sp --country JPN` |
| 世界人権索引（UHRI、uhri.ohchr.org） | 条約機関・UPR・特別手続の勧告と所見を段落ごとに切り、主題（人種差別・女性への差別・平等と差別の禁止など）と対象の人々（少数者・先住民族・移住者・LGBTI・障害者など）を付けたもの。全世界の全データを JSON で配っている（毎日更新） | `curl https://uhri.ohchr.org/api/uhri/export-results/export-full-en.json` |

文書は英語の原文（国連の公用語に日本語は無い）。文書ごとに英語の PDF を取り、無ければ Word を取る。

## 2026-12-20 の結果

- 文書 1171 本（条約機関の日本の審査 773・UPR 212・特別手続 15・一般的勧告と一般的意見 171）、939MB。取れなかったもの 9 本（条約機関 4: CEDAW/C/SR.890・891 と CRC/C/Q/JPN/2 はデータベースにも ODS にもファイルが無い、INT/CRC/NGO/JPN/33525 は 68MB の手前で毎回切れる。UPR 5: OHCHR に置いた PDF が 403）。
- 本文のあるもの 1109 本。無い 61 本のうち 54 本は画像の PDF（委員会から政府への書簡・代表団の名簿・NGO の資料など、OCR が要る）、残りは表計算とスライド。
- UHRI の日本の段落 1749（UPR 726・CEDAW 159・CCPR 152・CRC 139・CERD 131 など）、うち差別がらみ 1043。
- 特別手続の記号は UHRI の日本の段落に出てくる記号と突き合わせて、抜けていた 2 本（対外債務 2013・国内避難民 2022）を足した。

主題ごとの文書の数（言い回しが 1 回でも出てくる文書）と UHRI の段落の数:

| 主題 | 文書 | UHRI の段落 |
|---|---:|---:|
| 人種差別 | 350 | 69 |
| ヘイトスピーチ・憎悪の扇動 | 194 | 34 |
| 差別を禁じる法律・差別の定義 | 140 | 48 |
| 部落（世系による差別） | 179 | 33 |
| アイヌ | 223 | 41 |
| 琉球・沖縄 | 206 | 24 |
| 在日コリアン・朝鮮学校 | 356 | 43 |
| 移住者・外国人労働者・技能実習 | 482 | 162 |
| 難民・庇護・入管収容 | 371 | 59 |
| 女性への差別 | 466 | 143 |
| 「慰安婦」・軍の性奴隷制 | 263 | 38 |
| 性的指向・性自認 | 196 | 67 |
| 障害 | 394 | 163 |
| ハンセン病 | 40 | 21 |
| 婚外子 | 160 | 20 |

## 置き場（`work/un_docs/`）

- `tb/JPN/`・`tb/GENERAL-<委員会>/`・`upr/JPN/`・`sp/JPN/`
  - `manifest.json` 文書ごとの記号・委員会・種類・日付・題・原典の URL・SHA-256・取得日時・失敗の理由
  - `source/` 取った文書（PDF・Word）
  - `text/` 抜き出した本文（`.txt.gz`、頭に記号・種類・日付・原典の行）
- `uhri/export-full-en.json` UHRI の全データ
- `catalog_JPN.csv` 全文書の一覧と、差別の主題ごとの言及の数（`tools/un_docs/build_catalog.py`）
- `uhri_JPN.jsonl` UHRI の日本の段落（主題・対象の人々・差別がらみの印）
- `topics_JPN.json` 主題ごとの文書の数・段落の数

本文の抜き出しは PDF・Word が PyMuPDF と python-docx（`tools/document_crawl.py`）、古い Word（.doc）が antiword（mingw）、RTF が LibreOffice（`tools/un_docs/un_text.py`）。取ったあとで .doc の本文を抜き直すときは `collect_treaty_bodies.py --country JPN --reextract`（`--name GENERAL-CERD` なども同じ）。

## 差別の主題

`build_catalog.py` の `TOPICS` に、主題ごとの英語の言い回しを並べて数える。人種差別・ヘイトスピーチ・差別を禁じる法律・部落（世系）・アイヌ・琉球/沖縄・在日コリアン/朝鮮学校・移住者/技能実習・難民/入管収容・女性・「慰安婦」・性的指向/性自認・障害・ハンセン病・婚外子・先住民族・少数者・宗教・HIV。言い回しで数えるだけなので、文書の主題の目安にとどめ、UHRI の主題（委員会の段落に OHCHR が付けたもの）と並べて使う。

## 取れないもの・取らないもの

- **外務省の日本語訳**（www.mofa.go.jp）は機械の取得を 403 で断っている（CDN の Akamai が、プログラムからの接続を robots.txt まで一律に断る）。断りを回り込まない。日本語訳が要るなら、人が開いて保存するか、別の出どころ（日弁連・反差別国際運動などの訳）を当たる。
- **www.ohchr.org の一覧の頁**（documents-listing）は Cloudflare の確かめが掛かる。個々の頁は読めるが、Python の requests からは 403 になることがある。UPR の国の頁は保存した控えを `--index-file` で渡す。OHCHR に置いた PDF の一部（高等弁務官の書簡・図解）は 403 で取れない。
- **特別手続の通報**（特別報告者が政府に送った書簡、spcommreports.ohchr.org）は robots.txt で機械の取得を全部断っているので集めない。
- 国連の電子図書館（digitallibrary.un.org）の検索は自動の取得を受け付けない（202 で空）。文書は記号が分かれば ODS（`https://documents.un.org/api/symbol/access?s=<記号>&l=en&t=pdf`）から取れる。

## 間隔

条約機関データベース・ODS・uprdoc は 1 件ごとに 2 秒（一般的勧告は 3 秒）おく。2 つの道具を同時に流しても毎秒 1 件まで。

## サイト・API・MCP

集めた原文から公開用の束を作り、本番の `data/un_docs/` に送る。画面は `/un/`、全文検索の索引は OpenSearch の `miyabe-un-current`。

    .venv/Scripts/python.exe tools/un_docs/ocr_pdfs.py              # 画像だけの頁を OCR（初回だけ時間がかかる。済んだ頁は飛ばす）
    .venv/Scripts/python.exe tools/un_docs/build_public.py          # work/un_docs → work/un_docs/public（2 分ほど）
    python deploy/sync_un_docs.py deploy.json --reindex           # 本番の data/un_docs へ送り、索引を作り直す

### 公開用の束（`tools/un_docs/build_public.py`）

- `index.json`: 主題（`key`・`label`・数える言い回し `pattern`）・委員会など・出どころ・文書の一覧。文書は `id`（文書の鍵を小文字の英数字と `-` にしたもの）・記号・出どころ（`tb` 条約機関の日本の審査・`upr`・`sp` 特別報告者など・`general` 一般的意見と一般的勧告）・委員会など・種類（英語と日本語）・題名（英語）・日本語の見出し・日付・年・頁の数・主題ごとの言及の数・国連のサイトの頁と元のファイル。題名の無い NGO などの文書（記号が `INT/` で始まるもの）は、本文の書き出し（`lead`、国連の決まり文句の行を飛ばした最初の数行）を添える。
- `docs/<id>.json`: 頁ごとの文字。PDF は PyMuPDF で頁ごとに抜き直す（収集の本文の 7 割以上が取れたとき。`paged: true`）。Word などは段落の切れ目で 4000 字ほどずつに区切る（`paged: false`、画面では「区切り」と呼ぶ）。国連の文書の頭のバーコード（私用領域の字）は消す。
- 画像だけの頁（PDF から取れる文字が 30 字に満たず、画像を含む頁）は、`tools/un_docs/ocr_pdfs.py` が Tesseract（英語、確からしさの平均が 70 に満たなければ日本語でも読んで確からしい方）で読んだ文字に差し替え、頁の番号を `ocr_pages` に入れる。OCR の結果は原文の横の `ocr/<ファイル名>.json`（原文の SHA-256 が変わったら使わない）。画面は頁の見出しに「OCR」、API・MCP は `ocr_pages` と〔N頁・OCR〕の印・検索の当たりの `ocr`。
- `recommendations.json`: UHRI の日本の段落（`id` は `rec-` と記号・本文の SHA-1 の頭 12 字）。勧告した国・日本の回答（UPR）・UHRI の主題・対象の人々・このサイトの主題。
- 日本語の見出しはこのサイトが付けたもの（「人種差別撤廃委員会の総括所見」「UPR 4 回目の関係者の情報（団体名）」など）。年は日付から、UPR は回から決める。年の分からない文書（NGO の文書の多く）は 555 本。
- 2026-12-20: 文書 1162 本（文字のあるもの 1110、頁ありの PDF 787）、17,789 頁、勧告の段落 1749、57MB。文字の無い 52 本は画像だけの PDF（45）・スライド・表計算。

### 全文検索（`tools/un_docs/un_search.py`・`lib/un_docs_search.php`）

- 文書の頁 1 つと勧告の段落 1 つをそれぞれ索引の 1 文書にする（`_id` は `un:<id>:<頁>`・`un:<rec-id>`）。本文は `english` 分析器（語幹をそろえる）と `ja_cjk`（日本語の NGO の文書のため）の両方で入れる。題名の無い NGO の文書は書き出しを題名の代わりにする。
- 作り直しは行政文書と同じ: 新しい世代（`miyabe-un-v<日時>`）を作り終えてから別名を切り替え、件数が前の半分に満たなければ切り替えない（`--allow-shrink`）。古い世代は消さない。
- 検索は `simple_query_string`（AND が既定、`OR`・`NOT`・`-`・括弧・引用符）。本文は英語なので、決まった日本語（部落・同和・ヘイトスピーチ・アイヌ・琉球・在日コリアン・朝鮮学校・技能実習・難民・慰安婦・性的指向・ハンセン病・婚外子・死刑・代用監獄など）は英語の言い回しに広げる（`UN_SEARCH_GLOSSARY`、引用符の中は広げない）。同じ文書の頁は 1 件にまとめ、当たった頁を上位 3 つまで返す。

### API と MCP

| API | MCP | 中身 |
|---|---|---|
| `/api/un-documents.php` | `list_un_documents` | 文書の一覧。委員会（`body`）・主題（`topic`）・出どころ・種類・年・記号や見出しの言葉で絞る。主題で絞ると言及の多い順 |
| `/api/un-search.php` | `search_un_documents` | 文書の頁と勧告の段落の全文検索 |
| `/api/un-document.php` | `get_un_document` | 文書 1 つの頁の文字（〔N頁〕・〔N区切り〕の印、`page_from`・`page_to`・`max_chars`）、勧告の id なら段落の全文 |

- 試験: `php tests/un_docs_test.php`（束は一時フォルダ、OpenSearch は固定応答）、`python -m pytest tools/un_docs/test_un_docs.py -q`。
- 手元の試し（`dev/preview/router.php`）は `work/un_docs/public` を読む。全文検索だけは OpenSearch が要る。
