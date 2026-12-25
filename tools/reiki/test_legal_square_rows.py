"""一覧の行から番号・公布日・保存名を読む。題名に「第○号」があっても番号と取り違えない。"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools" / "reiki" / "scrapers"), str(ROOT / "tools" / "reiki")]

import legal_square  # noqa: E402

# 小牧市（2026-12）。題名のセルに「第1号」がある。
KOMAKI = "小牧市第1号介護予防支援事業実施要綱"
KOMAKI_CELLS = [KOMAKI, "平成29年3月31日", "告示第60号", "介護保険課"]


class ReadRowTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.html = Path(self.directory.name)

    def test_number_is_not_taken_from_the_title(self):
        stem, date_text, number = legal_square.read_row(self.html, KOMAKI, KOMAKI_CELLS)
        self.assertEqual(number, "告示第60号")
        self.assertEqual(date_text, "平成29年3月31日")
        self.assertEqual(stem, legal_square.stem_for(KOMAKI, "告示第60号", "平成29年3月31日"))

    def test_date_is_not_taken_from_the_title(self):
        title = "平成28年4月14日の地震による災害の被災者に対する市税の減免に関する条例"
        _stem, date_text, number = legal_square.read_row(
            self.html, title, [title, "平成28年6月30日", "条例第25号", "税務課"]
        )
        self.assertEqual((date_text, number), ("平成28年6月30日", "条例第25号"))

    def test_file_saved_under_the_old_name_keeps_it(self):
        # 名前を変えると前のファイルが残り、同じ例規が二重に載る。
        old = legal_square.stem_for(KOMAKI, KOMAKI, "平成29年3月31日")
        (self.html / f"{old}.html").write_text("<div></div>", encoding="utf-8")
        stem, _date, number = legal_square.read_row(self.html, KOMAKI, KOMAKI_CELLS)
        self.assertEqual(stem, old)
        self.assertEqual(number, "告示第60号")

    def test_new_name_wins_when_both_exist(self):
        new = legal_square.stem_for(KOMAKI, "告示第60号", "平成29年3月31日")
        for stem in (new, legal_square.stem_for(KOMAKI, KOMAKI, "平成29年3月31日")):
            (self.html / f"{stem}.html").write_text("<div></div>", encoding="utf-8")
        self.assertEqual(legal_square.read_row(self.html, KOMAKI, KOMAKI_CELLS)[0], new)

    def test_ordinary_row_keeps_its_name(self):
        cells = ["小牧市行政手続条例", "平成9年3月28日", "条例第1号", "総務課"]
        stem, _date, _number = legal_square.read_row(self.html, cells[0], cells)
        self.assertEqual(stem, legal_square.stem_for("小牧市行政手続条例", "条例第1号", "平成9年3月28日"))

    def test_row_without_a_number_leaves_it_blank(self):
        self.assertEqual(legal_square.read_row(self.html, KOMAKI, [KOMAKI, "平成29年3月31日"])[2], "")


if __name__ == "__main__":
    unittest.main()
