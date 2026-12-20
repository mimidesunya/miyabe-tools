"""同じ文書を二度載せない。

南国市の議決一覧は `fd_17file` と `fd_21file` の下に同じ `downfile105294.pdf`
があり、本文は同じで `出典:` 行だけが違う。その行を含めて比べていたので、
別物として二つとも索引に載っていた。取得元の住所は文書の中身ではない。

無作為 50 自治体・16,553 ファイルのうち 56 件（0.34%）が同じ本文だった。

会議録検索システムは同じ会議録を暦年と年度の両方の一覧に載せることがあり、
頭の年の行も違う（東大阪市の決算審査特別委員会、「令和7年」と「令和6年度」）。
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_opensearch_index import body_without_source_header, duplicate_body_keys  # noqa: E402


class BodyWithoutSourceHeaderTest(unittest.TestCase):
    def test_the_same_pdf_under_two_paths_matches(self):
        first = "令和1年\n議決一覧\n出典: https://example.jp/fd_17file/x.pdf\n本文\n"
        second = "令和1年\n議決一覧\n出典: https://example.jp/fd_21file/x.pdf\n本文\n"
        self.assertEqual(
            body_without_source_header(first), body_without_source_header(second)
        )

    def test_a_different_body_still_differs(self):
        first = "令和1年\n議決一覧\n出典: https://example.jp/a.pdf\n本文A\n"
        second = "令和1年\n議決一覧\n出典: https://example.jp/a.pdf\n本文B\n"
        self.assertNotEqual(
            body_without_source_header(first), body_without_source_header(second)
        )

    def test_a_different_title_still_differs(self):
        first = "令和1年\n議決一覧\n出典: https://example.jp/a.pdf\n本文\n"
        second = "令和1年\n会議録\n出典: https://example.jp/a.pdf\n本文\n"
        self.assertNotEqual(
            body_without_source_header(first), body_without_source_header(second)
        )

    def test_text_without_a_source_line_is_untouched(self):
        body = "令和1年\n議決一覧\n本文\n"
        self.assertEqual(body_without_source_header(body), body)

    def test_a_url_inside_the_body_is_kept(self):
        """本文中の URL は文書の一部である。落とすのは頭の `出典:` 行だけ。"""
        body = "令和1年\n議決一覧\n詳しくは https://example.jp/a.pdf を参照\n"
        self.assertIn("https://example.jp/a.pdf", body_without_source_header(body))


NL = chr(10)
BODY = "○議長　ただいまから本日の会議を開きます。"


def saved(header: list[str], body: str = BODY) -> str:
    """会議録の取得が保存する形: 見出しの段落、空行、本文。"""
    return NL.join(header) + NL + NL + body + NL


def same_document(first: tuple[str, str], second: tuple[str, str]) -> bool:
    """(保存先のパス, 中身) の二つが同じ文書として一つにまとまるか。"""
    return bool(set(duplicate_body_keys(first[1], first[0])) & set(duplicate_body_keys(second[1], second[0])))


KOGANEI_HEADER = [
    "03月27日－本文", "第１回定例会", "{label}", "開催日: 2019年3月27日",
    "Source URL: https://example.jp/index.php/{session}?Template=document&Id=1496",
    "List URL: https://example.jp/index.php/100000?Template=list",
]


def koganei(label: str, session: str, group: str = "第１回定例会", title: str = "03月27日－本文"):
    header = [line.format(label=label, session=session) for line in KOGANEI_HEADER]
    header[0], header[1] = title, group
    return f"{label}/{group}/{title}.txt.gz", saved(header)


class SavedLocationTest(unittest.TestCase):
    def test_a_year_list_and_a_fiscal_year_list_copy_match(self):
        """東大阪市: 暦年の一覧と年度の一覧の両方から取った同じ会議録。"""
        first = ("令和6年度/決算審査/10月28日-06号.txt.gz",
                 saved(["10月28日-06号", "令和6年度", "Source URL: https://example.jp/v.exe?FYY=2025&TYY=2026"]))
        second = ("令和7年/決算審査/10月28日-06号.txt.gz",
                  saved(["10月28日-06号", "令和7年", "Source URL: https://example.jp/v.exe?FYY=2025&TYY=2025"]))
        self.assertTrue(same_document(first, second))

    def test_an_old_and_a_new_storage_layout_match(self):
        """小金井市: 年の無い古い置き場所（会議種別の行と年の行が同じ名前）と今の置き場所。"""
        self.assertTrue(same_document(koganei("2019年 第１回定例会", "214198"), koganei("第１回定例会", "510468")))

    def test_a_body_saved_under_another_meeting_is_not_merged(self):
        """小金井市: 一覧と違う会議の本文を返され、別の会議の名前で保存したもの。"""
        right = koganei("2014年 総務企画委員会", "526008", group="総務企画委員会")
        wrong = koganei("2009年 全員協議会", "179777", group="全員協議会")
        self.assertFalse(same_document(right, wrong))

    def test_a_body_saved_under_another_title_is_not_merged(self):
        """生駒市: 06月22日 の名前で 03月20日 の本文を保存したもの。"""
        right = koganei("2006年 企画総務委員会", "1", group="企画総務委員会", title="03月20日－本文")
        wrong = koganei("2006年 企画総務委員会", "2", group="企画総務委員会", title="06月22日－本文-593f1ac3")
        self.assertFalse(same_document(right, wrong))

    def test_a_different_body_still_differs(self):
        first = ("令和7年/a/1.txt.gz", saved(["1", "令和7年", "Source URL: https://example.jp/a"], body="本文A"))
        second = ("令和6年/a/1.txt.gz", saved(["1", "令和6年", "Source URL: https://example.jp/a"], body="本文B"))
        self.assertFalse(same_document(first, second))

    def test_a_year_line_that_is_not_the_folder_name_stays(self):
        """保存先のフォルダ名と違う年の行は、年ラベルと言い切れないので比べ続ける。"""
        first = ("令和7年/a/1.txt.gz", saved(["1", "令和7年", "Source URL: https://example.jp/a"]))
        second = ("令和7年/a/1.txt.gz", saved(["1", "令和6年", "Source URL: https://example.jp/a"]))
        self.assertFalse(same_document(first, second))

    def test_a_header_without_a_source_line_is_left_alone(self):
        first = ("令和7年/a/1.txt", NL.join(["1", "令和7年", "", BODY]))
        second = ("令和6年度/a/1.txt", NL.join(["1", "令和6年度", "", BODY]))
        self.assertFalse(same_document(first, second))

    def test_a_year_line_in_the_body_stays(self):
        first = ("令和7年/a/1.txt.gz", saved(["1", "令和7年", "Source URL: https://example.jp/a"], body="令和7年"))
        second = ("令和6年/a/1.txt.gz", saved(["1", "令和6年", "Source URL: https://example.jp/a"], body="令和6年"))
        self.assertFalse(same_document(first, second))

    def test_the_full_text_key_still_matches_what_it_matched_before(self):
        text = "令和1年" + NL + "議決一覧" + NL + "出典: https://example.jp/fd_{n}file/x.pdf" + NL + "本文" + NL
        self.assertTrue(same_document(("fd_17file/x.pdf", text.format(n=17)), ("fd_21file/x.pdf", text.format(n=21))))
