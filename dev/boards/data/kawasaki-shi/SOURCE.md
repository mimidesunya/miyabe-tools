# 川崎市 選挙ポスター掲示場データの出典

## 採用資料

- 選挙名: 令和8年（2026年）2月8日執行 第51回衆議院小選挙区選出議員選挙。
- 公表元: 川崎市選挙管理委員会事務局選挙部選挙課、川崎・幸・中原・高津・宮前・多摩・麻生の各区選挙管理委員会。
- 掲載ページ: https://www.city.kawasaki.jp/910/page/0000177800.html
- 掲載ページの公開日: 2025-06-23、更新日: 2026-01-23。選挙名・執行日は全7ファイルの表紙でも照合した。
- 取得日・ジオコーディング実行日: 2026-12-09（Asia/Tokyo）。
- 2027年4月統一地方選用の一覧は、取得日時点の公式掲載ページとサイト内を対象とする検索では確認できなかった。全7区がそろう最新の上記資料を採用した。**2027年用として確定した設置場所ではない**。
- CSVの掲示場一覧は確認できず、PDFと併載されている公式Excel（XLSX）を優先した。欠けた区はない。

| 区 | 件数 | 取得した公式一覧表 |
| --- | ---: | --- |
| 川崎区 | 229 | [0101kawasaki.xlsx](https://www.city.kawasaki.jp/910/cmsfiles/contents/0000177/177800/0101kawasaki.xlsx) |
| 幸区 | 152 | [0201saiwai.xlsx](https://www.city.kawasaki.jp/910/cmsfiles/contents/0000177/177800/0201saiwai.xlsx) |
| 中原区 | 221 | [0301nakahara.xlsx](https://www.city.kawasaki.jp/910/cmsfiles/contents/0000177/177800/0301nakahara.xlsx) |
| 高津区 | 188 | [0401takatu.xlsx](https://www.city.kawasaki.jp/910/cmsfiles/contents/0000177/177800/0401takatu.xlsx) |
| 宮前区 | 189 | [0501miyamae.xlsx](https://www.city.kawasaki.jp/910/cmsfiles/contents/0000177/177800/0501miyamae.xlsx) |
| 多摩区 | 194 | [0601tama.xlsx](https://www.city.kawasaki.jp/910/cmsfiles/contents/0000177/177800/0601tama.xlsx) |
| 麻生区 | 153 | [0701asao.xlsx](https://www.city.kawasaki.jp/910/cmsfiles/contents/0000177/177800/0701asao.xlsx) |
| 合計 | 1,326 | 全7区 |

## TSVへの変換

- 列は `code address place lat lon`（タブ区切り、UTF-8）。
- 各Excelの「設置場所一覧表」シートのC列「図面表示番号」を `code`、D列を住所、E列を `place` とした。繰り返しの表見出しを除去し、前後の余白だけを除いた。全角数字、半角カナ、施設の方角・フェンス等の記述は原表どおり保持した。
- `address` は各区名＋半角空白＋原表の住所。例: `川崎区 砂子1丁目9番3号`。
- 番号は原表どおり `101-1` 等。先頭は1=川崎区、2=幸区、3=中原区、4=高津区、5=宮前区、6=多摩区、7=麻生区。続く2桁が投票区、ハイフンの後が掲示場番号。1,326件すべて一意。
- 各区の抽出件数は表紙の「ポスター掲示場設置総数」（D11）と一致。既存の架空の35件から住所・設置場所・座標は流用していない。
- 原資料、抽出行とExcel行番号の対応、作業スクリプトはローカルの `work/kawasaki-refresh/` に保存。公開元で同じURLの内容が更新される可能性があるため、以下の取得時ハッシュでも識別する。

| 原資料 | SHA-256 |
| --- | --- |
| 0101kawasaki.xlsx | `9a405dc70bac9544e266801bad15242cddf27eae894ad8073f599baca206f7cb` |
| 0201saiwai.xlsx | `7b4b86369bd9311425d5f94c88f474c2424b27e4ed6794b261e3eb382374f816` |
| 0301nakahara.xlsx | `d8cd5ed4fe8b4e96c0802b049b723eb4f45519ea32b7910cba4f19d9e7e8ecab` |
| 0401takatu.xlsx | `bbc9f7ff5e25081474e3141921c0eed46ce0f5272b762a2e76685dc6653461fb` |
| 0501miyamae.xlsx | `4223d51f36a0fdb5347d331ae948a1155749ee12ab8333968bda0ced65900b2d` |
| 0601tama.xlsx | `88fa92c8b3afd237db092c9e6117c334ff6cb413f89a9d16be84ec57e2bfa9a4` |
| 0701asao.xlsx | `1bfe285a37b07fcb90603a31193d8bc9366771d638338a8e5fa6ea368f267093` |

## 緯度・経度と品質上の注意

原表には緯度・経度の列がないため、`domains/election_poster_boards/tools/geocode_boards.py` の `load_api_key()` と `geocode()` を使用した。`data/config.json` のキーをプログラム内だけで読み、値を出力・記録していない。

- 検索文字列: `神奈川県川崎市` + `address`。Google Geocoding API、`language=ja`、`region=jp`。
- 同じ住所は結果を再利用（1,172種類の住所）。取得済み結果を再利用して再開し、最大4並列、各呼出し後0.1秒待機、接続10秒・読み取り30秒のタイムアウトを付けた。小数点以下6桁で保存。
- **最終座標取得: 1,326件。未取得0件。指定された概略範囲（35.47～35.64、139.46～139.80）外0件。**
- 住所の区・市とGoogleの返却住所が合わない4件を再検索した。`322-7` は「神奈川県川崎市中原区上小田中3-3 上小田中高架下公園」、`602-5` は「神奈川県川崎市多摩区宿河原4-8 宿河原第3児童公園」で、原表の区名・施設名に一致する結果を得たため差し替えた。602-5の初回結果は「神奈川県練馬区多摩区豊玉中…」という不整合な返却住所で、その結果は採用していない。
- **未解決の区名不一致は2件**（下表）。座標は概略市内にあるが、正確な掲示位置として未確認。自動取得した結果を残し、要確認に分類した。
- **同一座標は141組・319件、最大7件/座標**。同じ学校の別の門や同じ公園の別の辺など、異なる掲示場が同じ住所にある場合を含む。座標を人工的にずらしたり、番号をまとめたりしていない。
- `APPROXIMATE`（概略）103件、`partial_match`（部分一致）10件。両者や重複座標、区名不一致には重なりがある。
- 要確認行は合計367件。[coordinate-review.tsv](coordinate-review.tsv) に全件を掲載した。番号・住所・場所・座標・理由・Googleの返却住所・同じ座標の全番号を確認できる。API結果が `ROOFTOP` でも掲示板そのものの測量座標ではなく、施設の出入口やフェンス位置までは保証しない。

| 番号 | 原表の住所・場所 | Google返却住所 | 保存座標 |
| --- | --- | --- | --- |
| 323-6 | 中原区 上小田中6丁目27番 / 駐車場フェンス | 川崎市宮前区馬絹6丁目1-27 | 35.581829, 139.642511 |
| 508-1 | 宮前区 野川本町3丁目7番 / 影向寺南方向側畑地 | 川崎市高津区北野川3丁目7 | 35.578215, 139.620107 |

これら2件は住所の番地をハイフンにした再検索でも改善せず。原資料の設置図面または現地で確認が必要。

## ローカルDBと確認手順

`import_tsv.py` は引数のslugをTSVの読込先とSQLiteの出力先の両方に使う。元TSVは `kawasaki-shi`、実行時DBは `14130-kawasaki-shi` なので、**そのまま `kawasaki-shi` を渡すと別のDBを作ってしまう**。

正本TSVの反映後、取込用に `dev/boards/data/14130-kawasaki-shi/data.tsv` へ一時コピーし、次を実行する。取込後は自分が作った一時コピーだけを削除する。既存の同名ディレクトリがある場合は先に内容を確認し、上書きしない。

```text
python domains/election_poster_boards/tools/import_tsv.py 14130-kawasaki-shi
```

`init_db.py` は tasks.sqlite も初期化するので、今回の差し替えには使わない。

今回の検証は書込可能な `work/kawasaki-refresh/preview/` に必要なコードをそのままコピーして行った。**正本 `dev/boards/data/kawasaki-shi/data.tsv` への書込がアクセス拒否されたため、正本TSV・指定の実行時DBへの反映は未完了。** 完成ファイルは `work/kawasaki-refresh/final/` にある。

- 同一内容の `import_tsv.py` で検証用 `boards.sqlite` を再作成。boards=1,326、boards_rtree=1,326、`PRAGMA integrity_check`=ok。
- 地図URL `/boards/?slug=14130-kawasaki-shi`、一覧URL `/boards/list.php?slug=14130-kawasaki-shi` のHTTP 200を確認。一覧HTMLの「1326件表示中」、全件API・概略範囲のbbox APIとも1,326件。全件の番号・住所・場所・座標がTSVと一致。
- 既存のWindows PHP 8.4.14と8.3.6のSQLiteはR-Tree非対応。システムを変更せず、`work/kawasaki-refresh/php-runtime/` にPHP 8.4.14のコピーとSQLite公式のWindows x64 DLL（3.55.0、公式SHA3-256照合済み）を置いて検証した。入手元: https://www.sqlite.org/download.html 。
- 検証用コピーには空のusers.sqliteとtasks.sqliteを使った。元のローカル環境にはどちらも存在せず、元の作業記録・ユーザーDBは作成・変更していない。
- ブラウザ連携ホストが利用不可で、Computer UseのChrome操作も拒否されたため、**JavaScript実行後の地図の目視確認は未実施**。HTTP/API検証を目視確認の代わりとみなしてはいけない。
- `python -m unittest discover -s domains/election_poster_boards/tests -v`: 4件成功。`php domains/election_poster_boards/tests/domain_boundary_test.php`: OK。

## 本番反映時の注意（今回は本番未操作）

通常の配備では `boards.sqlite`・`tasks.sqlite`・`users.sqlite` が保護され、上書きされない。2027年用の公式資料との再照合、上記の要確認行の確認を行い、別途明示された本番データ差替え作業が必要。

1. 本番の掲示場更新・作業状況更新を止める時間帯を設け、既存の `boards.sqlite` と `tasks.sqlite` を整合性を保った方法でバックアップする（稼働中のSQLiteはbackup API等を使い、WALを無視した単純なコピーは避ける）。users.sqliteは保持する。
2. 旧35件の番号は**35件すべて実在資料の番号と衝突**する。旧データでは101系が麻生区等であり、新データの101系は川崎区。`tasks.task_status` と `status_history` は `board_code` に紐づくため、旧tasks.sqliteをそのまま付けると、旧場所の進捗・コメント・履歴が新しい別の場所に誤って表示される。
3. 旧データに記録があれば、退避して閲覧可能な状態で保存し、実在地点が同一だと確認できた記録だけを明示した対応表で移す。番号だけで自動移行しない。新しい選挙用として空の作業状態から始める場合も、旧記録の削除ではなく退避を先に行う。本番tasks.sqliteの有無・内容は今回確認していない。
4. 検証済みの掲示場DBを対象市だけに差し替えるか、対象TSVを明示して再取込する。本番の通常配備でデータが更新されると考えない。差替え後に全7区の件数、空間索引、地図と一覧、進捗の紐づきを確認する。
5. ロールバックは保存したboards.sqliteと対応するtasks.sqliteを同じ組で戻す。

コミット・push・配備・本番書込は行っていない。秘密設定の内容は表示・ログ出力していない。
