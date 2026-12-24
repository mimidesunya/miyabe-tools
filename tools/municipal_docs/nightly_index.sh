#!/bin/sh
# 予算書・決算書・政務活動費などの索引に、変わった文書だけを足す（本番のホストの cron から毎晩 1 回流す）。
#
# 取得と文字起こしは文書の置き場に書くだけなので、検索に出すには索引への追加が要る。
# 作り直し（--rebuild）や手で流した追加と重なったら、鍵が取れずに何もせず終わる。次の晩にまとめて入る。
#
#     sh tools/municipal_docs/nightly_index.sh /mnt/big/miyabe-tools/work/municipal_docs
#
# cron の例（行の末に CR を入れない）:
#     10 2 * * * /bin/sh $HOME/services/miyabe-tools/tools/municipal_docs/nightly_index.sh /mnt/big/miyabe-tools/work/municipal_docs >> $HOME/services/miyabe-tools/zaisei-index.log 2>&1
set -eu

work=${1:?置き場（work/municipal_docs）を渡してください}
root=$(cd "$(dirname "$0")/../.." && pwd)

say() { echo "=== $* $(date '+%F %T')"; }

say "始め"
code=0
# 名前を決めておくので、前の晩の分がまだ動いていれば docker が断る。固まっても 6 時間で止める。
docker run --rm --init --name miyabe-zaisei-nightly --cpus 2 --user "$(id -u):$(id -g)" \
    --network miyabe-tools_default -w /workspace \
    -e HOME=/tmp -e PYTHONUNBUFFERED=1 -e PYTHONDONTWRITEBYTECODE=1 \
    -v "$root:/workspace" -v "$work:/workspace/work/municipal_docs" \
    miyabe-tools-scraper timeout -k 60 6h nice python3 tools/municipal_docs/zaisei_search.py \
    --update --workers 2 --opensearch-url http://opensearch:9200 || code=$?
if [ "$code" -ne 0 ]; then
    say "失敗（終了コード $code）"
    exit "$code"
fi
say "終わり"
