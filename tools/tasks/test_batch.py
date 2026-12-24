from __future__ import annotations

import argparse
import json
import sys
import unittest
from datetime import timedelta
from pathlib import Path
import time
import tempfile
from types import SimpleNamespace
from unittest import mock

from tools.tasks import batch


class FakePriority:
    def __init__(self, info_by_slug: dict[str, dict[str, object]]) -> None:
        self.info_by_slug = info_by_slug

    def target_priority_info(self, target: dict) -> dict[str, object]:
        return self.info_by_slug[str(target["slug"])]

    def sort_targets_by_priority(self, targets: list[dict]) -> list[dict]:
        return sorted(targets, key=lambda target: str(target["slug"]))


class SelectRunnableTargetsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.targets = [
            {"slug": "failed"},
            {"slug": "recent"},
            {"slug": "runnable"},
        ]
        self.spec = SimpleNamespace(
            priority=FakePriority(
                {
                    "failed": {"priority_score": 0, "priority_label": "previous_failed"},
                    "recent": {"priority_score": 0, "priority_label": "recent_complete"},
                    "runnable": {"priority_score": 1, "priority_label": "unknown_total"},
                }
            )
        )

    def test_previous_failures_are_excluded_by_default(self) -> None:
        selected = batch.select_runnable_targets(self.spec, self.targets)
        self.assertEqual(["runnable"], [target["slug"] for target in selected])

    def test_retry_failed_includes_only_previous_failures_among_zero_scores(self) -> None:
        selected = batch.select_runnable_targets(self.spec, self.targets, retry_failed=True)
        self.assertEqual(["failed", "runnable"], [target["slug"] for target in selected])


class IgnoreWaitTest(unittest.TestCase):
    # 本文が空の自治体の取り直しは件数が揃っているので「最近取り切った」で 0 点。
    # 強制でも選定で外れていて、本番では毎回 1 秒で「対象自治体がありません」だった。
    def test_ignore_wait_takes_targets_that_recently_completed(self) -> None:
        spec = SimpleNamespace(
            priority=FakePriority({"hollow": {"priority_score": 0, "priority_label": "recent_complete"}})
        )
        self.assertEqual([], batch.select_runnable_targets(spec, [{"slug": "hollow"}]))
        selected = batch.select_runnable_targets(spec, [{"slug": "hollow"}], ignore_wait=True)
        self.assertEqual(["hollow"], [target["slug"] for target in selected])

    def _args(self, *argv: str):
        import argparse

        parser = argparse.ArgumentParser()
        batch.add_common_arguments(parser)
        return parser.parse_args(list(argv))

    def test_ignore_wait_needs_a_filter(self) -> None:
        # 絞らずに使うと、全自治体を待ちに関わらず取り直してしまう。
        self.assertIn("--filter", batch.validate_common_args(self._args("--ignore-wait")))
        self.assertEqual(
            "", batch.validate_common_args(self._args("--ignore-wait", "--filter", "28585-mikata-kami-cho"))
        )

    def test_both_batch_runners_still_build_their_parsers(self) -> None:
        # 例規の一括取得には別の意味の --force がある。共通の引数と名前がぶつかると
        # argparse が起動のたびに落ちる。
        from tools.gijiroku import scrape_all_minutes
        from tools.reiki import scrape_all_reiki

        for module in (scrape_all_minutes, scrape_all_reiki):
            args = module.build_parser().parse_args(["--ignore-wait", "--filter", "x"])
            self.assertTrue(args.ignore_wait, module.__name__)


class StalledWorkersTest(unittest.TestCase):
    def _worker(self, tmpdir, text: str) -> dict:
        path = Path(tmpdir) / "out.log"
        path.write_text(text, encoding="utf-8")
        return {
            "target": {"slug": "x"},
            "stdout_path": str(path),
            "stderr_path": "",
            "output_size": 0,
            "output_seen_at": time.monotonic() - 10_000,
        }

    def test_worker_that_keeps_writing_is_not_stalled(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            worker = self._worker(tmpdir, "進んでいる")
            # 前回の記録と大きさが違う=進んでいるので、打ち切らない。
            self.assertEqual(batch.stalled_workers([worker], 1800), [])

    def test_silent_worker_is_stalled(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            worker = self._worker(tmpdir, "止まっている")
            worker["output_size"] = batch.worker_output_size(worker)
            self.assertEqual(batch.stalled_workers([worker], 1800), [worker])

    def test_zero_disables_the_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            worker = self._worker(tmpdir, "止まっている")
            worker["output_size"] = batch.worker_output_size(worker)
            self.assertEqual(batch.stalled_workers([worker], 0), [])

    def test_stalled_worker_is_recorded_as_a_failure_not_a_stop(self) -> None:
        from tools.tasks import priority

        stalled = {"stalled": True}
        returncode = batch.scrape_worker_returncode(stalled, -15)
        # 打ち切りを「止められた実行」と記録すると、待たずにすぐ再起動される。
        self.assertNotIn(returncode, priority.STOP_RETURN_CODES)
        from tools.tasks import backfill

        self.assertTrue(backfill.failed_item_should_persist({"status": "failed", "returncode": returncode}))

    def test_stopped_worker_keeps_its_returncode(self) -> None:
        from tools.tasks import priority

        self.assertIn(batch.scrape_worker_returncode({}, -15), priority.STOP_RETURN_CODES)


class RetryFailedCoversAutoRetryTest(unittest.TestCase):
    def test_failed_retry_is_picked_up_by_retry_failed(self) -> None:
        # 失敗から時間が経って自動再試行の対象になったものも、手動で拾えないと
        # 復旧経路が使えなくなる。
        spec = SimpleNamespace(
            priority=FakePriority(
                {
                    "auto": {"priority_score": 0, "priority_label": "failed_retry"},
                    "recent": {"priority_score": 0, "priority_label": "recent_complete"},
                }
            )
        )
        targets = [{"slug": "auto"}, {"slug": "recent"}]
        selected = batch.select_runnable_targets(spec, targets, retry_failed=True)
        self.assertEqual(["auto"], [t["slug"] for t in selected])

    def test_failed_retry_is_not_picked_up_without_the_flag(self) -> None:
        spec = SimpleNamespace(
            priority=FakePriority({"auto": {"priority_score": 0, "priority_label": "failed_retry"}})
        )
        self.assertEqual(batch.select_runnable_targets(spec, [{"slug": "auto"}]), [])


class PreservePreviousFailedItemsTest(unittest.TestCase):
    def _preserve(self, excluded_slugs=()) -> dict:
        from unittest import mock

        previous = {
            "20417-ooshika-mura": {"slug": "20417-ooshika-mura", "status": "failed", "returncode": -1},
            "01234-test-shi": {"slug": "01234-test-shi", "status": "failed", "returncode": 1},
        }
        state = {"items": {"99999-running-shi": {"slug": "99999-running-shi", "status": "pending"}}}
        with mock.patch.object(batch.task_backfill, "previous_failed_items", return_value=previous):
            batch.preserve_previous_failed_items(state, "gijiroku", excluded_slugs)
        return state["items"]

    def test_failures_outside_this_run_are_kept(self) -> None:
        self.assertEqual(
            sorted(self._preserve()),
            ["01234-test-shi", "20417-ooshika-mura", "99999-running-shi"],
        )

    def test_failures_of_excluded_municipalities_are_dropped(self) -> None:
        # 取得対象外にした自治体は二度と走らないので、古い失敗が永久に「直近失敗」と出る。
        items = self._preserve({"20417-ooshika-mura"})
        self.assertNotIn("20417-ooshika-mura", items)
        self.assertIn("01234-test-shi", items)


class CycleTimeLimitTest(unittest.TestCase):
    """長い巡回は時間で区切り、残りを次の回へ回す。"""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        script = self.root / "tools" / "reiki" / "scrapers" / "fake.py"
        script.parent.mkdir(parents=True)
        script.write_text("import time\ntime.sleep(1.2)\nprint('done')\n", encoding="utf-8")
        batch.batch_status.configure_status_root(self.root / "status")
        self.addCleanup(batch.batch_status.configure_status_root, None)
        for patcher in (
            mock.patch.object(batch.batch_status, "management_db", None),
            mock.patch.object(batch.batch_status, "invalidate_runtime_caches"),
            mock.patch.object(batch.task_backfill, "previous_failed_items", return_value={}),
            mock.patch.object(batch, "install_stop_signal_handlers", return_value=SimpleNamespace(
                should_stop=lambda: False, returncode=lambda: 143)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        batch.scraping_priority._TASK_STATUS_CACHE.clear()
        self.addCleanup(batch.scraping_priority._TASK_STATUS_CACHE.clear)
        self.targets = [
            {"slug": slug, "code": slug[:5], "name": slug, "system_type": "g-reiki", "source_url": "https://same.example/"}
            for slug in ("01001-a", "01002-b", "01003-c")
        ]

    def run_batch(self, *arguments: str) -> dict:
        parser = argparse.ArgumentParser()
        batch.add_common_arguments(parser)
        args = parser.parse_args(["--parallel", "2", "--per-host-start-interval", "0", "--no-build-index", *arguments])
        spec = batch.BatchSpec(
            task_name="reiki", progress_unit="ordinance", index_doc_type="reiki",
            batch_dir=self.root / "batch", project_root=self.root,
            priority=SimpleNamespace(
                target_priority_info=lambda _target: {"priority_score": 1, "priority_label": "stale_complete"},
                sort_targets_by_priority=lambda targets: targets,
                priority_queue_key=lambda target: target["slug"],
            ),
            build_child_command=lambda _args, _target: [sys.executable, "tools/reiki/scrapers/fake.py"],
            scrape_state_path=lambda target: self.root / f"{target['slug']}.json",
            actual_scrape_progress=lambda _target: (1, 1),
            scrape_completion_error=lambda _target, _progress: "",
            target_freshness=lambda _target: {"freshness_date": "", "freshness_basis": ""},
        )
        self.assertEqual(batch.run_batch(spec, args, [dict(target) for target in self.targets]), 0)
        return batch.batch_status.read_state("reiki")["items"]

    def test_the_rest_is_deferred_and_the_running_one_finishes(self) -> None:
        items = self.run_batch("--max-cycle-seconds", "1")
        self.assertEqual([items[t["slug"]]["status"] for t in self.targets], ["ok", "pending", "pending"])
        self.assertEqual(items["01002-b"]["message"], batch.CYCLE_DEFERRED_MESSAGE)
        self.assertTrue(items["01002-b"][batch.scraping_priority.CYCLE_DEFERRED_KEY])
        self.assertNotIn(batch.scraping_priority.CYCLE_DEFERRED_KEY, items["01001-a"])
        # どの版の取得器で走らせたかも残る。
        self.assertEqual(items["01001-a"]["scraper_script"], "tools/reiki/scrapers/fake.py")

    def test_long_unconfirmed_municipalities_are_written_down(self) -> None:
        now = batch.freshness_metadata.now_tokyo()
        checked = {"01001-a": 3, "01002-b": 78}
        items = {
            slug: {"last_checked_at": (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")}
            for slug, days in checked.items()
        }
        with mock.patch.object(batch.scraping_priority, "task_item",
                               side_effect=lambda name, slug: items.get(slug, {}) if name == "reiki_snapshot" else {}):
            batch.write_unconfirmed(SimpleNamespace(task_name="reiki"), self.targets)
        written = json.loads((self.root / "status" / "reiki_unconfirmed.json").read_text(encoding="utf-8"))
        self.assertEqual((written["count"], written["days"]), (2, batch.UNCONFIRMED_DAYS))
        self.assertEqual([(row["slug"], row["days"]) for row in written["items"]], [("01003-c", None), ("01002-b", 78)])

    def test_filtered_runs_and_zero_are_not_limited(self) -> None:
        args = SimpleNamespace(max_cycle_seconds=1, filter="")
        self.assertTrue(batch.cycle_time_is_up(args, time.monotonic() - 2))
        self.assertFalse(batch.cycle_time_is_up(args, time.monotonic()))
        self.assertFalse(batch.cycle_time_is_up(SimpleNamespace(max_cycle_seconds=1, filter="x"), time.monotonic() - 2))
        self.assertFalse(batch.cycle_time_is_up(SimpleNamespace(max_cycle_seconds=0, filter=""), time.monotonic() - 2))


if __name__ == "__main__":
    unittest.main()
