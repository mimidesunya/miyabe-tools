"""保存ファイル 1 件から作るレコードの、開催日・年・会議名・題名・種別（build_minutes_record）。

読み取りの細かい規則は minutes_meeting_day などの試験で見る。ここでは、取得時に付いた値と本文から
読んだ値のどちらを採るかと、原典 URL の照合が変わらないことを見る。
"""

from __future__ import annotations

import gzip
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scraped_source_records import build_minutes_record, classify_doc_type, parse_minutes_source_meta  # noqa: E402


ATTENDANCE = "出席議員（12名）\n１番　山田　太郎君　　２番　鈴木　花子君\n○議長（山田太郎君）　おはようございます。\n"


class RecordTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def record(self, rel: str, text: str, index: list[dict] | None = None):
        downloads = self.base / "downloads"
        path = downloads / f"{rel}.txt.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as handle:
            handle.write(text)
        index_path = self.base / "meetings_index.json"
        index_path.write_text(json.dumps(index or [], ensure_ascii=False), encoding="utf-8")
        found = build_minutes_record(path, downloads, parse_minutes_source_meta(index_path), "2026-12-25T00:00:00Z")
        self.assertIsNotNone(found)
        return found

    def test_year_only_name_is_filled_and_the_source_is_still_matched(self) -> None:
        # 新潟市（gijiroku.com）。照合は今までどおりの会議名で行い、公開する会議名だけを補う。
        record = self.record(
            "令和4年/文教常任/05月13日-01号",
            "05月13日-01号\n令和4年\n令和　４年文教常任委員会－05月13日-01号\n令和　４年文教常任委員会\n○委員長　開会します。\n",
            [{"title": "05月13日-01号", "year_label": "令和4年", "meeting_group": "文教常任", "url": "https://example.jp/view?FINO=12"}],
        )
        self.assertEqual(record.meeting_name, "令和 ４年文教常任委員会")
        self.assertEqual(record.title, "05月13日-01号")
        self.assertEqual(record.held_on, "2022-05-13")
        self.assertEqual(record.source_url, "https://example.jp/view?FINO=12")

    def test_enforcement_date_saved_as_the_meeting_day_is_dropped(self) -> None:
        # 下川町。条例の施行日 2016-01-01 が開催日になっていた。年ラベルは残る。
        record = self.record(
            "平成27年/議案審議",
            "平成27年\n議案審議\n開催日: 2016-01-01\nHeld-On: 2016-01-01\n出典: https://example.jp/27.12.18.pdf\n"
            + ATTENDANCE
            + "附則では、平成28年1月1日から施行することを規定するものです。\n",
        )
        self.assertIsNone(record.held_on)
        self.assertIsNone(record.month)
        self.assertEqual(record.year_label, "平成27年")

    def test_opening_day_of_the_session_is_replaced_by_the_sitting_day(self) -> None:
        # 府中町。3 日目の会議録に、会期の初日が付いていた。
        record = self.record(
            "平成27年/会議録(第3号)本文",
            "平成27年\n会議録(第3号)本文\n開催日: 2015-09-11\nHeld-On: 2015-09-11\n出典: https://example.jp/1289.pdf\n"
            "平成27年第4回府中町議会定例会\n会議録（第3号）\n1.開会年月日　平成27年9月11日（金）\n3.開議年月日　平成27年9月15日（火）\n"
            + ATTENDANCE,
        )
        self.assertEqual(record.held_on, "2015-09-15")
        self.assertEqual((record.gregorian_year, record.month, record.day), (2015, 9, 15))

    def test_day_in_the_title_is_never_replaced(self) -> None:
        # 上島町のように本文に会期の初日があっても、題名の月日を採る。
        record = self.record(
            "令和2年/03月23日-04号",
            "03月23日-04号\n令和2年第1回定例会\n令和2年\n開催日: 2020-03-23\nHeld-On: 2020-03-23\n令和2年3月5日 午前10時 開議\n" + ATTENDANCE,
        )
        self.assertEqual(record.held_on, "2020-03-23")

    def test_day_listed_by_a_minutes_system_is_trusted(self) -> None:
        # 会議録検索システムの一覧の日付は、発言の中に同じ日付が別の意味で出てきても疑わない。
        record = self.record(
            "令和6年/本会議",
            "本会議\n令和6年第1回定例会\n令和6年\n開催日: 2024-04-01\n出典: https://ssp.kaigiroku.net/tenant/x/MinuteView.html?council_id=1\n"
            + ATTENDANCE
            + "この条例は、令和6年4月1日から施行する。\n",
        )
        self.assertEqual(record.held_on, "2024-04-01")

    def test_year_of_the_listing_that_contradicts_the_heading(self) -> None:
        # 和木町。一覧の「平成29年」の下に 平成24年 の会議録が並ぶ。
        record = self.record(
            "平成29年/議事録-a1a739ce",
            "平成29年\n議事録\n出典: https://example.jp/1532.pdf\n平成24年第4回和木町議会定例会\n" + ATTENDANCE,
        )
        self.assertEqual(record.year_label, "平成24年")
        self.assertEqual(record.title, "平成24年第4回和木町議会定例会")

    def test_restored_body_that_lost_its_speakers(self) -> None:
        # 中間市「平成29年02月28日」。番号から戻した本文に字の欠けがあり、「○議長」も出席の欄も読めない。
        head = "日程案\n会期日程\n議案上程・提案理由説明\n議委員会項事査\n"
        spoken = "平取町議会臨時会を開会します。\n出席は成立いたします。\n提案理由の説明を求めます。\n税務課長。\nご覧ください。\n" * 3
        self.assertEqual(classify_doc_type("平成29年02月28日", head + spoken, restored=True), "minutes")
        spaced = "開 会 し ま す 。\n提 案 理 由 の 説 明 を 求 め ま す 。\n" * 6
        self.assertEqual(classify_doc_type("第5回平取町議会（臨時会）［5月26日］", head + spaced, restored=True), "minutes")
        # 文字化けから戻した議案は「である」で書かれているので、今までどおり分ける。
        bill = "提出者\n中間市議会議員\n中間市議会委員会条例の一部を次のように改正する。\n附則\nこの条例は、公布の日から施行する。\n議案第1号\n"
        self.assertEqual(classify_doc_type("中間市議会委員会条例の一部を改正する条例", bill, restored=True), "aux")

    def test_day_of_the_title_beats_the_day_of_approval(self) -> None:
        # 滝川市「第2回（5月29日）」に、起案した日の 2023-07-11 が付いていた。
        record = self.record(
            "令和5年/第2回（5月29日）",
            "第2回（5月29日）\n令和5年\nHeld-On: 2023-07-11\n第２回　経済建設常任委員会会議録\n令和5年7月11日決裁\n開催年月日　令和5年5月29日（月曜日）　開会 13時24分\n" + ATTENDANCE,
        )
        self.assertEqual(record.held_on, "2023-05-29")

    def test_question_list_is_not_minutes(self) -> None:
        record = self.record(
            "平成28年/一般質問表-709dc82b",
            "平成28年\n一般質問表\n出典: https://example.jp/6809.pdf\n一般質問表\n○松下善法\n１．防災対策について\n２．観光について\n",
        )
        self.assertEqual(record.doc_type, "aux")


if __name__ == "__main__":
    unittest.main()
