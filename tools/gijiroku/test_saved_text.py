"""読めない本文の見分けと、縦書きの 1 文字ごとの改行の直し。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.gijiroku import saved_text  # noqa: E402

HEAD = "令和5年\n第2回定例会\n出典: https://example.jp/a.pdf\n\n"


class GarbledTest(unittest.TestCase):
    def test_cid_numbers_are_garbled(self) -> None:
        # 身延町・まんのう町。フォントの中の番号が、そのまま字になっている。
        self.assertTrue(saved_text.garbled_parts(HEAD + "ฏ\u0a52\u0ce5 ୈճ ձఆྫ ձ Ͱ͢ɻ" * 40))

    def test_utf16_read_as_latin_is_garbled(self) -> None:
        # 湯前町。
        self.assertTrue(saved_text.garbled_parts(HEAD + "N\u00e4T\u008c\u00ff\u0015^t{,\u00ff\u0011V\u00de[\u009aO\u008bO\u001a" * 40))

    def test_normal_minutes_tables_and_short_texts_are_not(self) -> None:
        self.assertFalse(saved_text.garbled_parts(HEAD + "○議長（佐藤一郎君）　ただいまから会議を開きます。① ㎡ ㈱ ｶﾞｽ × ÷ ℃ ─── ■\n" * 40))
        self.assertFalse(saved_text.garbled_parts(HEAD + "1,234,567 △12,000 98.5% -\n" * 40))
        self.assertFalse(saved_text.garbled_parts(HEAD + "ฏ\u0a52"))


class OneCharPerLineTest(unittest.TestCase):
    def test_vertical_text_is_joined(self) -> None:
        # 草津町・五條市。空行は、縦書きの 1 行の終わり。
        spoken = ["○議長（宮﨑謹一君）これより会議を開きます。", "出席議員は10人です。", "日程第一、議案第三号を"]
        body = "\n\n".join("\n".join(line.replace("10", "X")).replace("X", "10") for line in spoken * 3)
        text = saved_text.join_one_char_lines(HEAD + body)
        self.assertTrue(text.startswith(HEAD))
        self.assertEqual(text[len(HEAD):].split("\n")[:3], spoken)

    def test_speaker_and_sentence_start_a_new_line(self) -> None:
        body = "\n".join("以上です。○議長（宮﨑君）よろしいですか。「はい」と呼ぶ者あり、異議なしと認めます。")
        lines = saved_text.join_one_char_lines(HEAD + body)[len(HEAD):].split("\n")
        self.assertEqual(lines[:3], ["以上です。", "○議長（宮﨑君）よろしいですか。", "「はい」と呼ぶ者あり、異議なしと認めます。"])

    def test_normal_text_is_left_alone(self) -> None:
        text = HEAD + "○議長　ただいまから本日の会議を開きます。\n異議なし\n" * 40
        self.assertEqual(saved_text.join_one_char_lines(text), text)


if __name__ == "__main__":
    unittest.main()
