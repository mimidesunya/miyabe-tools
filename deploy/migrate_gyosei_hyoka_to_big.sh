#!/bin/bash
# 本番（risu）の data/gyosei（行政文書の束、31GB）と data/hyoka（事務事業評価の控え、11GB）を
# /mnt/big/miyabe-tools へ移す。reiki・gijiroku・news と同じく、web と php が
# /mnt/big/miyabe-tools/<名前> を /var/www/data/<名前> に重ねて読む形にそろえる（2026-12-20、HQ の頼み）。
#
# risu で、リポジトリの置き場（~/services/miyabe-tools）から段ごとに流す。root は要らない。
#
#   bash deploy/migrate_gyosei_hyoka_to_big.sh copy      # 写して数と大きさを比べる（止まる物なし。何度流してもよい）
#   bash deploy/migrate_gyosei_hyoka_to_big.sh switch    # 写し直してから compose に 4 行足し、php と web だけ作り直す
#   bash deploy/migrate_gyosei_hyoka_to_big.sh verify    # 容器の中の数と、頁・PDF・API の応答を確かめる
#   bash deploy/migrate_gyosei_hyoka_to_big.sh rollback  # compose を戻して php と web を作り直す（元が残っている間だけ）
#   bash deploy/migrate_gyosei_hyoka_to_big.sh cleanup --yes   # 元を消す。確かめのあと、ユーザーの承認を取ってから
#
# 取得の容器（miyabe-tools-scraping の worker・miyabe-municipal-docs など）は触らない。
# 止まるのは switch で php と web を作り直す間だけ（数秒〜数十秒、5xx が出る）。
# switch のあとは、行政文書の送り（deploy/sync_gyosei.py）と控えの作り直し（build_display_data.py）は
# /mnt/big 側へ書く（このコミットで向け直した）。前の版の sync_gyosei.py で送ると空の置き場へ書いてしまう。

set -euo pipefail

APP="${APP:-$HOME/services/miyabe-tools}"
SHARED="${SHARED:-/mnt/big/miyabe-tools}"
NAMES=(gyosei hyoka)
SITE="${SITE:-https://tools.miya.be}"
COMPOSE="$APP/docker-compose.yml"

cd "$APP"

count_and_size() {  # 置き場のファイルの数と、ファイルだけの大きさの合計（バイト）
    # du はフォルダ自体の大きさも足す。フォルダの大きさはファイルシステムと育ち方で変わるので、
    # 中身が同じでも合わなくなる（2026-12-23、hyoka で 221,184 バイト違った）。ファイルだけを数える。
    local dir="$1"
    printf '%s files+bytes=%s\n' "$dir" \
        "$(find "$dir" -type f -printf '%s\n' | awk '{s += $1} END {printf "%d %d", NR, s}')"
}

copy_all() {
    for name in "${NAMES[@]}"; do
        local src="$APP/data/$name" dst="$SHARED/$name"
        [ -d "$src" ] || { echo "元がありません: $src" >&2; exit 1; }
        mkdir -p "$dst"
        # /mnt/big は取得が書いていて混むので、優先度を下げて写す。
        nice -n 10 ionice -c2 -n7 rsync -aH --delete "$src/" "$dst/"
        local a b
        a="$(cd "$src" && count_and_size .)"
        b="$(cd "$dst" && count_and_size .)"
        echo "[$name] 元   $a"
        echo "[$name] 写し $b"
        [ "$a" = "$b" ] || { echo "[$name] 数か大きさが合いません" >&2; exit 1; }
    done
}

patch_compose() {  # web と php の volumes に 2 行ずつ足す（deploy.py の compose と同じ並び）
    cp -p "$COMPOSE" "$COMPOSE.bak-gyosei-hyoka"
    python3 - "$COMPOSE" "$SHARED" <<'PY'
import sys
path, shared = sys.argv[1], sys.argv[2]
lines = open(path, encoding="utf-8").read().split("\n")
add = [f"      - {shared}/gyosei:/var/www/data/gyosei:ro", f"      - {shared}/hyoka:/var/www/data/hyoka:ro"]
if any("/var/www/data/gyosei" in line for line in lines):
    sys.exit("compose には既に gyosei の行があります")

def block(name):
    start = lines.index(f"  {name}:")
    end = next((i for i in range(start + 1, len(lines))
                if lines[i].strip() and len(lines[i]) - len(lines[i].lstrip(" ")) <= 2), len(lines))
    return start, end

def insert_after(name, anchor):
    start, end = block(name)
    hits = [i for i in range(start, end) if lines[i] == f"      - {shared}/{anchor}"]
    if len(hits) != 1:
        sys.exit(f"{name} の {anchor} の行が見つかりません")
    lines[hits[0] + 1:hits[0] + 1] = add

insert_after("php", "news:/var/www/data/news:ro")
insert_after("web", "gijiroku:/var/www/data/gijiroku")
open(path, "w", encoding="utf-8", newline="\n").write("\n".join(lines))
PY
    docker compose config --quiet
    diff "$COMPOSE.bak-gyosei-hyoka" "$COMPOSE" || true
}

recreate_web() {
    # up -d は設定の変わった容器だけ作り直す。--no-deps で mcp・opensearch・postgres には触らない。
    docker compose up -d --no-deps php web
}

verify_all() {
    for name in "${NAMES[@]}"; do
        local host_count inner_php inner_web
        host_count="$(find "$SHARED/$name" -type f | wc -l)"
        inner_php="$(docker compose exec -T php sh -c "find /var/www/data/$name -type f | wc -l")"
        inner_web="$(docker compose exec -T web sh -c "find /var/www/data/$name -type f | wc -l")"
        echo "[$name] /mnt/big=$host_count php=$inner_php web=$inner_web"
        [ "$host_count" = "$inner_php" ] && [ "$host_count" = "$inner_web" ] || { echo "[$name] 容器の中の数が合いません" >&2; exit 1; }
    done
    local case_id pdf record slug doc
    case_id="$(basename "$(dirname "$(find "$SHARED/gyosei" -mindepth 2 -maxdepth 2 -name case.json -print -quit)")")"
    pdf="$(find "$SHARED/gyosei/$case_id" -maxdepth 1 -name '*.pdf' -printf '%f\n' -quit)"
    record="$(find "$SHARED/hyoka/records" -mindepth 2 -maxdepth 2 -name '*.json' -print -quit)"
    slug="$(basename "$(dirname "$record")")"
    doc="$(basename "$record" .json)"
    # API は文書の id に加えて、事業の記録の番号（record）が要る。無いと 422 を返す。
    rid="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["records"][0]["id"])' "$record")"
    # 行政文書の一覧・案件・PDF（nginx が出す）、事務事業評価の控え（API）、控えの status.json を読む頁。
    # curl はボット扱いで 1 分 12 回までなので、間を空ける（2 秒おきだと 5 つ目が 429 になった）。
    for url in "$SITE/gyosei/" "$SITE/gyosei/?case=$case_id" "$SITE/data/gyosei/$case_id/$pdf" \
               "$SITE/api/hyoka-record.php?id=hyoka:$slug:$doc&record=$rid" "$SITE/status/"; do
        printf '%s %s\n' "$(curl -s -o /dev/null -w '%{http_code}' "$url")" "$url"
        sleep 6
    done
}

case "${1:-}" in
    copy)
        copy_all
        ;;
    switch)
        copy_all            # 写してから時間が経っていれば差分だけ写し直す
        patch_compose
        recreate_web
        sleep 5
        verify_all
        ;;
    verify)
        verify_all
        ;;
    rollback)
        [ -f "$COMPOSE.bak-gyosei-hyoka" ] || { echo "控えがありません: $COMPOSE.bak-gyosei-hyoka" >&2; exit 1; }
        cp -p "$COMPOSE.bak-gyosei-hyoka" "$COMPOSE"
        recreate_web
        ;;
    cleanup)
        [ "${2:-}" = "--yes" ] || { echo "元を消すには cleanup --yes（確かめのあと、ユーザーの承認を取ってから）" >&2; exit 1; }
        grep -q "/var/www/data/gyosei" "$COMPOSE" || { echo "compose が切り替わっていません" >&2; exit 1; }
        verify_all
        for name in "${NAMES[@]}"; do
            # 置き場の名前は残す（./data の上に重ねる先として空のまま置く。reiki・gijiroku・news と同じ）。
            find "$APP/data/$name" -mindepth 1 -delete
            echo "[$name] 元を消した: $APP/data/$name（空の置き場として残す）"
        done
        ;;
    *)
        sed -n '2,18p' "$0"
        exit 1
        ;;
esac
