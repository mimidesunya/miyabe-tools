#!/usr/bin/env python3
"""OCR の有効化と、再試行の止め方を確かめる。

紙をスキャンしただけの PDF は本文を取り出せず、除外されたまま毎周回同じ
結果になる。OCR は 1 件に数十秒かかるので、通常の巡回では動かさない。
取れない PDF を毎周回 OCR し直すと、それだけで CPU を使い切る。
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

sys.path.append(str(Path(__file__).resolve().parent))

import pdf_ocr


class EnabledTest(unittest.TestCase):
    def test_off_by_default(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(pdf_ocr.is_enabled())

    def test_turned_on_by_the_environment(self) -> None:
        for value in ("1", "true", "yes", "ON"):
            with mock.patch.dict(os.environ, {"MIYABE_MINUTES_OCR": value}):
                self.assertTrue(pdf_ocr.is_enabled(), value)
        for value in ("0", "false", "", "no"):
            with mock.patch.dict(os.environ, {"MIYABE_MINUTES_OCR": value}):
                self.assertFalse(pdf_ocr.is_enabled(), value)


class ToolLookupTest(unittest.TestCase):
    def test_missing_tool_reports_a_reason(self) -> None:
        with mock.patch.object(pdf_ocr, "tool_directory", return_value=None):
            body, reason = pdf_ocr.ocr_pdf_text(Path("dummy.pdf"))
        self.assertEqual(body, "")
        self.assertIn("NDLOCR-Lite", reason)

    def test_missing_pdf_reports_a_reason(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(pdf_ocr, "tool_directory", return_value=Path(directory)):
                body, reason = pdf_ocr.ocr_pdf_text(Path(directory) / "none.pdf")
        self.assertEqual(body, "")
        self.assertIn("保存されていない", reason)


# NDLOCR-Lite の代わりに、決まった .txt を出すだけの ocr.py を置いて呼ぶ。
FAKE_OCR = '''
import argparse, pathlib
parser = argparse.ArgumentParser()
parser.add_argument("--sourcepdf")
parser.add_argument("--output")
parser.add_argument("--device")
args = parser.parse_args()
out = pathlib.Path(args.output)
for name, text in %r:
    (out / name).write_text(text, encoding="utf-8")
'''


class OutputFilesTest(unittest.TestCase):
    def run_fake(self, files: list[tuple[str, str]], **options) -> tuple[str, str]:
        with tempfile.TemporaryDirectory() as directory:
            tool = Path(directory) / "ndlocr-lite"
            (tool / "src").mkdir(parents=True)
            (tool / "src" / "ocr.py").write_text(FAKE_OCR % (files,), encoding="utf-8")
            pdf = Path(directory) / "会議録.pdf"
            pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
            with mock.patch.object(pdf_ocr, "tool_directory", return_value=tool), \
                    mock.patch.object(pdf_ocr, "python_executable", return_value=sys.executable), \
                    mock.patch.object(pdf_ocr, "pdf_page_count", return_value=3):
                return pdf_ocr.ocr_pdf_text(pdf, **options)

    def test_pages_written_one_file_each_are_joined_in_order(self) -> None:
        # 1.3.0 から（2.0.0 も）の形。頁ごとの .txt を、名前の順（=頁の順）でつなぐ。
        body, reason = self.run_fake([
            ("input_00002.txt", "二頁目\n"),
            ("input_00010.txt", "十頁目\n"),
            ("input_00001.txt", "一頁目\n"),
        ])
        self.assertEqual(reason, "")
        self.assertEqual(body, "一頁目\n二頁目\n十頁目")

    def test_a_single_file_is_read_as_before(self) -> None:
        # 1.2 までの形（PDF 全体で input.txt の 1 つ）
        body, reason = self.run_fake([("input.txt", "全部の頁\n続き\n")])
        self.assertEqual(reason, "")
        self.assertEqual(body, "全部の頁\n続き")

    def test_pages_can_be_kept_apart(self) -> None:
        # 検索で「何頁か」を出す文書は、改頁文字でつなぐ。文字の無い頁も、出力の抜けた頁も 1 頁と数える。
        body, reason = self.run_fake([("input_00001.txt", "\n"), ("input_00003.txt", "三頁目\n")], keep_pages=True)
        self.assertEqual((body, reason), ("\f\f三頁目", ""))
        body, reason = self.run_fake([("input_00001.txt", "\n"), ("input_00002.txt", "")], keep_pages=True)
        self.assertEqual((body, reason), ("", "OCR の結果が空だった"))

    def test_no_text_file_is_reported(self) -> None:
        body, reason = self.run_fake([("input.json", "{}")])
        self.assertEqual(body, "")
        self.assertIn("テキストを出さなかった", reason)


# 渡された --device を記録し、GPU_FAILS が立っていれば cuda のときだけ落ちる ocr.py。
FAKE_DEVICE_OCR = '''
import argparse, os, pathlib, sys
parser = argparse.ArgumentParser()
parser.add_argument("--sourcepdf")
parser.add_argument("--output")
parser.add_argument("--device")
args = parser.parse_args()
with open(os.environ["DEVICE_LOG"], "a", encoding="utf-8") as log:
    log.write(args.device + "\\n")
out = pathlib.Path(args.output)
(out / "input_00001.txt").write_text(args.device + " で読んだ\\n", encoding="utf-8")
if args.device == "cuda" and os.environ.get("GPU_FAILS"):
    print("CUDA failure 2: out of memory", file=sys.stderr)
    sys.exit(1)
'''


class DeviceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        root = Path(self.directory.name)
        self.tool = root / "ndlocr-lite"
        (self.tool / "src").mkdir(parents=True)
        (self.tool / "src" / "ocr.py").write_text(FAKE_DEVICE_OCR, encoding="utf-8")
        self.pdf = root / "会議録.pdf"
        self.pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
        self.log = root / "devices.log"
        self.locks = root / "locks"

    def tearDown(self) -> None:
        self.directory.cleanup()

    def run_ocr(self, environment: dict[str, str]) -> tuple[str, str, list[str]]:
        base = {"DEVICE_LOG": str(self.log), "MIYABE_NDLOCR_LOCK_DIR": str(self.locks)}
        with mock.patch.dict(os.environ, {**base, **environment}, clear=True), \
                mock.patch.object(pdf_ocr, "tool_directory", return_value=self.tool), \
                mock.patch.object(pdf_ocr, "python_executable", return_value=sys.executable), \
                mock.patch.object(pdf_ocr, "pdf_page_count", return_value=1):
            body, reason = pdf_ocr.ocr_pdf_text(self.pdf)
        devices = self.log.read_text(encoding="utf-8").split() if self.log.exists() else []
        return body, reason, devices

    def test_cpu_by_default(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(pdf_ocr.ocr_device(), "cpu")
        for value in ("cuda", "GPU"):
            with mock.patch.dict(os.environ, {"MIYABE_NDLOCR_DEVICE": value}):
                self.assertEqual(pdf_ocr.ocr_device(), "cuda", value)
        body, reason, devices = self.run_ocr({})
        self.assertEqual((body, reason, devices), ("cpu で読んだ", "", ["cpu"]))

    def test_slot_count_comes_from_the_environment(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(pdf_ocr.gpu_slots(), pdf_ocr.DEFAULT_GPU_SLOTS)
        with mock.patch.dict(os.environ, {"MIYABE_NDLOCR_GPU_SLOTS": "1"}):
            self.assertEqual(pdf_ocr.gpu_slots(), 1)
        with mock.patch.dict(os.environ, {"MIYABE_NDLOCR_GPU_SLOTS": "多い"}):
            self.assertEqual(pdf_ocr.gpu_slots(), pdf_ocr.DEFAULT_GPU_SLOTS)

    @unittest.skipIf(os.name == "nt", "flock は Linux（容器）でだけ使う")
    def test_gpu_is_used_when_a_slot_is_free(self) -> None:
        body, reason, devices = self.run_ocr({"MIYABE_NDLOCR_DEVICE": "cuda"})
        self.assertEqual((body, reason, devices), ("cuda で読んだ", "", ["cuda"]))

    @unittest.skipIf(os.name == "nt", "flock は Linux（容器）でだけ使う")
    def test_a_gpu_failure_is_read_again_on_the_cpu(self) -> None:
        # メモリ不足などで GPU の回が落ちても、試した回数を無駄にせず CPU で読み直す。
        body, reason, devices = self.run_ocr({"MIYABE_NDLOCR_DEVICE": "cuda", "GPU_FAILS": "1"})
        self.assertEqual((body, reason, devices), ("cpu で読んだ", "", ["cuda", "cpu"]))

    @unittest.skipIf(os.name == "nt", "flock は Linux（容器）でだけ使う")
    def test_cpu_is_used_while_every_slot_is_taken(self) -> None:
        with mock.patch.dict(os.environ, {"MIYABE_NDLOCR_LOCK_DIR": str(self.locks)}):
            with pdf_ocr.gpu_slot() as first, pdf_ocr.gpu_slot() as second:
                self.assertEqual({first, second}, {0, 1})
                body, reason, devices = self.run_ocr({"MIYABE_NDLOCR_DEVICE": "cuda"})
            # 持ち主が終われば、空きは戻る。
            with pdf_ocr.gpu_slot() as again:
                self.assertEqual(again, 0)
        self.assertEqual((body, reason, devices), ("cpu で読んだ", "", ["cpu"]))

    @unittest.skipIf(os.name == "nt", "flock は Linux（容器）でだけ使う")
    def test_a_long_document_waits_for_a_slot(self) -> None:
        # 枠を持っているほかの OCR が終われば、CPU へ回さずその枠で読む。
        with mock.patch.dict(os.environ, {"MIYABE_NDLOCR_LOCK_DIR": str(self.locks), "MIYABE_NDLOCR_GPU_SLOTS": "1"}):
            holder = pdf_ocr.gpu_slot()
            self.assertEqual(holder.__enter__(), 0)
            timer = threading.Timer(0.5, holder.__exit__, (None, None, None))
            timer.start()
            self.addCleanup(timer.join)
            with pdf_ocr.gpu_slot(30) as slot:
                self.assertEqual(slot, 0)

    @unittest.skipIf(os.name == "nt", "flock は Linux（容器）でだけ使う")
    def test_the_wait_ends(self) -> None:
        with mock.patch.dict(os.environ, {"MIYABE_NDLOCR_LOCK_DIR": str(self.locks), "MIYABE_NDLOCR_GPU_SLOTS": "1"}):
            with pdf_ocr.gpu_slot(), pdf_ocr.gpu_slot(0.3) as slot:
                self.assertIsNone(slot)
        # 枠が 0 なら、待っても空かないので待たない。
        with mock.patch.dict(os.environ, {"MIYABE_NDLOCR_LOCK_DIR": str(self.locks), "MIYABE_NDLOCR_GPU_SLOTS": "0"}), \
                mock.patch.object(pdf_ocr.time, "sleep", side_effect=AssertionError("待った")):
            with pdf_ocr.gpu_slot(30) as slot:
                self.assertIsNone(slot)


class TimeoutTest(unittest.TestCase):
    """頁の多い会議録は、一律 30 分では CPU で読み終わらない（美深町ほか 19 自治体・57 本）。"""

    def test_the_time_grows_with_the_pages(self) -> None:
        self.assertEqual(pdf_ocr.timeout_for(3), pdf_ocr.DEFAULT_TIMEOUT_SECONDS)
        self.assertEqual(pdf_ocr.timeout_for(174), 174 * pdf_ocr.SECONDS_PER_PAGE)
        # CPU で読み終わる時間より長い。
        self.assertGreater(pdf_ocr.timeout_for(174), 174 * pdf_ocr.CPU_SECONDS_PER_PAGE)

    def test_the_gpu_wait_grows_with_the_pages_up_to_a_limit(self) -> None:
        self.assertEqual(pdf_ocr.gpu_wait_for(0), 0)
        self.assertEqual(pdf_ocr.gpu_wait_for(10), 10 * pdf_ocr.CPU_SECONDS_PER_PAGE)
        self.assertEqual(pdf_ocr.gpu_wait_for(1000), pdf_ocr.MAX_GPU_WAIT_SECONDS)

    def allowed(self, **options) -> int:
        seen: list[int] = []

        def fake_run(tool, staged, output, *, device, timeout_seconds, pages):
            seen.append(timeout_seconds)
            (output / "input_00001.txt").write_text("本文", encoding="utf-8")
            return "ok", ""

        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / "a.pdf"
            pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
            with mock.patch.object(pdf_ocr, "tool_directory", return_value=Path(directory)), \
                    mock.patch.object(pdf_ocr, "pdf_page_count", return_value=174), \
                    mock.patch.object(pdf_ocr, "run_ndlocr", side_effect=fake_run):
                pdf_ocr.ocr_pdf_text(pdf, **options)
        return seen[0]

    def test_a_long_document_gets_the_longer_time(self) -> None:
        self.assertEqual(self.allowed(), pdf_ocr.timeout_for(174))
        # 呼ぶ側が決めたときは、それに従う。
        self.assertEqual(self.allowed(timeout_seconds=99), 99)


# 1 頁目だけ出して、そのあと動かなくなる ocr.py。
FAKE_STALLED_OCR = """
import argparse, pathlib, time
parser = argparse.ArgumentParser()
parser.add_argument("--sourcepdf")
parser.add_argument("--output")
parser.add_argument("--device")
args = parser.parse_args()
(pathlib.Path(args.output) / "input_00001.txt").write_text("1 頁目", encoding="utf-8")
time.sleep(60)
"""


class StallTest(unittest.TestCase):
    def test_a_stalled_run_is_stopped_early(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "src").mkdir()
            (root / "src" / "ocr.py").write_text(FAKE_STALLED_OCR, encoding="utf-8")
            output = root / "out"
            output.mkdir()
            with mock.patch.object(pdf_ocr, "python_executable", return_value=sys.executable), \
                    mock.patch.object(pdf_ocr, "STALL_SECONDS", 1.5), \
                    mock.patch.object(pdf_ocr, "POLL_SECONDS", 0.1):
                status, reason = pdf_ocr.run_ndlocr(
                    root, root / "input.pdf", output, device="cpu", timeout_seconds=60
                )
        self.assertEqual(status, "stalled")
        self.assertIn("固まった", reason)

    def test_the_finishing_step_is_not_taken_for_a_stall(self) -> None:
        # 2 頁のうち 1 頁しか出ていなければ固まり、1 頁で全部なら仕上げの途中と見る。
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(pdf_ocr, "STALL_SECONDS", 0.2):
            (Path(directory) / "input_00001.txt").write_text("1 頁目", encoding="utf-8")
            process = mock.Mock()
            process.wait.side_effect = self.expire
            self.assertEqual(pdf_ocr.wait_with_watch(process, Path(directory), 0.6, pages=2), "stalled")
            self.assertEqual(pdf_ocr.wait_with_watch(process, Path(directory), 0.6, pages=1), "timeout")

    @staticmethod
    def expire(timeout: float) -> None:
        time.sleep(0.05)
        raise pdf_ocr.subprocess.TimeoutExpired("ocr", timeout)

    def read_with(self, results: list[str]) -> tuple[str, str, list[str]]:
        """GPU の枠が取れたことにして、決まった結果を順に返す。使った装置の順も返す。"""
        devices: list[str] = []

        def fake_run(tool, staged, output, *, device, timeout_seconds, pages):
            devices.append(device)
            self.assertEqual(list(output.iterdir()), [], "前の回の途中の出力が残っている")
            status = results[len(devices) - 1]
            (output / "input_00001.txt").write_text(f"{device} {status}", encoding="utf-8")
            return status, "" if status == "ok" else status

        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / "a.pdf"
            pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
            with mock.patch.object(pdf_ocr, "tool_directory", return_value=Path(directory)), \
                    mock.patch.object(pdf_ocr, "pdf_page_count", return_value=1), \
                    mock.patch.object(pdf_ocr, "ocr_device", return_value="cuda"), \
                    mock.patch.object(pdf_ocr, "gpu_slot", return_value=nullcontext(0)), \
                    mock.patch.object(pdf_ocr, "run_ndlocr", side_effect=fake_run):
                body, reason = pdf_ocr.ocr_pdf_text(pdf)
        return body, reason, devices

    def test_a_stalled_gpu_run_is_read_once_more_on_the_gpu(self) -> None:
        self.assertEqual(self.read_with(["stalled", "ok"]), ("cuda ok", "", ["cuda", "cuda"]))

    def test_two_stalls_fall_back_to_the_cpu(self) -> None:
        self.assertEqual(self.read_with(["stalled", "stalled", "ok"]), ("cpu ok", "", ["cuda", "cuda", "cpu"]))

    def test_a_timeout_is_not_read_again(self) -> None:
        self.assertEqual(self.read_with(["timeout"]), ("", "timeout", ["cuda"]))


class ComposeGpuTest(unittest.TestCase):
    def build(self, ocr_gpu: bool) -> dict:
        import yaml

        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from deploy.scraping_stack import build_scraping_compose

        text = build_scraping_compose(
            image_name="img", shared_data_dir="/mnt/big/miyabe-tools", uid="1000", gid="1000",
            gijiroku_loop_seconds=21600, reiki_loop_seconds=21600, fail_sleep_seconds=60,
            ocr_gpu=ocr_gpu,
        )
        return yaml.safe_load(text)["services"]

    def setUp(self) -> None:
        try:
            import yaml  # noqa: F401
        except ModuleNotFoundError:
            self.skipTest("PyYAML が無い環境では確かめない")

    def test_gpu_goes_only_to_the_index_worker_that_runs_the_ocr_sweep(self) -> None:
        services = self.build(True)
        index = services["scraper-gijiroku-index"]
        self.assertEqual(index["environment"]["MIYABE_NDLOCR_DEVICE"], "cuda")
        self.assertEqual(index["deploy"]["replicas"], 5)
        devices = index["deploy"]["resources"]["reservations"]["devices"]
        self.assertEqual(devices, [{"driver": "nvidia", "count": "all", "capabilities": ["gpu"]}])
        for name, service in services.items():
            if name == "scraper-gijiroku-index":
                continue
            self.assertNotIn("MIYABE_NDLOCR_DEVICE", service.get("environment", {}), name)
            self.assertNotIn("resources", service.get("deploy", {}), name)

    def test_no_gpu_without_the_nvidia_runtime(self) -> None:
        index = self.build(False)["scraper-gijiroku-index"]
        self.assertNotIn("MIYABE_NDLOCR_DEVICE", index["environment"])
        self.assertEqual(index["deploy"], {"replicas": 5})


class AttemptsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.work = Path(self.directory.name)

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_first_time_is_always_tried(self) -> None:
        self.assertTrue(pdf_ocr.should_try(self.work, "a.pdf", "digest1"))

    def test_success_is_never_retried(self) -> None:
        pdf_ocr.record_attempt(self.work, "a.pdf", "digest1", status="ok")
        self.assertFalse(pdf_ocr.should_try(self.work, "a.pdf", "digest1"))
        # 読めたあとで取得元が差し替えたら、新しい中身を読む。
        self.assertTrue(pdf_ocr.should_try(self.work, "a.pdf", "digest2"))

    def test_a_renamed_pdf_is_known_by_its_content(self) -> None:
        pdf_ocr.record_attempt(self.work, "24_会議録.pdf", "digest1", status="ok")
        self.assertFalse(pdf_ocr.should_try(self.work, "25_会議録.pdf", "digest1", renamed=True))
        self.assertTrue(pdf_ocr.should_try(self.work, "24_会議録.pdf", "digest2", renamed=True))
        # 文書ごとに本文が要る取得器（予算書など）は、同じ PDF が 2 か所にあっても両方読む。
        self.assertTrue(pdf_ocr.should_try(self.work, "25_会議録.pdf", "digest1"))
        # 失敗の途中のものは、名前が変わってもまだ試す。
        pdf_ocr.record_attempt(self.work, "a.pdf", "digest3", status="failed")
        self.assertTrue(pdf_ocr.should_try(self.work, "b.pdf", "digest3", renamed=True))

    def test_failures_stop_at_the_limit(self) -> None:
        for _ in range(pdf_ocr.MAX_ATTEMPTS):
            self.assertTrue(pdf_ocr.should_try(self.work, "a.pdf", "digest1"))
            pdf_ocr.record_attempt(self.work, "a.pdf", "digest1", status="failed", reason="読めない")
        self.assertFalse(pdf_ocr.should_try(self.work, "a.pdf", "digest1"))

    def test_a_better_reader_tries_the_failures_again(self) -> None:
        # 本番の 47 件。版の記録が無い「時間切れ」は、前の読み方で試し尽くしただけ。
        pdf_ocr.save_attempts(self.work, {
            "a.pdf": {"status": "failed", "attempts": 2, "digest": "digest1", "reason": "時間切れ（1800秒）"},
            "b.pdf": {"status": "ok", "attempts": 1, "digest": "digest1"},
        })
        self.assertTrue(pdf_ocr.should_try(self.work, "a.pdf", "digest1"))
        self.assertFalse(pdf_ocr.should_try(self.work, "b.pdf", "digest1"))
        pdf_ocr.record_attempt(self.work, "a.pdf", "digest1", status="failed")
        self.assertEqual(pdf_ocr.load_attempts(self.work)["a.pdf"]["attempts"], 1)
        pdf_ocr.record_attempt(self.work, "a.pdf", "digest1", status="failed")
        self.assertFalse(pdf_ocr.should_try(self.work, "a.pdf", "digest1"))

    def test_a_replaced_pdf_is_tried_again(self) -> None:
        # 取得元が差し替えたら、前回の結果は当てにならない。
        for _ in range(pdf_ocr.MAX_ATTEMPTS):
            pdf_ocr.record_attempt(self.work, "a.pdf", "digest1", status="failed")
        self.assertFalse(pdf_ocr.should_try(self.work, "a.pdf", "digest1"))
        self.assertTrue(pdf_ocr.should_try(self.work, "a.pdf", "digest2"))

    def test_broken_attempt_file_is_ignored(self) -> None:
        pdf_ocr.attempts_path(self.work).write_text("{ broken", encoding="utf-8")
        self.assertTrue(pdf_ocr.should_try(self.work, "a.pdf", "digest1"))

    def test_digest_of_a_missing_file_is_empty(self) -> None:
        self.assertEqual(pdf_ocr.file_digest(self.work / "none.pdf"), "")


if __name__ == "__main__":
    unittest.main()
