# 議会中継の録音（gikai-live）

議会のインターネット中継の音声を、サーバーで部屋ごとに録る。録った音声を AI で書き起こし、独自の速報として出すための土台。
**録音そのものは配らない。** 管理者だけが `/gikai-live/recordings/` で聞ける。一般に出すのは書き起こし（まだ作っていない）。

## 対象

台帳は `tools/gikai_live/sources.json`。今は川崎市議会だけ。

- 中継は JFIT の「インターネット議会中継」（`https://kawasaki-city.stream.jfit.co.jp/`）。ほかの議会でも同じ仕組みの所が多い（愛知県・静岡県・熊本市などで、同じ形で録れることを確かめた）。足すときは台帳に 1 件足す。
- 川崎市の部屋: 1 本会議（予算・決算の全体会、全員協議会も）、2 本会議の字幕付き（音声は 1 と同じなので `skip_rooms` で外す）、3〜7 常任委員会（総務・文教・健康福祉・まちづくり・環境）。常任委員会は 5 つが同時に中継されることがある（2025-03-13）。
- 会議の日取りは市議会の「会議日程」の頁にある。委員会の視察は中継が無い。

## 中継の作り（2026-12 に調べた形）

1. 入口の頁に、生中継のある部屋だけボタン `/?tpl=play_live&room_id=N` が出る（中継が無いと出ない）。
2. 部屋の頁の `#bm_data` に base64 の JSON（Bitmovin の設定）。`isLive` と `playerSetting.source`（`/?tpl=contentsource&title=...&islive=true`）。
3. contentsource は JSON の配列で、HLS と DASH が東（`castliveejedge`）と西（`castlivewjedge`）の 2 つずつ。鍵は無い。
4. HLS の master に、映像とは別の音声だけの道（CMAF、AAC 96kbps、2 秒ずつ、窓は 5 分）がある。これだけを取る。

2025 年までは部屋の頁に `<source src="...m3u8">` が直に書いてあった（Shaka）。どちらの形も読む。
録画は別の配信先（`hotstreaming.info`、映像と音声が一緒の TS）。録画を録るときも同じプログラムで音声だけにできる（`--url`）。

## 録り方（`tools/gikai_live/recorder.py`）

- 常駐して、入口を 1 分ごと（夜 23 時〜朝 7 時は 5 分ごと）に見る。中継が出た部屋ごとに 1 本のスレッドで録る。
- HLS の一覧を数秒ごとに読み、新しい区切りを取って part に足す（init のあとに区切りをつなぐので、音声だけの CMAF ならそのまま聞ける）。区切りの番号で重ねず、窓から落ちたら途切れとして書く。窓が 5 分あるので、5 分より短い取りこぼしは取り戻せる。
- 東が 5 回続けて読めなければ西へ替える。番号は東西で違うので、配信の時刻（PROGRAM-DATE-TIME）で重ならない所から取る。
- 頁の `playtext`（会議名と、いま話している人・項目）を 1 分ごとに見て、変わったら `events.jsonl` に書く。書き起こしで話者を付ける手がかりにする。
- 頁から中継が消え、区切りが 45 秒増えなければ閉じる。頁では中継中なのに 10 分増えなくても閉じる。閉じたら ffmpeg で part をつないで `audio.m4a`（faststart）にする。part の形（入れ物・標本化）がそろっていれば写すだけ、違えば音声を作り直してつなぐ。
- 同じ日・同じ部屋・同じ会議名（`playtext` の 1 行目）の中継が 2 時間以内に再開したら（昼の休憩など）、同じ録音に続ける（`resumed`）。プロセスを起こし直したときも同じで、5 分以内なら抜けなく続く。
- 空きが 2GB を切ったら新しく録り始めない。

置き場は `<置き場>/<団体>/<YYYY-MM-DD>/room<NN>-<HHMMSS>/`。

| ファイル | 中身 |
|---|---|
| `meta.json` | 部屋・会議名・始まりと終わり・状態（recording / finalizing / done / empty / failed）・長さ・途切れ（gaps）・part・続きの位置（cursor） |
| `events.jsonl` | 頁の文字の移り変わり（playtext）、配信先、途切れ、再開、終わり |
| `segments.jsonl` | 取った区切り 1 つに 1 行（part、その中の位置と大きさ、番号、長さ、配信の時刻）。書き起こしで音声の位置と時刻を結ぶ |
| `part-NNN.mp4` / `.ts` | 取った区切りをつないだ物。録っている途中でも聞ける |
| `audio.m4a` | 閉じたときにまとめた物 |

音声だけなら 1 時間 約 43MB（part と m4a の両方を残すので、その倍）。

## サーバー

- 容器 `gikai-live`（`docker/gikai-live/Dockerfile`、python:3.12-slim と ffmpeg）。本番の `docker-compose.yml`（`deploy/deploy.py` が作る）に入っていて、`deploy.py` のたびに `docker compose up -d --build gikai-live` する。像か設定が替わったときだけ作り直す。
- プログラムは `tools/gikai_live` を読み取り専用で mount する。替わったら、録っている部屋が無いときに自分で起こし直す。
- 置き場は HDD の `/mnt/big/miyabe-tools/work/gikai-live`（web・php からは `/var/www/work/gikai-live`）。サーバーの利用者の uid:gid で書く。
- 止める合図（SIGTERM）を受けたら、録っている部屋を閉じて m4a にまとめてから終わる（`stop_grace_period` 2 分）。

```sh
docker compose logs -f gikai-live          # 見張りの様子
docker compose restart gikai-live          # 起こし直す（録っている最中なら 5 分以内に）
```

手元では `docker compose --profile gikai-live up gikai-live`（`./work/gikai-live` に書く）。1 本だけ試すときは:

```sh
python tools/gikai_live/recorder.py --data-root work/gikai-live --url "<m3u8 か contentsource の URL>" --seconds 60
```

試しは `_test/` に入り、管理者の画面には出ない。

## 管理者の画面

- `/gikai-live/recordings/`（`app/gikai-live/recordings/`、`lib/gikai_live.php`）。日ごとに、部屋・会議名・時刻・長さ・途切れ・再開と、再生（済んだ物は m4a、録っている途中はいまの part）、m4a を落とす、頁に出ていた文字の移り変わり。
- 管理者の判定は掲示場の LINE ログインと `ADMIN_LINE_IDS`（`lib/gikai_live_admin.php`）。ログインしていなければ LINE のログインへ送り、済んだらこの画面へ戻す（`callback.php` の `login_return_path`）。
- 音声は `audio.php` が管理者を確かめてから `X-Accel-Redirect` で nginx の内部の口 `/_gikai_live/` に渡す（頭出しの Range は nginx が扱う）。nginx は `work` を外へ出さない。
- 手元で画面を見るときは `.claude/launch.json` の `php-site-gikai-live`（`MIYABE_PREVIEW_GIKAI_LIVE=1`）。`dev/preview/router.php` が手元の最初の管理者としてログインした扱いにし、`work/gikai-live` を読む。手元の簡易サーバーは Range を扱わないので、頭出しはできない。

## 権利

- 中継の頁には「著作権は川崎市に帰属」「著作権法の範囲内で」とある。録音と映像は配らない。
- 議会での公開の発言は、著作権法 40 条 1 項で使える（同じ人の発言を集めて編集する使い方は除く）。書き起こしを出すときは、公式の記録ではない旨を必ず書く。

## これから

- 書き起こし（速報）: 録っている途中の part を数分ずつ切って文字起こしへ送り、会議の頁に足していく。`segments.jsonl` で音声の位置と時刻を、`events.jsonl` の playtext で話者の手がかりを結ぶ。
- 正式の会議録が出たら、そちらへのリンクを付ける。
- part を残す期間（書き起こしが済めば消してよい）。
