import unittest
from datetime import date

from tools.search import scraped_source_records


class ExtractHeldOnTest(unittest.TestCase):
    def test_explicit_iso_metadata_is_preserved(self) -> None:
        held_on, year, month, day = scraped_source_records.extract_held_on(
            "会議録\nHeld-On: 2026-02-24\nSource URL: https://example.test/",
            "会議録",
            None,
        )

        self.assertEqual((held_on, year, month, day), ("2026-02-24", 2026, 2, 24))

class FutureMinutesDateTest(unittest.TestCase):
    def test_future_date_is_rejected(self) -> None:
        self.assertIsNone(
            scraped_source_records.accept_minutes_date(
                "令和8年8月20日", 2027, 8, 19, "sample", today=date(2026, 8, 6)
            )
        )

    def test_today_is_accepted(self) -> None:
        self.assertEqual(
            scraped_source_records.accept_minutes_date(
                "令和8年8月6日", 2026, 8, 6, "sample", today=date(2026, 8, 6)
            ),
            ("2026-08-06", 2026, 8, 6),
        )

    def test_impossible_date_is_rejected(self) -> None:
        self.assertIsNone(
            scraped_source_records.accept_minutes_date(
                "2026年2月30日", 2026, 2, 30, "sample", today=date(2026, 8, 6)
            )
        )


class ClassifyDocTypeTest(unittest.TestCase):
    def test_title_ending_with_toc_is_toc(self) -> None:
        self.assertEqual(scraped_source_records.classify_doc_type("3月定例会－目次", "短い本文"), "toc")

    def test_short_document_with_toc_marker_is_toc(self) -> None:
        text = "会議録目次" + chr(10) + "第1 会議録署名議員の指名" + chr(10) + ("項目" + chr(10)) * 100
        self.assertEqual(scraped_source_records.classify_doc_type("3月定例会", text), "toc")

    def test_a_day_filed_under_its_first_sheet_is_minutes(self) -> None:
        # 入善町。1 日分をまとめた文書の題名が、先頭の「目次」「名簿」になっている。
        day = "◯議長（野島 浩君）　これより本日の日程に入ります。\n◯１番（田中君）　質問します。\nお答えください。\n" * 5
        for title, shown in (
            ("09月02日－定例会 目次", "09月02日－定例会"),
            ("12月09日－名簿", "12月09日－本文"),
        ):
            kind = scraped_source_records.classify_doc_type(title, day, from_minutes_system=True)
            self.assertEqual(kind, "minutes", title)
            self.assertEqual(scraped_source_records.title_of_spoken_record(title), shown)
        self.assertEqual(scraped_source_records.title_of_spoken_record("目次"), "目次")
        for title in ("議会広報常任委員会(10月30日)", "議会だより編集委員会", "（資料）", "【6月3日】本会議（表紙・上程・提案説明等）《本文》"):
            self.assertEqual(scraped_source_records.classify_doc_type(title, day), "minutes", title)
        for title in ("議会だよりを更新しました（8月号）", "議会だより第132号（令和3年6月1日発行）"):
            self.assertEqual(scraped_source_records.classify_doc_type(title, day), "aux", title)
        # 本物の目次と名簿には、議長の行も話し言葉も続かない。
        sheet = "○議事日程\n○出席議員\n○議長の報告\n○会議録署名議員の指名\n" * 30
        self.assertEqual(scraped_source_records.classify_doc_type("09月02日－定例会 目次", sheet, from_minutes_system=True), "toc")
        self.assertEqual(scraped_source_records.classify_doc_type("12月09日－名簿", sheet, from_minutes_system=True), "aux")

    def test_long_body_with_leading_toc_is_minutes(self) -> None:
        # 本文の冒頭に目次を載せる会議録がある。全体を目次扱いしない。
        body = "◯議長　ただいまから本日の会議を開きます。" + chr(10)
        text = "会議録目次" + chr(10) + body * 3000
        self.assertGreater(len(text), scraped_source_records.TOC_TEXT_MAX_LENGTH)
        self.assertEqual(scraped_source_records.classify_doc_type("3月定例会", text), "minutes")


if __name__ == "__main__":
    unittest.main()
