"""化けた会議録の読み直し。読めた分だけ書き替え、前の本文は残す。"""

import csv
import gzip
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.gijiroku import reread_saved_text as reread  # noqa: E402

GARBLED = "\u0a52\u0ce5 \u0df1\u0c74\u0cd4 \u0df0\u0c70 \u0bd5\u0a3a\u0f70\n" * 200
READABLE = "○議長（佐藤一郎君）　ただいまから会議を開きます。\n" * 200
URL = "https://example.jp/uploaded/attachment/3107.pdf"


class RereadTest(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.work = Path(self.directory.name) / "19365-minobu-cho"
        self.text = self.work / "downloads" / "平成17年" / "平成17年第1回定例会.txt.gz"
        self.text.parent.mkdir(parents=True)
        self.pdf = self.work / "pdfs" / "平成17年" / "3107_平成17年第1回定例会.pdf"
        self.pdf.parent.mkdir(parents=True)
        self.pdf.write_bytes(b"%PDF-1.4")
        self.write(GARBLED)

    def write(self, body: str) -> None:
        self.header = f"平成17年\n平成17年第1回定例会\n出典: {URL}\n\n"
        self.text.write_bytes(gzip.compress((self.header + body).encode("utf-8")))

    def read(self) -> str:
        return gzip.decompress(self.text.read_bytes()).decode("utf-8")

    def run_with(self, body: str, dry_run: bool = False):
        with mock.patch.object(reread, "read_again", return_value=body):
            return reread.reread_one(self.work, dry_run)

    def test_readable_pdf_replaces_the_body_and_keeps_the_old_one(self) -> None:
        self.assertEqual(self.run_with(READABLE)["reread"], 1)
        self.assertEqual(self.read(), self.header + READABLE + "\n")
        kept = [path for path in (self.work / "_archive").rglob("*.txt.gz")]
        self.assertEqual(len(kept), 1)
        self.assertEqual(gzip.decompress(kept[0].read_bytes()).decode("utf-8"), self.header + GARBLED)
        # もう一度流しても、読めている本文には触らない。
        self.assertEqual(self.run_with("")["garbled"], 0)

    def test_dry_run_writes_nothing(self) -> None:
        self.assertEqual(self.run_with(READABLE, dry_run=True)["reread"], 1)
        self.assertEqual(self.read(), self.header + GARBLED)

    def test_unreadable_pdf_is_left_for_ocr(self) -> None:
        self.assertEqual(self.run_with("")["to_ocr"], 1)
        self.assertFalse(self.text.exists())
        self.assertEqual(len(list((self.work / "_archive").rglob("*.txt.gz"))), 1)

    def test_without_the_pdf_nothing_changes(self) -> None:
        self.pdf.unlink()
        self.assertEqual(self.run_with(READABLE)["no_pdf"], 1)
        self.assertEqual(self.read(), self.header + GARBLED)

    def test_the_recorded_url_finds_the_pdf_among_same_names(self) -> None:
        # 同じ年に同じ題名の PDF が 2 つある。
        self.pdf.with_name("9999_平成17年第1回定例会.pdf").write_bytes(b"%PDF-1.4")
        self.assertEqual(self.run_with(READABLE, dry_run=True)["no_pdf"], 1)
        with (self.work / "run_result_20260915_224740.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["title", "year", "url", "status", "output", "pdf", "error"])
            writer.writerow(["", "", URL, "saved_text", "", f"/workspace/work/gijiroku/19365-minobu-cho/pdfs/平成17年/{self.pdf.name}", ""])
        self.assertEqual(self.run_with(READABLE, dry_run=True)["reread"], 1)


if __name__ == "__main__":
    unittest.main()
