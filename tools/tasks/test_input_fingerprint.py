from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.tasks import input_fingerprint as fingerprints


class InputFingerprintTest(unittest.TestCase):
    def test_minutes_aliases_share_the_canonical_fingerprint(self) -> None:
        voices = {"source_url": "https://example.test/path/", "system_type": "voices"}
        canonical = {"source_url": "https://example.test/path/", "system_type": "gijiroku.com"}
        self.assertEqual(
            fingerprints.input_fingerprint("minutes", voices),
            fingerprints.input_fingerprint("minutes", canonical),
        )

    def test_minutes_url_change_invalidates_the_generation(self) -> None:
        old = {"source_url": "https://old.example/", "system_type": "dbsr"}
        new = {"source_url": "https://new.example/", "system_type": "dbsr"}
        self.assertNotEqual(
            fingerprints.input_fingerprint("minutes", old),
            fingerprints.input_fingerprint("minutes", new),
        )

    def test_scraper_generation_is_part_of_the_hash(self) -> None:
        target = {"source_url": "https://example.test/", "system_type": "d1-law"}
        self.assertNotEqual(
            fingerprints.input_fingerprint("reiki", target, scraper_generation=1),
            fingerprints.input_fingerprint("reiki", target, scraper_generation=2),
        )

    def test_reiki_type_is_case_and_whitespace_normalized(self) -> None:
        left = {"source_url": "https://example.test/", "system_type": " G-Reiki "}
        right = {"source_url": "https://example.test/", "system_type": "g-reiki"}
        self.assertEqual(
            fingerprints.input_fingerprint("reiki", left),
            fingerprints.input_fingerprint("reiki", right),
        )

    def test_reiki_required_entry_url_is_part_of_the_hash(self) -> None:
        first = {
            "source_url": "https://example.test/",
            "entry_url": "https://example.test/reiki/",
            "system_type": "taikei",
        }
        second = {**first, "entry_url": "https://example.test/changed/"}
        self.assertNotEqual(
            fingerprints.input_fingerprint("reiki", first),
            fingerprints.input_fingerprint("reiki", second),
        )

    def test_legacy_item_accepts_same_input_but_rejects_registry_change(self) -> None:
        old_item = {
            "source_url": "https://example.test/",
            "system_type": "dbsr",
            "status": "snapshot",
            "returncode": 0,
        }
        self.assertTrue(fingerprints.fingerprint_matches_published("minutes", dict(old_item), old_item))
        changed = {**old_item, "source_url": "https://changed.example/"}
        self.assertFalse(fingerprints.fingerprint_matches_published("minutes", changed, old_item))

    def test_queued_index_state_is_not_treated_as_unpublished(self) -> None:
        # `queued` は投げた直後という意味で、失敗ではない。ここを未公開と読むと、
        # 取得の終わった自治体が毎周期やり直しになる。索引が落ちたときに
        # 投げ直すのは index_outbox の役目で、取得のやり直しではない。
        target = {"source_url": "https://example.test/", "system_type": "d1-law"}
        item = {
            **target,
            "index_status": "queued",
            "input_fingerprint": fingerprints.input_fingerprint("reiki", target),
        }
        self.assertTrue(fingerprints.fingerprint_matches_published("reiki", target, item))

    def test_failed_index_state_is_not_published(self) -> None:
        target = {"source_url": "https://example.test/", "system_type": "d1-law"}
        item = {
            **target,
            "index_status": "failed",
            "input_fingerprint": fingerprints.input_fingerprint("reiki", target),
        }
        self.assertFalse(fingerprints.fingerprint_matches_published("reiki", target, item))

    def test_legacy_generation_stops_matching_after_generation_bump(self) -> None:
        target = {"source_url": "https://example.test/", "system_type": "d1-law"}
        with mock.patch.dict("os.environ", {"MIYABE_REIKI_SCRAPER_GENERATION": "2"}):
            self.assertFalse(fingerprints.fingerprint_matches_published("reiki", target, dict(target)))


class ScraperCodeTest(unittest.TestCase):
    """直した取得器を、直す前の失敗の待ちに関わらず試せるようにする印。"""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        scrapers = self.root / "tools" / "gijiroku" / "scrapers"
        scrapers.mkdir(parents=True)
        self.script = scrapers / "dbsr.py"
        self.script.write_text("import re\nimport gijiroku_storage\nfrom tools.tasks import status as s\n", encoding="utf-8")
        self.shared = self.root / "tools" / "gijiroku" / "gijiroku_storage.py"
        self.shared.write_text("A = 1\n", encoding="utf-8")
        self.command = ["python3", "-u", str(Path("tools") / "gijiroku" / "scrapers" / "dbsr.py"), "--slug", "x"]
        self.item = fingerprints.scraper_code(self.command, self.root)

    def changed(self) -> bool:
        return fingerprints.scraper_code_changed(self.item, self.root)

    def test_the_script_is_recorded_and_unchanged_code_waits(self) -> None:
        self.assertEqual(self.item["scraper_script"], "tools/gijiroku/scrapers/dbsr.py")
        self.assertFalse(self.changed())

    def test_changing_the_scraper_or_its_own_part_is_noticed(self) -> None:
        self.shared.write_text("A = 2\n", encoding="utf-8")
        self.assertTrue(self.changed())
        self.shared.write_text("A = 1\n", encoding="utf-8")
        self.assertFalse(self.changed())
        self.script.write_text("import re\n", encoding="utf-8")
        self.assertTrue(self.changed())

    def test_line_endings_are_not_a_change(self) -> None:
        self.shared.write_bytes(b"A = 1\r\n")
        self.assertFalse(self.changed())

    def test_results_without_the_mark_keep_waiting(self) -> None:
        self.assertFalse(fingerprints.scraper_code_changed({"status": "failed"}, self.root))
        self.assertFalse(fingerprints.scraper_code_changed({**self.item, "scraper_script": "../../etc/passwd"}, self.root))

    def test_every_real_scraper_can_be_marked(self) -> None:
        from tools.gijiroku import scrape_all_minutes
        from tools.reiki import scrape_all_reiki

        root = Path(fingerprints.__file__).resolve().parents[2]
        scripts = {f"tools/reiki/{script}" for _kind, script in scrape_all_reiki.SUPPORTED_SYSTEMS.values()}
        scripts |= {f"tools/gijiroku/{script}" for script in scrape_all_minutes.SUPPORTED_SYSTEMS.values()}
        for script in sorted(scripts):
            self.assertTrue(fingerprints.scraper_code(["python3", script], root), script)


if __name__ == "__main__":
    unittest.main()
