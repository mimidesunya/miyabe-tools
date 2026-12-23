from __future__ import annotations

import hashlib
from pathlib import Path

try:  # tests は deploy.scraping_stack、deploy.py は deploy/ を path に入れて読む
    from deploy.scratch_tmp import CONTAINER_TMP_DIR, compose_volume
except ImportError:  # pragma: no cover
    from scratch_tmp import CONTAINER_TMP_DIR, compose_volume


SCRAPING_COMPOSE_PROJECT = "miyabe-tools-scraping"
# 会議録の索引 worker の数。1 自治体の再索引に 13〜28 分かかり、世代の
# 追いつきや取り直しで 1,000 自治体単位の待ち行列ができる。1 つでは
# 2〜3 週間かかる。ホストは 16 コアで空きがあるので 3 つ並べる。
# 同じ自治体を同時に索引しないのは `index_enqueue` の印が保証する。
# 3 で 35 自治体/時（負荷 5〜8 / 16 コア、OpenSearch の CPU は 1 割未満）。
# 世代の追いつき 74 万文書を 1 日で終えるために 5 にした。
DEFAULT_GIJIROKU_INDEX_REPLICAS = 5
SCRAPER_IMAGE_INPUTS = (
    "docker/scraper/Dockerfile",
    "docker/scraper/requirements.txt",
)


def yaml_scalar(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    if isinstance(value, str):
        if text.lower() in {"no", "yes", "true", "false", "on", "off", "null", "~"}:
            escaped = text.replace("\\", "\\\\").replace("\"", "\\\"")
            return f"\"{escaped}\""
        escaped = text.replace("\\", "\\\\").replace("\"", "\\\"")
        return f"\"{escaped}\""
    if text == "" or any(ch in text for ch in ":#[]{}&,>*!|%@`'\" \t"):
        escaped = text.replace("\\", "\\\\").replace("\"", "\\\"")
        return f"\"{escaped}\""
    return text


def yaml_dump(value: object, indent: int = 0) -> str:
    pad = " " * indent
    if isinstance(value, dict):
        lines: list[str] = []
        for key, item in value.items():
            if isinstance(item, (dict, list)):
                lines.append(f"{pad}{key}:")
                lines.append(yaml_dump(item, indent + 2))
            else:
                lines.append(f"{pad}{key}: {yaml_scalar(item)}")
        return "\n".join(lines)
    if isinstance(value, list):
        lines = []
        for item in value:
            if isinstance(item, (dict, list)):
                lines.append(f"{pad}-")
                lines.append(yaml_dump(item, indent + 2))
            else:
                lines.append(f"{pad}- {yaml_scalar(item)}")
        return "\n".join(lines)
    return f"{pad}{yaml_scalar(value)}"


def build_scraping_compose(
    *,
    image_name: str,
    shared_data_dir: str,
    uid: str,
    gid: str,
    gijiroku_loop_seconds: int,
    reiki_loop_seconds: int,
    gijiroku_index_replicas: int = DEFAULT_GIJIROKU_INDEX_REPLICAS,
    fail_sleep_seconds: int,
    ocr_gpu: bool = False,
    scratch_tmp: bool = True,
) -> str:
    common_environment = {
        "HOME": "/tmp",
        "PYTHONUNBUFFERED": "1",
        "CELERY_BROKER_URL": "redis://scraper-redis:6379/0",
        "CELERY_RESULT_BACKEND": "redis://scraper-redis:6379/1",
        "CELERY_TIMEZONE": "Asia/Tokyo",
        "CELERY_DISPATCH_INTERVAL_SECONDS": "60",
        "CELERY_GIJIROKU_SCHEDULE_SECONDS": str(gijiroku_loop_seconds),
        "CELERY_REIKI_SCHEDULE_SECONDS": str(reiki_loop_seconds),
        "SCRAPER_INCOMPLETE_SCHEDULE_SECONDS": "600",
        "SCRAPER_FAIL_SLEEP_SECONDS": str(fail_sleep_seconds),
        # OCR ツール（NDLOCR-Lite）の場所。`.` を /workspace へ mount して
        # いるので、サーバーの vendor/ndlocr-lite がそのまま見える。
        # 掃き取りは maintenance キュー（index worker）で動くので、
        # 取得 worker だけでなく全部に渡す。
        "MIYABE_NDLOCR_DIR": "/workspace/vendor/ndlocr-lite",
        "SCRAPER_PYTHON_COMMAND": "python3",
        "SCRAPER_PHP_COMMAND": "php",
        "OPENSEARCH_URL": "${OPENSEARCH_URL:-http://host.docker.internal:9200}",
        "OPENSEARCH_USER": "${OPENSEARCH_USER:-}",
        "OPENSEARCH_PASSWORD": "${OPENSEARCH_PASSWORD:-}",
        "OPENSEARCH_INSECURE_DEV": "${OPENSEARCH_INSECURE_DEV:-true}",
        "MIYABE_SEARCH_ALIAS": "${MIYABE_SEARCH_ALIAS:-miyabe-documents-current}",
        "MIYABE_MINUTES_ALIAS": "${MIYABE_MINUTES_ALIAS:-miyabe-minutes-current}",
        "MIYABE_REIKI_ALIAS": "${MIYABE_REIKI_ALIAS:-miyabe-reiki-current}",
        "MIYABE_HYOKA_ALIAS": "${MIYABE_HYOKA_ALIAS:-miyabe-hyoka-current}",
        "MANAGEMENT_DATABASE_URL": "${MANAGEMENT_DATABASE_URL:-postgresql://miyabe:miyabe@host.docker.internal:5432/miyabe_management}",
        "SCRAPER_BUILD_SEARCH_INDEX": "1",
    }
    if scratch_tmp:
        # 一時ファイル（PDF の OCR の頁の画像など）は作業用の SSD に置く（deploy/scratch_tmp.py）。
        common_environment["TMPDIR"] = CONTAINER_TMP_DIR
    gijiroku_index_deploy: dict[str, object] = {"replicas": max(1, int(gijiroku_index_replicas))}
    gijiroku_index_environment = dict(common_environment)
    if ocr_gpu:
        # 文字情報のない PDF の OCR（掃き取りは gijiroku-index キューで動く）を GPU で読む。
        # この worker は CPU 1 つに絞ってあり、その条件で事務事業評価の 10 頁が CPU だけで
        # 118 秒、GPU で 21 秒だった（2026-12-19、risu、読んだ文字は同じ）。
        # 同時に GPU を使う本数は pdf_ocr.py が数える（既定 2）。
        gijiroku_index_deploy["resources"] = {
            "reservations": {
                "devices": [{"driver": "nvidia", "count": "all", "capabilities": ["gpu"]}],
            },
        }
        gijiroku_index_environment["MIYABE_NDLOCR_DEVICE"] = "cuda"
    compose = {
        "name": SCRAPING_COMPOSE_PROJECT,
        "services": {
            "scraper-redis": {
                "image": "redis:7-alpine",
                "restart": "unless-stopped",
                "command": [
                    "redis-server",
                    "--save",
                    "60",
                    "1",
                    "--loglevel",
                    "warning",
                ],
            },
            "scraper-gijiroku": {
                "image": image_name,
                "restart": "unless-stopped",
                "cpus": "1.5",
                "init": True,
                "stop_grace_period": "2m",
                "user": f"{uid}:{gid}",
                "working_dir": "/workspace",
                "depends_on": ["scraper-redis"],
                "environment": {
                    **common_environment,
                    "SCRAPER_GIJIROKU_AUTO_AUDIT": "1",
                    "SCRAPER_GIJIROKU_PARALLEL": "3",
                    "SCRAPER_GIJIROKU_INDEX_PARALLEL": "1",
                    "SCRAPER_GIJIROKU_PER_HOST_PARALLEL": "1",
                    "SCRAPER_GIJIROKU_PER_HOST_START_INTERVAL": "10",
                    # 0 は無制限。既定の 900 秒では件数の多い DBSR 自治体が
                    # 全一覧を走査し切れず partial_planned のまま再投入され続ける。
                    "SCRAPER_GIJIROKU_DBSR_DISCOVERY_TIMEOUT": "0",
                },
                "extra_hosts": ["host.docker.internal:host-gateway"],
                "volumes": [
                    ".:/workspace",
                    f"{shared_data_dir}/gijiroku:/workspace/data/gijiroku",
                    f"{shared_data_dir}/work/gijiroku:/workspace/work/gijiroku",
                    f"{shared_data_dir}/work/celery:/workspace/work/celery",
                ],
                "command": [
                    "celery",
                    "-A",
                    "deploy.scraper_runtime.celery.app:app",
                    "worker",
                    "--loglevel=INFO",
                    "--pool=solo",
                    "--concurrency=1",
                    "-Q",
                    "gijiroku",
                    "-n",
                    "gijiroku@%h",
                ],
            },
            "scraper-reiki": {
                "image": image_name,
                "restart": "unless-stopped",
                "cpus": "1.5",
                "init": True,
                "stop_grace_period": "2m",
                "user": f"{uid}:{gid}",
                "working_dir": "/workspace",
                "depends_on": ["scraper-redis"],
                "environment": {
                    **common_environment,
                    "SCRAPER_REIKI_CHECK_UPDATES": "1",
                    "SCRAPER_REIKI_PARALLEL": "3",
                    "SCRAPER_REIKI_INDEX_PARALLEL": "1",
                    # 例規集は 1 ホストに多数の自治体が同居する
                    # （www1.g-reiki.net だけで 514 件）。同じホストへ
                    # 並べて当てると 429 を招き、取得が途中で止まる。
                    "SCRAPER_REIKI_PER_HOST_PARALLEL": "1",
                    "SCRAPER_REIKI_PER_HOST_START_INTERVAL": "5",
                },
                "extra_hosts": ["host.docker.internal:host-gateway"],
                "volumes": [
                    ".:/workspace",
                    f"{shared_data_dir}/reiki:/workspace/data/reiki",
                    f"{shared_data_dir}/work/reiki:/workspace/work/reiki",
                    f"{shared_data_dir}/work/celery:/workspace/work/celery",
                ],
                "command": [
                    "celery",
                    "-A",
                    "deploy.scraper_runtime.celery.app:app",
                    "worker",
                    "--loglevel=INFO",
                    "--pool=solo",
                    "--concurrency=1",
                    "-Q",
                    "reiki",
                    "-n",
                    "reiki@%h",
                ],
            },
            "scraper-gijiroku-index": {
                "image": image_name,
                "restart": "unless-stopped",
                # 文書生成は CPU で決まる（昭島市 1 億字で 768 秒）。0.5 では
                # 半分の速さでしか回らない。
                "cpus": "1.0",
                "deploy": gijiroku_index_deploy,
                "init": True,
                "stop_grace_period": "2m",
                "user": f"{uid}:{gid}",
                "working_dir": "/workspace",
                "depends_on": ["scraper-redis"],
                "environment": gijiroku_index_environment,
                "extra_hosts": ["host.docker.internal:host-gateway"],
                "volumes": [
                    ".:/workspace",
                    f"{shared_data_dir}/gijiroku:/workspace/data/gijiroku",
                    f"{shared_data_dir}/work/gijiroku:/workspace/work/gijiroku",
                    f"{shared_data_dir}/work/celery:/workspace/work/celery",
                ],
                "command": [
                    "celery",
                    "-A",
                    "deploy.scraper_runtime.celery.app:app",
                    "worker",
                    "--loglevel=INFO",
                    "--pool=solo",
                    "--concurrency=1",
                    "-Q",
                    # index worker に maintenance も持たせる。掃き取りタスクを
                    # 受ける worker が居ないと、待ち行列は溜まるだけになる。
                    "gijiroku-index,maintenance",
                    "-n",
                    "gijiroku-index@%h",
                ],
            },
            "scraper-reiki-index": {
                "image": image_name,
                "restart": "unless-stopped",
                "cpus": "1.0",
                "init": True,
                "stop_grace_period": "2m",
                "user": f"{uid}:{gid}",
                "working_dir": "/workspace",
                "depends_on": ["scraper-redis"],
                "environment": common_environment,
                "extra_hosts": ["host.docker.internal:host-gateway"],
                "volumes": [
                    ".:/workspace",
                    f"{shared_data_dir}/reiki:/workspace/data/reiki",
                    f"{shared_data_dir}/work/reiki:/workspace/work/reiki",
                    f"{shared_data_dir}/work/celery:/workspace/work/celery",
                ],
                "command": [
                    "celery",
                    "-A",
                    "deploy.scraper_runtime.celery.app:app",
                    "worker",
                    "--loglevel=INFO",
                    "--pool=solo",
                    "--concurrency=1",
                    "-Q",
                    # index worker に maintenance も持たせる。掃き取りタスクを
                    # 受ける worker が居ないと、待ち行列は溜まるだけになる。
                    "reiki-index,maintenance",
                    "-n",
                    "reiki-index@%h",
                ],
            },
            # 自治体の新着情報のフィード・リンク先の本文・添付の PDF を読む（3 時間おき）。
            # フィードと本文は 15 分ほどで CPU はほとんど使わない。PDF の本文の抜き出しは
            # 1 回 60 分まで、CPU 0.5 を使い切ってよい（溜まった分がなくなれば短くなる）。
            # お知らせの全文検索の索引（OpenSearch）へも入れるので、ほかの索引の worker と同じく
            # host.docker.internal を引けるようにする（無いと OpenSearch に届かない。2026-11-23）。
            "scraper-news": {
                "image": image_name,
                "restart": "unless-stopped",
                "cpus": "0.5",
                "init": True,
                "stop_grace_period": "1m",
                "user": f"{uid}:{gid}",
                "working_dir": "/workspace",
                "depends_on": ["scraper-redis"],
                "environment": common_environment,
                "volumes": [
                    ".:/workspace",
                    f"{shared_data_dir}/news:/workspace/data/news",
                    f"{shared_data_dir}/work/news:/workspace/work/news",
                ],
                "extra_hosts": ["host.docker.internal:host-gateway"],
                "command": [
                    "celery",
                    "-A",
                    "deploy.scraper_runtime.celery.app:app",
                    "worker",
                    "--loglevel=INFO",
                    "--pool=solo",
                    "--concurrency=1",
                    "-Q",
                    "news",
                    "-n",
                    "news@%h",
                ],
            },
            "scraper-beat": {
                "image": image_name,
                "restart": "unless-stopped",
                "cpus": "0.25",
                "init": True,
                "stop_grace_period": "30s",
                "user": f"{uid}:{gid}",
                "working_dir": "/workspace",
                "depends_on": ["scraper-redis"],
                "environment": common_environment,
                "volumes": [
                    ".:/workspace",
                    f"{shared_data_dir}/work/celery:/workspace/work/celery",
                ],
                "command": [
                    "celery",
                    "-A",
                    "deploy.scraper_runtime.celery.app:app",
                    "beat",
                    "--loglevel=INFO",
                    "-s",
                    "/workspace/work/celery/celerybeat-schedule",
                ],
            },
        },
    }
    if scratch_tmp:
        for service in compose["services"].values():
            if "volumes" in service:
                service["volumes"].append(compose_volume())
    return yaml_dump(compose)


def scraper_image_source_hash(workspace_root: Path) -> str:
    digest = hashlib.sha256()
    digest.update(b"scraper-image-v1\n")
    for relative in SCRAPER_IMAGE_INPUTS:
        path = workspace_root / relative
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()
