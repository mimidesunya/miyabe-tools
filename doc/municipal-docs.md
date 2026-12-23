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
  - 探索の CSV の high・medium の頁（候補の列も含む）を起点に、2 段まで辿る。
  - PDF・Excel・Word を取って文字を取り出す。
  - 開く頁の上限は 1 自治体・1 種類ごと（既定 60）。4 種類で取り合うと、予算の頁で使い切って決算に番が来ない。
  - 公報・広報の頁では頁の種類を引き継がない。文書の名前が種類を名乗るものだけ取る。
  - 政務活動費は、種類を名乗らないリンクの先の頁へ種類を引き継がない（`Kind.pass_down`）。議会の頁の横の欄に「【令和8年度】年末年始のごみ収集日」のような年度入りの新着が並び、引き継ぐとその頁の PDF まで取ってしまう。引き継ぐのは、年度だけのリンク（「令和5年度」）と、URL が `seimu` を含む頁（神戸市の会派ごとの頁）だけ。
  - 政務活動費の入口探しは、議会のサイトが自治体のドメインの外にある団体（千代田区議会 gikai-chiyoda-tokyo.jp・渋谷区議会 shibukugi.tokyo・滋賀県議会 shigaken-gikai.jp）のために、リンク文字が議会の名前だけ（「渋谷区議会」「区議会（外部リンク）」）のリンクなら別のドメインへも入る（`Kind.off_site_label`）。「議会」の字がある「審議会」「協議会」・議員の選挙の頁へは行かない。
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
