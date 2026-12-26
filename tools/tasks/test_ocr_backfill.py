from __future__ import annotations

import csv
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


class UnreadCountTest(unittest.TestCase):
    """読んでいない PDF を、記録と 1 本ずつ突き合わせて数える（八雲町・長野原町）。"""

    FIELDS = ("title", "url", "status", "output", "pdf")

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.work = Path(self.directory.name) / "01346-yakumo-cho"
        (self.work / "pdfs").mkdir(parents=True)

    def pdf(self, name: str, body: bytes | None = None) -> str:
        path = self.work / "pdfs" / name
        path.write_bytes(b"%PDF " + name.encode() if body is None else body)
        return str(path)

    def run_result(self, stamp: str, pdfs: list[str], *, fields=FIELDS) -> None:
        with (self.work / f"run_result_{stamp}.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerow({"title": "取れた会議", "status": "skipped_existing", "output": "a.txt.gz"})
            for path in pdfs:
                writer.writerow({"title": "写し", "status": "empty_pdf_text", "pdf": path})

    def state(self, empty: int) -> None:
        (self.work / "scrape_state.json").write_text(
            json.dumps({"validation": {"status_counts": {"empty_pdf_text": empty}}}), encoding="utf-8"
        )

    def ok(self, *paths: str) -> None:
        for path in paths:
            ocr_backfill.pdf_ocr.record_attempt(
                self.work, Path(path).name, ocr_backfill.pdf_ocr.file_digest(Path(path)), status="ok"
            )

    def test_meetings_read_and_saved_do_not_hide_the_unread_ones(self) -> None:
        # 読めて保存した 3 件は次の巡回で「文字の無い PDF」に入らない。引き算だと 2 − 3 で 0 件になっていた。
        self.ok(*(self.pdf(f"saved{i}.pdf") for i in range(3)))
        self.run_result("20261204_010000", [self.pdf("new.pdf"), self.pdf("failed.pdf")])
        self.state(2)
        ocr_backfill.pdf_ocr.save_attempts(self.work, {
            **ocr_backfill.pdf_ocr.load_attempts(self.work),
            "failed.pdf": {"status": "failed", "attempts": 2, "reason": "時間切れ（1800秒）",
                           "digest": ocr_backfill.pdf_ocr.file_digest(self.work / "pdfs" / "failed.pdf")},
        })
        self.assertEqual(ocr_backfill.unread_count(self.work), 2)

    def test_a_pdf_that_only_changed_its_number_was_read_already(self) -> None:
        # 一覧に会議が足されると、名前の頭の番号が後ろへずれる（基山町 265 件・士幌町 87 件）。
        self.ok(self.pdf("81_補正予算.pdf", b"%PDF same"))
        self.run_result("20261204_010000", [self.pdf("82_補正予算.pdf", b"%PDF same"), self.pdf("81_補正予算.pdf", b"%PDF new one")])
        self.state(2)
        self.assertEqual(ocr_backfill.unread_count(self.work), 1)

    def test_an_interrupted_run_is_not_the_answer(self) -> None:
        # 途中で止まった実行には 1 件しか書かれていない。その前の、最後まで走った結果を見る。
        paths = [self.pdf(f"{i}.pdf") for i in range(3)]
        self.run_result("20261204_010000", paths)
        self.run_result("20261226_010000", paths[:1])
        self.state(3)
        self.ok(paths[0])
        self.assertEqual(ocr_backfill.unread_count(self.work), 2)

    def test_without_the_places_the_retries_still_count(self) -> None:
        # PDF の置き場所を書いていなかった頃の結果しか無いとき。
        self.run_result("20261204_010000", ["x"], fields=("title", "url", "status", "output"))
        self.state(1)
        self.ok(self.pdf("a.pdf"), self.pdf("b.pdf"))
        self.assertEqual(ocr_backfill.unread_count(self.work), 0)
        ocr_backfill.pdf_ocr.record_attempt(self.work, "c.pdf", "digest", status="failed", reason="時間切れ")
        self.assertEqual(ocr_backfill.unread_count(self.work), 1)

    def test_what_the_ocr_cannot_take_is_not_waiting(self) -> None:
        # RTF と、手元に無い PDF は OCR に掛からない。数えると永久に選び続ける。
        self.run_result("20261204_010000", [self.pdf("a.pdf", b"{\\rtf1 "), str(self.work / "pdfs" / "gone.pdf")])
        self.state(2)
        self.assertEqual(ocr_backfill.unread_count(self.work), 0)

    def test_a_meeting_of_several_scans_counts_each_one(self) -> None:
        first, second = self.pdf("k-1.pdf"), self.pdf("k-2.pdf")
        self.run_result("20261204_010000", [f"{first}|{second}"])
        self.state(1)
        self.ok(first)
        self.assertEqual(ocr_backfill.unread_count(self.work), 1)

    def test_an_unchanged_pdf_is_not_read_again_to_count(self) -> None:
        self.run_result("20261204_010000", [self.pdf("a.pdf"), self.pdf("b.pdf")])
        self.state(2)
        self.assertEqual(ocr_backfill.unread_count(self.work), 2)
        self.pdf("b.pdf", b"%PDF a longer replacement")
        with mock.patch.object(ocr_backfill.pdf_ocr, "file_digest", return_value="new") as digest:
            self.assertEqual(ocr_backfill.unread_count(self.work), 2)
        self.assertEqual([call.args[0].name for call in digest.call_args_list], ["b.pdf"])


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
