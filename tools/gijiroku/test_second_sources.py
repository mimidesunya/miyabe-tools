"""会議録の 2 つ目の置き場。1 つ目の一覧・状態と混ざらず、索引には一緒に出る。"""

import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT, ROOT / "tools", ROOT / "tools" / "gijiroku", ROOT / "tools" / "gijiroku" / "scrapers",
              ROOT / "tools" / "tasks", ROOT / "tools" / "search"):
    sys.path.insert(0, str(extra))

import gijiroku_targets  # noqa: E402
import same_speech  # noqa: E402
import second_source_rules  # noqa: E402
import second_sources  # noqa: E402
import second_sources_sweep as sweep  # noqa: E402
from bs4 import BeautifulSoup  # noqa: E402
from gikai_pdf_sites import page_documents, page_links  # noqa: E402
from tools.search import scraped_source_records as records  # noqa: E402


class RegistryTest(unittest.TestCase):
    def test_every_row_has_a_scraper_and_an_active_first_source(self) -> None:
        rows = second_sources.load_rows()
        self.assertTrue(rows)
        found = {target["code"]: target for target in sweep.targets()}
        self.assertEqual(set(found), set(rows))
        for target in found.values():
            self.assertTrue(Path(sweep.command_for(target)[1]).is_file())
            self.assertIsNotNone(second_source_rules.site_rule(target["code"]))

    def test_the_environment_switches_the_entry_and_the_folders(self) -> None:
        first = gijiroku_targets.load_gijiroku_target("31202")
        with mock.patch.dict(os.environ, {second_sources.ENVIRONMENT: "1"}):
            second = gijiroku_targets.load_gijiroku_target("31202", expected_system="独自")
            with self.assertRaises(ValueError):
                gijiroku_targets.load_gijiroku_target("01100")
        self.assertEqual(first["system_type"], "kensakusystem")
        self.assertIn("city.yonago.lg.jp", second["source_url"])
        self.assertEqual(second["slug"], first["slug"])
        self.assertEqual(Path(second["work_dir"]), Path(first["work_dir"]) / "second_source")
        self.assertEqual(Path(second["downloads_dir"]), Path(first["downloads_dir"]) / "_second")


class RuleTest(unittest.TestCase):
    def titles(self, code: str, page: str, base: str) -> list[tuple[str, str]]:
        documents, _dropped = page_documents(
            second_source_rules.site_rule(code), BeautifulSoup(page, "html.parser"), base,
            shelf="", is_document=lambda url, _text: url.endswith(".pdf"),
        )
        return [(document.year_label, document.title) for document in documents]

    def test_yonago_committee_name_comes_from_the_page_or_the_menu(self) -> None:
        committee = "<title>総務政策委員会会議録/米子市ホームページ</title><h1>総務政策委員会会議録</h1><h3>委員会会議録</h3>" \
            "<h3>令和8年度</h3><a href='a.pdf'>令和8年11月13日会議録</a>"
        year = "<title>令和4年度/米子市ホームページ</title><h1>令和4年度</h1><h3>都市経済委員会会議録</h3><a href='b.pdf'>令和5年2月16日会議録</a>"
        base = "https://www.city.yonago.lg.jp/26305.htm"
        self.assertEqual(self.titles("31202", committee, base), [("令和8年", "総務政策委員会会議録 令和8年11月13日会議録")])
        self.assertEqual(self.titles("31202", year, base), [("令和5年", "都市経済委員会会議録 令和5年2月16日会議録")])

    def test_hitachiota_drops_the_repeated_label(self) -> None:
        page = "<title>令和5年第7回定例会（12月） | 常陸太田市公式ホームページ</title>" \
            "<a href='1.pdf'>12月1日（金）：開会，議案説明</a><h4>関連ファイル</h4><a href='1.pdf'>R05.12.01 令和５年常陸太田市第７回定例会（第１号）</a>"
        self.assertEqual(
            self.titles("08212", page, "https://www.city.hitachiota.ibaraki.jp/"),
            [("令和5年", "令和5年第7回定例会（12月） 会議録 12月1日（金）：開会，議案説明")],
        )


class ShelfTest(unittest.TestCase):
    def test_the_first_source_is_read_first_and_the_shelf_is_not_a_meeting_name(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            downloads = Path(name)
            for rel in ("_second/令和8年/6月定例会.txt.gz", "令和8年/定例会/06月12日.txt.gz", "zzz/a.txt.gz"):
                (downloads / rel).parent.mkdir(parents=True, exist_ok=True)
                (downloads / rel).write_bytes(b"")
            files = [path.relative_to(downloads).as_posix() for path in records.choose_minutes_source_files(downloads)]
            self.assertEqual(files, ["zzz/a.txt.gz", "令和8年/定例会/06月12日.txt.gz", "_second/令和8年/6月定例会.txt.gz"])
            self.assertEqual(records.meeting_dir_from_path(downloads / files[-1], downloads), "")
            self.assertEqual(records.meeting_dir_from_path(downloads / files[1], downloads), "定例会")

    def test_the_same_day_is_kept_once_but_committees_stay(self) -> None:
        same = same_speech.SameDayFilter()
        same.keep("令和8年/06月12日.txt.gz", "2026-06-12", "令和8年第3回定例会 06月12日")
        self.assertEqual(same.repeat_of("2026-06-12", "6月定例会会議録"), "令和8年/06月12日.txt.gz")
        self.assertEqual(same.repeat_of("2026-06-12", "総務政策委員会会議録"), "")
        self.assertEqual(same.repeat_of("2026-06-13", "6月定例会会議録"), "")
        self.assertEqual(same.repeat_of(None, "6月定例会会議録"), "")
        # 委員会は同じ日にいくつも開かれるので、名前の違うものは別の会議。
        same.keep("令和8年/総務.txt.gz", "2026-06-15", "令和8年 総務常任委員会 本文")
        self.assertEqual(same.repeat_of("2026-06-15", "令和8年第2回総務委員会会議録"), "令和8年/総務.txt.gz")
        self.assertEqual(same.repeat_of("2026-06-15", "文教厚生常任委員会会議録"), "")


class SweepTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.target = {"slug": "31202-yonago-shi", "source_url": "https://example.jp/", "system_type": "独自",
                       "work_dir": root / "second_source", "downloads_dir": root / "downloads" / "_second"}

    def run_with(self, returncode: int, files: dict[str, str]):
        def scrape(_command, **options):
            self.assertEqual(options["env"][second_sources.ENVIRONMENT], "1")
            for name, text in files.items():
                path = Path(self.target["downloads_dir"]) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            return mock.Mock(returncode=returncode)

        with mock.patch.object(sweep.subprocess, "run", side_effect=scrape), \
                mock.patch.object(sweep.index_outbox, "record_pending") as pending:
            return sweep.run_one(self.target), pending

    def test_new_minutes_are_sent_to_the_index_and_the_next_visit_waits(self) -> None:
        result, pending = self.run_with(0, {"令和8年/a.txt.gz": "本文"})
        self.assertEqual((result["ok"], result["changed"]), (True, 1))
        pending.assert_called_once_with("minutes", "31202-yonago-shi")
        now = float(result["finished_at"])
        self.assertFalse(sweep.is_due(self.target, now + 29 * 86400))
        self.assertTrue(sweep.is_due(self.target, now + 30 * 86400 + 1))

    def test_nothing_new_does_not_touch_the_index_and_a_failure_is_retried_next_day(self) -> None:
        result, pending = self.run_with(1, {})
        pending.assert_not_called()
        now = float(result["finished_at"])
        self.assertFalse(sweep.is_due(self.target, now + 3600))
        self.assertTrue(sweep.is_due(self.target, now + 86400 + 1))
        self.assertEqual(json.loads((Path(self.target["work_dir"]) / sweep.RUN_NAME).read_text(encoding="utf-8"))["ok"], False)

    def test_two_lanes_do_not_visit_the_same_municipality(self) -> None:
        def visit(target, **_options):
            work_dir = Path(target["work_dir"])
            (work_dir / sweep.RUN_NAME).write_text(json.dumps({"ok": True, "finished_at": time.time()}), encoding="utf-8")
            # 1 本目が動いている間に、2 本目が同じ一覧で始まる。
            if len(visited) == 0:
                visited.append(target["slug"])
                self.assertEqual(sweep.main(["--limit", "9"]), 0)
            else:
                visited.append(target["slug"])
            return {"ok": True}

        visited: list[str] = []
        with mock.patch.object(sweep, "due_targets", return_value=[self.target]), \
                mock.patch.object(sweep, "run_one", side_effect=visit):
            self.assertEqual(sweep.main(["--limit", "9"]), 0)
            # 鍵が空いたあとに同じ一覧で来た列も、済んだ自治体は飛ばす。
            self.assertEqual(sweep.main(["--limit", "9"]), 0)
        self.assertEqual(visited, ["31202-yonago-shi"])


class DefaultRuleTest(unittest.TestCase):
    """入口だけを登録した自治体に使う、共通の決まり。"""

    HTML = """<html><head><title>{title}</title></head><body><h1>x</h1><h2>総務委員会</h2>
      <a href="a.pdf">9月14日 [PDFファイル／1.1MB]</a><a href="b.pdf">付託議案一覧</a>
      <a href="r7.html">令和7年 委員会記録</a><a href="day.html">令和7年 会議日程</a>
      <a href="?page=2">次へ</a></body></html>"""

    def documents(self, title: str):
        soup = BeautifulSoup(self.HTML.format(title=title), "html.parser")
        rule = second_source_rules.site_rule("99999")
        found, _dropped = page_documents(
            rule, soup, "https://example.jp/a/", shelf="", is_document=lambda url, _text: url.endswith(".pdf")
        )
        return found, page_links(rule, soup, "https://example.jp/a/")

    def test_minutes_are_taken_and_other_papers_are_left(self) -> None:
        found, links = self.documents("例市ホームページ - 委員会記録（令和8年）")
        self.assertEqual([item.title for item in found], ["委員会記録（令和8年） 総務委員会 9月14日"])
        self.assertEqual([url for url, _text in links], ["https://example.jp/a/r7.html", "https://example.jp/a/?page=2"])

    def test_the_site_name_is_dropped_on_either_side(self) -> None:
        trim = second_source_rules.DEFAULT_RULE.page_trim
        for title in ("例県議会：常任委員会の会議録", "常任委員会の会議録／例市ホームページ", "常任委員会の会議録 | 議会 | 例村"):
            self.assertEqual(re.sub(trim, "", title).strip(), "常任委員会の会議録")


if __name__ == "__main__":
    unittest.main()
