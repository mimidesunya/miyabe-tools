"""会議録の一覧に混ざる会議録以外の文書（minutes_side_documents）。

**逆向きの危険の方が大きい。** 会議録の細切れは「議案第３号」「一般質問 山田議員」のような題名を持つ。
本文に発言・出席・議事の跡があれば、題名が何でも会議録のままにする。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from minutes_side_documents import side_document_reason  # noqa: E402


class SideDocumentTest(unittest.TestCase):
    def test_documents_that_are_not_minutes(self) -> None:
        for title, text, reason in (
            ("一般質問表 (ファイル名：H26_9ippan.pdf サイズ：79KB)", "順番　質問者　質問事項\n１　山田太郎　防災対策について\n", "question_notice"),
            ("定例会日程", "月日　曜　会議等\n3月2日　月　本会議\n", "schedule"),
            ("賛否公表（会派・個人別）", "○：賛成　×：反対\n議案第1号　可決\n", "vote_result"),
            ("第2回臨時会", "令和５年山県市議会第２回臨時会\n議案番号　件名　議決年月日　結果\n議第69号　補正予算 5.11.6 原案可決\n", "vote_result"),
            ("令和8年度議長交際費", "支出日　内容　金額\n", "expense_report"),
            ("11月", "令和7年11月分\n支出区分　支出日　支出内容　支出金額\n交際費執行状況\n", "expense_report"),
            ("認定第1号", "認定第1号\n令和2年度一般会計決算の認定について\n令和4年9月6日提出\n", "bill"),
            ("・濵砂 恒光議員", "一般質問通告内容\n質問者　質問の大綱\n", "question_notice"),
        ):
            self.assertEqual(side_document_reason(title, text), reason, title)

    def test_newsletter_with_speeches_inside(self) -> None:
        # 吉備中央町の議会だより。一般質問の書き起こしに「○議長」があっても会議録ではない。
        text = "第38号\n平成26年10月20日発行\n発行／岡山県吉備中央町議会\n編集／議会広報編集委員会\n○議長（山田太郎君）　質問を許します。\n"
        self.assertEqual(side_document_reason("第38号", text), "newsletter")
        # 周防大島町・榛東村。頁の頭に、議会広報の名前と号がある。
        oshima = "周防大島町議会広報2022(令和4年)第71号\n7\n総務文教常任委員会\n開催日時：9月7日(水)9時30分から\n出席委員\n"
        self.assertEqual(side_document_reason("総務文教常任委員会報告", oshima), "newsletter")
        shinto = "17\nNo.92\nしんとうむら\n村政を問う\n一般質問に5人登壇\n議長\n"
        self.assertEqual(side_document_reason("村政を問う", shinto), "newsletter")

    def test_issue_named_by_the_title_or_the_file(self) -> None:
        # 厚沢部町・八幡浜市。議員の名簿や「出席」の言葉が本文にあっても、議会だよりである。
        text = "定例会の結果\n出席議員 全員\n"
        self.assertEqual(side_document_reason("132号（2025.9月号）", text), "newsletter")
        url = "https://www.city.yawatahama.ehime.jp/files/gikaidayori67gou.pdf"
        self.assertEqual(side_document_reason("６７号", text, source_url=url), "newsletter")

    def test_schedule_that_lists_the_signers(self) -> None:
        # 宇美町の日割表は「会議録署名議員の指名」も予定として並べる。発言者の行があれば会議録である。
        text = "仮議席の指定\n会議録署名議員の指名\n3月11日\n(水)本会議 午前10時\n"
        self.assertEqual(side_document_reason("3月定例会 日割表", text), "schedule")
        self.assertIsNone(side_document_reason("会期日程の決定", text + "○議長（山田太郎君）　会期の決定を議題といたします。\n"))

    def test_file_names_of_kushiro_cho(self) -> None:
        # 釧路町は題名がどれも「会議録」で、ファイルの名前だけが違う。
        base = "https://www.town.kushiro.lg.jp/gikai/2023/teirei_1/"
        text = "賛成　反対\n山田　○\n"
        self.assertEqual(side_document_reason("会議録", text, source_url=base + "kekka.pdf"), "vote_result")
        self.assertIsNone(side_document_reason("会議録", text, source_url=base + "kaigi351.pdf"))


    def test_issues_told_by_the_date_line(self) -> None:
        # 基山町の議会だよりは「平成24年第1回定例会」の題名で並ぶ。中間市は誌名を英字で書く。
        speech = "○議長（山田太郎君）　質問します。\n出席議員は12名です。\n"
        kiyama = "平成24年第1回定例会・第1回臨時会\n平成24年5月1日発行\n3月議会\nこんなことが決まりました\n"
        self.assertEqual(side_document_reason("平成２４年第１回定例会", kiyama + speech), "newsletter")
        nakama = "ShigikaidayoriNAKAMA\n2017.9.10\nhttp://www.example.jp\nNo.163\n"
        self.assertEqual(side_document_reason("第163号【09月10日】", nakama + speech), "newsletter")

    def test_issue_whose_text_is_still_garbled(self) -> None:
        self.assertEqual(side_document_reason("第106号【06月10日】", "ฏ成ޒ年\n出席議員\n"), "newsletter")

    def test_handbooks_and_rules(self) -> None:
        # 会津坂下町の議会要覧と、中間市・穴水町の規則。どちらも本文に「出席」「開議」が出てくる。
        rules = "第1条　議員は、招集の日に応招する。\n第2条　議員は、出席できないとき届け出る。\n第3条　開議の時刻は午前10時とする。\n出席議員\n議事日程\n"
        self.assertEqual(side_document_reason("議会要覧（令和元年5月現在）", rules), "activity_report")
        self.assertEqual(side_document_reason("穴水町議会会議規則", rules), "bill")


class PlainTitleTest(unittest.TestCase):
    """甲良町。題名が「日程」「一般質問」だけの紙を、会議録と並べて載せる。"""

    def test_schedule_with_a_request_to_visitors(self) -> None:
        text = (
            "月日曜会議等\n6火 本会議 午前9時 一般質問、散会\n7水 休会\n令和４年１２月甲良町議会定例会会期日程\n"
            "※傍聴の際には、マスク着用をお願いしております。\nモニター視聴をお願いしております。\n"
            "皆様のご理解・ご協力をお願いいたします。\n"
        )
        self.assertEqual(side_document_reason("日程", text), "schedule")
        self.assertIsNone(side_document_reason("日程", text + "○議長（山田太郎君）　日程第1を議題といたします。\n"))

    def test_schedule_that_lists_the_signers(self) -> None:
        # 五所川原市「会期および日程」、多良木町「会議日程」。
        text = "月日曜会議区分\n１． 開　　　会\n２． 会議録署名議員の指名\n３． 会期の決定\n２９土\n３０日\n"
        self.assertEqual(side_document_reason("会期および日程", text), "schedule")
        # 仙台市。会議録検索システムが会議録の付録として配る日程は残す。
        dbsr = "https://www.city.sendai.miyagi.dbsr.jp/index.php/2834156?Template=view"
        self.assertIsNone(side_document_reason("会期および日程", text, source_url=dbsr))
        self.assertIsNone(side_document_reason("会期および日程", "１． 開　　　会\n２． 会議録署名議員の指名\n出席議員\n"))

    NOTICE = "質問者　質問事項　答弁を求める者\n８番\n木村修\n１、教育行政について\n" + "".join(
        f"{mark} 前回の質問で聞いたが、状況は。\n" for mark in "①②③④⑤⑥⑦"
    )

    def test_questions_in_a_list(self) -> None:
        self.assertEqual(side_document_reason("一般質問", self.NOTICE), "question_notice")
        self.assertEqual(side_document_reason("質問", self.NOTICE), "question_notice")

    def test_transcript_under_the_same_title(self) -> None:
        # 南幌町・小野町は、一般質問の書き起こしを「一般質問」の題名で載せる。
        spoken = "　それでは伺います。\n　町長のお考えをお聞かせください。\n　以上でございます。\n　前向きに検討していただきます。\n"
        self.assertIsNone(side_document_reason("一般質問", self.NOTICE + spoken))
        self.assertIsNone(side_document_reason("一般質問", "○議長（山田太郎君）　質問を許します。\n" + self.NOTICE))
        self.assertIsNone(side_document_reason("一般質問", "１、教育について\n質　現状を伺う。\n答　進めている。\n"))


class StaysMinutesTest(unittest.TestCase):
    def test_pieces_of_minutes_with_document_like_titles(self) -> None:
        speech = "○議長（山田太郎君）　日程第3、議案第3号を議題といたします。\n○町長（鈴木花子君）　提案理由を申し上げます。\n"
        for title in ("議案第３号", "一般質問通告", "会議結果", "議員派遣", "第25号"):
            self.assertIsNone(side_document_reason(title, speech), title)

    def test_cover_with_the_date_of_issue(self) -> None:
        text = "令和5年第2回定例会会議録\n令和5年8月1日発行\n出席議員（12名）\n○議長（山田太郎君）　開会します。\n"
        self.assertIsNone(side_document_reason("令和5年第2回定例会", text))

    def test_minutes_that_read_out_the_articles(self) -> None:
        # 永平寺町「310307補正・条例.pdf」。題名が「条例」で終わり、質疑の中で条文を読み上げる。
        text = "平成31年第1回永平寺町議会定例会議事日程\n出席議員（18名）\n○議長（山田太郎君）　質疑を許します。\n"
        text += "第1条　目的でございます。\n第2条　定義でございます。\n第3条　責務でございます。\n"
        self.assertIsNone(side_document_reason("310307補正・条例.pdf", text))

    def test_issue_number_of_the_minutes(self) -> None:
        # 壱岐市「第1号（3月12日）」は会議録の号。
        self.assertIsNone(side_document_reason("第1号（3月12日）", "本日の会議に付した事件\n"))

    def test_minutes_of_the_public_relations_committee(self) -> None:
        text = "議会広報編集特別委員会\n令和6年5月10日 午前10時開会\n出席委員（6名）\n○委員長　ただいまから開会します。\n"
        self.assertIsNone(side_document_reason("議会広報編集特別委員会", text))

    def test_quoted_newsletter_in_a_speech(self) -> None:
        # 南風原町の一般質問が、隣町の「議会広報誌110号（6月15日発行）」に触れている。
        text = "平成28年第4回一般質問\n○11番（宮城君）　隣町の議会広報誌110号（6月15日発行）に、一般質問が掲載されております。\n"
        self.assertIsNone(side_document_reason("宮城寛諄", text))

    def test_minutes_search_systems_are_left_alone(self) -> None:
        # 豊中市。会議録検索システムが会議録の付録として「質問通告内容」を配る。
        url = "https://www.city.toyonaka.dbsr.jp/index.php/123?Template=document"
        self.assertIsNone(side_document_reason("付録", "質問通告内容\n１　山田太郎\n", source_url=url))


if __name__ == "__main__":
    unittest.main()
