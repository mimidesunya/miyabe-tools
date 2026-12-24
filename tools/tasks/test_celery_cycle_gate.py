"""周回の判定と取り直しの起動で、本番の作業者の違いに左右されない。

判定は maintenance キューで動き、会議録の作業領域を mount していない例規の
索引 worker も受ける。本文が空の自治体の取り直しは、件数が揃っていて優先度が
0 点でも、絞った自治体を実際に取る。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from deploy.scraper_runtime.celery import runtime as celery_runtime  # noqa: E402

try:  # celery はスクレイパのコンテナにしか入っていない。
    from deploy.scraper_runtime.celery import tasks as celery_tasks
except ModuleNotFoundError:  # pragma: no cover - 手元では読み飛ばす
    celery_tasks = None


@unittest.skipIf(celery_tasks is None, "celery が無い環境では確かめない")
class ForcedRefetchCommandTest(unittest.TestCase):
    def test_forced_run_skips_the_priority_wait(self) -> None:
        command = celery_tasks._gijiroku_scrape_command(name_filter="28585-mikata-kami-cho", force=True)
        self.assertIn("--no-resume", command)
        self.assertIn("--ignore-wait", command)
        self.assertEqual("28585-mikata-kami-cho", command[command.index("--filter") + 1])

    def test_regular_run_keeps_the_priority_wait(self) -> None:
        command = celery_tasks._gijiroku_scrape_command(name_filter="28585-mikata-kami-cho")
        self.assertNotIn("--no-resume", command)
        self.assertNotIn("--ignore-wait", command)

    def test_forced_reiki_run_refetches_and_skips_the_priority_wait(self) -> None:
        command = celery_tasks._reiki_scrape_command(name_filter="11000-saitama-ken", force=True)
        self.assertIn("--force", command)
        self.assertIn("--ignore-wait", command)
        self.assertEqual("11000-saitama-ken", command[command.index("--filter") + 1])

    def test_regular_reiki_run_keeps_the_priority_wait(self) -> None:
        command = celery_tasks._reiki_scrape_command(name_filter="11000-saitama-ken")
        self.assertNotIn("--force", command)
        self.assertNotIn("--ignore-wait", command)


@unittest.skipIf(celery_tasks is None, "celery が無い環境では確かめない")
class EmptyBodySweepTest(unittest.TestCase):
    MINUTES = "miyabe-minutes-current"
    REIKI = "miyabe-reiki-current"

    def _sweep(self) -> list[tuple[str, dict]]:
        totals = {
            self.MINUTES: {"g-peer-1": 40, "g-peer-2": 40, "g-peer-3": 40, "g-short": 40},
            self.REIKI: {"r-peer-1": 40, "r-peer-2": 40, "r-peer-3": 40, "r-short": 40, "r-empty": 40},
        }
        empty = {self.MINUTES: {}, self.REIKI: {"r-empty": 30}}
        medians = {
            self.MINUTES: {"g-peer-1": 40000, "g-peer-2": 40000, "g-peer-3": 40000, "g-short": 400},
            self.REIKI: {"r-peer-1": 1700, "r-peer-2": 1700, "r-peer-3": 1700, "r-short": 400, "r-empty": 0},
        }
        targets = [{"slug": slug, "system_type": "dbsr"} for slug in totals[self.MINUTES]]
        reiki = [{"slug": slug, "system_type": "taikei"} for slug in totals[self.REIKI]]
        send_task = mock.MagicMock()
        fake_client_module = mock.MagicMock()
        with mock.patch.dict(
            os.environ, {"MIYABE_MINUTES_ALIAS": self.MINUTES, "MIYABE_REIKI_ALIAS": self.REIKI}
        ), mock.patch.dict(sys.modules, {"opensearch_client": fake_client_module}), mock.patch.object(
            celery_tasks, "_slug_counts", side_effect=lambda _c, alias, query: (empty if query else totals)[alias]
        ), mock.patch.object(
            celery_tasks, "_slug_medians", side_effect=lambda _c, alias, _field: medians[alias]
        ), mock.patch.object(
            celery_tasks.gijiroku_targets, "iter_gijiroku_targets", return_value=targets
        ), mock.patch.object(
            celery_tasks.reiki_targets, "iter_reiki_targets", return_value=reiki
        ), mock.patch.object(
            celery_tasks.generation_sweep_state,
            "filter_recently_queued",
            side_effect=lambda _kind, slugs, **_kw: list(slugs),
        ), mock.patch.object(celery_tasks.generation_sweep_state, "mark_queued"), mock.patch.object(
            celery_tasks.app, "send_task", send_task
        ), mock.patch("builtins.print"):
            celery_tasks.sweep_empty_body()
        return [(call.args[0].rsplit(".", 1)[-1], call.kwargs["kwargs"]) for call in send_task.call_args_list]

    def test_both_kinds_are_queued_as_forced_refetches(self) -> None:
        sent = self._sweep()
        self.assertIn(("run_gijiroku_cycle", {"name_filter": "g-short", "force": True}), sent)
        self.assertIn(("run_reiki_cycle", {"name_filter": "r-empty", "force": True}), sent)

    def test_short_reiki_bodies_are_not_refetched(self) -> None:
        # 告示の多い県（埼玉県・青森県）は、全文そろっていても中央値が短い。
        sent = self._sweep()
        self.assertNotIn("r-short", [kwargs["name_filter"] for _task, kwargs in sent])


@unittest.skipIf(celery_tasks is None, "celery が無い環境では確かめない")
class RegistryAuditWorkDirTest(unittest.TestCase):
    def _audit_with_work_dir(self, work_dir: Path) -> mock.MagicMock:
        audit = mock.MagicMock(return_value=mock.Mock(selected_rows=0, enabled_targets_changed=False))
        with mock.patch.object(
            celery_tasks.audit_minutes_registry,
            "DEFAULT_POLICY_CACHE",
            work_dir / "registry_policy_cache.json",
        ), mock.patch.object(celery_tasks.audit_minutes_registry, "audit_registry", audit):
            self.assertFalse(celery_tasks._audit_gijiroku_registry_changes())
        return audit

    def test_worker_without_the_minutes_work_dir_does_not_audit(self) -> None:
        # 例規の索引 worker では作業領域が行き先の無いリンク。監査すると台帳を
        # 書いたあとキャッシュを書けずに落ちる。
        with tempfile.TemporaryDirectory() as tmpdir:
            link = Path(tmpdir) / "gijiroku"
            try:
                os.symlink(Path(tmpdir) / "not-mounted", link)
            except OSError:
                self.skipTest("symlink を作れない環境")
            self.assertFalse(self._audit_with_work_dir(link).called)

    def test_worker_with_the_minutes_work_dir_audits(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            self.assertTrue(self._audit_with_work_dir(Path(tmpdir)).called)

    def test_work_dir_not_made_yet_is_still_audited(self) -> None:
        # 作られる前の新しい環境では、監査がキャッシュの置き場を作る。
        with tempfile.TemporaryDirectory() as tmpdir:
            self.assertTrue(self._audit_with_work_dir(Path(tmpdir) / "gijiroku").called)


HOUR = 60 * 60
DAY = 24 * HOUR


class FullCycleGateTest(unittest.TestCase):
    """周回の待ちは、自治体を絞らない周回（全体の周回）で測る。

    本文が空の自治体の取り直しは、6 時間おきに 1 自治体だけの周回を投げる。
    その記録で待ちを測っていたので、24 時間の待ちが起き直され続け、会議録の
    全体の周回は 2026-11-03 から 1 か月走らなかった（TECH-20261204-006）。
    """

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        for patcher in (
            mock.patch.object(celery_runtime, "ROOT", Path(self._tmpdir.name)),
            mock.patch.object(celery_runtime, "task_has_remaining_work", return_value=False),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _write_status(self, **fields: object) -> None:
        path = celery_runtime.background_task_path("gijiroku")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"task": "gijiroku", **fields}), encoding="utf-8")

    def _stamp(self, seconds_ago: float) -> str:
        return datetime.fromtimestamp(time.time() - seconds_ago, ZoneInfo("Asia/Tokyo")).strftime("%Y-%m-%d %H:%M:%S")

    def _due(self) -> bool:
        return celery_runtime.cycle_is_due("gijiroku", DAY)

    def test_without_a_record_the_full_cycle_is_due(self) -> None:
        self.assertTrue(self._due())

    def test_filtered_runs_do_not_postpone_the_full_cycle(self) -> None:
        celery_runtime.mark_full_cycle("gijiroku", "finished", now=time.time() - 25 * HOUR)
        # 1 時間前に 1 自治体だけの取り直しが終わった。
        self._write_status(running=False, started_at=self._stamp(1.2 * HOUR), finished_at=self._stamp(HOUR))
        self.assertTrue(self._due())

    def test_recent_full_cycle_waits(self) -> None:
        celery_runtime.mark_full_cycle("gijiroku", "finished", now=time.time() - 23 * HOUR)
        self.assertFalse(self._due())

    def test_dispatched_cycle_is_not_dispatched_again_before_it_starts(self) -> None:
        celery_runtime.mark_full_cycle("gijiroku", "finished", now=time.time() - 30 * DAY)
        celery_runtime.mark_full_cycle("gijiroku", "dispatched")
        self.assertFalse(self._due())

    def test_running_filtered_run_still_holds_the_full_cycle(self) -> None:
        # 取得 worker は 1 つ。走っている間は積まない（今までどおり）。
        self._write_status(running=True, started_at=self._stamp(60), heartbeat_at=self._stamp(10))
        self.assertFalse(self._due())

    def test_targets_left_by_the_time_limit_count_as_remaining_work(self) -> None:
        # 完了済みの確認だけが残っても、24 時間待たずに続きを回す。
        mock.patch.stopall()
        with mock.patch.object(celery_runtime, "ROOT", Path(self._tmpdir.name)), mock.patch.object(
            celery_runtime, "_iter_supported_target_slugs", return_value=["x"]
        ):
            done = {"status": "ok", "progress_current": 3, "progress_total": 3}
            self._write_status(items={"x": done})
            self.assertFalse(celery_runtime.task_has_remaining_work("gijiroku"))
            self._write_status(items={"x": {**done, "cycle_deferred_at": self._stamp(60)}})
            self.assertTrue(celery_runtime.task_has_remaining_work("gijiroku"))

    def test_mark_keeps_other_events_and_writes_tokyo_time(self) -> None:
        at = datetime(2026, 12, 4, 13, 30, 5, tzinfo=ZoneInfo("Asia/Tokyo")).timestamp()
        celery_runtime.mark_full_cycle("gijiroku", "started", now=at)
        celery_runtime.mark_full_cycle("gijiroku", "finished", now=at + 60)
        record = celery_runtime.load_full_cycle("gijiroku")
        self.assertEqual("2026-12-04 13:30:05", record["started_at"])
        self.assertEqual("2026-12-04 13:31:05", record["finished_at"])
        self.assertEqual(at + 60, celery_runtime.last_full_cycle_timestamp("gijiroku"))
        self.assertEqual([], list(celery_runtime.full_cycle_path("gijiroku").parent.glob(".*.tmp")))


@unittest.skipIf(celery_tasks is None, "celery が無い環境では確かめない")
class FullCycleMarkTest(unittest.TestCase):
    """全体の周回だけを記録する。絞った周回は記録しない。"""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.send_task = mock.MagicMock(return_value=mock.Mock(id="task-1"))
        for patcher in (
            mock.patch.object(celery_runtime, "ROOT", Path(self._tmpdir.name)),
            mock.patch.object(celery_tasks, "_recover_stale_metadata"),
            mock.patch.object(celery_tasks, "_run_gijiroku_scrape_impl"),
            mock.patch.object(celery_tasks, "_run_reiki_scrape_impl"),
            mock.patch.object(celery_tasks, "_audit_gijiroku_registry_changes", return_value=False),
            mock.patch.object(celery_tasks.app, "send_task", self.send_task),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_filtered_run_is_not_recorded(self) -> None:
        celery_tasks.run_gijiroku_cycle(name_filter="01610-shinhidaka-hokkaido-cho", force=True)
        celery_tasks.run_reiki_cycle(name_filter="11000-saitama-ken", force=True)
        self.assertEqual({}, celery_runtime.load_full_cycle("gijiroku"))
        self.assertEqual({}, celery_runtime.load_full_cycle("reiki"))

    def test_full_run_records_start_and_finish(self) -> None:
        for task_name, run in (("gijiroku", celery_tasks.run_gijiroku_cycle), ("reiki", celery_tasks.run_reiki_cycle)):
            run()
            record = celery_runtime.load_full_cycle(task_name)
            self.assertIn("started_at", record, task_name)
            self.assertIn("finished_at", record, task_name)

    def test_dispatch_records_the_enqueue(self) -> None:
        with mock.patch.object(celery_runtime, "task_has_remaining_work", return_value=False):
            self.assertTrue(celery_tasks.dispatch_gijiroku_cycle()["enqueued"])
            self.assertFalse(celery_tasks.dispatch_gijiroku_cycle()["enqueued"])
            self.assertTrue(celery_tasks.dispatch_reiki_cycle()["enqueued"])
        self.assertEqual(2, self.send_task.call_count)
        self.assertIn("dispatched_at", celery_runtime.load_full_cycle("gijiroku"))


if __name__ == "__main__":
    unittest.main()
