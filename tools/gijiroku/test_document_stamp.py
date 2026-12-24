"""文書番号の付け替えで、別の会議の本文を掴んだことを見分ける。

形は本番のもの（福岡市・三鷹市・広島県・仙台市・西尾市・島根県、2026-12-24）。
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import document_stamp  # noqa: E402


class StampedDateTest(unittest.TestCase):
    def test_the_forms_used_by_the_sources(self) -> None:
        cases = {
            "2024年03月27日：令和６年生活環境委員会\n\n３月27日　午前11時45分　開会": "2024-03-27",
            "令和４年生活福祉保健委員会　本文\n                    2022-06-09\n-----": "2022-06-09",
            "仙台市議会会議録\n--------\n文書情報\n総務財政委員会　本文\n開催日: 1995-08-21\n文書中の発言: 6": "1995-08-21",
            "2026-01-07：\n                令和８年　経済建設部会　本文\n----": "2026-01-07",
        }
        for text, expected in cases.items():
            with self.subTest(expected=expected):
                self.assertEqual(document_stamp.stamped_date(text), expected)

    def test_a_date_inside_a_speech_is_not_the_stamp(self) -> None:
        text = "島根県議会の会議録検索\n-----\n午前10時７分開議\n◯議長　おはようございます。\n2004-06-10\n"
        self.assertEqual(document_stamp.stamped_date(text), "")

    def test_which_differences_mean_another_meeting(self) -> None:
        moving = "https://e.jp/index.php/1?DocumentID=77"
        fixed = "https://e.jp/index.php/1?Template=document&Id=9"
        cases = (
            ("2024-03-27", "2025-06-16", moving, True),
            ("2024-03-27", "2025-06-16", fixed, True),
            # 年度の見出しから組み立てた開催日は、年だけ 1 つずれる。
            ("2019-01-24", "2018-01-24", moving, False),
            # 仙台市。たまたま同じ月日の別の年の会議。
            ("2025-11-21", "1994-11-21", moving, True),
            # 千代田区。番号がずれない取得元では、一覧の見出しの年の方が誤り。
            ("2008-10-10", "2021-10-10", fixed, False),
            ("", "2025-06-16", moving, False),
            ("2024-03-27", "", moving, False),
        )
        for stamp, held_on, url, expected in cases:
            with self.subTest(stamp=stamp, held_on=held_on):
                self.assertEqual(document_stamp.is_other_day(stamp, held_on, url), expected)


class DayListUrlTest(unittest.TestCase):
    def test_only_the_cabinet_is_carried_over(self) -> None:
        self.assertEqual(
            document_stamp.day_list_url(
                "https://www.city.nishio.aichi.dbsr.jp/index.php/7332214?Template=list&Cabinet=28"
                "&ListOrder=ASC&QueryType=New&TermEnd=2026-12-31&TermStart=1970-01-01",
                "2023-02-02",
            ),
            "https://www.city.nishio.aichi.dbsr.jp/index.php/100000?Template=list&Cabinet=28"
            "&QueryType=New&TermStart=2023-02-02&TermEnd=2023-02-02",
        )

    def test_unusable_inputs_give_nothing(self) -> None:
        self.assertEqual(document_stamp.day_list_url("https://e.jp/index.php/1?Template=list", ""), "")
        self.assertEqual(document_stamp.day_list_url("https://e.jp/minutes.html", "2023-02-02"), "")

    def test_a_list_url_without_conditions_is_narrowed_by_date_only(self) -> None:
        expected = "https://e.jp/index.php/100000?Template=list&QueryType=new&TermStart=2023-02-02&TermEnd=2023-02-02"
        for url in ("https://e.jp/index.php/100000", "https://e.jp/index.php/7?Template=doc-one-frame&DocumentID=3"):
            with self.subTest(url=url):
                self.assertEqual(document_stamp.day_list_url(url, "2023-02-02"), expected)

    def test_numbers_that_can_be_reassigned(self) -> None:
        self.assertEqual(document_stamp.document_number("https://e.jp/index.php/1?DocumentID=77&x=1"), "77")
        self.assertEqual(document_stamp.document_number("https://e.jp/index.php/1?Template=document&Id=9"), "9")
        self.assertEqual(document_stamp.document_number("https://e.jp/index.php/1?VoiceExpand1=r07-0304_001"), "")
        self.assertTrue(document_stamp.is_session_numbered("https://e.jp/index.php/1?DocumentID=77"))
        self.assertFalse(document_stamp.is_session_numbered("https://e.jp/index.php/1?Template=document&Id=9"))


if __name__ == "__main__":
    unittest.main()
