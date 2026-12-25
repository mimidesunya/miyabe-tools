"""会議録の開催日の読み取り（minutes_meeting_day）。書き方の実例と、付けてはいけない日付の実例。

見本はどれも取得元の書き方をそのまま短くしたもの。**付けてはいけない側の試験を消さないこと。**
間違った日付は、空より悪い。
"""

from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from minutes_meeting_day import (  # noqa: E402
    find_meeting_day,
    is_another_day,
    meeting_year_label,
    session_heading_label,
    url_years,
)


ATTENDANCE = "出席議員（12名）\n１番　山田　太郎君　　２番　鈴木　花子君\n○議長（山田太郎君）　おはようございます。\n"


def day_of(text: str, **kwargs: object) -> str | None:
    kwargs.setdefault("today", date(2026, 12, 25))
    found = find_meeting_day(text, **kwargs)  # type: ignore[arg-type]
    return found.held_on if found else None


class ReadsTheMeetingDayTest(unittest.TestCase):
    def test_one_day_session_written_as_opened_and_closed(self) -> None:
        # 飯綱町。題名は「会議録」で、表紙の括弧だけに月日がある（第48ラウンドの宿題）。
        text = "令和元年第４回臨時会（１０月９日開会・閉会）\n飯綱町議会会議録\n令和元年第４回飯綱町議会臨時会会議録目次\n" + ATTENDANCE
        self.assertEqual(day_of(text, title="会議録"), "2019-10-09")

    def test_day_number_with_month_and_day_takes_the_year_of_the_session(self) -> None:
        # 隠岐の島町・南伊豆町。号や何日目の日付に年が無く、年は会議の名前の側にある。
        text = "平成１４年９月南伊豆町議会定例会会議録\n第 １ 日（９月６日）\n" + ATTENDANCE
        self.assertEqual(day_of(text), "2002-09-06")

    def test_question_date_of_shizuoka(self) -> None:
        text = "教育長\n令和5年12月静岡県議会定例会\n質問日：\n2023/12/12\n会派名：\n"
        self.assertEqual(day_of(text), "2023-12-12")

    def test_weekday_decides_the_fiscal_year(self) -> None:
        # 栃木県。年ラベルが「令和3年度」で、2月25日（金）は翌年の2022年。
        text = "栃木県議会会議録\n2月25日（金曜日）午前10時開議\n" + ATTENDANCE
        self.assertEqual(day_of(text, labels=["令和3年度"]), "2022-02-25")

    def test_western_year(self) -> None:
        # 多度津町。
        text = "多度津町議会定例会会議録\n2014年(平成26年)3月11日　午前9時 開議\n" + ATTENDANCE
        self.assertEqual(day_of(text), "2014-03-11")

    def test_first_day_is_read_from_the_schedule_read_aloud(self) -> None:
        # 和歌山県美浜町。開いた日はどこにも書いておらず、事務局長の読み上げる会期予定表の頭が初日。
        def minutes(day: int, weekday: str = "金") -> str:
            return (
                f"令和８年美浜町議会第３回定例会（第{day}日）\n4\n午前九時〇〇分開会\n" + ATTENDANCE
                + f"令和８年美浜町議会第３回定例会会期予定表。\n９月１１日{weekday}曜日、本会議\n１番、会議録署名議員の指名\n"
            )

        self.assertEqual(day_of(minutes(1)), "2026-09-11")
        self.assertIsNone(day_of(minutes(2)))
        self.assertIsNone(day_of(minutes(1, "木")))

    def test_vertical_text_split_into_single_characters(self) -> None:
        # 五條市。縦書きの日付が 1 字ずつ行になっている。
        text = "五條市議会会議録\n" + "\n".join("令和四年二月三日") + "\n午前十時開議\n" + ATTENDANCE
        self.assertEqual(day_of(text), "2022-02-03")

    def test_day_in_the_title_takes_the_year_from_the_heading(self) -> None:
        # 八峰町・御代田町。題名に月日だけがある。
        text = "平成23年第4回御代田町議会定例会会議録\n" + ATTENDANCE
        self.assertEqual(day_of(text, title="一般質問（12月5日）"), "2011-12-05")

    def test_sitting_day_beats_the_opening_day_of_the_session(self) -> None:
        # 府中町は「開会年月日」に会期の初日、「開議年月日」にその日を書く。阿蘇市・大町町も同じ形。
        text = (
            "平成27年第4回府中町議会定例会\n会議録（第3号）\n1.開会年月日　平成27年9月11日（金）\n"
            "2.招集の場所　府中町議会議事堂\n3.開議年月日　平成27年9月15日（火）\n" + ATTENDANCE
        )
        found = find_meeting_day(text, today=date(2026, 12, 25))
        self.assertEqual(found.held_on, "2015-09-15")
        self.assertTrue(found.certain)
        aso = "第2回阿蘇市議会会議録\n1.平成29年6月2日 午前10時00分 招集\n2.平成29年6月15日 午前10時00分 開議\n" + ATTENDANCE
        self.assertEqual(day_of(aso), "2017-06-15")


    def test_page_number_above_the_day_is_not_a_label(self) -> None:
        # 江田島市・坂城町・和木町。頁の番号「-1-」の下に日付があると、「～」の続きとみて捨てていた。
        etajima = "2月26日(第1日)\n- 1 -\n2月26日（火）第1日 午前10時00分開議\n" + ATTENDANCE
        url = "https://www.city.etajima.hiroshima.jp/cms/files/uploads/江田島市平成31年第１回定例会H310226.pdf"
        self.assertEqual(day_of(etajima, source_url=url), "2019-02-26")
        # 年ラベルが 平成16年 でも、曜日の合わない年は付けない。
        self.assertIsNone(day_of(etajima, labels=["平成16年"]))
        waki = "- 1 -\n平成17年10月6日(木) 午前9時から和木町役場議事堂において、第4\n回和木町議会定例会を再開する。\n" + ATTENDANCE
        self.assertEqual(day_of(waki), "2005-10-06")


    def test_wrong_weekday_with_the_day_in_the_title(self) -> None:
        # 川崎市。令和2年1月23日は木曜で、取得元が「（金）」と書き間違えている。題名の月日と年が合えば採る。
        text = "令和　２年　１月まちづくり委員会\n日時　令和２年１月２３日（金）　午前１０時００分開会\n" + ATTENDANCE
        self.assertEqual(day_of(text, title="01月23日-01号", labels=["令和2年"]), "2020-01-23")
        # 安堵町「第1日（5月8日）」。平成27年5月8日は金曜。
        text = "平成27年第1回安堵町議会臨時会会議録\n平成27年5月8日（水）\n" + ATTENDANCE
        self.assertEqual(day_of(text, title="第1日（5月8日）", labels=["平成27年"]), "2015-05-08")

    def test_wrong_weekday_with_the_hour_of_opening(self) -> None:
        # 釧路町。題名に月日が無くても、開議の時刻が並び、年が見出しと合えば採る。
        text = "平成３１年第２回釧路町議会臨時会会議録（第１号）\n平成３１年４月２５日（水曜日）　午前１０時００分　開議\n" + ATTENDANCE
        self.assertEqual(day_of(text, labels=["平成31年"]), "2019-04-25")

    def test_year_from_the_weekday_when_no_year_is_written(self) -> None:
        # 江田島市。見出しに年が無い。曜日の合う年を、本文が話している年の前後から選ぶ。
        head = "12月13日（第1日）\n-1-\n12月13日（木）　第1日　午前10時00分　開議\n" + ATTENDANCE
        text = head + "平成24年度江田島市一般会計補正予算\n平成24年10月に実施しました。\n平成25年4月から始めます。\n"
        self.assertEqual(day_of(text, title="第5回定例会会議録(1日目・PDF703KB)"), "2012-12-13")

    def test_era_letter_in_the_heading(self) -> None:
        # 飛騨市。頁の頭が「R5.9.13」で、題名は質問の件名だけ。
        text = "第3回定例会（一般質問・1日目）R5.9.13\n1/17\n〔10番　野村勝憲　登壇〕\n○10番（野村勝憲）\nそれでは通告に従い質問します。\n"
        self.assertEqual(day_of(text, title="1 観光対策について"), "2023-09-13")

    def test_opening_of_the_session_told_in_a_report(self) -> None:
        # 由仁町の第2号。委員長報告の「9月10日開会の第3回定例会において」は、この会議録の日ではない。
        text = "令和6年由仁町議会第3回定例会第2号\n令和6年9月18日（水）\n" + ATTENDANCE + "令和6年9月10日開会の第3回定例会におい\n"
        self.assertEqual(day_of(text, title="PDF資料"), "2024-09-18")

    def test_day_of_the_title_with_the_same_day_in_the_convocation(self) -> None:
        # 知立市。招集の欄にしか年が無く、曜日も書き間違えているが、題名の月日と同じ日である。
        text = "平成28年知立市議会6月定例会予算・決算委員会\n1.招集年月日　平成28年6月28日（水）午前10時\n" + ATTENDANCE
        self.assertEqual(day_of(text, title="予算・決算委員会（ 6月28日）", labels=["平成28年"]), "2016-06-28")

    def test_missing_character_before_the_weekday(self) -> None:
        # 八郎潟町「令和元年12月10(火)」。
        text = "令和元年八郎潟町議会12月定例会会議録\n第1日目 令和元年12月10(火)\n" + ATTENDANCE
        self.assertEqual(day_of(text), "2019-12-10")


class DoesNotGuessTest(unittest.TestCase):
    def test_days_in_a_report_are_not_the_meeting_day(self) -> None:
        # 真室川町。議会運営委員会を開いた日を、委員長が報告している。加美町は震災の日を振り返っている。
        for line in ("さる5月27日 午前10時から302会議室において議会運営委員5人の出席のもと、", "忘れもしない、\n3月11日 午後2時46分"):
            text = "平成25年第2回真室川町議会定例会\n" + ATTENDANCE + line + "\n"
            self.assertIsNone(day_of(text), line)

    def test_schedule_of_a_long_session(self) -> None:
        # 鞍手町「3月議会全議事録」・長野県高山村。会期日程の表の行を、その会議録の日にしない。
        kurate = (
            "平成23年第2回鞍手町議会定例会会期日程\n会期 3月2日(水)から17日(木)まで16日間\n月日 曜日 会議名 開議時刻\n"
            "3月2日 水 本会議 13時 開会・議案上程\n3日 木\n" + ATTENDANCE
        )
        self.assertIsNone(day_of(kurate))
        rows = "提案説明\n質疑応答\n討論採決\n委員長報告\n" * 4
        takayama = "高山村議会9月定例会会議録\n令和3年8月26日開会\n令和3年9月10日閉会\n第1日 8月26日 木 午前10時\n" + rows + "第7日 9月1日 水\n" + ATTENDANCE
        self.assertIsNone(day_of(takayama))

    def test_reports_that_cover_a_whole_session(self) -> None:
        # 尼崎市の議会報。
        text = "平成11年6月議会報(343回)\n(第1日)\n6月8日午前10時35分開会。\n(第2日)\n議長\n△議会運営委員会\n6月1日\n出席委員\n"
        self.assertIsNone(day_of(text, title="第10回市議会定例会"))
        self.assertIsNone(day_of("平成17年1・2月議会報(第386回)\n△議会運営委員会\n1月13日\n出席委員\n", title="議会報"))

    def test_two_meetings_bound_together(self) -> None:
        # 宇検村。
        text = (
            "令和8年第1回臨時会 第3回定例会\n令和8年9月7日開会\n令和8年9月16日閉会\n令和8年8月5日開会\n令和8年8月5日閉会\n"
            "令和8年8月5日(水曜日) 午前9時30分開議\n" + ATTENDANCE
        )
        self.assertIsNone(day_of(text))

    def test_notice_with_two_question_days(self) -> None:
        # 福島県金山町。前の行が文でも、年と曜日のそろった日付は 2 日とも数える。
        text = (
            "定例会一般質問\n質問内容は次のとおりです。\n令和5年3月13日（月曜日）午後1時より\n議席番号 質問事項\n"
            "令和5年3月14日（火曜日）午前10時より\n議席番号 質問事項\n"
        )
        self.assertIsNone(day_of(text))

    def test_a_whole_session_in_one_file_has_no_single_day(self) -> None:
        # 壱岐市「全ページ・一括表示」、熊野市「12月議会」。目次に日が並ぶ。
        for text in (
            "平成22年第3回壱岐市議会定例会会議録目次\n第1日（9月2日 木曜日）\n議事日程表（第1号）…7\n"
            "第2日（9月6日 月曜日）\n議事日程表（第2号）…30\n" + ATTENDANCE,
            "平成17年12月熊野市議会定例会会議録目次\n第1日目（12月5日）\n出席議員…1\n第2日目（12月12日）\n" + ATTENDANCE,
        ):
            self.assertIsNone(day_of(text))

    def test_later_days_far_down_the_text_are_seen(self) -> None:
        text = "平成15年3月南伊豆町議会定例会会議録\n第1日（3月10日）\n" + ATTENDANCE + "発言の行です。\n" * 3000 + "第2日（3月14日）\n"
        self.assertIsNone(day_of(text))

    def test_notice_and_closing_days_are_not_the_meeting_day(self) -> None:
        text = "南越前町議会定例会会議録\n招集の告示　令和8年2月3日　南越前町告示第8号\n閉会　令和8年3月19日\n" + ATTENDANCE
        self.assertIsNone(day_of(text))

    def test_weekday_that_does_not_match_is_not_used(self) -> None:
        # 2月25日（金）は 2021 年ではない。
        text = "第1回定例会会議録\n2月25日（金）午前10時開議\n" + ATTENDANCE
        self.assertIsNone(day_of(text, labels=["令和5年"]))

    def test_wrong_weekday_without_any_other_support(self) -> None:
        # 開議の時刻も題名の月日も無い日付は、曜日が合わなければ今までどおり使わない。
        text = "令和5年第2回八雲町議会定例会会議録\n令和5年6月13日（木）\n" + ATTENDANCE
        self.assertIsNone(day_of(text))
        # 年が見出しと合わないもの。更別村の表紙は 1 年ずれている。
        text = "平成26年第2回更別村議会臨時会会議録\n平成25年5月8日（金）　午前10時00分　開議\n" + ATTENDANCE
        self.assertIsNone(day_of(text))

    def test_coming_meetings_told_in_a_report(self) -> None:
        # 美浜町（福井）の全員協議会。話の中の「6月8日午前10時から」は、これからの委員会の予定。
        text = "（開会宣言 午前9:56）\n○議長　協議に入ります。\n" + "委員会の会議の結果を報告いたします。\n" * 20 + "6月8日午前10時から総務文教常任委員会、\n" + ATTENDANCE
        self.assertIsNone(day_of(text, title="１日目全協（５／３１）", labels=["令和4年"]))

    def test_weekday_of_the_neighbouring_year(self) -> None:
        # 江田島市。平成23年3月18日は金曜なのに「（木）」と書く。平成22年の曜日に合うが、本文は平成23年度の予算ばかり。
        text = "3月18日（第4日）\n3月18日（木）　第4日　午前10時00分　開議\n" + ATTENDANCE
        text += "平成23年度江田島市一般会計予算\n" * 12 + "平成22年4月\n" * 2
        self.assertIsNone(day_of(text))
        # 士幌町「令和元年…9月13日(木曜日)」。年が書いてあれば、曜日から別の年（2018年）を選ばない。
        text = "令和元年士幌町議会第3回定例会会議録\n1　議事日程第3号　9月13日(木曜日)　午後3時00分開会\n" + ATTENDANCE + "平成30年度士幌町一般会計決算\n" * 9
        self.assertNotEqual(day_of(text), "2018-09-13")

    def test_schedule_table_with_the_weekday_in_brackets(self) -> None:
        # 小樽市。会期の全部を 1 つの PDF に綴じ、頭の会期日程が「月日（曜日）」で始まる。
        text = "平成13年\n小樽市議会会議録\n第2回定例会\n会期　6月11日～6月28日（18日間）\n月日（曜日）　本会議　委員会\n6月11日（月）提案説明\n12日（火）休会\n15日（金）会派代表質問\n"
        self.assertIsNone(day_of(text + ATTENDANCE + "平成13年度\n" * 5))

    def test_title_with_several_days(self) -> None:
        # 板倉町。
        self.assertIsNone(day_of("平成30年 板倉町議会会議録\n" + ATTENDANCE, title="本会議（5月7日、5月26日、6月2日）"))

    def test_url_numbers_that_can_be_read_two_ways(self) -> None:
        # 長与町 `200312` は 2020-03-12 とも 2003年12月 とも読める。六戸町 `190605` は 1906年 ではない。
        self.assertEqual(url_years("https://webtown.nagayo.jp/kaigiroku/200312.pdf"), [])
        self.assertEqual(url_years("https://www.town.rokunohe.aomori.jp/file/190605_kaigi.pdf"), [])
        # CMS の置き場の年月は、載せた日である。
        self.assertEqual(url_years("https://example.jp/wp-content/uploads/2023/05/gikai.pdf"), [])

    def test_restored_digits_need_support(self) -> None:
        # 文字化けから戻した本文は数字の並びが乱れる（あわら市の「2月12日」は 21日）。曜日が無ければ使わない。
        text = "平成16年度 第2回あわら市議会臨時会会議録\n平成16年2月12日 午前9時開議\n" + ATTENDANCE
        self.assertIsNone(day_of(text, shaky_digits=True))
        self.assertEqual(day_of(text), "2004-02-12")

    def test_a_document_without_any_sign_of_a_meeting(self) -> None:
        self.assertIsNone(day_of("令和6年度の主な事業\n6月10日（月）午前10時\n受付場所　役場1階\n"))


class AnotherDayTest(unittest.TestCase):
    """取得時に付いた開催日が、本文では別の意味の日付としてしか出てこないとき。"""

    def test_dates_that_belong_to_something_else(self) -> None:
        body = "一般質問\n" + ATTENDANCE
        for held_on, line in (
            ("2015-09-09", "本題に入る前に、平成27年9月9日に発生しました関東・東北豪雨から丸２年がたとうとしています。"),
            ("2016-01-01", "附則では、平成28年1月1日から施行することを規定するものです。"),
            ("2021-08-12", "決裁期日　令和3年8月12日（木）"),
            ("2011-12-12", "閉会　平成23年12月12日 午前10時24分"),
            ("2014-04-01", "平成26年4月1日現在の当町の人口は7,387人であります。"),
        ):
            self.assertTrue(is_another_day(held_on, body + line + "\n"), line)

    def test_a_date_broken_across_lines_is_still_the_enforcement_day(self) -> None:
        # 和歌山県美浜町。PDF の行の折り返しが、日付の途中に来る。
        body = "一般質問\n" + ATTENDANCE + "法律が平成２７年１２月２５日に公布され、平成２８年１\n月１日から施行されることになりました。\n"
        self.assertTrue(is_another_day("2016-01-01", body))
        self.assertFalse(is_another_day("2016-01-01", body + "次の会議は１\n月１日に開きます。\n"))

    def test_days_written_as_the_meeting_day_are_kept(self) -> None:
        for held_on, text in (
            ("2024-03-05", "招集年月日　令和6年3月5日\n" + ATTENDANCE),
            ("2025-12-11", "○開会期日　令和7年12月11日 午前9時00分\n" + ATTENDANCE),
            ("2016-09-01", ATTENDANCE + "今日は9月1日、防災の日ということで、\n"),
        ):
            self.assertFalse(is_another_day(held_on, text), text)

    def test_a_day_the_body_never_mentions_is_trusted(self) -> None:
        # 一覧の頁から読んだ日。本文に無くても疑わない。
        self.assertFalse(is_another_day("2024-03-05", ATTENDANCE))

    def test_a_day_in_the_title_or_the_url_is_trusted(self) -> None:
        line = ATTENDANCE + "この条例は、令和6年4月1日から施行する。\n"
        self.assertTrue(is_another_day("2024-04-01", line))
        self.assertFalse(is_another_day("2024-04-01", line, title="第1回臨時会（4月1日）"))
        self.assertFalse(is_another_day("2024-04-01", line, source="令和6年/x.txt.gz /gikai/060401.pdf"))


class YearLabelTest(unittest.TestCase):
    def test_year_in_the_heading(self) -> None:
        # 松崎町。一覧に年が無い。
        text = "平成27年松崎町議会第３回定例会\n福本 栄一郎\n"
        self.assertEqual(meeting_year_label(text), "平成27年")
        self.assertEqual(session_heading_label("平成24年第4回和木町議会定例会\n"), "平成24年")

    def test_year_directory_below_the_year_the_site_was_split(self) -> None:
        # 江差町。`h24-honkaigi/` はサイトを分けた年で、会議の年は次の階層。
        base = "https://www.example.jp/gikai/h24-honkaigi/"
        self.assertEqual({hint.year for hint in url_years(base + "honkaigi30/kaigiroku/180614teirei/0614.pdf")}, {2018})
        self.assertEqual({hint.year for hint in url_years(base + "honkaigiR2/kaigiroku/200611teirei/0611.pdf")}, {2020})

    def test_budget_year_is_not_the_meeting_year(self) -> None:
        self.assertEqual(meeting_year_label("平成27年度一般会計補正予算について\n"), "")

    def test_two_years_are_not_settled(self) -> None:
        self.assertEqual(meeting_year_label("平成27年第4回定例会会議録\n平成28年第1回臨時会会議録\n"), "")


if __name__ == "__main__":
    unittest.main()
