#!/usr/bin/env python3
"""国連の人権文書の公開用の束（work/un_docs/public）を本番の data/un_docs/ へ送る。

束は `tools/un_docs/build_public.py` が手元の収集の結果（work/un_docs）から作る。リポジトリにも deploy.py の同期にも
入れない（集めた原文が手元にしか無いため）。束の json は PHP（app/un/・app/api/un-*.php）だけが読む
（nginx は /data/ の json を出さない）。

    python deploy/sync_un_docs.py deploy.json --dry-run
    python deploy/sync_un_docs.py deploy.json
    python deploy/sync_un_docs.py deploy.json --reindex   # 送ったあと、全文検索の索引も作り直す

--delete を付けるので、束から外した文書は本番からも消える。

--reindex は、送り終えてから本番で一時の容器（取得の worker と同じ像 miyabe-tools-scraper）を立て、
`tools/un_docs/un_search.py --rebuild` で OpenSearch の `miyabe-un-current` を作り直す
（新しい世代を作り終えてから別名を切り替える。作っている間も前の索引で検索できる）。
先に tools/un_docs/un_search.py を本番へ送っておくこと。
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

SOURCE = WORKSPACE_ROOT / "work" / "un_docs" / "public"
REMOTE_RELATIVE = "data/un_docs"
REINDEX_CONTAINER = "miyabe-un-index"
REINDEX_CPUS = 2


def remote_reindex_command(dest_dir: str, image: str = "miyabe-tools-scraper", cpus: int = REINDEX_CPUS) -> str:
    """本番で国連の文書の全文検索の索引を作り直す。取得の worker と同じ像・同じ OpenSearch への道で動かす。"""
    return (
        # 一時ファイルは作業用の SSD に置く。付いていなければ起こさない（deploy/scratch_tmp.py）。
        docker_run_guard()
        + f"docker rm -f {REINDEX_CONTAINER} >/dev/null 2>&1 || true; "
        f"docker run --rm --name {REINDEX_CONTAINER} --cpus {cpus} --user \"$(id -u):$(id -g)\" -w /workspace "
        f"-v \"$HOME/{dest_dir}:/workspace\" "
        # data/ が別の円盤への link でも読めるよう、束はそれだけで差し込む（読むだけ）。
        f"-v \"$HOME/{dest_dir}/{REMOTE_RELATIVE}:/workspace/{REMOTE_RELATIVE}:ro\" "
        f"--add-host host.docker.internal:host-gateway -e HOME=/tmp -e PYTHONUNBUFFERED=1 "
        + docker_run_options()
        + f"-e OPENSEARCH_URL=http://host.docker.internal:9200 "
        f"{image} python3 tools/un_docs/un_search.py --rebuild --data-root /workspace/{REMOTE_RELATIVE}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="国連の人権文書の公開用の束を本番へ送る。")
    parser.add_argument("config_file", help="deploy.json のパス")
    parser.add_argument("--dry-run", action="store_true", help="転送せず対象だけ表示する")
    parser.add_argument("--reindex", action="store_true", help="送ったあと、全文検索の索引（miyabe-un-current）を作り直す")
    args = parser.parse_args()

    if not (SOURCE / "index.json").is_file():
        print(f"[ERROR] 束がありません: {SOURCE}（先に python tools/un_docs/build_public.py）")
        return 1
    documents = len(list((SOURCE / "docs").glob("*.json")))

    config = deploy_module.load_config(args.config_file)
    deploy_module.prepare_ssh_key_from_config(config)
    destination = f"{config['dest_dir']}/{REMOTE_RELATIVE}"
    print(f"同期元: {SOURCE}（文字のある文書 {documents}）")
    print(f"同期先: {config['user']}@{config['host']}:~/{destination}")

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
        deploy_module.ssh_exec(config, remote_reindex_command(config["dest_dir"]), stream=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
