"""会議名の補い（minutes_meeting_name）。年だけ・日付だけ・画面の言葉を、書いてある会議名に置き換える。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from minutes_meeting_name import (  # noqa: E402
    fill_meeting_name,
    is_year_only,
    meeting_name_in,
    name_weakness,
    readable_title,
)


class WeakNameTest(unittest.TestCase):
    def test_year_only(self) -> None:
        for name in ("令和4年", "平成２９年", "平成31年・令和元年", "令和元〔平成31〕年", "平成 3 年", "2022年度", "令和元(平成31)年"):
            self.assertTrue(is_year_only(name), name)
        for name in ("令和4年第1回定例会", "平成29年文教常任委員会", "決算", "", None):
            self.assertFalse(is_year_only(name), name)

    def test_kinds_of_weak_names(self) -> None:
        for name, kind in (
            (None, "empty"),
            ("令和4年", "year"),
            ("03月03日", "day"),
            ("12月6日会議録 [PDFファイル／300KB]", "day"),
            ("全ての", "word"),
            ("トップページ", "word"),
            ("〇日程第１会議録署名議員の指名 ･･･････ ５頁", "word"),
            ("3月10日（一般質問）", "note"),
            ("議事日程第1号", "note"),
        ):
            self.assertEqual(name_weakness(name), kind, name)

    def test_names_in_use_are_not_weak(self) -> None:
        for name in ("文教常任", "決算", "第2回定例会", "予算審査特別委員会（3月10日）", "平成２８年第４回定例会", "本会議"):
            self.assertEqual(name_weakness(name), "", name)


class FillTest(unittest.TestCase):
    def test_a_good_name_is_never_touched(self) -> None:
        body = "05月13日\n令和4年\n令和４年文教常任委員会－05月13日-01号\n令和４年文教常任委員会\n"
        self.assertEqual(fill_meeting_name("第2回定例会", title="05月13日-01号", text=body), "第2回定例会")

    def test_gijiroku_com_heading_pair(self) -> None:
        # 新潟市・世田谷区。2 行目が「令和4年」で、本文は「会議名－題名／会議名」で始まる。
        body = "05月13日-01号\n令和4年\n出典: https://example.jp/x\n令和　４年文教常任委員会－05月13日-01号\n令和　４年文教常任委員会\n"
        self.assertEqual(fill_meeting_name("令和4年", title="05月13日-01号", text=body), "令和 ４年文教常任委員会")

    def test_dbsr_document_heading(self) -> None:
        # 神戸市・碧南市・南房総市。「○○ 本文」の行が会議の名前。何日目・日程の番号は落とす。
        for line, name in (
            ("令和３年未来都市創造に関する特別委員会　本文", "令和３年未来都市創造に関する特別委員会"),
            ("2015年12月08日：平成27年第６回定例会（第４日）　　本文", "平成27年第６回定例会"),
            ("文書閲覧 平成26年第２回定例会（第４号） 本文 |", "平成26年第２回定例会"),
        ):
            body = f"01月13日－本文\n全ての\n出典: https://example.jp/x\n{line}\n2021-01-13\n"
            self.assertEqual(fill_meeting_name("01月13日", title="01月13日－本文", text=body), name)

    def test_meeting_directory_and_listing_are_the_last_resort(self) -> None:
        self.assertEqual(fill_meeting_name("令和4年", title="05月13日-01号", text="", meeting_dir="文教常任"), "文教常任")
        self.assertEqual(fill_meeting_name("令和4年", title="05月13日-01号", text="", hint="決算特別委員会"), "決算特別委員会")
        for word in ("全ての", "トップページ", "不明", "会議録", "None", "令和4年"):
            self.assertIsNone(fill_meeting_name("03月03日", title="03月03日", text="", hint=word, meeting_dir=word), word)

    def test_nothing_written_means_no_name(self) -> None:
        # 年は会議の名前ではない。見つからなければ空にする。注記つきのものは残す。
        self.assertIsNone(fill_meeting_name("令和4年", title="会議録", text="発言が続きます。\n"))
        self.assertEqual(fill_meeting_name("3月10日（一般質問）", title="", text=""), "3月10日（一般質問）")

    def test_name_only_in_the_words_of_the_chair(self) -> None:
        # 朝倉市。見出しが無く、議長の言葉に回数つきの名前がある。
        body = "会議録\n○議長　これより平成24年第３回朝倉市議会臨時会を開会し、直ちに会議を開きます。\n"
        self.assertEqual(fill_meeting_name("平成24年", title="会議録", text=body), "平成24年第3回朝倉市議会臨時会")


class NameInLineTest(unittest.TestCase):
    def test_names(self) -> None:
        for line, name in (
            ("平成２８年第４回定例会会議録（第２号）", "平成２８年第４回定例会"),
            ("令和７年第４回（定例会）", "令和７年第４回定例会"),
            ("令和７年壱岐市議会定例会９月会議会議録", "令和７年壱岐市議会定例会９月会議"),
            ("１．令和４年第２回郡上市議会臨時会議事日程（第１日）", "令和４年第２回郡上市議会臨時会"),
            ("小城市議会会議録：平成25年小城市議会（８月）第３回臨時会会議録 目次", "平成25年小城市議会（８月）第３回臨時会"),
        ):
            self.assertEqual(meeting_name_in(line), name)

    def test_sentences_and_cut_off_names(self) -> None:
        for line in (
            "委員長ただいまの出席委員数は９名であり 、 定足数に達しておりますので 、 議会予算審議特別委員会",
            "議会運営委員長（大西功君） 令和5年下川町議会定例会",
            "報編集特別委員会",
            "定例会定例会",
            "特別委員会",
            "教育委員会",
            "議案第５号 委員会条例の一部改正について",
        ):
            self.assertEqual(meeting_name_in(line), "", line)


    def test_lines_that_are_not_names(self) -> None:
        # 松前町（北海道）・大津町・奥尻町・栗山町・松前町（愛媛）。
        for line in ("12定例会12定例会", "【目次】", "2018（平成30）年5月", "議会が住民に信頼され民 主的なまちづくり定例会", "かく収集できるよう２つの常任委員会"):
            self.assertEqual(fill_meeting_name("令和4年", title="会議録", text=line + "\n"), None, line)


class ReadableTitleTest(unittest.TestCase):
    def test_screen_words_are_replaced_by_the_heading(self) -> None:
        # 由仁町「PDF資料」、玉川村・釧路町「会議録」。
        body = "令和７年\nPDF資料\n出典: https://example.jp/x.pdf\n令和７年由仁町議会第３回定例会 第２号\n"
        self.assertEqual(readable_title("PDF資料", meeting_name=None, text=body), "令和７年由仁町議会第３回定例会 第２号")
        self.assertEqual(readable_title("会議録", meeting_name="令和６年３月玉川村議会定例会", text=""), "令和６年３月玉川村議会定例会")

    def test_agenda_line_from_the_contents(self) -> None:
        # 五所川原市。目次の行が題名になっていた（第34ラウンドの宿題）。名前が無ければ保存名へ戻す。
        line = "〇日程第１会議録署名議員の指名 ･･････････ ５頁"
        self.assertEqual(readable_title(line, meeting_name=None, text="", saved_title="会議録 (300KB)"), "会議録")
        self.assertEqual(readable_title(line, meeting_name="第1回臨時会", text="", saved_title="会議録 (300KB)"), "第1回臨時会")

    def test_year_and_month_written_as_a_day(self) -> None:
        # 小野町。町の頁の「2月10日…」は、令和 2 年 10 月の会議。
        for title, held_on, expected in (
            ("2月10日議案の上程、説明、採決など", "2020-10-19", "令和2年10月 議案の上程、説明、採決など"),
            ("2月2日議案の上程、説明、採決など", "2020-02-19", "令和2年2月 議案の上程、説明、採決など"),
            ("2月10日本会議", "2020-02-10", "2月10日本会議"),  # 月日として合っている
            ("3月4日本会議", "2020-03-05", "3月4日本会議"),  # 1 日ずれているだけ
            ("2月10日", "2020-10-19", "2月10日"),
        ):
            self.assertEqual(readable_title(title, meeting_name=None, text="", held_on=held_on), expected)

    def test_other_titles_stay(self) -> None:
        body = "平成25年第4回定例会会議録\n"
        for title in ("03月11日-01号", "第２日目", "一般質問 山田議員", "61"):
            self.assertEqual(readable_title(title, meeting_name="平成25年第4回定例会", text=body), title)


if __name__ == "__main__":
    unittest.main()
