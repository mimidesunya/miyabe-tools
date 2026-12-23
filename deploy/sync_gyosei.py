#!/usr/bin/env python3
"""行政文書の公開用の束（work/gyosei/public）を本番の共有の置き場（/mnt/big/miyabe-tools/gyosei）へ送る。

束は `tools/gyosei/build_public.py` が I:\\行政文書 から作る。リポジトリにも deploy.py の同期にも入れない
（PDF が重いのと、元が手元の I: にしか無いため）。nginx は /data/gyosei/<id>/<nn>.pdf を出し、
case.json と <nn>.json は PHP（app/gyosei/）だけが読む。

    python deploy/sync_gyosei.py deploy.json --dry-run
    python deploy/sync_gyosei.py deploy.json
    python deploy/sync_gyosei.py deploy.json --reindex   # 送ったあと、全文検索の索引も作り直す

--delete を付けるので、publish.json から外した案件は本番からも消える。

送り先は deploy.json の shared_data_dir（既定 /mnt/big/miyabe-tools）の gyosei。web と php は
そこを /var/www/data/gyosei に重ねて読む（deploy.py の compose）。本番の ~/services/miyabe-tools/data/gyosei
は空の置き場で、そこへ送っても画面には出ない。

--reindex は、送り終えてから本番で一時の容器（取得の worker と同じ像 miyabe-tools-scraper）を立て、
`tools/gyosei/gyosei_search.py --rebuild` で OpenSearch の `miyabe-gyosei-current` を作り直す
（新しい世代を作り終えてから別名を切り替える。作っている間も前の索引で検索できる）。
先に deploy.py で tools/gyosei/gyosei_search.py を本番へ送っておくこと。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(WORKSPACE_ROOT))
sys.path.append(str(WORKSPACE_ROOT / "deploy"))

import deploy as deploy_module  # noqa: E402
from sync_ocr_tool import rsync_path_text, rsync_ssh_base  # noqa: E402
from scratch_tmp import docker_run_guard, docker_run_options  # noqa: E402

SOURCE = WORKSPACE_ROOT / "work" / "gyosei" / "public"
REMOTE_RELATIVE = "data/gyosei"
REINDEX_CONTAINER = "miyabe-gyosei-index"
REINDEX_WORKERS = 4


def remote_reindex_command(
    dest_dir: str,
    data_dir: str | None = None,
    image: str = "miyabe-tools-scraper",
    workers: int = REINDEX_WORKERS,
) -> str:
    """本番で行政文書の全文検索の索引を作り直す。取得の worker と同じ像・同じ OpenSearch への道で動かす。

    data_dir は束の置き場（本番の共有の置き場の gyosei）。無ければ前の置き場（リポジトリの data/gyosei）。
    """
    source = data_dir or f"$HOME/{dest_dir}/{REMOTE_RELATIVE}"
    return (
        # 一時ファイルは作業用の SSD に置く。付いていなければ起こさない（deploy/scratch_tmp.py）。
        docker_run_guard()
        + f"docker rm -f {REINDEX_CONTAINER} >/dev/null 2>&1 || true; "
        f"docker run --rm --name {REINDEX_CONTAINER} --cpus {workers} --user \"$(id -u):$(id -g)\" -w /workspace "
        f"-v \"$HOME/{dest_dir}:/workspace\" "
        # data/ が別の円盤への link でも読めるよう、束はそれだけで差し込む（読むだけ）。
        f"-v \"{source}:/workspace/{REMOTE_RELATIVE}:ro\" "
        f"--add-host host.docker.internal:host-gateway -e HOME=/tmp -e PYTHONUNBUFFERED=1 "
        + docker_run_options()
        + f"-e OPENSEARCH_URL=http://host.docker.internal:9200 "
        f"{image} python3 tools/gyosei/gyosei_search.py --rebuild --workers {workers} --data-root /workspace/{REMOTE_RELATIVE}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="行政文書の公開用の束を本番へ送る。")
    parser.add_argument("config_file", help="deploy.json のパス")
    parser.add_argument("--dry-run", action="store_true", help="転送せず対象だけ表示する")
    parser.add_argument("--reindex", action="store_true", help="送ったあと、全文検索の索引（miyabe-gyosei-current）を作り直す")
    args = parser.parse_args()

    cases = sorted(path for path in SOURCE.glob("*/case.json")) if SOURCE.is_dir() else []
    if not cases:
        print(f"[ERROR] 束がありません: {SOURCE}（先に python tools/gyosei/build_public.py）")
        return 1

    config = deploy_module.load_config(args.config_file)
    deploy_module.prepare_ssh_key_from_config(config)
    destination = f"{deploy_module.resolve_remote_shared_data_dir(config)}/gyosei"
    print(f"同期元: {SOURCE}（{len(cases)} 案件）")
    print(f"同期先: {config['user']}@{config['host']}:{destination}")

    deploy_module.ssh_exec(config, f"mkdir -p {destination} && chmod 2755 {destination}")
    dry_flag = " --dry-run" if args.dry_run else ""
    command = (
        f"rsync -rtvz --delete{dry_flag} "
        f"--chmod=Du=rwx,Dgo=rx,Fu=rw,Fgo=r "
        f"-e \"{rsync_ssh_base(config)}\" "
        f"{rsync_path_text(SOURCE)}/ {config['user']}@{config['host']}:{destination}/"
    )
    deploy_module.run_command(command, capture_output=False)
    if args.dry_run:
        print("（--dry-run のため転送していません）")
        return 0
    if args.reindex:
        print("全文検索の索引を作り直します（数分）")
        deploy_module.ssh_exec(config, remote_reindex_command(config["dest_dir"], destination), stream=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
