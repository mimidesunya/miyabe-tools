#!/usr/bin/env python3
"""発言表示の画面ごと保存した会議録から、本文だけを読む。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import scraped_source_records as records  # noqa: E402

HEADER = "06月30日－本文\n６月定例会\n令和８年\n開催日: 令和８年6月30日\nSource URL: https://example.dbsr.jp/index.php/1?Template=document&DocumentID=2203\n\n令和８年６月定例会（第４日）　本文\n-----------------------------\n"


def viewer(speeches: str, *, start: str = "                ↓ 最初のヒットへ\n\n                （全 0 ヒット）\n", footer: str = "広島県議会") -> str:
    return (
        "発言者の表示切り替え\n\n                            全 3 発言 /\n                            ヒット 0 発言\n\n"
        "                            選択表示\n\n                    発言者一覧\n\n                            選択\n\n"
        "                                1\n                                :\n"
        "                                                                ◯議長（中本隆志君）\n\n"
        "                        ↑ 発言者の先頭へ\n\n    本文\n\n"
        f"{start}\n{speeches}\n            発言が指定されていません。\n\n    {footer}\n\n        ↑ 本文の先頭へ\n"
    )


SPEECHES = (
    "                    1:\n                    　　　　午前10時32分開議\n\n◯議長（中本隆志君）　これより会議を開きます。\n\n"
    "　　出席議員は次のとおり。\n        61\n\n"
    "                    2:\n                    ◯知事（湯﨑英彦君）　お答えします。\n\n"
    "                    3:\n                    ◯議長（中本隆志君）　散会いたします。\n"
)


class ViewerChromeTest(unittest.TestCase):
    def assert_clean(self, text: str) -> None:
        for word in ("選択表示", "発言者一覧", "ヒットへ", "先頭へ", "発言が指定されていません", "広島県議会"):
            self.assertNotIn(word, text)

    def test_only_the_speeches_are_left(self) -> None:
        text = records.strip_viewer_chrome(HEADER + viewer(SPEECHES))

        self.assert_clean(text)
        self.assertTrue(text.startswith("06月30日－本文\n"))
        self.assertIn("Source URL: https://example.dbsr.jp/", text)
        self.assertIn("\n午前10時32分開議\n\n◯議長（中本隆志君）　これより会議を開きます。", text)
        self.assertIn("\n◯知事（湯﨑英彦君）　お答えします。", text)
        self.assertTrue(text.endswith("◯議長（中本隆志君）　散会いたします。"))
        self.assertNotIn("1:", text)

    def test_numbers_in_the_text_are_kept(self) -> None:
        self.assertIn("\n        61\n", records.strip_viewer_chrome(HEADER + viewer(SPEECHES)))

    def test_every_meeting_in_one_file_is_read(self) -> None:
        # 島根県は同じ日の委員会が 1 つのファイルに続く。
        second = "総務委員会　本文\n---------\n" + viewer(SPEECHES.replace("散会", "閉会"))

        text = records.strip_viewer_chrome(HEADER + viewer(SPEECHES) + "\n" + second)

        self.assert_clean(text)
        self.assertIn("散会いたします。\n\n総務委員会　本文", text)
        self.assertTrue(text.endswith("閉会いたします。"))

    def test_hit_count_on_the_same_line(self) -> None:
        # 大和高田市は「↓ 最初のヒットへ（全 / 0 ヒット）」と折れる。
        text = records.strip_viewer_chrome(
            HEADER + viewer(SPEECHES, start="                ↓ 最初のヒットへ（全\n                0 ヒット）\n")
        )

        self.assert_clean(text)
        self.assertIn("午前10時32分開議", text)

    def test_other_minutes_are_untouched(self) -> None:
        plain = HEADER + "◯議長　発言者の表示切り替えについて。\n                    1:\n"
        self.assertEqual(records.strip_viewer_chrome(plain), plain)

    def test_a_frame_only_file_is_not_minutes(self) -> None:
        note = "\nこのページをご覧になるには、フレーム表示ができるブラウザが必要です。"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "令和８年" / "第１回定例会" / "03月26日－本文.txt"
            path.parent.mkdir(parents=True)
            path.write_text(HEADER + note, encoding="utf-8")
            empty = records.build_minutes_record(path, root, {}, "2026-12-24T00:00:00Z")
            path.write_text(HEADER + "◯議長　これより会議を開きます。" * 100 + note, encoding="utf-8")
            full = records.build_minutes_record(path, root, {}, "2026-12-24T00:00:00Z")

        self.assertEqual(empty.doc_type, "aux")
        self.assertEqual(full.doc_type, "minutes")


if __name__ == "__main__":
    unittest.main()
