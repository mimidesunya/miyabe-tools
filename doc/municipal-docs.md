# 自治体の予算書・決算書・住民監査請求・情報公開審査会の答申・政務活動費

全国の自治体（1,794 団体）のサイトから、次の 5 種類の文書を集める。

| 種類 | キー | 主な中身 |
|---|---|---|
| 予算書 | `yosan` | 当初予算・補正予算の予算書、予算説明書、予算の概要 |
| 決算書 | `kessan` | 歳入歳出決算書、事項別明細書、主要な施策の成果、決算の概要 |
| 住民監査請求 | `jumin_kansa` | 住民監査請求（職員措置請求）の監査結果 |
| 情報公開審査会の答申 | `toshin` | 情報公開・個人情報保護審査会の答申（情報公開の不服を行政不服審査会で扱う団体はその答申も） |
| 政務活動費 | `seimu` | 議会の会派・議員ごとの収支報告書、領収書、活動報告書、交付額の一覧、交付条例・手引（2013 年の地方自治法の改正の前は政務調査費） |

## 道具

- `tools/municipal_docs/discover_docs.py`
  - 自治体のホームページから、種類ごとに入口の頁を探す。種類ごとに開く頁は 80 まで。
  - 結果は自治体×種類の CSV で、`confidence` は high / medium / low / none。
  - 候補の頁は `candidates` 列に入る。
- `tools/municipal_docs/scrape_docs.py`
  - 探索の CSV の high・medium・low の頁（候補の列も含む）を起点に、2 段まで辿る（`--confidence` で絞れる）。
  - low の頁は種類を引き継がない。文書か、その先の頁の名前が種類を名乗るときだけ取る。36 団体ずつ 2 回試すと、役に立つ文書があったのは予算 14/23・決算 12/31・住民監査請求 4/31・答申 5/60 団体（2026-12-24）。
  - 種類の名の無い「広報〇月号」「公報第〇号」は、予算・決算の頁に載っていても取らない。
  - 情報公開・個人情報保護審査会の頁にある「答申第〇号」は、文書の名前に情報公開の語が無くても答申として取る（青梅市・石狩市）。
  - リンクが .html で終わるものは、名前に「（PDF）」とあっても頁として開く（熊本市・長与町・練馬区・五島市）。
  - 時間切れ・接続断で落ちた文書は、その自治体の最後にもう一度だけ取りに行く。
  - 1 団体の文書の上限は 6,000（`--max-documents`）。香川県は 3,689 件ある。
  - manifest は 100 件ごとに書く。途中で止まっても、そこまでの分は次の回に引き継ぐ。
  - PDF・Excel・Word を取って文字を取り出す。
  - 開く頁の上限は 1 自治体・1 種類ごと（既定 60）。4 種類で取り合うと、予算の頁で使い切って決算に番が来ない。
  - 公報・広報の頁では頁の種類を引き継がない。文書の名前が種類を名乗るものだけ取る。
  - 政務活動費は、種類を名乗らないリンクの先の頁へ種類を引き継がない（`Kind.pass_down`）。議会の頁の横の欄に「【令和8年度】年末年始のごみ収集日」のような年度入りの新着が並び、引き継ぐとその頁の PDF まで取ってしまう。引き継ぐのは、年度だけのリンク（「令和5年度」）と、URL が `seimu` を含む頁（神戸市の会派ごとの頁）だけ。
  - 政務活動費の入口探しは、議会のサイトが自治体のドメインの外にある団体（千代田区議会 gikai-chiyoda-tokyo.jp・渋谷区議会 shibukugi.tokyo・滋賀県議会 shigaken-gikai.jp）のために、リンク文字が議会の名前だけ（「渋谷区議会」「区議会（外部リンク）」）のリンクなら別のドメインへも入る（`Kind.off_site_label`）。「議会」の字がある「審議会」「協議会」・議員の選挙の頁へは行かない。
  - よその自治体のサイトと分かっているホスト（`municipality_homepages.csv` から引く `document_crawl.SiteOwners`）へは入らず、探索の CSV にあっても起点にしない。上の規則が県議会やよその市議会へのリンクまで通し、上尾市が埼玉県、水戸市が高松市、大田原市が足利市・宇都宮市、富津市が千葉県、津市が三重県の文書を取っていた（2026-12-24）。
  - 探索の CSV の一部の種類だけで流すときは、`--kinds` でその種類を指定する。指定しない回は、起点のある種類の文書のうち見つからなかったものに `missing_since` を付ける（起点の無い種類には付けない）。
  - 文書のアドレスを開くと 200 のまま「見つかりません」の頁や空の中身が返るものは、404・410 と同じくリンク切れ（`dead_links`）に数え、失敗にしない（2026-12-25 は 31 件）。1 自治体で 5 件以上あり、取れた文書より多いときは、締め出しや工事中とみて失敗に数える。
  - `--discovery` は複数の CSV を受け取る（種類ごとに探した CSV をまとめて使う）。`--kinds` で絞った回も、ほかの種類の文書と起点は manifest に残す。
  - 1 件ごとの間隔は既定 1.5 秒。接続を切られ続けたホストは休む（`document_crawl.HostGuard`）。
  - 30 日以内に確かめた文書は問い合わせない。
- `tools/document_crawl.py` の `same_organization`
  - 自治体のドメインが同じ兄弟のホストを、同じ組織と見なす。自治体のドメインとは、市・町・村・県・都の言葉から右（`metro.tokyo.lg.jp`・`city.kawasaki.jp` など）。
  - 東京都の予算書は、財務局の頁 `www.zaimu.metro.tokyo.lg.jp` から `www.zaimu1.metro.tokyo.lg.jp` に置かれている。
  - 県と県庁所在地の市（`pref.okayama.lg.jp` と `city.okayama.lg.jp`）は別の組織のまま。
- 試験: `python -m pytest tools/municipal_docs/test_municipal_docs.py -q`

## 置き場

```
work/municipal_docs/
  discovery_all_YYYYMMDD.csv   探索の結果
  <slug>/manifest.json         文書ごとの出どころ・種類・年度・sha256・頁数・文字数
  <slug>/source/<文書ID>.pdf   取った原本（xlsx・docx なども）
  <slug>/text/<文書ID>.txt.gz  取り出した文字
```

本番は `/mnt/big/miyabe-tools/work/municipal_docs`（システムのドライブは空きが少ないので置かない）。

## 文字の取り出し（`tools/municipal_docs/pdf_text.py`）

- PDF は pdfium（`pypdfium2`）で頁ごとに読み、開けないものだけ pypdf で読む。頁は改頁文字（`\f`）でつなぐ。空の頁も残すので、番号がずれない。
- pypdf だけで読んでいた 2026-12-24 までの本文は、抜き取りの約 7% が化けていた（日本語のフォントの番号がそのまま文字になる）。その半分強は pdfium なら読め、1 頁 17ms が 3ms になった。残りはフォントの対応表そのものが誤っていて、OCR でしか読めない。
- 化けた頁（かな・漢字・ASCII などの割合が 8 割に満たない頁、`/edGj0` のような字形の名前だけの頁）は空にする。化けた頁が文字のある頁の半分以上なら `needs_ocr` にして OCR に回す。
- 前の読み方の本文は、保存してある原本から読み直す（取り直しはしない）。manifest の `text_reader` に版が付く。止めても続きから。取得と同時に流してよい（取得の最中の自治体は飛ばして、最後に名前を出す）。

```bash
python3 tools/municipal_docs/reread_pdf_text.py --workers 6
python3 tools/municipal_docs/ocr_docs.py --reread-unpaged …   # 頁の区切りの無い OCR の本文を読み直す
```

## 全文検索・API・MCP

- **索引**: `tools/municipal_docs/zaisei_search.py`。OpenSearch の `miyabe-zaisei-current` に、**頁 1 つを 1 文書**にして入れる。検索では `doc_key` でまとめて（collapse）、当たった頁を 3 つまで返す。
  - `--rebuild` は新しい世代を作り、全部入ったら別名を切り替える。頁の数が前の半分に満たなければ切り替えない。止まったら同じ `--build-id` で続きから。古い世代は消さない（確かめてから手で消す）。
  - `--update` は公開中の索引に、変わった文書だけを入れ直す。文書ごとの版（`doc_rev`）を索引の中に持ち、自治体ごとに見比べる。台帳の読めない自治体は飛ばして続け、終了コード 1 を返す。
  - **毎晩 2:10 に、本番のホストの cron が `nightly_index.sh` で `--update` を流す**（2026-12-25 から。CPU 2 つ分、15〜30 分）。取得や OCR で増えた分は翌朝には検索に出る。記録は本番の `zaisei-index.log`。`=== 失敗` の行があれば見る。
  - 頁の区切りの無い本文と、Excel・Word は、4,000 字ほどの区切りで入れる（`unit` が `section`。画面では「区切りN」）。
  - 種類の `jumin_kansa` は、索引で「住民監査請求」（`jumin_kansa`）と「監査結果」（`kansa`、定期監査・外部監査など）に分ける。取得器は監査の頁にあるものを全部 `jumin_kansa` で集めていて、2026-12-24 は 12,516 件のうち、住民監査請求と分かるものは 5,365 件だった。監査の手がかりの無い文書は入れない（`kind_of`）。
  - 種類の `seimu` から、議会の頁にあった議案・日程・会議録・議会だより・交際費などを外す（`council_expense.py`。取得でも使う）。政務活動費の頁が見つからない自治体では議会の頁を起点にするためで、2026-12-25 は 94,820 件のうち 38 自治体の 1,474 件だった。議員の名前だけの文書など、違うと言い切れないものは残す。
  - 種類の選び方を変えたら `KIND_RULES` のその種類の版を上げる。次の `--update` で、その種類の文書だけが入れ直される。
  - 年度は、掲載ページの「2021年度以降実施分」「2011~2020年度実施分」から読んだものを使わず、題名の日付から出す（1〜3 月は前の年度。`year_of`）。manifest は直さない。
  - 1 字ずつ空けた見出し（「歳 入 歳 出 予 算」）は、つないでから入れる。
- **文字を入れないもの**
  - OCR 待ち・読めない形式は、題名と出どころだけの 1 件にする。題名で見つかり、原本へ行ける。
  - **政務活動費の領収書の束（`ocr_docs.tier_of` の 2 段目）は、文字があっても入れない**。店や個人の名前・住所が並ぶため。
- **API**: `/api/zaisei-search.php`・`/api/zaisei-document.php`（`lib/zaisei_search.php`）。文書の文字も索引から読む。MCP は `search_zaisei_documents`・`get_zaisei_document`。
- **画面**: サイトの検索の「予算・決算」のタブ（`/search/?doc_type=zaisei`）と、文書の頁 `/zaisei/?doc=<自治体>:<文書ID>&page=N`。原本は自治体のサイトにあるので、文書の頁は検索エンジンに載せない（noindex）。原本の PDF はこのサイトでは配らない。
- 試験: `python -m pytest tools/municipal_docs`、`php tests/zaisei_search_test.php`、`docker/mcp` の `npm test`。

```bash
# 取得器の容器の一時容器で流す。ほかの索引の作り直しと重ねない。
python3 tools/municipal_docs/zaisei_search.py --rebuild --workers 4 --opensearch-url http://opensearch:9200
python3 tools/municipal_docs/zaisei_search.py --update --workers 2 --opensearch-url http://opensearch:9200
```

## 本番で流す

取得器の容器の一時容器で流す。

```bash
cd ~/services/miyabe-tools
# 一時ファイルの置き場（作業用の SSD）が付いているときだけ起こす
mountpoint -q /mnt/scratch && \
docker run -d --name miyabe-municipal-docs --cpus 4 --user 1000:1000 -w /workspace \
  -v ~/services/miyabe-tools:/workspace \
  -v /mnt/big/miyabe-tools/work/municipal_docs:/workspace/work/municipal_docs \
  -e HOME=/tmp -e PYTHONUNBUFFERED=1 \
  -v /mnt/scratch/miyabe-tools/tmp:/scratch-tmp -e TMPDIR=/scratch-tmp \
  miyabe-tools-scraper python3 tools/municipal_docs/scrape_docs.py \
  --discovery work/municipal_docs/discovery_all_1219.csv --all --workers 8 \
  --summary-json work/municipal_docs/summary_all.json
docker logs -f miyabe-municipal-docs    # 終わったら docker rm miyabe-municipal-docs
```

政務活動費（`seimu`）は別に探した CSV で流す。年度×会派の頁が多く、神戸市は 1 年に十数頁あるので、頁の上限を上げる。上と同じ `docker run` で、名前を `miyabe-municipal-docs-seimu` に、引数を次に替える（今の取得と同じ manifest に書くので、同時に流さない）。

```bash
  python3 tools/municipal_docs/scrape_docs.py \
  --discovery work/municipal_docs/discovery_seimu_1221.csv --kinds seimu --max-pages 200 --all --workers 8 \
  --summary-json work/municipal_docs/summary_seimu.json
```

## 2026-12-20 の状況

全国の探索（手元、`discovery_all_1219.csv`）で high になった団体の数:

| 種類 | high | 割合 |
|---|---|---|
| 予算書 | 1,302 | 73% |
| 決算書 | 1,074 | 60% |
| 住民監査請求 | 551 | 31% |
| 答申 | 243 | 14% |

- 開けないホームページが 20 団体、公式 URL が無い団体が 6 ある。
- 答申の拾いは弱い。
- 14 団体の試しの取得は、文書 5,065・7.4GB だった。
- 全国の見込みは 200〜500GB。

## 2026-12-21 政務活動費の探索

全国の探索（手元、`discovery_seimu_1221.csv`。high でなかった市・特別区・都道府県と、medium・none の団体 283 は直したあとの道具で探し直して良い方を採った）:

| | high | medium | low | none | 計 |
|---|---|---|---|---|---|
| 都道府県 | 45 | 0 | 1 | 1 | 47 |
| 特別区 | 18 | 1 | 4 | 0 | 23 |
| 市 | 629 | 23 | 128 | 12 | 792 |
| 町村 | 103 | 20 | 772 | 37 | 932 |

- 町村の low の多くは政務活動費が無い団体（議会の頁まで来て見つからない）。
- 秋田県はホームページを開けない（サーバーが証明書の中間の CA を送らず、requests が確かめられない）。和歌山県・港区・品川区・中野区・葛飾区は議会の頁まで来たが見つからない。
- 9 団体の試しの取得: 文書 1,217・4.2GB・46,400 頁、約 8 割が画像だけの PDF（文字を取るには OCR が要る）。神戸市は会派ごとの領収書・広報紙・調査委託の報告書まで載せていて 3.5GB。東京都・大阪府・名古屋市は収支の一覧と条例・手引だけ。
- 全国の見込みは 100〜300GB・100 万頁ほど。

### OCR の順番（案、2026-12-22）

試しの 9 団体で、OCR が要る頁（42,224 頁）を書類の区分に分けて数えた（区分は見出しと題の言葉で分けた）:

| 区分 | 要 OCR の文書 | 要 OCR の頁 | 割合 |
|---|---|---|---|
| 領収書・証拠書類の束（収支報告書・整理簿と一緒の束も含む） | 416 | 36,391 | 86% |
| 収支報告書（会派・議員ごと） | 327 | 5,415 | 13% |
| 収支の一覧・概要・交付額 | 184 | 184 | 0.4% |
| 手引・条例・その他 | 34 | 234 | 0.6% |

- 神戸市だけで 33,417 頁（79%）。年度は 2021〜2025 年度が各 7,000〜8,500 頁で、それより古いのは少ない。
- 速さは、事務事業評価の画像 PDF で GPU 1 頁 1.2 秒（risu、2026-12-19）。GPU で同時に読めるのは会議録の索引 worker と合わせて 2 本なので、空いていれば 1 日 10 万頁ほど。全国で要 OCR が 80 万頁なら 1 週間ほどかかる。

順番:

1. **一覧・概要・収支報告書・手引**（10 頁まで）。薄くて、誰がいくら何に使ったかが分かる。新しい年度から。全国で 3.2 万本・9.7 万頁、20 時間ほど。
   - 11 頁以上は、名前は収支報告書でも領収書や請求書が一緒に綴じてある（2026-12-24 に福井県・愛知県・さいたま市・島根県・松山市・奈良市の 1 本ずつを開いて、6 本とも 2 頁目あたりから領収書など）。1.7 万本・92 万頁あるので 2 段目に分け、決算書（8 千本・20 万頁、42 時間）と予算書（2.5 万本・62 万頁、127 時間）のあとに読む。
2. **領収書の読み取りを確かめる**。神戸市・小金井市・富田林市の束から 100 頁ほどを読み、店名・金額・日付が取れるかを見る（手書き・印影・感熱紙の写し）。取れなければ、束は頭の数頁（収支報告書・支出調書の部分）だけ読むなどに変える。
3. **領収書・証拠書類の束**。新しい年度から。同じ年度の中は頁の少ない束から（多くの団体が早く検索に載り、神戸市のような大きい束は後ろに回る）。

- GPU の読み取りは、読める頁の途中で固まることがある（2026-12-24 は 1,100 本に 6 本。同じ頁を読み直すと 9 秒で読めた）。`pdf_ocr.run_ndlocr` は、新しい頁の出力が 180 秒出なければ止め、GPU でもう 1 回、それも固まれば CPU で読む。それまでは時間切れ（30 分以上）まで GPU の枠をふさいでいた。
- 取得（`scrape_docs.py`）と同時に走らせてよい（2026-12-24 から）。manifest を書くときは両方が `document_crawl.file_lock` を取り、取得の側は書く前に OCR の結果を manifest から拾い直す。同じ自治体を 2 つの取得が同時に開くと、後から来た方は `busy` で飛ばす。
  - 本番に古い版の取得の容器（2026-12-24 より前に起こしたもの）が残っている間は、鍵を見ないので同時に走らせない。
- 読む道具は `tools/municipal_docs/ocr_docs.py`（2026-12-22、`tools/hyoka/ocr_hyoka_docs.py` と同じ NDLOCR-Lite・`ocr_attempts.json` で打ち切り）。全国の OCR 待ちを上の順に 1 列に並べて読む。領収書の束かどうかは、見出し・題・載っていた頁の題の「領収・証拠・証憑・支出伝票・添付書類」で分ける。試しの 9 団体では、1 段目 545 本・5,833 頁、2 段目 416 本・36,391 頁になった。
  - 本番の OCR 待ち（2026-12-24）: 住民監査請求 962 本・1.2 万頁、答申 874 本・6 千頁、政務活動費 1 段目 49,102 本・102 万頁、2 段目 22,418 本・103 万頁、決算 7,446 本・19 万頁、予算 22,195 本・59 万頁。
  - 速さ（2026-12-24、risu、2 本並び）: 1 本ごとに起動で 4〜5 秒、あとは 1 頁 0.3〜0.6 秒。
  - 領収書の束の試し（2026-12-24、神戸市・小金井市・富田林市の 9 本）: 活字の頁（収支報告書・出納簿・支出調書・貼付台紙）は品目・日付・金額まで読める。手書きの領収書と、横向きに貼った領収書は店名も金額もほとんど読めず、罫線だけの頁は「m」「II」のような屑の文字になる。束は最後に読む。
  - `--dry-run` は並べて数えるだけ（段・種類・年度ごとの本数と頁数、先頭の何本か）。`--tier 1`（一覧・報告書）/ `--tier 2`（政務活動費の 11 頁以上）/ `--tier 3`（領収書の束）で段を、`--kinds`・`--code` で種類と団体を絞る。`--limit-docs` は並べた順の先頭から何本読むか。
  - 読むたびに manifest を読み直して書き戻す。読んでいる間に原典が差し替わっていたら書かない。
  - GPU で同時に読むのは会議録の索引 worker と合わせて 2 本までなので、`--workers 2` まで。

  ```bash
  cd ~/services/miyabe-tools
  docker run --rm --gpus all -u $(id -u):$(id -g) \
    -e MIYABE_NDLOCR_DEVICE=cuda -e MIYABE_NDLOCR_DIR=/workspace/vendor/ndlocr-lite \
    -v $PWD:/workspace -v /mnt/big/miyabe-tools/work/municipal_docs:/workspace/work/municipal_docs \
    -w /workspace miyabe-tools-scraper python3 tools/municipal_docs/ocr_docs.py --kinds seimu --tier 1 --workers 2
  # 領収書を本格的に読む前に、少しだけ読んで店名・金額・日付が取れるかを見る
  #   … ocr_docs.py --kinds seimu --tier 3 --code 28100 --limit-docs 3
  ```
