"""文書番号の付け替えで壊れた会議録を、検索に出さない・開催日と原典を正す。

福岡市では、題名が「令和7年 生活環境委員会 06月16日」で中身が 2024年3月27日、という
会議録が 11,553 件検索に出ていた。43 自治体で 28,023 件（2026-12-24）。
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import build_opensearch_index as builder  # noqa: E402
from scraped_source_records import OTHER_MEETING_KIND, build_minutes_record, parse_minutes_source_meta  # noqa: E402

BASE = "https://www.city.example.dbsr.jp/index.php"
SPEECH = "◯委員長　ただいまから生活環境委員会を開会します。" + "所管の事務について説明を求めます。" * 60


def saved(title: str, date_line: str, number: str, section: str, key: str = "DocumentID") -> str:
    return (
        f"{title}\n生活環境委員会\n令和7年\n開催日: {date_line}\n"
        f"Source URL: {BASE}/2377789?Template=doc-one-frame&{key}={number}&VoiceType=onehit\n"
        f"List URL: {BASE}/2377789?Template=list&Cabinet=3&TermStart=1970-01-01&TermEnd=2026-12-31\n\n{section}\n"
    )


class RenumberedMinutesTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.downloads = Path(self._tmp.name) / "downloads"

    def write(self, name: str, text: str) -> Path:
        path = self.downloads / "令和7年" / "生活環境委員会" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def record(self, name: str, text: str, meta=None):
        return build_minutes_record(self.write(name, text), self.downloads, meta or {}, "2026-12-24T00:00:00Z")

    def test_the_text_of_another_meeting_is_not_listed(self) -> None:
        record = self.record(
            "06月16日－本文-b5a93d71.txt",
            saved("06月16日－本文", "令和7年6月16日", "10", f"2024年03月27日：令和６年生活環境委員会\n\n{SPEECH}"),
        )
        self.assertEqual(record.doc_type, OTHER_MEETING_KIND)
        self.assertIn(OTHER_MEETING_KIND, builder.INTENTIONAL_SOURCE_OUTCOMES)

    def test_the_source_link_is_the_list_of_that_day(self) -> None:
        record = self.record(
            "06月16日－本文.txt",
            saved("06月16日－本文", "令和7年6月16日", "10", f"2025年06月16日：令和７年生活環境委員会\n\n{SPEECH}"),
        )
        self.assertEqual(record.doc_type, "minutes")
        self.assertEqual(record.held_on, "2025-06-16")
        self.assertEqual(
            record.source_url,
            f"{BASE}/100000?Template=list&Cabinet=3&TermStart=2025-06-16&TermEnd=2025-06-16",
        )

    def test_another_date_in_the_text_does_not_become_the_meeting_date(self) -> None:
        # 本文が先の会議の日付に触れていると、そちらが開催日になっていた（千代田区・小金井市）。
        section = f"令和７年生活環境委員会　本文\n          2025-06-16\n------\n令和７年５月１日（木曜日）開会\n\n{SPEECH}"
        record = self.record("06月16日－本文.txt", saved("06月16日－本文", "2025年6月16日", "10", section, key="Id"))
        self.assertEqual(record.held_on, "2025-06-16")
        # 番号が付け替わっていない方式では、会議録を直接開く。
        self.assertIn("Id=10", record.source_url)

    def test_a_fiscal_year_label_is_corrected_by_the_stamp(self) -> None:
        section = f"令和６年度第４回定例会　本文\n          2025-01-24\n------\n\n{SPEECH}"
        record = self.record("01月24日－本文.txt", saved("01月24日－本文", "令和6年1月24日", "10", section, key="Id"))
        self.assertEqual((record.doc_type, record.held_on), ("minutes", "2025-01-24"))

    def test_the_day_list_is_used_once_the_number_has_moved(self) -> None:
        index = Path(self._tmp.name) / "meetings_index.json"
        index.write_text(
            '[{"title": "06月16日－本文", "year_label": "令和7年", "meeting_name": "生活環境委員会",'
            f' "url": "{BASE}/1?Template=document&Id=23"}}]',
            encoding="utf-8",
        )
        section = f"令和７年生活環境委員会　本文\n          2025-06-16\n------\n\n{SPEECH}"
        record = self.record(
            "06月16日－本文.txt",
            saved("06月16日－本文", "令和7年6月16日", "10", section, key="Id"),
            parse_minutes_source_meta(index),
        )
        self.assertIn("TermStart=2025-06-16", record.source_url)

    def test_a_committee_record_without_the_usual_marks_is_listed(self) -> None:
        # 島根県の全員協議会。議案の説明だけで、出席議員の欄も署名も無い。
        section = (
            "平成25年_全員協議会（11月20日）　　本文\n                2013-11-20\n------\n\n"
            "◯五百川議長\n\n　議会から説明を求めた事項について、執行部から説明を受けます。\n\n"
            "◯総務部長\n\n　議案第１号について、地方自治法の規定により提出するものです。" + "説明します。" * 100
        )
        record = self.record("11月20日－本文.txt", saved("11月20日－本文", "平成25年11月20日", "10", section))
        self.assertEqual(record.doc_type, "minutes")

    def test_a_committee_record_with_unnamed_questions_is_listed(self) -> None:
        # 西尾市の平成8年の委員会。質問する議員の名前を書かず「○　」で始める。
        section = (
            "1996-09-09：\n                平成８年　教育経済委員会　本文\n----\n\n"
            "１　議案第４２号　条例の一部を改正する条例の制定について\n\n○　名称のいわれを説明してほしい。\n\n"
            "文化振興課長　意味合いですが、" + "説明します。" * 100
        )
        record = self.record("09月09日－本文.txt", saved("09月09日－本文", "平成8年9月9日", "10", section))
        self.assertEqual(record.doc_type, "minutes")

    def test_the_same_day_of_the_year_before(self) -> None:
        name, date_line = "09月13日－本文", "令和5年9月13日"
        section = f"文書閲覧\n開催日: 2022-09-13\n\n{SPEECH}"
        alone = self.record(f"{name}-5cc5ddfb.txt", saved(name, date_line, "10", section))
        self.assertEqual((alone.doc_type, alone.held_on), ("minutes", "2022-09-13"))
        self.write(f"{name}.txt", saved(name, date_line, "20", section.replace("2022", "2023")))
        beside = self.record(f"{name}-5cc5ddfb.txt", saved(name, date_line, "10", section))
        self.assertEqual(beside.doc_type, OTHER_MEETING_KIND)

    def test_the_plain_name_is_kept_when_only_the_heading_differs(self) -> None:
        plain = self.write("06月16日－本文.txt", f"見出しのある方\n\n{SPEECH}")
        suffixed = self.write("06月16日－本文-c2b74230.txt", f"古い画面の見出し\n\n{SPEECH}")
        rel = "令和7年/生活環境委員会/"

        def read(path: Path) -> str:
            return path.read_text(encoding="utf-8")

        self.assertTrue(builder.repeats_plain_named_file(suffixed, rel + suffixed.name, read(suffixed), read))
        self.assertFalse(builder.repeats_plain_named_file(plain, rel + plain.name, read(plain), read))
        # 全文が同じ組は、これまでどおり先に読んだ方が残る。
        self.assertFalse(builder.repeats_plain_named_file(suffixed, rel + suffixed.name, read(plain), read))
        # 発言が違えば別の会議録である。
        self.assertFalse(
            builder.repeats_plain_named_file(suffixed, rel + suffixed.name, f"見出し\n\n{SPEECH}以上。", read)
        )


if __name__ == "__main__":
    unittest.main()
