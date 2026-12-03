#!/bin/sh
# 行政文書の受付の知らせを送る（本番のホストの cron から数分おきに流す）。
#
# PHP（/gyosei/submit/、lib/gyosei_submit.php）は、受け付けると <置き場>/_outbox/<受付番号>.eml に知らせを書く。
# この台本はそれをメールサーバーの容器の sendmail で送り（宛先は tatsuhiko@miya.be）、送れた物を _outbox/sent/ へ移す。
# 送れなかった物は残し、次の回にもう一度送る。sent/ の物は tools/gyosei/inbox.py purge が受付と一緒に消す。
#
#     sh tools/gyosei/send_inbox_mail.sh /mnt/big/miyabe-tools/work/gyosei-inbox [メールサーバーの容器の名前]
#
# cron の例（行の末に CR を入れない）:
#     */5 * * * * /bin/sh $HOME/services/miyabe-tools/tools/gyosei/send_inbox_mail.sh /mnt/big/miyabe-tools/work/gyosei-inbox mailserver >> $HOME/services/miyabe-tools/gyosei-inbox-mail.log 2>&1
set -eu

inbox=${1:?置き場（work/gyosei-inbox）を渡してください}
container=${2:-mailserver}
outbox="$inbox/_outbox"

[ -d "$outbox" ] || exit 0
mkdir -p "$outbox/sent"

for mail in "$outbox"/*.eml; do
    [ -f "$mail" ] || continue
    name=$(basename "$mail")
    # 受付番号の形の物（受付の知らせ <受付番号>.eml と、書き添えの知らせ <受付番号>-note<n>.eml）だけを送る
    # （ほかの物が紛れ込んでも流さない）。
    case "$name" in
        [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9][0-9][0-9]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f].eml) ;;
        [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9][0-9][0-9]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]-note[0-9].eml) ;;
        *) continue ;;
    esac
    if docker exec -i "$container" sendmail -t -f noreply@miya.be < "$mail"; then
        mv "$mail" "$outbox/sent/$name"
        echo "$(date '+%F %T') 送った $name"
    else
        echo "$(date '+%F %T') 送れなかった $name（次の回にもう一度）" >&2
    fi
done
