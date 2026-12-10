# 議会中継の録音（gikai-live）

議会のインターネット中継の音声を、サーバーで部屋ごとに録り、録っている途中から AI で書き起こして要約する（独自の速報）。
**録音そのものは配らない。** 管理者だけが `/gikai-live/recordings/` で聞ける。一般に出すのは `/gikai-live/` の書き起こしと要約。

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
- part が 1 本なら、まとめる前の形の確認（ffprobe）を省く。ffprobe・ffmpeg の時間切れは 900 秒。起動時には「まとめられない」で `failed` になった録音も、残っている part からまとめ直す。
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
| `transcript.jsonl` | 書き起こし（下の「書き起こしと要約」）。1 行 1 区間 |
| `summary.json` | 要約 |
| `transcribe.json` | 書き起こしの状態（続けて失敗した回数・最後の失敗・次に試す時刻） |

音声だけなら 1 時間 約 43MB（part と m4a の両方を残すので、その倍）。

## 書き起こしと要約（`tools/gikai_live/transcriber.py`）

録音とは別の常駐（同じ像の容器 `gikai-live-transcribe`）。台帳で `"transcribe": true` の団体の録音だけを扱う（今は川崎市）。
15 秒ごとに置き場を見て、録っている途中の物を先に、5 つまで並べて書き起こす。

- **区間の切り方**: `segments.jsonl` から録音の中の時刻（秒、`audio.m4a` の位置と同じ）を組み、区切りのバイトを part から読み出して ffmpeg で 16 kHz・1 声にする。2 分半（`CHUNK_MAX`）たまったら、1〜2 分半の間で音のいちばん小さい 0.5 秒（息継ぎ・間）を探して切る（2 分に近い所ほど良い）。part が替わる所・区切りの番号が飛ぶ所（途切れ）では必ず切る。録音が閉じたら残りも書き起こす。
- **書き起こし**: OpenAI の `gpt-transcribe`（1 分 $0.0045。1 時間 約 $0.27）に FLAC で送る。`languages` は `ja`。`prompt` に議会と部屋の名前・その時刻に中継の頁に出ていた文字（会議名・話している人）・直前の区間の終わり 200 字、`keywords` に頁の文字から拾った議員の名前と台帳の `keywords`。手がかりで断られたら（400）、手がかりなしでもう 1 度。2 分ぶんが 5 秒ほどで返るので、速報の遅れは 2〜3 分。
- **声の無い区間**（休憩中など、-40 dBFS より大きい音が 1.5 秒に満たない）は送らずに `silent` とする。同じ区間が 3 回続けて音にできなければ飛ばす（`error`）。
- **要約**: 書き起こしが 5 分たまったら最初の要約、そのあと 10 分増えるごと、録音が閉じて書き起こしが終わったときに、全体を `gpt-6-luna` で作り直す（見出し 1 文・あらまし・話題ごとの要旨と発言した人・決まったこと）。書き起こしに無いことを足さない・発言した人は分かるときだけ書く、と指示している。話題の始まりは書き起こしの区間に合わせて、録音の位置と配信の時刻を付ける。
- **失敗**: OpenAI が使えない・クレジット切れなどは、その録音だけ 1 分・2 分・4 分…（最長 30 分）あけてやり直す。位置は `transcript.jsonl` の最後の行なので、止めても起こし直しても続きから。
- **歯止め**: 1 日に書き起こすのは録音 40 時間ぶんまで（置き場の上の `transcribe-usage.json`）。超えたらその日は止める。
- キーは `data/config.json` の `openai.apiKey`。容器には `/config/config.json` として読み取り専用で見せる（キーを替えたら `docker compose restart gikai-live-transcribe`）。

`transcript.jsonl` の 1 行:

```json
{"start": 130.35, "end": 251.5, "at": "2026-12-04T10:54:38.913+09:00", "text": "国においても…", "model": "gpt-transcribe",
 "usage": {"type": "duration", "seconds": 122}, "created_at": "…", "took": 5.6}
```

`start`・`end` は録音の中の秒、`at` は配信の時刻（区切りに時刻が無い配信では null）。声の無い区間は `"silent": true`、読めずに飛ばした区間は `"error"`。

`summary.json`: `headline`・`overview`・`topics`（`start`・`at`・`title`・`speakers`・`summary`）・`decisions`、`until`（録音の何秒目までの要約か）・`complete`（録音が閉じてからの要約か）・`model`・`usage`。

1 本だけ試すとき（台帳の `transcribe` を見ない。OpenAI に送るので費用がかかる）:

```sh
python tools/gikai_live/transcriber.py --session work/gikai-live/14130/2026-12-08/room01-095800
```

2026-12-04 に愛知県の一般質問（6 分）で試した: 3 区間、それぞれ 5 秒ほど。ほぼ正確で、目立つ誤りは「2次・3次（の取引先）」を「2時、3時」とした所くらい。要約は質問の中身を 2 つの話題に分け、答弁がまだ無いことも書いた。

## サーバー

- 容器 `gikai-live`（録る）と `gikai-live-transcribe`（書き起こす）。像は同じ（`docker/gikai-live/Dockerfile`、python:3.12-slim と ffmpeg）。本番の `docker-compose.yml`（`deploy/deploy.py` が作る）に入っていて、`deploy.py` のたびに `docker compose up -d --build gikai-live gikai-live-transcribe` する。像か設定が替わったときだけ作り直す。
- プログラムは `tools/gikai_live` を読み取り専用で mount する。替わったら、手が空いたとき（録っている部屋が無い・書き起こしている録音が無い）に自分で起こし直す。
- 置き場は `deploy.json` の `gikai_live_data_dir` で指定する。既定は `{shared_data_dir}/work/gikai-live`（本番では HDD の `/mnt/big/miyabe-tools/work/gikai-live`）。NVMe へ移すときは `/mnt/fast/services/miyabe-tools/gikai-live` を指定する。配備時に置き場を作り、群を `web_group`（既定 `www-data`）、権限を `2775` にする。サーバーの利用者の uid:gid で書く（本番の `miyabe` は `www-data` 群に所属）。
- 録音・書き起こしの容器にはその置き場を `/data` として見せる。web・php には従来の `/var/www/work` の mount に重ねて `/var/www/work/gikai-live` を読み取り専用で見せる。nginx の `work` 非公開と、管理者だけが使える内部の音声配信は変えない。録音の CPU 上限は同時 5 部屋に備えて `1.0`（書き起こしは `0.5`）。
- 止める合図（SIGTERM）を受けたら、録っている部屋を閉じて m4a にまとめてから終わる（`stop_grace_period` 2 分）。

```sh
docker compose logs -f gikai-live          # 見張りの様子
docker compose logs -f gikai-live-transcribe   # 書き起こしの様子
docker compose restart gikai-live          # 起こし直す（録っている最中なら 5 分以内に）
```

### HDD から NVMe への移し替え（1 回だけの手作業）

録音の無い時間に行う。配備処理は既存の録音を自動では移さない。

1. サーバーの配備先（`docker-compose.yml` のある場所）で両方の容器を止め、停止を確認する。

   ```sh
   docker compose stop gikai-live gikai-live-transcribe
   docker compose ps -a gikai-live gikai-live-transcribe
   ```

2. サーバーで新しい置き場を用意し、旧置き場の中身を写す。末尾の `/` を付け、録音だけでなく台帳・書き起こし・使用量の記録も全部写す。作成に管理者権限が要る場合は、先に新しい置き場を `miyabe` が書けるようにする。

   ```sh
   mkdir -p /mnt/fast/services/miyabe-tools/gikai-live
   rsync -a /mnt/big/miyabe-tools/work/gikai-live/ /mnt/fast/services/miyabe-tools/gikai-live/
   ```

3. 手元の `deploy.json` に `"gikai_live_data_dir": "/mnt/fast/services/miyabe-tools/gikai-live"` を追加し、リポジトリのルートで `python deploy/deploy.py deploy.json` を実行する。新しい置き場の権限を整え、web・php・録音・書き起こしの mount を切り替える。
4. 新しい置き場で録音・書き起こしが続き、管理者の `/gikai-live/recordings/` から以前の録音・要約が見え、音声を再生できることを確かめる。**旧置き場を消すのは、ユーザーが確認してから**。確認前は控えとして残す。

手元では `docker compose --profile gikai-live up gikai-live gikai-live-transcribe`（`./work/gikai-live` に書く）。1 本だけ録って試すときは:

```sh
python tools/gikai_live/recorder.py --data-root work/gikai-live --url "<m3u8 か contentsource の URL>" --seconds 60
```

試しは `_test/` に入り、管理者の画面には出ない。

## 管理者の画面

- `/gikai-live/recordings/`（`app/gikai-live/recordings/`、`lib/gikai_live.php`）。日ごとに、部屋・会議名・時刻・長さ・途切れ・再開と、再生（済んだ物は m4a、録っている途中はいまの part）、m4a を落とす、要約（中継中は「録音の何分まで」）、書き起こし、頁に出ていた文字の移り変わり。書き起こしが止まっていれば、その理由と次に試す時刻。
- 要約の話題と書き起こしの区間には配信の時刻が付き、押すとその所から聞ける（`recordings.js`。録っている途中は、いまの part より前は押せない）。
- 管理者の判定は掲示場の LINE ログインと `ADMIN_LINE_IDS`（`lib/gikai_live_admin.php`）。ログインしていなければ LINE のログインへ送り、済んだらこの画面へ戻す（`callback.php` の `login_return_path`）。
- 音声は `audio.php` が管理者を確かめてから `X-Accel-Redirect` で nginx の内部の口 `/_gikai_live/` に渡す（頭出しの Range は nginx が扱う）。nginx は `work` を外へ出さない。
- 手元で画面を見るときは `.claude/launch.json` の `php-site-gikai-live`（`MIYABE_PREVIEW_GIKAI_LIVE=1`）。`dev/preview/router.php` が手元の最初の管理者としてログインした扱いにし、`work/gikai-live` を読む。録音の置き場は `MIYABE_GIKAI_LIVE_ROOT` で替えられる。頭出しのため、router は nginx と同じく Range に答える。

## 公開の頁

- 一覧 `/gikai-live/` と、1 件の `/gikai-live/<団体>/<YYYY-MM-DD>/room<NN>-<HHMMSS>/`。ログインせずに読める。例: `/gikai-live/14130/2026-12-08/room01-094745/`。
- 一覧は新しい日から、議会・部屋・会議名、時刻・録音の長さ、要約の見出しを出す。録っている途中は「中継中（○分まで）」と書く。
- 一覧の検索欄（`/gikai-live/?q=副市長`）で、公開されている会議の書き起こしと要約を探せる。1 件の頁の `?q=` はその会議だけを探す。検索語は100字まで。空白区切りはすべての語を含む区間（AND）で、全角・半角の英数字と空白をそろえ、大文字小文字は区別しない。声のない区間・読めなかった区間・一覧に出ない会議は対象外。
- 検索結果は新しい会議からまとめ、配信の日本時間（無ければ録音内の位置）、一致語を強調した前後の抜き出し、件数を出す。書き起こしのリンクは全文の区間（`#t-<開始の整数秒>`、同じ秒の区間には連番）へ飛ぶ。要約は見出しとあらましを1件、話題ごとの題・発言した人・要旨を各1件として探し、「要約」と明記して該当する要約へ飛ぶ。書き起こしと要約を合わせて200件まで表示し、それ以上一致すると打ち切りを知らせる。
- `q` のある頁は `noindex`、`Cache-Control: public, max-age=60`。検索結果にも公式の会議録ではないことと AI の誤りについての注意を出す。JSON/JSONL の読み込みはファイルの更新時刻とサイズをキーに APCu（60秒）、使えなければリクエスト内の静的変数に保持する。将来件数が増えたら、同じ公開条件と区間へのリンクを保って OpenSearch へ移す。
- 1 件の頁には、要約の見出し・あらまし・話題ごとの要旨と発言した人・決まったこと、その下に書き起こし全文を出す。話題と書き起こしには配信の日本時間を付ける。配信時刻がない場合は、録音内の位置と明記する。声のない区間・読み取れなかった区間は省く。
- 録音・書き起こし・要約が途中でも、本文のある区間が 1 つあれば出す。途中であること、録音の何分までか、あとで書き直されることを示す。`empty`、本文のある区間がない物は一覧に出さず、個別 URL も 404。`failed` でも書き起こしの本文があれば出す。
- 全頁の上部に「公式の会議録ではない」「AI による機械の書き起こしと要約で誤りを含む」「正確な内容は議会の会議録・録画中継で確かめる」と記し、川崎市議会の録画中継の入口へリンクする。
- 音声の再生・ダウンロード、管理者画面へのリンク、events の内部情報、失敗理由、費用は出さない。PHP は `meta.json`・`transcript.jsonl`・`summary.json` の読み取りだけで、表示する項目だけを取り出す。本番の読み取り専用 mount と nginx の内部音声配信はそのまま。
- 中継中、録音のまとめ中、書き起こし・要約の未完了を含む頁は `Cache-Control: public, max-age=60`、完了した物だけなら 600 秒。未完了の判定では録音と書き起こし・要約の秒数も比べる（末尾の丸め差は 1 秒まで許容）。
- 画面は `app/gikai-live/index.php`、補助処理は `lib/gikai_live_public.php`、追加の見た目は `app/gikai-live/gikai-live.css`。共通のヘッダー・フッターと `docs-page` を使う。フッターの「議会中継の要約」と `app/sitemap.xml` から案内する。
- URL の書き換えは `nginx/default.conf` と `dev/preview/router.php`。手元では `.claude/launch.json` の `php-site`（管理者用の環境変数は不要）で開く。置き場は既定の `work/gikai-live`、または `MIYABE_GIKAI_LIVE_ROOT`。
- 試験は `php tests/gikai_live_test.php`。本番への配備は別途、ユーザーの指示があってから。

## MCP・公開API

`search_council_live` と `get_council_live_session` で、公開頁と同じ書き起こし・要約を検索・取得できる。互換用のAPIは `/api/gikai-live-search.php`（`q`・`page`・`per_page`）と `/api/gikai-live-session.php`（`id`・`max_chars`、id省略で `limit` 件の一覧）。仕様と注意は [MCP連携](mcp.md#議会中継)。掲示板用の `latest.php` は変更しない。

## 最新の書き起こしと電光掲示板

- `/gikai-live/latest.php` は `live`（公開できる中継の配列）と `recent`（中継が無い場合の最新の公開録音1件、それ以外は null）を返す。書き起こしが全く無い場合は `live: []`・`recent: null`。公開頁と同じく `empty`・発言本文の無い録音は除く。
- 各録音は `id`・`day`・`council`・`room_label`・`title`・`url` と `lines`。`url` は `/gikai-live/<id>/`、`lines` は発言のある最新6区間を録音の秒順に並べた `start`（秒）・`at`（配信時刻、無ければ空文字）・`text`。音声・管理画面・events・失敗理由・費用は返さない。`Cache-Control: public, max-age=10`、`X-Robots-Tag: noindex`。
- 一覧の見出し直下とトップの「川崎市」に、共通の `assets/js/gikai-ticker.js`・`assets/css/gikai-ticker.css` で表示する。中継が無いときは前回の日付・会議を出す。中継が複数あれば録音ごとに1段。最初の文字と公開頁へのリンクは PHP で出し、JS が無くても読める。
- 15秒ごとに取得し、新しい区間は流れている文の末尾に追加する。同じ区間を重ねず、修正された本文は追加する。38px/秒で流し、ホバー・フォーカス・停止ボタンで停止。`prefers-reduced-motion: reduce` では最新1行を固定表示する。読み上げ用の時刻つき本文を別に持ち、`aria-live` は使わない。通信失敗時は表示済みの文字を保つ。
- JSON は `/api/search`・`/api/document`・MCP とは独立した掲示板用の口。検索の公開 API 契約は変更しない。
- 手元のルーターは `latest.php` の許可が必要。書き込み不可のため、変更を `work/ticker-router.patch` に残した。

## 著作権・注意

- 中継の頁には「著作権は川崎市に帰属」「著作権法の範囲内で」とある。録音と映像は配らない。
- 議会での公開の発言は、著作権法 40 条 1 項で使える（同じ人の発言を集めて編集する使い方は除く）。書き起こしを出すときは、公式の記録ではない旨を必ず書く。

## これから

- 話者: 書き起こしの区間ごとに、だれが話しているかを付ける（頁の playtext と、書き起こしの中の指名「○○議員」「○○局長」から）。
- 台帳の `keywords` に川崎市議会の議員・市長などの名前を足す（名前の聞き違いを減らす）。
- 正式の会議録が出たら、そちらへのリンクを付ける。
- part を残す期間（書き起こしが済めば消してよい）。
