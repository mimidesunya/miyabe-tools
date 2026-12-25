"""部首の字を普通の漢字にする。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kanji_forms import plain_kanji, without_old_radicals  # noqa: E402

DAY, MONTH, PEOPLE, DOOR, BLACK, BLUE, LONG = map(chr, (0x2F47, 0x2F49, 0x2EA0, 0x2F3E, 0x2FCA, 0x2ED8, 0x2ED1))


class KanjiFormsTest(unittest.TestCase):
    def test_radicals_become_the_words_people_search_for(self) -> None:
        self.assertEqual(plain_kanji(f"{DAY}本の市{PEOPLE}"), "日本の市民")
        self.assertEqual(plain_kanji(f"令和5年6{MONTH}1{DAY}"), "令和5年6月1日")
        # 決まった変換（NFKC）だけだと「戶籍」「黑字」になる。
        self.assertEqual(plain_kanji(f"{DOOR}籍 {BLACK}字 {BLUE}少年 {LONG}寿"), "戸籍 黒字 青少年 長寿")

    def test_old_forms_in_names_are_kept_unless_asked(self) -> None:
        self.assertEqual(plain_kanji("黑田議員"), "黑田議員")
        self.assertEqual(without_old_radicals("戶籍"), "戸籍")

    def test_ordinary_text_is_untouched(self) -> None:
        self.assertEqual(plain_kanji("市民の皆さん、会議を開きます。"), "市民の皆さん、会議を開きます。")


if __name__ == "__main__":
    unittest.main()
