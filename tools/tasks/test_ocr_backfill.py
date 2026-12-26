from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(WORKSPACE_ROOT))
sys.path.append(str(WORKSPACE_ROOT / "tools"))
sys.path.append(str(WORKSPACE_ROOT / "tools" / "gijiroku"))

from tools.tasks import ocr_backfill  # noqa: E402


class PendingCountTest(unittest.TestCase):
    """OCR 待ちの数え方。

    通常の巡回は OCR 無しで走るので、OCR で本文にできた PDF も毎回
    「文字情報が無い」と数え直される。読めた分を引かないと件数が減らず、
    同じ自治体を 2 時間おきに取り直し続ける（三宅町・士幌町で実際に起きた）。
    """

    def _work_dir(self, attempts: dict, empty: int) -> Path:
        directory = Path(self.directory.name) / "01632-shihoro-cho"
        (directory / "").mkdir(parents=True, exist_ok=True)
        (directory / "ocr_attempts.json").write_text(
            json.dumps(attempts, ensure_ascii=False), encoding="utf-8"
        )
        (directory / "scrape_state.json").write_text(
            json.dumps({"validation": {"status_counts": {"empty_pdf_text": empty}}}),
            encoding="utf-8",
        )
        return directory

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def test_successful_ocr_is_not_pending_any_more(self) -> None:
        work_dir = self._work_dir({f"{i}.pdf": {"status": "ok", "attempts": 1} for i in range(3)}, 3)
        self.assertEqual(ocr_backfill.settled_count(work_dir), 3)

    def test_exhausted_attempts_are_settled_too(self) -> None:
        attempts = {
            "a.pdf": {"status": "failed", "attempts": ocr_backfill.pdf_ocr.MAX_ATTEMPTS,
                      "reader": ocr_backfill.pdf_ocr.READER_GENERATION},
            "b.pdf": {"status": "failed", "attempts": 1},
        }
        work_dir = self._work_dir(attempts, 2)
        # 試し尽くした 1 件だけを片付いた扱いにする。もう 1 件はまだ試せる。
        self.assertEqual(ocr_backfill.settled_count(work_dir), 1)

    def test_a_broken_record_does_not_count(self) -> None:
        work_dir = self._work_dir({"a.pdf": "壊れている"}, 1)
        self.assertEqual(ocr_backfill.settled_count(work_dir), 0)


class NotTargetTest(unittest.TestCase):
    """取得対象でない自治体が先頭に居座ると、掃き取りが毎回そこで終わる（猿払村・留寿都村）。"""

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        for slug, empty in (("01511-sarufutsu-mura", 73), ("01397-rusutsu-mura", 35), ("10443-katashina-mura", 30)):
            (root / slug).mkdir()
            (root / slug / "scrape_state.json").write_text(
                json.dumps({"validation": {"status_counts": {"empty_pdf_text": empty}}}), encoding="utf-8"
            )
        patches = [
            mock.patch.object(ocr_backfill, "WORK_ROOT", root),
            mock.patch.object(ocr_backfill, "scrapeable_slugs", return_value={"10443-katashina-mura"}),
            mock.patch.object(ocr_backfill.pdf_ocr, "tool_directory", return_value=root),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_only_scrapeable_municipalities_are_pending(self) -> None:
        self.assertEqual(ocr_backfill.pending_targets(), [("10443-katashina-mura", 30)])

    def test_a_target_that_fails_to_load_does_not_use_up_the_limit(self) -> None:
        # 台帳が掃き取りの途中で変わった形。読めない自治体は飛ばして次を走らせる。
        def run_one(slug: str) -> dict:
            if slug == "01511-sarufutsu-mura":
                raise ValueError(f"Municipality slug not found: {slug}")
            return {"slug": slug, "returncode": 0}

        with mock.patch.object(ocr_backfill, "scrapeable_slugs", return_value={"01511-sarufutsu-mura", "10443-katashina-mura"}), \
                mock.patch.object(ocr_backfill, "run_one", side_effect=run_one) as runner:
            result = ocr_backfill.run(limit=1)
        self.assertEqual([call.args[0] for call in runner.call_args_list], ["01511-sarufutsu-mura", "10443-katashina-mura"])
        self.assertEqual(result["targets"][-1]["returncode"], 0)

    def test_a_failed_run_still_uses_up_the_limit(self) -> None:
        # 走ってから落ちた（時間切れなど）分は数える。続けると 1 回の掃き取りが何時間も延びる。
        with mock.patch.object(ocr_backfill, "scrapeable_slugs", return_value={"01511-sarufutsu-mura", "10443-katashina-mura"}), \
                mock.patch.object(ocr_backfill, "run_one", side_effect=RuntimeError("timeout")) as runner:
            ocr_backfill.run(limit=1)
        self.assertEqual(runner.call_count, 1)

    def test_the_second_source_is_counted_and_read_on_its_own(self) -> None:
        # 2 つ目の置き場は状態を別に持つ。1 つ目が片付いていても、2 つ目の画像だけの PDF は待っている。
        second = ocr_backfill.WORK_ROOT / "10443-katashina-mura" / "second_source"
        second.mkdir()
        (second / "scrape_state.json").write_text(
            json.dumps({"validation": {"status_counts": {"empty_pdf_text": 63}}}), encoding="utf-8"
        )
        self.assertEqual(
            ocr_backfill.pending_targets(),
            [("10443-katashina-mura/second_source", 63), ("10443-katashina-mura", 30)],
        )
        with mock.patch.object(ocr_backfill, "run_second_source", return_value={"returncode": 0}) as runner:
            ocr_backfill.run(limit=1)
        self.assertEqual(runner.call_args.args[0], "10443-katashina-mura")

    def test_only_one_sweep_runs_at_a_time(self) -> None:
        # 前の回が続いている間に次の回が始まると、同じ自治体を先頭から選んで二重に読む（美深町）。
        def run_one(slug: str) -> dict:
            self.assertEqual(ocr_backfill.run(limit=1)["reason"], "前の掃き取りが続いている")
            return {"slug": slug, "returncode": 0}

        with mock.patch.object(ocr_backfill, "run_one", side_effect=run_one) as runner:
            self.assertEqual(ocr_backfill.run(limit=1)["checked"], 1)
            self.assertEqual(runner.call_count, 1)
            # 終われば、次の回は走る。
            self.assertEqual(ocr_backfill.run(limit=1)["checked"], 1)


# 子を 1 つ立てて、その番号を書いてから止まり続ける取得器。
FAKE_SCRAPER = """
import pathlib, subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
pathlib.Path(sys.argv[1]).write_text(str(child.pid))
print("[INFO] OCR で本文にしました", flush=True)
time.sleep(float(sys.argv[2]))
child.kill()
"""


class RunOneTest(unittest.TestCase):
    def run_one(self, directory: str, seconds: float, timeout: float) -> dict:
        script = Path(directory) / "scraper.py"
        script.write_text(FAKE_SCRAPER, encoding="utf-8")
        self.pid_file = Path(directory) / "pid"
        command = [sys.executable, str(script), str(self.pid_file), str(seconds)]
        with mock.patch.object(ocr_backfill.gijiroku_targets, "load_gijiroku_target", return_value={}), \
                mock.patch.object(ocr_backfill, "child_command", return_value=command):
            return ocr_backfill.run_one("01469-bifuka-cho", timeout_seconds=timeout)

    def test_the_result_carries_the_ocr_lines(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_one(directory, 0, 60)
        self.assertEqual((result["returncode"], result["ocr_lines"]), (0, 1))

    @unittest.skipIf(os.name == "nt", "プロセスのまとめ停止は Linux（容器）でだけ使う")
    def test_a_timeout_also_stops_the_ocr_it_started(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(subprocess.TimeoutExpired):
                self.run_one(directory, 60, 5)
            pid = int(self.pid_file.read_text())
        for _ in range(50):
            try:
                os.kill(pid, 0)
                state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
            except (ProcessLookupError, FileNotFoundError):
                return
            if state == "Z":  # 止まっていて、親が片付けるのを待つだけ。
                return
            time.sleep(0.1)
        self.fail("取得器が動かしていた OCR が残っている")


if __name__ == "__main__":
    unittest.main()
