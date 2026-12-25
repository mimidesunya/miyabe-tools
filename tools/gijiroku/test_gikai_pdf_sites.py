"""自治体ごとの決まり（gikai_pdf_sites）で、辿る頁・採る文書・題名が決まることを確かめる。

頁の形はどれも 2026-12-25 に見た実物から、要る所だけを写した。
"""

import csv
import unittest
from pathlib import Path
from unittest import mock

from tools.gijiroku.scrapers import gikai_pdf, gikai_pdf_sites, kami_city_pdf

ROOT = Path(__file__).resolve().parents[2]


def page(title: str, body: str, head: str = "") -> str:
    return f"<html><head><title>{title}</title>{head}</head><body>{body}</body></html>"


def crawl(code: str, start: str, pages: dict[str, str]) -> tuple[list, dict]:
    def request_text(_session, url, _timeout_ms, *_args, **_kwargs):
        if url not in pages:
            raise RuntimeError("404 " + url)
        return pages[url]

    walk: dict = {}
    with mock.patch.object(gikai_pdf, "request_text", request_text):
        items = gikai_pdf.crawl_pdf_items(
            object(),
            start,
            timeout_ms=1000,
            max_pages=30,
            max_depth=3,
            walk=walk,
            rule=gikai_pdf_sites.site_rule(code),
        )
    return items, walk


class SiteRuleTest(unittest.TestCase):
    def test_bifuka_takes_the_meeting_name_from_the_heading(self) -> None:
        base = "https://www.town.bifuka.hokkaido.jp/cms/section/gikai/"
        items, walk = crawl(
            "01469",
            base + "index.html",
            {
                base + "index.html": page(
                    "議会事務局",
                    '<a href="r8.html">議会開催状況（令和8年）</a><a href="tayori.html">議会だより</a>',
                ),
                base + "r8.html": page(
                    "議会開催状況（令和8年）",
                    '<h3>令和8年第1回定例会</h3><a href="a.pdf">会議録(PDF形式：610KB)</a>'
                    '<a href="b.pdf">議決結果(PDF形式：61KB)</a>',
                ),
            },
        )
        self.assertEqual([(i.title, i.year_label) for i in items], [("令和8年第1回定例会 会議録", "令和8年")])
        self.assertEqual(walk["dropped_non_minutes_reasons"], {"site_rule": 1})

    def test_hinokage_reads_the_table_row(self) -> None:
        base = "https://www.town.hinokage.lg.jp/"
        items, _walk = crawl(
            "45442",
            base + "categories/gikai/",
            {
                base + "categories/gikai/": page("定例会・臨時会", '<a href="/docs/r8/">令和8年本会議</a>'),
                base + "docs/r8/": page(
                    "令和8年本会議",
                    "<table><tr><th>第1回定例会</th>"
                    '<td><a href="nittei.pdf">会期日程</a></td>'
                    '<td><a href="kaigi.pdf">会議録（3月3日）</a></td></tr></table>',
                ),
            },
        )
        self.assertEqual(len(items), 1)
        self.assertIn("第1回定例会", items[0].title)
        self.assertIn("会議録（3月3日）", items[0].title)
        self.assertEqual(items[0].year_label, "令和8年")

    def test_obanazawa_tells_the_agenda_from_the_minutes(self) -> None:
        base = "https://www.city.obanazawa.yamagata.jp/shisei/shigikai/gikai-kaigiroku/"
        items, _walk = crawl(
            "06212",
            base,
            {
                base: page("会議録", '<a href="gikai-r4/">令和4年</a>'),
                base + "gikai-r4/": page("令和4年", '<a href="gikai-r4-6/">6月定例会</a>'),
                base + "gikai-r4/gikai-r4-6/": page(
                    "6月定例会",
                    '<a href="n.pdf">令和4年6月14日（火）本会議</a>'
                    '<a href="k.pdf">「令和4年6月14日本会議」をダウンロードする（PDF）</a>'
                    '<a href="m.pdf">目次</a>',
                ),
            },
        )
        self.assertEqual([i.url.rsplit("/", 1)[1] for i in items], ["k.pdf"])
        self.assertIn("6月定例会", items[0].title)
        self.assertIn("令和4年6月14日", items[0].title)
        self.assertEqual(items[0].year_label, "令和4年")

    def test_nishikatsura_takes_the_year_from_the_board_name(self) -> None:
        base = "https://www.town.nishikatsura.yamanashi.jp/"
        items, _walk = crawl(
            "19423",
            base + "menu/26",
            {
                base + "menu/26": page("議会", '<a href="/list/9">令和4年度議会掲示板</a>'),
                base + "list/9": page("令和4年度議会掲示板", '<a href="/info/1">12月定例議会</a>'),
                base + "info/1": page(
                    "12月定例議会",
                    '<a href="/Link/Pdf/2417">本会議録</a><a href="/Link/Pdf/2418">議決結果</a>',
                ),
            },
        )
        self.assertEqual(
            [(i.title, i.url) for i in items],
            [("令和4年度 12月定例議会 本会議録", base + "Link/Pdf/2417")],
        )

    def test_mugi_dates_the_excerpt_from_the_text_above(self) -> None:
        base = "https://www.town.tokushima-mugi.lg.jp/"
        items, _walk = crawl(
            "36383",
            base + "category/gikai/teirei/more@docs_1.html",
            {
                base + "category/gikai/teirei/more@docs_1.html": page(
                    "議会定例会・臨時会",
                    '<a href="/doc/11/">令和８年　第２回牟岐町議会定例会</a>'
                    '<a href="/doc/12/">令和８年第３回定例町議会を次の日程で開催します</a>',
                ),
                base + "doc/11/": page(
                    "令和８年　第２回牟岐町議会定例会 | 牟岐町",
                    "<p>第１日</p><p>令和８年６月９日（火）　開会：９時３０分</p>"
                    '<a href="file_contents/00.pdf">町長議案説明[PDF：229KB]</a>'
                    "<p>第２日</p><p>令和８年６月１２日（金）　開会：９時３０分</p>"
                    '<a href="file_contents/01.pdf">01　木本議員[PDF：255KB]</a>'
                    '<a href="file_contents/02.pdf">02　議員提案説明[PDF：88KB]</a>',
                ),
            },
        )
        self.assertEqual(
            [i.title for i in items],
            ["令和８年 第２回牟岐町議会定例会 令和8年6月12日 会議録（一般質問及び答弁） 木本議員"],
        )

    def test_geisei_leaves_out_the_cover_and_the_notice(self) -> None:
        base = "https://www.vill.geisei.kochi.jp/gikai/pages/"
        items, _walk = crawl(
            "39307",
            base + "a11b03.php",
            {
                base + "a11b03.php": page("定例会審議結果", '<a href="page0040.php">会議録及び議会の結果(令和８年)</a>'),
                base + "page0040.php": page(
                    "会議録及び議会の結果(令和８年) | 芸西村議会",
                    '<a href="a.pdf">R8.3　　会議録　表紙・目次</a><a href="b.pdf">R8.3.10　会議録</a>'
                    '<a href="c.pdf">令和８年第１回  一般質問通告一覧表</a>',
                ),
            },
        )
        self.assertEqual([(i.title, i.year_label) for i in items], [("芸西村議会 R8.3.10 会議録", "令和8年")])

    def test_kariwa_turns_the_pages_of_its_own_category_only(self) -> None:
        base = "https://www.vill.kariwa.niigata.jp/www/info/"
        start = base + "result.jsp?life_genre=169"
        items, walk = crawl(
            "15504",
            start,
            {
                start: page(
                    "会議録",
                    '<a href="detail.jsp?id=1">令和8年第1回刈羽村議会（臨時会）会議録</a>'
                    '<a href="detail.jsp?id=2">令和8年第6回刈羽村議会（12月定例）音声①</a>'
                    '<a href="result.jsp?life_genre=169&amp;p=10">2</a>'
                    '<a href="result.jsp?life_genre=1">お知らせ</a>',
                ),
                base + "result.jsp?life_genre=169&p=10": page("会議録", ""),
                base + "detail.jsp?id=1": page(
                    "会議録", '<a href="/open/info/1.pdf">令和8年第1回刈羽村議会臨時会会議録(PDF形式：610KB)</a>'
                ),
            },
        )
        self.assertEqual([i.title for i in items], ["令和8年第1回刈羽村議会臨時会会議録"])
        self.assertEqual((walk["missed_pages"], walk["visited_pages"]), (0, 3))

    def test_a_municipality_without_a_rule_is_crawled_as_before(self) -> None:
        self.assertIsNone(gikai_pdf_sites.site_rule("01455"))

    def test_every_rule_belongs_to_a_row_the_generic_crawler_handles(self) -> None:
        path = ROOT / "data" / "municipalities" / "assembly_minutes_system_urls.tsv"
        with path.open(encoding="utf-8", newline="") as handle:
            rows = {row["jis_code"]: row for row in csv.DictReader(handle, delimiter="\t")}
        for code in gikai_pdf_sites.SITE_RULES:
            with self.subTest(code=code):
                self.assertEqual((rows[code]["system_type"], rows[code]["crawl_status"]), ("独自", "enabled"))


class NarrowEntryTest(unittest.TestCase):
    """入口を直した自治体（2026-12-25）。文字列に会議名の無い頁から、会期と日を組み立てる。"""

    def titles(self, code: str, start: str, pages: dict[str, str]) -> list[tuple[str, str]]:
        items, _walk = crawl(code, start, pages)
        return [(item.title, item.year_label) for item in items]

    def test_okawa_names_each_day_after_the_heading(self) -> None:
        start = "https://www.city.okawa.lg.jp/s078/010/080/20150902133811.html"
        body = (
            '<h2>令和8年9月定例会</h2><p><a href="0831.pdf">8月31日</a>（PDF：149KB）<br><a href="0903.pdf">9月3日</a></p>'
            '<h2>平成28年12月定例会</h2><p>12<a href="1205.pdf">月5日</a></p>'
            '<h2>平成20年6月定例会</h2><p><a href="0627.pdf">6月27日</a></p>'
        )
        self.assertEqual(
            self.titles("40212", start, {start: page("会議録 - 大川市", body)}),
            [
                ("令和8年9月定例会 会議録 8月31日", "令和8年"),
                ("令和8年9月定例会 会議録 9月3日", "令和8年"),
                # 「12」がリンクの外にある。
                ("平成28年12月定例会 会議録 月5日", "平成28年"),
                ("平成20年6月定例会 会議録 6月27日", "平成20年"),
            ],
        )

    def test_kashima_reads_the_day_before_a_link_that_only_tells_the_size(self) -> None:
        start = "https://www.city.saga-kashima.lg.jp/main/107.html"
        year = "https://www.city.saga-kashima.lg.jp/main/38494.html"
        body = (
            "<h2>令和7年12月定例会会議録</h2>"
            '<p>目次<a href="/a.pdf">（PDF92KB）</a></p><p>11月28日（開会日）<a href="/b.pdf">（PDF269KB）</a></p>'
            # 平成25年などは、月の前に空白が入る。
            '<p>12 月2日（一般質問）<a href="/c.pdf">（PDF279KB）</a></p>'
        )
        self.assertEqual(
            self.titles(
                "41207",
                start,
                {start: page("市議会会議録", '<a href="38494.html">令和７年</a>'), year: page("令和７年", body)},
            ),
            [
                ("令和7年12月定例会 会議録 11月28日（開会日）", "令和7年"),
                ("令和7年12月定例会 会議録 12 月2日（一般質問）", "令和7年"),
            ],
        )

    def test_uryu_joins_the_year_the_kind_and_the_number(self) -> None:
        start = "https://www.town.uryu.hokkaido.jp/docs/4719.html"
        body = (
            "<h2>令和8年（2026年）</h2><table><caption><h3>定例会</h3></caption><tr><th>第1回</th><td>3月4日から3月11日</td>"
            '<td><a href="/fs/t1.pdf">会議録 (PDF 698KB)</a></td><td><a href="/fs/k1.pdf">議決結果 (PDF 90KB)</a></td></tr></table>'
            "<table><caption><h3>臨時会</h3></caption><tr><th>第1回</th><td>1月15日</td>"
            '<td><a href="/fs/r1.pdf">会議録 (PDF 100KB)</a></td></tr></table>'
        )
        self.assertEqual(
            self.titles("01436", start, {start: page("議会会議録 - 北海道雨竜町", body)}),
            [
                ("令和8年（2026年） 定例会 第1回 会議録", "令和8年"),
                ("令和8年（2026年） 臨時会 第1回 会議録", "令和8年"),
            ],
        )

    def test_urausu_leaves_the_notice_and_the_results_in_the_same_row(self) -> None:
        start = "https://www.town.urausu.hokkaido.jp/kurashi/gyosei/urausutyo/kaigiroku.html"
        body = (
            "<h2>令和８年 一般質問通告、議決結果、会議録</h2><table><tr><td>第１回定例会</td><td>3月3日～17日</td>"
            '<td><a href="files/t.pdf">一般質問通告</a></td><td><a href="files/g.pdf">議決結果</a></td>'
            '<td><a href="files/k.pdf">会議録</a></td></tr></table>'
        )
        self.assertEqual(
            self.titles("01431", start, {start: page("会議録・一般質問通告・議決結果", body)}),
            [("令和８年 第１回定例会 3月3日～17日 会議録", "令和8年")],
        )

    def test_noheji_takes_documents_without_an_extension(self) -> None:
        start = "https://www.town.noheji.aomori.jp/life/chosei/gikai/2787"
        year, meeting = start + "/3", "https://www.town.noheji.aomori.jp/life/chosei/gikai/2787/3/100"
        pages = {
            start: page("会議録 | 野辺地町", f'<a href="{year}">令和３年会議録</a>'),
            year: page("令和３年会議録 | 野辺地町", f'<a href="{meeting}">令和３年第７回１２月定例会</a>'),
            meeting: page(
                "令和３年第７回１２月定例会 | 野辺地町",
                '<h2>令和３年第７回１２月定例会</h2><a href="/download_file/view/1/100">本会議会議録目次</a>'
                '<a href="/download_file/view/2/100">本会議第１号（１２月 ８日）【開会】</a>',
            ),
        }
        self.assertEqual(
            self.titles("02401", start, pages),
            [("令和３年第７回１２月定例会 会議録 本会議第１号（１２月 ８日）【開会】", "令和3年")],
        )

    def test_wazuka_skips_the_agenda_listed_with_the_same_words(self) -> None:
        start = "https://www.town.wazuka.lg.jp/kakukanogoannai/gikaijimukyoku/machigikai/index.html"
        year = "https://www.town.wazuka.lg.jp/kakukanogoannai/gikaijimukyoku/machigikai/4533.html"
        body = (
            '<h3>第2回定例会</h3><h4>議事日程</h4><a href="n.pdf">定例会1日目 (PDFファイル: 74KB)</a>'
            '<h4>議事録</h4><a href="g.pdf">定例会1日目(6月11日) (PDFファイル: 970KB)</a>'
        )
        self.assertEqual(
            self.titles(
                "26365",
                start,
                {start: page("町議会", '<a href="4533.html">令和8年議会</a>'), year: page("令和8年議会／和束町", body)},
            ),
            [("令和8年 会議録 定例会1日目(6月11日)", "令和8年")],
        )

    def test_masaki_reads_years_written_only_in_the_western_calendar(self) -> None:
        start = "https://www.town.masaki.ehime.jp/site/gikai/list159.html"
        r8, h30, tayori, r4 = (f"https://www.town.masaki.ehime.jp/site/gikai/{n}.html" for n in (1, 2, 3, 4))
        pages = {
            start: page(
                "会議録",
                f'<a href="{r8}">会議録（令和8（2026）年9月定例会）</a><a href="{h30}">会議録（2018年12月定例会）</a>'
                f'<a href="{tayori}">まさき議会だより</a><a href="{r4}">会議録（令和4（2022）年第1回臨時会）</a>',
            ),
            r8: page("会議録（令和8（2026）年9月定例会）", '<a href="/a.pdf">会議録（令和8（2026）年9月定例会） [PDFファイル／29MB]</a>'),
            h30: page("会議録（2018年12月定例会）", '<a href="/b.pdf">会議録（2018年12月定例会） [PDFファイル／1MB]</a>'),
            tayori: page("まさき議会だより", '<a href="/c.pdf">意見・要望に対する回答</a>'),
            r4: page("会議録（令和4（2022）年第1回臨時会）", '<a href="/d.pdf">（令和4（2022）年第1回臨時会 [PDFファイル／214KB]</a>'),
        }
        self.assertEqual(
            self.titles("38401", start, pages),
            [
                ("松前町議会 会議録（令和8年9月定例会）", "令和8年"),
                ("松前町議会 会議録（2018年12月定例会）", "平成30年"),
                ("松前町議会 会議録 令和4年第1回臨時会", "令和4年"),
            ],
        )

    def test_urahoro_reads_the_committee_shelf_too(self) -> None:
        start = "https://www.urahoro.jp/council/?category=119"
        shelf = "https://www.urahoro.jp/council/?category=120"
        full, committee = "https://www.urahoro.jp/council/?content=1", "https://www.urahoro.jp/council/?content=2"
        pages = {
            start: page("本会議", f'<a href="{full}">令和8年浦幌町議会会議録</a>'),
            shelf: page("委員会", f'<a href="{committee}">令和8年浦幌町議会会議記録</a>'),
            full: page(
                "令和8年浦幌町議会会議録｜会議録｜浦幌町",
                '<h3>第3回定例会(会期:9月1日～9月11日)</h3><a href="/a.pdf">第3回第1号【9月1日開催】 [PDF｜302.5KB]</a>',
            ),
            committee: page(
                "令和8年浦幌町議会会議記録｜会議録｜浦幌町",
                '<h3>今後の公営住宅(令和8年2月12日開催)</h3><a href="/b.pdf">所管事務調査委員会報告書 [PDF｜100KB]</a>'
                '<a href="/c.pdf">所管事務調査委員会会議録(令和8年2月12日) [PDF｜200KB]</a>',
            ),
        }
        self.assertEqual(
            [title for title, _year in self.titles("01649", start, pages)],
            [
                "令和8年浦幌町議会会議録 第3回定例会 第3回第1号【9月1日開催】",
                "令和8年浦幌町議会会議記録 今後の公営住宅(令和8年2月12日開催) 所管事務調査委員会会議録(令和8年2月12日)",
            ],
        )

    def test_mihama_tells_the_minutes_from_the_bills_in_the_same_row(self) -> None:
        start = "https://www.town.aichi-mihama.lg.jp/gyoseijoho/gikai/teireikai-rinjikai/1476.html"
        body = (
            '<table><tr><td>9月</td><td><a href="a.pdf">令和8年9月定例会議案(PDFファイル:100KB)</a></td>'
            '<td><a href="b.pdf">令和8年9月第3回定例会会議録(PDFファイル:1.6MB)</a></td></tr>'
            '<tr><td>11月</td><td><a href="c.pdf">令和4年11月臨時会(PDFファイル:64.6KB)</a></td>'
            '<td><a href="d.pdf">令和4年11月第5回臨時会会議録(PDFファイル:300KB)</a></td></tr>'
            '<tr><td>3月</td><td><a href="e.pdf">平成30年3月議案(PDFファイル:138KB)</a></td>'
            '<td><a href="f.pdf">平成30年3月定例会(PDFファイル:3.3MB)</a></td></tr>'
            '<tr><td>7月</td><td></td><td><a href="g.pdf">平成25年7月第2回臨時会(PDFファイル:161KB)</a></td></tr></table>'
        )
        self.assertEqual(
            [title for title, _year in self.titles("23446", start, {start: page("美浜町議会開催状況", body)})],
            ["令和8年9月第3回定例会会議録", "令和4年11月第5回臨時会会議録", "平成30年3月定例会", "平成25年7月第2回臨時会"],
        )

    def test_nakijin_follows_the_older_years_kept_by_another_section(self) -> None:
        start = "https://www.nakijin.jp/pagtop/gyosei/songikai/1281.html"
        shelf = "https://www.nakijin.jp/pagtop/kakuka/gikai/2/2/2/gijiroku/939.html"
        r5, h26 = shelf.replace("939", "5018"), "https://www.nakijin.jp/pagtop/kakuka/somuka/3/5/2/2/520.html"
        pages = {
            start: page("議会", f'<a href="{shelf}">議会議事録</a><a href="{r5}">令和5年議事録</a>'),
            shelf: page("議会議事録", f'<a href="{h26}">平成26年 議会議事録</a>'),
            r5: page(
                "令和5年議事録",
                '<h2>第1回定例会</h2><a href="/a.pdf">目次・通告書 (PDFファイル: 90KB)</a><a href="/b.pdf">3月20日 (PDFファイル: 700KB)</a>'
                '<h2>議事日程</h2><a href="/c.pdf">3月20日 (PDFファイル: 60KB)</a>',
            ),
            h26: page(
                "平成26年 議会議事録",
                '<a href="/d.pdf">第4回定例 会議日程 (PDFファイル: 60KB)</a><a href="/e.pdf">第4回定例 会議録1 (PDFファイル: 900KB)</a>',
            ),
        }
        self.assertEqual(
            [(title.split(" (PDF")[0], year) for title, year in self.titles("47306", start, pages)],
            [("令和5年 第1回定例会 議事録 3月20日", "令和5年"), ("平成26年 議事録 第4回定例 会議録1", "平成26年")],
        )

    def test_ora_calls_the_minutes_of_a_one_day_session_an_agenda(self) -> None:
        """邑楽町の臨時会は「5月21日 議事日程」と書いてあるが、中身は会議録。"""
        start = "https://www.town.ora.gunma.jp/s049/070/020/kaigiroku.html"
        year = "https://www.town.ora.gunma.jp/s049/070/020/080/h19kaigiroku.html"
        body = (
            '<h2>平成19年第1回臨時会（5月）</h2><a href="h19/rinji01.pdf">5月21日 議事日程（PDF：90KB）</a>'
            '<h2>平成19年第2回定例会（6月）</h2><a href="h19/teirei01.pdf">6月8日 日程第1号（PDF：300KB）</a>'
        )
        self.assertEqual(
            self.titles(
                "10525",
                start,
                {start: page("会議録", f'<a href="{year}">平成19年</a>'), year: page("議会会議録（平成19年分）", body)},
            ),
            [
                ("議会会議録（平成19年分） 平成19年第1回臨時会（5月） 5月21日", "平成19年"),
                ("議会会議録（平成19年分） 平成19年第2回定例会（6月） 6月8日 日程第1号", "平成19年"),
            ],
        )


class LabelTest(unittest.TestCase):
    def test_file_notes_are_removed(self) -> None:
        cases = {
            "会議録（議案審議等）.pdf [123KB pdfファイル]": "会議録（議案審議等）",
            "平成29年9月定例会（第2日）（ＰＤＦ形式 1,030キロバイト）": "平成29年9月定例会（第2日）",
            "藤元雅文議員.pdf(360KBytes)": "藤元雅文議員",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(gikai_pdf_sites.document_label([raw]), expected)

    def test_a_title_split_over_two_links_is_joined(self) -> None:
        self.assertEqual(
            gikai_pdf_sites.document_label(["第２回臨時会本会議　第１日(", "令和５年５月２２日開催)"]),
            "第２回臨時会本会議 第１日(令和５年５月２２日開催)",
        )

    def test_a_second_title_for_the_same_file_is_not_joined(self) -> None:
        self.assertEqual(
            gikai_pdf_sites.document_label(["平成29年9月定例会終日会議録", "平成29年9月定例会（第2日）"]),
            "平成29年9月定例会終日会議録",
        )


class MetaRefreshTest(unittest.TestCase):
    """棚の記事が 1 件だけのとき、棚の頁は記事へすぐ飛ぶ（有田町）。"""

    def test_the_target_is_read_without_adding_depth(self) -> None:
        base = "https://www.town.example.lg.jp/gikai/"
        items, _walk = crawl(
            "",
            base + "list1.html",
            {
                base + "list1.html": page(
                    "会議録", "", '<meta http-equiv="refresh" content="0; URL=/gikai/kiji2.html">'
                ),
                base + "kiji2.html": page("会議録", '<a href="a.pdf">令和8年第1回定例会 会議録</a>'),
            },
        )
        self.assertEqual([i.url for i in items], [base + "a.pdf"])

    def test_a_slow_reload_is_not_a_redirect(self) -> None:
        soup = gikai_pdf.BeautifulSoup('<meta http-equiv="refresh" content="600;url=/x">', "html.parser")
        self.assertEqual(gikai_pdf.meta_refresh_target(soup), "")


class LinkPageTest(unittest.TestCase):
    """西桂町の `/Link/Pdf/N` は、PDF の置き場を書いただけの頁を返す。"""

    URL = "https://www.town.nishikatsura.yamanashi.jp/Link/Pdf/2816"

    def test_the_endpoint_is_a_document(self) -> None:
        self.assertTrue(kami_city_pdf.looks_like_attachment_pdf(self.URL, "本会議録"))
        self.assertFalse(kami_city_pdf.looks_like_attachment_pdf(self.URL + "/x", "本会議録"))

    def test_the_named_pdf_is_fetched(self) -> None:
        link_page = b'\r\n<input type="hidden" id="viewbag-url" value="/div/0011/pdf/R0711honkaigi.pdf" />'
        pdf_url = "https://www.town.nishikatsura.yamanashi.jp/div/0011/pdf/R0711honkaigi.pdf"
        replies = {self.URL: (link_page, "text/html"), pdf_url: (b"%PDF-1.7 ...", "application/pdf")}

        class Session:
            def get(self, url, **_kwargs):
                content, media_type = replies[url]
                return mock.Mock(content=content, headers={"Content-Type": media_type})

        self.assertEqual(kami_city_pdf.request_pdf_bytes(Session(), self.URL, 1000), b"%PDF-1.7 ...")

    def test_another_host_is_not_followed(self) -> None:
        raw = b'<input id="viewbag-url" value="https://example.com/a.pdf">'
        self.assertEqual(kami_city_pdf.linked_pdf_url(raw, self.URL), "")


class LostHostTest(unittest.TestCase):
    """平泉町の古い会議録は、もう名前の引けない外部のホストに置いたまま。"""

    ERROR = Exception("Max retries exceeded (Caused by NameResolutionError('getaddrinfo failed'))")
    URL = "https://hiraizumi.saksak.jp/a.pdf"
    PAGE = "https://www.town.hiraizumi.iwate.jp/minutes/"

    def classify(self, resolves) -> str:
        with mock.patch.object(kami_city_pdf, "host_resolves", resolves):
            return kami_city_pdf.classify_fetch_failure(self.ERROR, self.URL, self.PAGE)

    def test_only_the_external_host_is_gone(self) -> None:
        self.assertEqual(self.classify(lambda host: "saksak" not in host), "external_unavailable")

    def test_our_own_dns_trouble_is_an_error(self) -> None:
        self.assertEqual(self.classify(lambda _host: False), "error")


class UnreadablePageTest(unittest.TestCase):
    """字の対応表が無い PDF の頁は読み直し、読めなければ本文が無いものとして扱う。"""

    def extract(self, extracted: str, reread: str) -> str:
        reader = mock.Mock(pages=[mock.Mock(extract_text=lambda: extracted)])
        with (
            mock.patch("pypdf.PdfReader", return_value=reader),
            mock.patch.object(kami_city_pdf, "pdfium_page_text", return_value=reread),
        ):
            return kami_city_pdf.extract_pdf_text(b"%PDF-")

    def test_glyph_names_without_a_reading_leave_the_body_empty(self) -> None:
        self.assertEqual(self.extract("/TypeOne0/TypeOne1/TypeOne2 " * 60, ""), "")

    def test_a_wrong_script_is_read_again(self) -> None:
        self.assertEqual(self.extract("೔ʢॳ೔ʣ ࿨உ ৽Ұ࿕ ࣎ݪ" * 20, "平成18年12月8日（初日）"), "平成18年12月8日（初日）")

    def test_ascii_symbols_are_read_again(self) -> None:
        self.assertEqual(self.extract("!\"#$%&'( %)*+ ,-./ " * 20, "平成17年3月3日（初日）"), "平成17年3月3日（初日）")

    def test_a_readable_page_is_left_alone(self) -> None:
        self.assertIn("会議を開きます", self.extract("議長 これより本日の会議を開きます。", "x"))


if __name__ == "__main__":
    unittest.main()
