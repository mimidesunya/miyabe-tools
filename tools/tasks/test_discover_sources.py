"""登録した入口が死んだ自治体を、取得元の探索に回す。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import discovered_sources
from tools.tasks import discover_sources


class DeadEntryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        # discover_sources は sys.path 経由で読んだ別の discovered_sources を使う。両方を差し替えないと、
        # 手元の本物の work/gijiroku/discovered_sources.json に書いてしまう。
        for module in {discovered_sources, discover_sources.discovered_sources}:
            patcher = mock.patch.object(module, "WORK_ROOT", Path(self.directory.name))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.store = discover_sources.discovered_sources

    def test_dead_entry_is_due_until_it_has_been_searched_from_that_entry(self) -> None:
        dead = {"01234": "https://example.jp/gikai/old/"}
        self.assertEqual(discover_sources.due_dead_entries("gijiroku", dead, retry_days=14), ["01234"])

        self.store.record("gijiroku", "01234", confidence="none", replaces_url="https://example.jp/gikai/old/")
        self.assertEqual(discover_sources.due_dead_entries("gijiroku", dead, retry_days=14), [])

    def test_a_record_for_another_entry_does_not_count(self) -> None:
        # 前に空の行として探した記録は、いまの死んだ入口を探し直したことにならない。
        self.store.record("gijiroku", "01234", url="https://example.jp/gikai/old/",
                                  system_type="独自", confidence="medium")
        dead = {"01234": "https://example.jp/gikai/old/"}
        self.assertEqual(discover_sources.due_dead_entries("gijiroku", dead, retry_days=14), ["01234"])

    def test_run_records_the_replaced_entry(self) -> None:
        dead = {"01234": "https://example.jp/gikai/old/"}
        found = {"url": "https://example.jp/gikai/new/", "system_type": "独自", "confidence": "medium", "note": "link"}
        with mock.patch.object(discover_sources, "unresolved_codes", return_value=[]), mock.patch.object(
            discover_sources, "dead_entries", return_value=dead
        ), mock.patch.object(
            discover_sources, "load_names_and_homepages", return_value=({"01234": "例町"}, {"01234": "https://example.jp/"})
        ), mock.patch.dict(discover_sources.DISCOVERERS, {"gijiroku": lambda *_args: found}):
            result = discover_sources.run("gijiroku", limit=20)

        self.assertEqual(result["registered"], 1)
        entry = self.store.load("gijiroku")["01234"]
        self.assertEqual(entry["replaces_url"], "https://example.jp/gikai/old/")
        self.assertEqual(
            self.store.apply_to_row(entry, "https://example.jp/gikai/old/", "独自")[0],
            "https://example.jp/gikai/new/",
        )

    def test_finding_only_the_dead_entry_is_not_registered(self) -> None:
        dead = {"01234": "https://example.jp/gikai/old/"}
        found = {"url": "https://example.jp/gikai/old/", "system_type": "独自", "confidence": "high", "note": "link"}
        with mock.patch.object(discover_sources, "unresolved_codes", return_value=[]), mock.patch.object(
            discover_sources, "dead_entries", return_value=dead
        ), mock.patch.object(
            discover_sources, "load_names_and_homepages", return_value=({"01234": "例町"}, {"01234": "https://example.jp/"})
        ), mock.patch.dict(discover_sources.DISCOVERERS, {"gijiroku": lambda *_args: found}):
            result = discover_sources.run("gijiroku", limit=20)

        self.assertEqual(result["registered"], 0)
        self.assertEqual(discover_sources.due_dead_entries("gijiroku", dead, retry_days=14), [])


class StaleReikiEntryTest(unittest.TestCase):
    """元の置き場が消えずに残っていても、内容の新しい入口へ移る。"""

    OLD = "https://www.pref.example.jp/reiki_int/reiki_menu.html"
    NEW = "https://www1.g-reiki.net/pref.example/reiki_menu.html"

    def test_reads_the_content_date(self) -> None:
        for html, expected in (
            ("<h1>茨城県例規集</h1>（内容現在 令和7年12月25日）", "2025-12-25"),
            ("<p>日高市例規集 令和８年９月３０日現在</p>", "2026-09-30"),
            ("産山村例規集 2026/12/21内容現在 最近公布された例規を見る", "2026-12-21"),
            ("<li>令和8年4月1日 施行の条例</li>", "None"),
            ("内容現在：令和元年5月1日", "2019-05-01"),
        ):
            self.assertEqual(str(discover_sources.content_date_in(html)), expected, html)

    def _run(self, dates: dict, found_url: str = "") -> tuple[dict, dict]:
        found = {"url": found_url or self.NEW, "system_type": "g-reiki", "confidence": "high", "note": "link"}
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            discover_sources, "unresolved_codes", return_value=[]
        ), mock.patch.object(discover_sources, "dead_entries", return_value={}), mock.patch.object(
            discover_sources, "stale_reiki_entries", return_value={"08000": self.OLD}
        ), mock.patch.object(
            discover_sources, "load_names_and_homepages", return_value=({"08000": "例県"}, {"08000": "https://example.jp/"})
        ), mock.patch.object(discover_sources.discovered_sources, "WORK_ROOT", Path(directory)), mock.patch.object(
            discover_sources, "content_date", side_effect=lambda _session, url: dates.get(url)
        ), mock.patch.dict(discover_sources.DISCOVERERS, {"reiki": lambda *_args: found}):
            result = discover_sources.run("reiki", limit=20)
            return result, discover_sources.discovered_sources.load("reiki")["08000"]

    def test_moves_to_the_newer_entry(self) -> None:
        from datetime import date

        result, entry = self._run({self.OLD: date(2025, 12, 25), self.NEW: date(2026, 10, 31)})
        self.assertEqual(result["registered"], 1)
        self.assertEqual(
            discover_sources.discovered_sources.apply_to_row(entry, self.OLD, "taikei"), (self.NEW, "g-reiki", True))

    def test_stays_when_the_other_entry_is_not_newer_or_unreadable(self) -> None:
        from datetime import date

        for dates in ({self.OLD: date(2026, 10, 31), self.NEW: date(2025, 12, 25)}, {self.OLD: date(2025, 12, 25)}):
            result, entry = self._run(dates)
            self.assertEqual(result["registered"], 0)
            self.assertFalse(discover_sources.discovered_sources.apply_to_row(entry, self.OLD, "taikei")[2])

    def test_guesses_the_g_reiki_entry_when_the_site_links_elsewhere(self) -> None:
        # 01483 苫前町: 町のサイトは町村会の総合案内へリンクしたまま、例規集は g-reiki にあった
        from datetime import date

        import discover_reiki_urls

        old, guess = "http://www.town.tomamae.lg.jp/reiki/reiki_menu.html", "https://www1.g-reiki.net/tomamae/reiki_menu.html"
        dates = {old: date(2023, 10, 2), guess: date(2026, 11, 11)}
        found = {"url": "https://houmu.h-chosonkai.gr.jp/~reikidb/", "system_type": "legal-square", "confidence": "high", "note": "link"}
        for named, expected in ((True, guess), (False, found["url"])):
            with mock.patch.object(discover_sources, "content_date", side_effect=lambda _s, url: dates.get(url)), mock.patch.object(
                discover_reiki_urls, "guessed_g_reiki_urls", return_value=[guess]
            ), mock.patch.object(discover_reiki_urls, "registered_elsewhere", return_value=""), mock.patch.object(
                discover_reiki_urls, "names_municipality", return_value=named
            ):
                result = discover_sources.newer_than_registered(None, found, old, "01483", "苫前町")
            self.assertEqual(result["url"], expected)
            self.assertEqual(discover_sources.discovered_sources.is_usable(result), named)

    def test_targets_come_from_the_ledger(self) -> None:
        import reiki_targets

        ledger = {"sections": [
            {"doc_type": "reiki", "stale_rows": [{"slug": "08000-ibaraki-ken"}], "empty_date_rows": [{"slug": "02381-itayanagi-cho"}]},
            {"doc_type": "gijiroku", "stale_rows": [{"slug": "01000-hokkaido"}]},
        ]}
        targets = [{"slug": s, "code": s[:5], "source_url": f"https://example.jp/{s}/"} for s in
                   ("08000-ibaraki-ken", "02381-itayanagi-cho", "01000-hokkaido", "13000-tokyo-to")]
        with mock.patch.object(discover_sources.coverage_ledger, "read_ledger", return_value=ledger), mock.patch.object(
            reiki_targets, "iter_reiki_targets", return_value=targets
        ):
            self.assertEqual(sorted(discover_sources.stale_reiki_entries()), ["02381", "08000"])


class SearchSystemBehindTest(unittest.TestCase):
    """入口の頁は生きたまま、会議録をベンダの検索システムへ移した自治体（那珂市）。"""

    ENTRY = "https://www.city.naka.example.jp/gikai/teireikai/"
    SYSTEM_PAGE = "https://www.city.naka.example.jp/gikai/teireikai/page011900.html"
    VENDOR = "https://ssp.kaigiroku.net/tenant/citynaka/pg/index.html"

    def search(self, pages: dict[str, str], entry: str = "") -> tuple[dict | None, list[str]]:
        import discover_minutes_urls
        from bs4 import BeautifulSoup

        opened: list[str] = []

        def fetch_page(_session, url, _timeout):
            opened.append(url)
            return (BeautifulSoup(pages[url], "html.parser") if url in pages else None), url

        with mock.patch.object(discover_minutes_urls, "fetch_page", side_effect=fetch_page):
            return discover_sources.search_system_behind(entry or self.ENTRY), opened

    def test_the_linked_search_system_is_found(self) -> None:
        found, _opened = self.search({
            self.ENTRY: '<a href="page011895.html">令和4年会議録</a><a href="page011900.html">会議録検索システム</a>',
            self.SYSTEM_PAGE: f'<meta http-equiv="refresh" content="0;url={self.VENDOR}">',
        })
        self.assertEqual((found["url"], found["system_type"], found["confidence"]), (self.VENDOR, "kaigiroku.net", "high"))

    def test_an_unnamed_vendor_link_is_not_taken(self) -> None:
        found, opened = self.search({self.ENTRY: f'<a href="{self.VENDOR}">近隣市の議会</a><a href="page1.html">会議録</a>'})
        self.assertIsNone(found)
        self.assertEqual(opened, [self.ENTRY])

    def test_a_vendor_entry_is_not_opened(self) -> None:
        found, opened = self.search({}, entry=self.VENDOR)
        self.assertIsNone(found)
        self.assertEqual(opened, [])

    def test_a_failing_entry_that_moved_is_searched_again(self) -> None:
        import gijiroku_storage
        import gijiroku_targets

        targets = [{"code": code, "slug": slug, "source_url": f"https://{slug}.example.jp/", "work_dir": "x"}
                   for code, slug in (("08226", "naka"), ("03208", "tono"), ("01001", "new"))]
        with mock.patch.object(gijiroku_targets, "iter_scrapeable_gijiroku_targets", return_value=targets), \
                mock.patch.object(gijiroku_storage, "entry_looks_dead", return_value=None), \
                mock.patch.object(discover_sources, "failing_days", return_value={"naka": 52, "tono": 35, "new": 3}), \
                mock.patch.object(discover_sources, "entry_is_gone", return_value=False), \
                mock.patch.object(discover_sources, "search_system_behind",
                                  side_effect=lambda url: {"url": self.VENDOR} if "naka" in url else None) as behind:
            self.assertEqual(list(discover_sources.dead_entries("gijiroku")), ["08226"])
        # 失敗が 14 日続いていない自治体の頁は開かない。
        self.assertEqual(behind.call_count, 2)


class DeadReikiEntryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def target(self, code: str, observed: str, started: str) -> dict:
        work_root = self.root / code
        work_root.mkdir()
        (work_root / "source_coverage.json").write_text(
            json.dumps({"observed_at": observed, "walk_started_at": started}), encoding="utf-8")
        return {"code": code, "source_url": f"https://gone.example.jp/{code}/reiki/", "work_root": work_root}

    def test_only_a_stalled_walk_with_a_gone_entry_is_dead(self) -> None:
        # 40341 宇美町: 10-06 を最後に取り切れず、配信元の名前が引けない
        targets = [
            self.target("40341", "20261006_113231", "20261223_073318"),
            self.target("40342", "20261222_113231", "20261223_073318"),  # 取り切れている
        ]
        import reiki_targets

        with mock.patch.object(reiki_targets, "iter_reiki_targets", return_value=targets), mock.patch.object(
            discover_sources, "host_resolves", side_effect=lambda host: host == discover_sources.CONTROL_HOST
        ):
            self.assertEqual(discover_sources.dead_entries("reiki"), {"40341": "https://gone.example.jp/40341/reiki/"})

    def test_a_failing_entry_without_a_walk_record_is_dead(self) -> None:
        # 27215 寝屋川市: 入口につながらないと、taikei は走査を始めた印を書かない
        target = {**self.target("27215", "20261006_110000", ""), "slug": "27215-neyagawa-shi"}
        state = {"27215-neyagawa-shi": {
            "status": "failed", "finished_at": "2026-12-24 05:00:00", "last_checked_at": "2026-10-06 11:00:00"}}
        import reiki_targets

        with mock.patch.object(reiki_targets, "iter_reiki_targets", return_value=[target]), mock.patch.object(
            discover_sources.batch_status, "read_state",
            side_effect=lambda name: {"items": state} if name == "reiki" else {},
        ), mock.patch.object(discover_sources, "host_resolves", return_value=True), mock.patch.object(
            discover_sources, "host_connects", side_effect=lambda host, _port=443: host == discover_sources.CONTROL_HOST
        ):
            self.assertEqual(discover_sources.failing_days("reiki"), {"27215-neyagawa-shi": 78})
            self.assertEqual(list(discover_sources.dead_entries("reiki")), ["27215"])

    def test_dead_entries_are_searched_before_empty_rows(self) -> None:
        searched: list[str] = []

        def discover(_session, code, *_rest):
            searched.append(code)
            return {"url": "", "system_type": "", "confidence": "none", "note": ""}

        with mock.patch.object(discover_sources, "unresolved_codes", return_value=["01001", "01002"]), mock.patch.object(
            discover_sources, "dead_entries", return_value={"27215": "http://gone.example.jp/"}
        ), mock.patch.object(discover_sources, "stale_reiki_entries", return_value={}), mock.patch.object(
            discover_sources, "load_names_and_homepages", return_value=(
            {}, {code: "https://example.jp/" for code in ("01001", "01002", "27215")}
        )), mock.patch.object(discover_sources.discovered_sources, "WORK_ROOT", self.root), mock.patch.dict(
            discover_sources.DISCOVERERS, {"reiki": discover}
        ):
            discover_sources.run("reiki", limit=2)
        self.assertEqual(searched, ["27215", "01001"])

    def test_our_own_outage_does_not_kill_entries(self) -> None:
        with mock.patch.object(discover_sources, "host_resolves", return_value=False):
            self.assertFalse(discover_sources.entry_is_gone("https://gone.example.jp/reiki/"))
        with mock.patch.object(discover_sources, "host_resolves", return_value=True), mock.patch.object(
            discover_sources, "host_connects", return_value=False
        ):
            self.assertFalse(discover_sources.entry_is_gone("https://gone.example.jp/reiki/"))

    def test_what_counts_as_gone(self) -> None:
        import requests

        error_page = "<title>システムエラー</title>"
        for url, status, text, gone in (
            ("https://example.jp/reiki/", 404, "", True),
            ("https://example.jp/reiki/", 410, "", True),
            ("https://example.jp/reiki/", 403, "", False),
            ("https://example.jp/reiki/", 503, "", False),
            ("https://example.jp/reiki/", 200, error_page, False),
            # みやき町: D1-Law は移った自治体にも 200 で返す
            ("https://ops-jg.d1-law.com/opensearch/x/init", 200, error_page, True),
            ("https://ops-jg.d1-law.com/opensearch/x/init", 200, "<title>例規集</title>", False),
        ):
            response = mock.MagicMock(status_code=status, text=text)
            response.__enter__.return_value = response
            with mock.patch.object(discover_sources, "host_resolves", return_value=True), mock.patch.object(
                discover_sources, "host_connects", return_value=True
            ), mock.patch.object(requests, "get", return_value=response):
                self.assertEqual(discover_sources.entry_is_gone(url), gone, (url, status))


if __name__ == "__main__":
    unittest.main()
