# 議会中継の新着通知

選んだ自治体の議会中継の要約が出た日に、スマホやパソコンへプッシュ通知で知らせる。メールは使わない。町では振り分けない。

作りは手元でできている（2026-12-14）。本番にはまだ入れていない。

## なぜ作るか

市民の大半は、議会も市の会議も見ていない。見に来てもらうのを待つのをやめて、こちらから知らせる。行政に選ばれた人だけが入れる入口とは別に、手を挙げた人は誰でも受け取れる民間の入口にする。

LINE の公式アカウントではなく、サイト自身に付ける。

- 費用がかからない。LINE は無料だと月 200 通までで、その先は通数で払う。
- 全国の会議録を調べるサイトの通知のほうが、政治団体のアカウントより中立に見える。

## 決めたこと（2026-12-14）

- 知らせ方はプッシュ通知だけ。メールアドレスは預からない。
- 振り分けは自治体ごと。町や位置では振り分けない（町名を文書から拾う試しは、決まりが込み入りすぎるのでやめた）。
- 頁は `/alerts/`。
- 運営者の活動のお知らせは送らない。
- 最初は川崎市（議会中継の書き起こしと要約があるのが、今は川崎市議会だけ）。

## 利用者から見た流れ

1. `/alerts/` で自治体を選び、「通知を受け取る」を押す。ブラウザが通知を出してよいか尋ねる。
2. 議会中継の要約がそろった日に、通知が 1 つ届く（例:「川崎市議会 きょうの中継 3 件 ― 総務委員会ほか」）。
3. 押すと、その日の議会中継の一覧（`/gikai-live/`）が開く。
4. `/alerts/` で「通知を止める」を押すか、ブラウザの設定で止められる。

ログインは要らない。

### 端末ごとの違い

- Android とパソコンのブラウザ（Chrome・Edge・Firefox・Safari）は、そのまま受け取れる。
- iPhone と iPad は、Safari で `/alerts/` を開き「ホーム画面に追加」してから、ホーム画面のアイコンで開いたときだけ受け取れる（iOS 16.4 から）。頁にこの手順を書く。日本は iPhone が多いので、ここがいちばんの手間になる。

## 作り

- **アプリの設定ファイル**（`/alerts/manifest.webmanifest`）と、**裏で動く台本**（`/alerts/sw.js`、範囲は `/alerts/` だけ）。iPhone でホーム画面に追加できるようにするため。サイトのほかの頁には手を入れない。台本は頁の保存（キャッシュ）をしない。
- **中身の無いプッシュ**: サーバーはプッシュの窓口（Google・Apple・Mozilla が持つ）へ「知らせがある」とだけ送る。受けた台本がサイトの公開 API から自治体のきょうの見出しを取り、通知を出す。
  - 中身を暗号化しなくてよいので、外の部品を足さずに PHP の openssl だけで作れる（VAPID の署名 ES256 だけ要る）。
  - 窓口に通知の中身が渡らない。
- **鍵**: VAPID の鍵の組は、初めて使うときに `data/alerts/vapid.json`（600）へ作る。配備では同期せず、リポジトリにも入れない。公開鍵だけを頁に出す。作り直すと、それまでの購読には送れなくなる（購読し直してもらうことになる）。
- **送る台本**: cron で夕方に回す。その日に要約が出そろった（`complete`）中継が 1 件以上ある自治体の購読者に送る。窓口が 404・410 を返した購読は消す。ほかの失敗は残し、同じ日にもう一度流せば送れなかった物だけ送る（最後に送った日を覚える）。送るときに、その日のまとめを `data/alerts/digest-<団体>.json` に書き置き、端末が取りに来たらそれを返す（夕方に一斉に来ても書き起こしを読まない）。
- **送ってよい窓口**: `fcm.googleapis.com`・`updates.push.services.mozilla.com`・`web.push.apple.com`・`*.notify.windows.com` だけ。ほかの宛先は受け付けず、送りもしない（サーバーから任意の URL を叩かせないため）。

## 預かる情報

- 預かるもの: 購読の宛先（窓口の URL。ブラウザごとの番号で、名前やメールは入っていない）、自治体、作った日時、最後に送った日時。
- 預からないもの: メールアドレス、位置、IP アドレス。暗号化用の鍵（p256dh・auth）も、中身を送らないので預からない。
- 置き場は `data/alerts/alerts.sqlite`。ほかの道具の利用者（戸別訪問マップ・掲示場・グループ）とはつなげない。
- プライバシーポリシー（`app/privacy/`）に、預かるもの・使い道・止め方を書き足してから公開する。

## 購読の状態

| 今 | できごと | 次 |
|---|---|---|
| なし | 頁で「通知を受け取る」 | 配信中 |
| 配信中 | 頁で「通知を止める」 | なし（消す） |
| 配信中 | 窓口が 404・410 を返す（ブラウザ側で止めた・消えた） | なし（消す） |
| 配信中 | 頁で自治体を変える | 配信中（自治体だけ変わる） |

## 公職選挙法との関係

- 通知の中身は、議会の事実（会議の名前と要約の見出し）だけにする。候補者の名前、支持の呼びかけ、投票の呼びかけは載せない。
- 運営者の活動のお知らせは送らない。そうしておけば、選挙期間中も止めずに送れるはずだ。

## 作りの置き場

[domain-boundaries.md](domain-boundaries.md) に倣って分ける。

- `domains/alerts/php/alerts.php`: 購読の保存、送ってよい窓口、その日のまとめ、VAPID の署名、送る処理。
- `domains/alerts/http/index.php`（頁）・`domains/alerts/http/api.php`（API）。入口は `app/alerts/index.php`・`app/alerts/api.php`。
- `app/alerts/alerts.js`（購読を作る・止める）・`app/alerts/sw.js`（裏で動く台本）・`app/alerts/manifest.webmanifest`・`app/alerts/alerts.css`。
- `domains/alerts/cli/send_daily.php`: 送る台本。
- `data/alerts/`: `alerts.sqlite`（購読）・`vapid.json`（鍵）・`digest-<団体>.json`（書き置いたまとめ）。配備は 2770・660（web のグループだけ）にする。
- nginx: `/alerts/sw.js` と `/alerts/manifest.webmanifest` は長期保存にせず `no-cache`。設定ファイルの種類は `application/manifest+json`。
- 試験: `tests/alerts_test.php`（購読の状態の表、窓口、署名を公開鍵で確かめる、まとめ、送る台本の二度送らない・消す・残す、頁・配備・nginx・ポリシー）。

### API（`/alerts/api.php`、ログインなし・クッキーなし、すべて POST の JSON）

| action | 送る物 | 返す物 |
|---|---|---|
| `subscribe` | `endpoint`・`municipality` | `municipality`・`council`（自治体を変えるのも同じ） |
| `unsubscribe` | `endpoint` | `status` |
| `status` | `endpoint` | `municipality`・`council`（無ければ null） |
| `latest` | `endpoint` | `digest`（`title`・`body`・`url`。無ければ決まり文句） |

本文は 4 KB まで。GET は 405。

### 本番で流す

php の容器の中で www-data として流す（置き場と鍵の持ち主に合わせる）。夕方 19 時に 1 回、送れなかった物のために 21 時にもう 1 回。

```
0 19,21 * * * cd $HOME/services/miyabe-tools && docker compose exec -T -u www-data php php /var/www/domains/alerts/cli/send_daily.php >> $HOME/services/miyabe-tools/alerts-send.log 2>&1
```

日付を渡すと、その日の分を送る（`send_daily.php 2026-12-10`）。

### 手元で見る

`.claude/launch.json` の `php-site-alerts`（`MIYABE_ALERTS_DIR` に `work/alerts-preview`、`MIYABE_GIKAI_LIVE_ROOT` に `work/gikai-live`）。手元の Windows の PHP は openssl の設定ファイルの場所を知らないので、鍵を作るときだけ PHP に付いている `extras/ssl/openssl.cnf` を渡している。

## 進め方

1. 購読の頁・台本・設定ファイルと、購読の保存。（済み。2026-12-14 に Windows の Chrome で、購読 → 送る台本 → 通知が出るまでを確かめた。初めは Windows の設定で Chrome の通知がオフになっていて、窓口も台本も通るのに画面に出なかった。頁に「通知が出ないとき」を載せた）
2. 送る台本と VAPID の署名。（済み。Google の窓口が署名を受け付けるのを確かめた: でたらめな宛先に 410、違う鍵に 403）
3. プライバシーポリシーを書き足し、本番に入れる（鍵の置き場を作る、cron を足す）。iPhone でホーム画面から受け取れるのを確かめる。
4. 購読の数と、通知から来た数（リンクに `?from=alert`）を見る。よければ、議会中継の台帳に議会を足すたびに自治体を増やす。
