# 自治体の予算書・決算書・住民監査請求・情報公開審査会の答申

全国の自治体（1,794 団体）のサイトから、次の 4 種類の文書を集める。

| 種類 | キー | 主な中身 |
|---|---|---|
| 予算書 | `yosan` | 当初予算・補正予算の予算書、予算説明書、予算の概要 |
| 決算書 | `kessan` | 歳入歳出決算書、事項別明細書、主要な施策の成果、決算の概要 |
| 住民監査請求 | `jumin_kansa` | 住民監査請求（職員措置請求）の監査結果 |
| 情報公開審査会の答申 | `toshin` | 情報公開・個人情報保護審査会の答申（情報公開の不服を行政不服審査会で扱う団体はその答申も） |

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
docker run -d --name miyabe-municipal-docs --cpus 4 --user 1000:1000 -w /workspace \
  -v ~/services/miyabe-tools:/workspace \
  -v /mnt/big/miyabe-tools/work/municipal_docs:/workspace/work/municipal_docs \
  -e HOME=/tmp -e PYTHONUNBUFFERED=1 \
  miyabe-tools-scraper python3 tools/municipal_docs/scrape_docs.py \
  --discovery work/municipal_docs/discovery_all_1219.csv --all --workers 8 \
  --summary-json work/municipal_docs/summary_all.json
docker logs -f miyabe-municipal-docs    # 終わったら docker rm miyabe-municipal-docs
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
