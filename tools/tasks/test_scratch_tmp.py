"""本番の容器の一時ファイル（TMPDIR）を作業用の SSD（/mnt/scratch）へ置く設定の試験。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from deploy.scraping_stack import build_scraping_compose  # noqa: E402

yaml = pytest.importorskip("yaml")

SCRATCH_BIND = {
    "type": "bind",
    "source": "/mnt/scratch/miyabe-tools/tmp",
    "target": "/scratch-tmp",
    "bind": {"create_host_path": False},
}


def _compose(**options):
    return yaml.safe_load(build_scraping_compose(
        image_name="img", shared_data_dir="/mnt/big/miyabe-tools", uid="1000", gid="1000",
        gijiroku_loop_seconds=21600, reiki_loop_seconds=21600, fail_sleep_seconds=60, **options))


def test_every_worker_puts_temporary_files_on_the_scratch_ssd():
    services = _compose(ocr_gpu=True)["services"]
    workers = {name: service for name, service in services.items() if service.get("image") == "img"}
    assert set(workers) == {"scraper-gijiroku", "scraper-reiki", "scraper-gijiroku-index",
                            "scraper-reiki-index", "scraper-news", "scraper-beat"}
    for name, service in workers.items():
        assert service["environment"]["TMPDIR"] == "/scratch-tmp", name
        # 置き場が無いときに docker が作りに行かない（SSD が外れていたら起動に失敗する）。
        assert SCRATCH_BIND in service["volumes"], name
    assert services["scraper-gijiroku-index"]["environment"]["MIYABE_NDLOCR_DEVICE"] == "cuda"
    assert "volumes" not in services["scraper-redis"]


def test_scratch_can_be_turned_off():
    services = _compose(scratch_tmp=False)["services"]
    for service in services.values():
        assert "TMPDIR" not in service.get("environment", {})
        assert all(isinstance(volume, str) for volume in service.get("volumes", []))


@pytest.mark.parametrize("module", ["sync_un_docs", "sync_gyosei"])
def test_one_off_reindex_checks_the_mount_before_starting(module):
    # sync_*.py は deploy/ を path に入れて deploy.py を `deploy` として読むので、
    # 同じ試験の中で読むと deploy.scraping_stack が読めなくなる。別の python で取る。
    command = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", f"import {module}; print({module}.remote_reindex_command('services/miyabe-tools'))"],
        cwd=ROOT / "deploy", capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.strip()
    assert command.startswith("mountpoint -q /mnt/scratch || {")
    assert command.index("exit 1") < command.index("docker run")
    assert "-v /mnt/scratch/miyabe-tools/tmp:/scratch-tmp -e TMPDIR=/scratch-tmp " in command
