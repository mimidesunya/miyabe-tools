import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.gijiroku.scrapers import dbsr

gijiroku_storage = dbsr.gijiroku_storage


class FullPeriodListUrlTest(unittest.TestCase):
    def test_url_covers_whole_period_without_cabinet(self) -> None:
        url = dbsr.full_period_list_url("https://www.city.akiruno.tokyo.dbsr.jp/index.php/", "1995", "2026")
        self.assertEqual(
            url,
            "https://www.city.akiruno.tokyo.dbsr.jp/index.php/100000"
            "?Template=list&ListOrder=Asc&QueryType=New&TermStart=1995-01-01&TermEnd=2026-12-31",
        )

    def test_source_url_with_trailing_page_is_reduced_to_index_root(self) -> None:
        url = dbsr.full_period_list_url("https://example.dbsr.jp/index.php/100000?Template=list", "2000", "2001")
        self.assertTrue(url.startswith("https://example.dbsr.jp/index.php/100000?"))
        self.assertIn("TermStart=2000-01-01", url)
        self.assertIn("TermEnd=2001-12-31", url)


class EraYearLabelTest(unittest.TestCase):
    def test_heisei(self) -> None:
        self.assertEqual(dbsr.era_year_label("1997-12-18"), "平成9年")

    def test_reiwa(self) -> None:
        self.assertEqual(dbsr.era_year_label("2026-03-18"), "令和8年")

    def test_boundary_day_of_reiwa(self) -> None:
        self.assertEqual(dbsr.era_year_label("2019-05-01"), "令和1年")
        self.assertEqual(dbsr.era_year_label("2019-04-30"), "平成31年")

    def test_unknown_for_missing_date(self) -> None:
        self.assertEqual(dbsr.era_year_label(None), "不明")


class JapaneseDateLabelTest(unittest.TestCase):
    def test_era_year_comes_from_the_date_not_the_fiscal_year(self) -> None:
        # 「令和7年度」の 3 月議会は 2026 年 3 月＝令和8年。年度の年を使うと 1 年早くなる。
        self.assertEqual(dbsr.japanese_date_label("2026-03-13"), "令和8年3月13日")
        self.assertEqual(dbsr.japanese_date_label("2025-06-10"), "令和7年6月10日")

    def test_era_boundary(self) -> None:
        self.assertEqual(dbsr.japanese_date_label("2019-04-30"), "平成31年4月30日")
        self.assertEqual(dbsr.japanese_date_label("2019-05-01"), "令和1年5月1日")

    def test_missing_or_malformed_date(self) -> None:
        self.assertIsNone(dbsr.japanese_date_label(None))
        self.assertIsNone(dbsr.japanese_date_label("2026-03"))

    def test_document_date_label_ignores_fiscal_year_label(self) -> None:
        item = mock.Mock(year_label="令和7年度", held_on="2026-03-13")
        self.assertEqual(dbsr.document_date_label("<html></html>", item), "令和8年3月13日")


class MeetingNameFromDocumentTitleTest(unittest.TestCase):
    def test_name_before_parenthesis(self) -> None:
        self.assertEqual(
            dbsr.meeting_name_from_document_title("平成９年第４回定例会（第５日目）  　議事日程・名簿"),
            "平成９年第４回定例会（第５日目）",
        )

    def test_name_without_parenthesis(self) -> None:
        self.assertEqual(dbsr.meeting_name_from_document_title("令和８年第１回臨時会議 本文"), "令和８年第１回臨時会議")


class MeetingGroupFromMeetingNameTest(unittest.TestCase):
    def test_strips_year_session_and_day_number(self) -> None:
        self.assertEqual(dbsr.meeting_group_from_meeting_name("令和８年第１回定例会（第７号）"), "定例会")
        self.assertEqual(dbsr.meeting_group_from_meeting_name("令和８年第１回定例会［ 署名 ］"), "定例会")
        self.assertEqual(dbsr.meeting_group_from_meeting_name("平成17年第１回臨時会 目次"), "臨時会")
        self.assertEqual(dbsr.meeting_group_from_meeting_name("平成30年第2回総務委員会"), "総務委員会")

    def test_keeps_name_without_year_or_number(self) -> None:
        self.assertEqual(
            dbsr.meeting_group_from_meeting_name("総務企画地域振興委員会"),
            "総務企画地域振興委員会",
        )

    def test_keeps_original_when_everything_would_be_stripped(self) -> None:
        self.assertEqual(dbsr.meeting_group_from_meeting_name("本文"), "本文")


class BuildFullPeriodDayGroupsTest(unittest.TestCase):
    def test_same_day_different_meetings_are_not_merged(self) -> None:
        rows = [
            dbsr.DocumentRow(title="平成９年第４回定例会（第５日目）　本文", url="u1", held_on="1997-12-18"),
            dbsr.DocumentRow(title="平成９年第４回定例会（第５日目）　名簿", url="u2", held_on="1997-12-18"),
            dbsr.DocumentRow(title="平成９年福祉委員会　本文", url="u3", held_on="1997-12-18"),
        ]
        groups = dbsr.build_full_period_day_groups("list", rows)
        self.assertEqual(len(groups), 2)
        # 会議のまとめ方は表題ごとだが、meeting_group には種別だけを残す。
        # 年や回次を残すと会議ごとに別々の種別になり、種別で絞り込めなくなる。
        self.assertEqual(groups[0].meeting_group, "定例会")
        self.assertEqual(groups[0].doc_urls, ["u1"])  # 本文がある日は本文だけを採る
        self.assertEqual(groups[1].meeting_group, "福祉委員会")
        self.assertEqual(groups[1].doc_urls, ["u3"])
        for group in groups:
            self.assertEqual(group.year_label, "平成9年")
            self.assertEqual(group.held_on, "1997-12-18")

    def test_documents_without_body_keep_every_row(self) -> None:
        rows = [
            dbsr.DocumentRow(title="平成10年第1回定例会（第1日目）　議事日程・名簿", url="u1", held_on="1998-03-04"),
            dbsr.DocumentRow(title="平成10年第1回定例会（第1日目）　〔資料〕", url="u2", held_on="1998-03-04"),
        ]
        groups = dbsr.build_full_period_day_groups("list", rows)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].doc_urls, ["u1", "u2"])



class FullTextDownloadUrlTest(unittest.TestCase):
    def test_doc_one_frame_is_converted(self) -> None:
        url = dbsr.full_text_download_url(
            "https://example.dbsr.jp/index.php/3855602?Template=doc-one-frame&VoiceType=onehit&DocumentID=1140"
        )
        self.assertEqual(
            url,
            "https://example.dbsr.jp/index.php/3855602"
            "?Template=download&Download=yes&VoiceType=all&DocumentID=1140",
        )

    def test_other_templates_are_untouched(self) -> None:
        self.assertEqual(dbsr.full_text_download_url("https://example.dbsr.jp/index.php/1?Template=view&Id=9"), "")

    def test_missing_document_id_is_untouched(self) -> None:
        self.assertEqual(
            dbsr.full_text_download_url("https://example.dbsr.jp/index.php/1?Template=doc-one-frame"), ""
        )
    def test_uppercase_template_is_converted(self) -> None:
        # Template 名の大文字小文字は取得元によって違う。
        url = dbsr.full_text_download_url(
            "https://example.dbsr.jp/index.php/1?Template=Doc-One-Frame&DocumentID=7"
        )
        self.assertEqual(
            url,
            "https://example.dbsr.jp/index.php/1?Template=download&Download=yes&VoiceType=all&DocumentID=7",
        )




class RecentOnlyListLinksTest(unittest.TestCase):
    def _items(self, urls):
        return {
            url: dbsr.ListPage(
                title="", year_label="", url=url, meeting_group="", auxiliary_docs=[]
            )
            for url in urls
        }

    def test_links_limited_to_two_years_are_recent_only(self) -> None:
        # 福岡県は直近 2 年分の期間つきリンクしか並べない。
        items = self._items([
            "https://example.dbsr.jp/index.php/1?Template=list&TermStart=2026-01-01&TermEnd=2026-12-31",
            "https://example.dbsr.jp/index.php/2?Template=list&TermStart=2025-02-04&TermEnd=2025-03-25",
        ])
        self.assertTrue(dbsr.list_links_cover_recent_years_only(items))

    def test_links_spanning_many_years_are_not_recent_only(self) -> None:
        items = self._items([
            "https://example.dbsr.jp/index.php/1?Template=list&TermStartYear=1998&TermEndYear=1998",
            "https://example.dbsr.jp/index.php/2?Template=list&TermStartYear=2026&TermEndYear=2026",
        ])
        self.assertFalse(dbsr.list_links_cover_recent_years_only(items))

    def test_links_without_a_period_are_left_alone(self) -> None:
        # 期間を持たないリンクが混ざると全期間かどうかは判断できない。
        items = self._items([
            "https://example.dbsr.jp/index.php/1?Template=list&TermStart=2026-01-01&TermEnd=2026-12-31",
            "https://example.dbsr.jp/index.php/2?Template=list&CabinetName=t",
        ])
        self.assertFalse(dbsr.list_links_cover_recent_years_only(items))


class KeywordListUrlTest(unittest.TestCase):
    def test_plain_phrase_is_a_keyword_list(self) -> None:
        self.assertTrue(
            dbsr.is_keyword_list_url(
                "https://example.dbsr.jp/index.php/1?Template=list&Phrase=%E8%A6%B3%E5%85%89&QueryType=New"
            )
        )

    def test_bracketed_phrase_is_a_keyword_list(self) -> None:
        # 荒尾市は Phrase[]= で渡す。正規化すると Phrase%5B%5D= になり、
        # 「phrase=」の文字列照合をすり抜けて検索語ごとに会議が複製されていた。
        url = dbsr.canonicalize_template_url(
            "https://www.city.arao.kumamoto.dbsr.jp/index.php/5260491"
            "?QueryType=New&Template=list&Phrase[]=%E4%B8%8B%E6%B0%B4%E9%81%93"
        )
        self.assertIn("Phrase%5B%5D=", url)
        self.assertTrue(dbsr.is_keyword_list_url(url))

    def test_session_list_is_not_a_keyword_list(self) -> None:
        self.assertFalse(
            dbsr.is_keyword_list_url(
                "https://example.dbsr.jp/index.php/1?Template=list&Cabinet=1&TermStart=2026-06-04&TermEnd=2026-06-23"
            )
        )


class FakeListPage:
    def __init__(self) -> None:
        self.visited: list[str] = []

    def goto(self, url: str, **_kwargs) -> None:
        self.visited.append(url)

    def wait_for_load_state(self, *_args, **_kwargs) -> None:
        return None


class RecentOrWidenedTest(unittest.TestCase):
    SOURCE_URL = "https://www.city.example.dbsr.jp/index.php/"

    def setUp(self) -> None:
        self.original_extract = dbsr.extract_document_rows_from_page

    def tearDown(self) -> None:
        dbsr.extract_document_rows_from_page = self.original_extract

    def _items(self, urls):
        return {
            url: dbsr.ListPage(title="", year_label="", url=url, meeting_group="", auxiliary_docs=[])
            for url in urls
        }

    def _source_starts(self, held_on: str | None) -> None:
        rows = [] if held_on is None else [dbsr.DocumentRow(title="平成18年第１回臨時会 本文", url="u", held_on=held_on)]
        dbsr.extract_document_rows_from_page = lambda _page: rows

    def _session_links(self, years):
        return self._items(
            [
                f"https://www.city.example.dbsr.jp/index.php/1?Template=list&Cabinet=1&TermStart={year}-06-01&TermEnd={year}-06-20"
                for year in years
            ]
        )

    def test_recent_window_spanning_five_calendar_years_is_widened(self) -> None:
        # 宮若市の入口は 2022〜2026 年の会期だけを並べる。年の幅では直近分と
        # 判断できないが、取得元の全期間一覧は 2006 年から始まる。
        self._source_starts("2006-03-29")
        page = FakeListPage()

        pages, source = dbsr.recent_or_widened(
            self._session_links(range(2022, 2027)), page, self.SOURCE_URL, 1_000
        )

        self.assertEqual(source, dbsr.DISCOVERY_SOURCE_FULL_PERIOD)
        self.assertEqual(len(pages), 1)
        self.assertEqual(pages[0].url, page.visited[0])
        self.assertIn("TermStart=1970-01-01", pages[0].url)
        self.assertIn("ListOrder=Asc", pages[0].url)

    def test_links_reaching_the_oldest_document_are_the_whole_library(self) -> None:
        # 生駒市の入口は 2006〜2026 年を並べ、取得元の最古も 2006 年。
        # 全部取れているのに「直近分しか出していない」と出していた。
        self._source_starts("2006-02-23")
        items = self._session_links(range(2006, 2027))

        pages, source = dbsr.recent_or_widened(items, FakeListPage(), self.SOURCE_URL, 1_000)

        self.assertEqual(source, dbsr.DISCOVERY_SOURCE_LIBRARY)
        self.assertEqual([page.url for page in pages], list(items))

    def test_year_links_mixed_with_whole_period_links_are_the_whole_library(self) -> None:
        # 千代田区は会議種別ごとの全期間リンクと、1974 年からの年別リンクを並べる。
        self._source_starts("1974-02-20")
        items = self._items(
            [
                "https://www.city.example.dbsr.jp/index.php/100000?Template=list&Cabinet=1&ListOrder=asc&QueryType=new",
                "https://www.city.example.dbsr.jp/index.php/100000?Template=list&Cabinet=1&ListOrder=asc&QueryType=new&TermEndYear=1974&TermStartYear=1974",
                "https://www.city.example.dbsr.jp/index.php/100000?Template=list&Cabinet=1&ListOrder=asc&QueryType=new&TermEndYear=2026&TermStartYear=2026",
            ]
        )

        _pages, source = dbsr.recent_or_widened(items, FakeListPage(), self.SOURCE_URL, 1_000)

        self.assertEqual(source, dbsr.DISCOVERY_SOURCE_LIBRARY)

    def test_unreadable_full_period_list_stays_recent(self) -> None:
        # 取得元の最古が確かめられないなら、従来どおり直近分として扱う。
        self._source_starts(None)
        items = self._session_links(range(2022, 2027))

        pages, source = dbsr.recent_or_widened(items, FakeListPage(), self.SOURCE_URL, 1_000)

        self.assertEqual(source, dbsr.DISCOVERY_SOURCE_RECENT)
        self.assertEqual([page.url for page in pages], list(items))

    def test_without_page_behaves_as_before(self) -> None:
        items = self._session_links(range(2022, 2027))

        _pages, source = dbsr.recent_or_widened(items)

        self.assertEqual(source, dbsr.DISCOVERY_SOURCE_RECENT)

    def test_narrow_links_are_widened_without_probing(self) -> None:
        # 荒尾市（キーワード一覧を除くと 2025〜2026 年の会期だけ）。
        page = FakeListPage()

        pages, source = dbsr.recent_or_widened(self._session_links([2025, 2026]), page, self.SOURCE_URL, 1_000)

        self.assertEqual(source, dbsr.DISCOVERY_SOURCE_FULL_PERIOD)
        self.assertEqual(page.visited, [])
        self.assertTrue(all("TermStart=1970-01-01" in list_page.url for list_page in pages))


class WidenedPeriodListPagesTest(unittest.TestCase):
    def _items(self, urls):
        return {
            url: dbsr.ListPage(
                title="", year_label="", url=url, meeting_group="", auxiliary_docs=[]
            )
            for url in urls
        }

    def test_period_is_widened_and_grouped_per_cabinet(self) -> None:
        items = self._items([
            "https://example.dbsr.jp/index.php/1?Template=list&CabinetName=t&TermStart=2026-02-20&TermEnd=2026-03-24",
            "https://example.dbsr.jp/index.php/1?Template=list&CabinetName=t&TermStart=2025-02-04&TermEnd=2025-03-25",
            "https://example.dbsr.jp/index.php/1?Template=list&CabinetName=r&TermStart=2025-05-16&TermEnd=2025-05-20",
        ])
        pages = dbsr.widened_period_list_pages(items)
        # 会議種別ごとに 1 本へまとめる。
        self.assertEqual(len(pages), 2)
        for page in pages:
            self.assertIn("TermStart=1970-01-01", page.url)
            self.assertEqual(page.year_label, "全期間")

    def test_links_without_a_period_cannot_be_widened(self) -> None:
        items = self._items([
            "https://example.dbsr.jp/index.php/1?Template=list&CabinetName=t",
        ])
        self.assertEqual(dbsr.widened_period_list_pages(items), [])


class MissingCabinetListPagesTest(unittest.TestCase):
    def _items(self) -> dict:
        url = (
            "https://example.dbsr.jp/index.php/100000?Cabinet=1&Template=list"
            "&TermEnd=2026-03-25&TermStart=2026-02-18"
        )
        return {
            url: dbsr.ListPage(
                title="令和8年2月定例会",
                year_label="令和8年",
                url=url,
                meeting_group="",
                auxiliary_docs=[],
            )
        }

    def test_adds_pages_for_cabinets_missing_from_the_listing(self) -> None:
        # 年度別一覧が全期間そろっていても、本会議だけということがある。
        options = [
            {"key": "Cabinet", "value": "1", "text": "本会議"},
            {"key": "Cabinet", "value": "5", "text": "総務企画委員会"},
        ]
        pages = dbsr.missing_cabinet_list_pages(self._items(), options)
        self.assertEqual(len(pages), 1)
        self.assertIn("Cabinet=5", pages[0].url)
        self.assertIn(f"TermStart={dbsr.WIDENED_PERIOD_START}", pages[0].url)
        self.assertEqual(pages[0].year_label, "全期間")
        self.assertIn("総務企画委員会", pages[0].title)
        # 種別が分かっているのに空で渡すと、収録した会議が種別なしになる。
        self.assertEqual(pages[0].meeting_group, "総務企画委員会")

    def test_no_pages_when_every_cabinet_is_present(self) -> None:
        options = [{"key": "Cabinet", "value": "1", "text": "本会議"}]
        self.assertEqual(dbsr.missing_cabinet_list_pages(self._items(), options), [])

    def test_no_pages_without_options(self) -> None:
        self.assertEqual(dbsr.missing_cabinet_list_pages(self._items(), []), [])


class BuildDayGroupsTest(unittest.TestCase):
    def _page(self, year_label: str) -> "dbsr.ListPage":
        return dbsr.ListPage(
            title="全期間（総務企画委員会）",
            year_label=year_label,
            url="list",
            meeting_group="総務企画委員会",
            auxiliary_docs=[],
        )

    def test_full_period_listing_takes_the_year_from_the_meeting_date(self) -> None:
        # 「全期間」のままだと、呼び出し側が (年, 種別, 表題) で重複を除くときに
        # 同じ委員会の同じ月日が年をまたいで 1 件へ潰れてしまう。
        rows = [
            dbsr.DocumentRow(title="総務企画委員会 本文", url="u1", held_on="2010-02-18"),
            dbsr.DocumentRow(title="総務企画委員会 本文", url="u2", held_on="2015-02-18"),
        ]
        groups = dbsr.build_day_groups(self._page(dbsr.WIDENED_PERIOD_LABEL), "list", rows)
        self.assertEqual([g.year_label for g in groups], ["平成22年", "平成27年"])
        keys = {(g.year_label, g.meeting_group, g.title) for g in groups}
        self.assertEqual(len(keys), 2)

    def test_year_listing_keeps_its_own_label(self) -> None:
        rows = [dbsr.DocumentRow(title="本文", url="u1", held_on="2010-02-18")]
        groups = dbsr.build_day_groups(self._page("平成22年度"), "list", rows)
        self.assertEqual(groups[0].year_label, "平成22年度")

class RelabelNavigationGroupsTest(unittest.TestCase):
    def _items(self, cabinet: str, group: str) -> dict:
        url = "https://x.dbsr.jp/index.php/100000?Cabinet=%s&Template=list" % cabinet
        return {
            url: dbsr.ListPage(
                title="t", year_label="平成14年", url=url,
                meeting_group=group, auxiliary_docs=[],
            )
        }

    def test_navigation_label_is_replaced_with_the_meeting_type(self) -> None:
        # 一覧の見出しをそのまま種別にすると「トップページ」のような値が入る。
        items = self._items("2", "トップページ")
        options = [{"key": "Cabinet", "value": "2", "text": "企画総務委員会"}]
        self.assertEqual(dbsr.relabel_navigation_groups(items, options), 1)
        self.assertEqual(list(items.values())[0].meeting_group, "企画総務委員会")

    def test_unmatched_cabinet_is_left_alone(self) -> None:
        # 空にすると保存先が変わり、次の取得で旧ファイルが孤児になる。
        items = self._items("9", "トップページ")
        options = [{"key": "Cabinet", "value": "2", "text": "企画総務委員会"}]
        self.assertEqual(dbsr.relabel_navigation_groups(items, options), 0)
        self.assertEqual(list(items.values())[0].meeting_group, "トップページ")

    def test_real_meeting_type_is_left_alone(self) -> None:
        items = self._items("2", "企画総務委員会")
        options = [{"key": "Cabinet", "value": "2", "text": "別の名前"}]
        self.assertEqual(dbsr.relabel_navigation_groups(items, options), 0)
        self.assertEqual(list(items.values())[0].meeting_group, "企画総務委員会")

class ExpandCabinetValuesTest(unittest.TestCase):
    def test_grouped_values_are_split_per_number(self) -> None:
        # 束ねたまま一覧 URL に入れると、既存の Cabinet=1 と別物になってしまう。
        options = [{"key": "Cabinet", "value": "1,2", "text": "本会議"}]
        self.assertEqual(
            dbsr.expand_cabinet_values(options),
            [
                {"key": "Cabinet", "value": "1", "text": "本会議"},
                {"key": "Cabinet", "value": "2", "text": "本会議"},
            ],
        )

    def test_duplicates_are_dropped(self) -> None:
        options = [
            {"key": "Cabinet", "value": "1,2", "text": "本会議"},
            {"key": "Cabinet", "value": "2", "text": "本会議(再掲)"},
        ]
        self.assertEqual(len(dbsr.expand_cabinet_values(options)), 2)


class _Response:
    def __init__(self, status: int) -> None:
        self.status = status


class _FakePage:
    def __init__(self, outcomes: list) -> None:
        self.outcomes = outcomes
        self.timeouts: list[int] = []

    def goto(self, url, *, wait_until, timeout):
        self.timeouts.append(timeout)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        if isinstance(outcome, int):
            return _Response(outcome)
        return None


class GotoListPageRetryTest(unittest.TestCase):
    """10 秒の時間切れ 1 回で会議一覧を諦めない（島根県・橿原市・今治市がエラー停止のままだった）。"""

    def setUp(self) -> None:
        dbsr._consecutive_exhausted_gotos = 0
        dbsr._slow_list_pages = 0
        mock.patch.object(dbsr.time, "sleep").start()
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(setattr, dbsr, "_consecutive_exhausted_gotos", 0)
        self.addCleanup(setattr, dbsr, "_slow_list_pages", 0)

    def test_timeout_is_retried_with_a_longer_wait(self) -> None:
        page = _FakePage([dbsr.PlaywrightTimeoutError("Page.goto: Timeout 10000ms exceeded."), None])

        dbsr.goto_list_page(page, "https://example.dbsr.jp/index.php/1?Template=list", 10_000)

        self.assertEqual(page.timeouts, [10_000, dbsr.LIST_GOTO_RETRY_MIN_TIMEOUT_MS])

    def test_slow_source_waits_long_from_the_start(self) -> None:
        # 新城市は 1 頁に 11 秒ほどかかり、どの頁も 10 秒で切って開き直していた（2026-12）。
        slow = dbsr.LIST_GOTO_SLOW_PAGES
        page = _FakePage([dbsr.PlaywrightTimeoutError("t"), None] * slow + [None])

        for _ in range(slow + 1):
            dbsr.goto_list_page(page, "https://www.city.shinshiro.aichi.dbsr.jp/", 10_000)

        self.assertEqual(
            page.timeouts,
            [10_000, dbsr.LIST_GOTO_RETRY_MIN_TIMEOUT_MS] * slow + [dbsr.LIST_GOTO_RETRY_MIN_TIMEOUT_MS],
        )

    def test_connection_resets_do_not_count_as_slow(self) -> None:
        slow = dbsr.LIST_GOTO_SLOW_PAGES
        page = _FakePage([dbsr.PlaywrightError("net::ERR_CONNECTION_RESET"), None] * slow + [None])

        for _ in range(slow + 1):
            dbsr.goto_list_page(page, "https://example.dbsr.jp/", 10_000)

        self.assertEqual(page.timeouts[-1], 10_000)

    def test_connection_reset_is_retried(self) -> None:
        page = _FakePage([dbsr.PlaywrightError("net::ERR_CONNECTION_RESET at https://example.dbsr.jp/"), None])

        dbsr.goto_list_page(page, "https://example.dbsr.jp/", 10_000)

        self.assertEqual(len(page.timeouts), 2)

    def test_other_errors_are_not_retried(self) -> None:
        page = _FakePage([dbsr.PlaywrightError("Target page, context or browser has been closed")])

        with self.assertRaises(dbsr.PlaywrightError):
            dbsr.goto_list_page(page, "https://example.dbsr.jp/", 10_000)
        self.assertEqual(len(page.timeouts), 1)

    def test_gives_up_after_retries(self) -> None:
        page = _FakePage([dbsr.PlaywrightTimeoutError("t")] * 3)

        with self.assertRaises(dbsr.PlaywrightTimeoutError):
            dbsr.goto_list_page(page, "https://example.dbsr.jp/", 10_000)
        self.assertEqual(len(page.timeouts), 1 + len(dbsr.LIST_GOTO_RETRY_WAITS_SECONDS))

    def test_stops_retrying_while_the_source_is_down(self) -> None:
        attempts_per_call = 1 + len(dbsr.LIST_GOTO_RETRY_WAITS_SECONDS)
        give_up = dbsr.LIST_GOTO_RETRY_GIVE_UP_AFTER
        page = _FakePage([dbsr.PlaywrightTimeoutError("t")] * (attempts_per_call * give_up + 1) + [None])

        for _ in range(give_up + 1):
            with self.assertRaises(dbsr.PlaywrightTimeoutError):
                dbsr.goto_list_page(page, "https://example.dbsr.jp/", 10_000)
        self.assertEqual(len(page.timeouts), attempts_per_call * give_up + 1)

        dbsr.goto_list_page(page, "https://example.dbsr.jp/", 10_000)
        self.assertEqual(dbsr._consecutive_exhausted_gotos, 0)

    def test_retry_does_not_run_past_the_discovery_deadline(self) -> None:
        page = _FakePage([dbsr.PlaywrightTimeoutError("t"), None])

        with self.assertRaises(dbsr.DiscoveryTimeoutError):
            dbsr.goto_list_page(page, "https://example.dbsr.jp/", 10_000, deadline=0.0)
        self.assertEqual(len(page.timeouts), 1)

    def test_server_error_status_is_retried(self) -> None:
        # page.goto は 503 でも例外を投げない。見ないとエラー画面を 0 件の一覧として読む。
        page = _FakePage([503, 200])

        dbsr.goto_list_page(page, "https://www.pref.hiroshima.dbsr.jp/index.php/1?Template=list&Page=3", 10_000)

        self.assertEqual(len(page.timeouts), 2)

    def test_server_error_status_that_persists_is_raised(self) -> None:
        page = _FakePage([503] * 3)

        with self.assertRaises(dbsr.ListPageStatusError):
            dbsr.goto_list_page(page, "https://example.dbsr.jp/", 10_000)
        self.assertEqual(len(page.timeouts), 1 + len(dbsr.LIST_GOTO_RETRY_WAITS_SECONDS))

    def test_not_found_is_not_retried(self) -> None:
        page = _FakePage([404])

        dbsr.goto_list_page(page, "https://example.dbsr.jp/", 10_000)

        self.assertEqual(len(page.timeouts), 1)


class _LoadStatePage:
    url = "https://www.pref.hiroshima.dbsr.jp/index.php/5572008?Template=list&Cabinet=1"

    def wait_for_load_state(self, state, timeout=None):
        return None


class ListReadNavigationRetryTest(unittest.TestCase):
    """読み込みのあとで取得元がページを移しても、その一覧を落とさない（広島県で 163 会期のうち 13）。"""

    URL = "https://www.pref.hiroshima.dbsr.jp/index.php/5572008?Template=list&Cabinet=1"
    DESTROYED = "Locator.count: Execution context was destroyed, most likely because of a navigation"

    def setUp(self) -> None:
        self.gotos = mock.patch.object(dbsr, "goto_list_page").start()
        mock.patch.object(dbsr.time, "sleep").start()
        self.addCleanup(mock.patch.stopall)

    def read(self, outcomes: list):
        reader = mock.patch.object(dbsr, "collect_document_rows_from_open_list", side_effect=outcomes).start()
        return reader, dbsr.collect_list_page_documents(_LoadStatePage(), self.URL, 10_000)

    def test_list_is_reopened_and_read_after_the_page_moved(self) -> None:
        row = dbsr.DocumentRow(title="2月定例会", url=self.URL + "&DocumentID=1", held_on="2026-02-17")

        reader, rows = self.read([dbsr.PlaywrightError(self.DESTROYED), [row]])

        self.assertEqual(rows, [row])
        self.assertEqual(self.gotos.call_count, 2)
        self.assertEqual(reader.call_count, 2)

    def test_page_that_keeps_moving_is_given_up(self) -> None:
        outcomes = [dbsr.PlaywrightError(self.DESTROYED)] * (dbsr.LIST_READ_NAVIGATION_RETRIES + 1)

        with self.assertRaises(dbsr.PlaywrightError):
            self.read(outcomes)
        self.assertEqual(self.gotos.call_count, dbsr.LIST_READ_NAVIGATION_RETRIES + 1)

    def test_other_browser_errors_are_not_retried(self) -> None:
        with self.assertRaises(dbsr.PlaywrightError):
            self.read([dbsr.PlaywrightError("Target page, context or browser has been closed")])
        self.assertEqual(self.gotos.call_count, 1)


class DeferredListRetryTest(unittest.TestCase):
    """開けなかった会議一覧は、ほかを見終えてからもう一度開く（広島県で 227 のうち 5 が落ちた）。"""

    BASE = "https://www.pref.hiroshima.dbsr.jp/index.php/"
    FEB = BASE + "2412451?Template=list&Cabinet=1&TermStart=2025-02-17"
    JUN = BASE + "2412451?Template=list&Cabinet=1&TermStart=2025-06-23"

    def setUp(self) -> None:
        self.sleep = mock.patch.object(dbsr.time, "sleep").start()
        pages = [
            dbsr.ListPage(title="２月定例会", year_label="令和７年", url=url, meeting_group="定例会", auxiliary_docs=[])
            for url in (self.FEB, self.JUN)
        ]
        mock.patch.object(dbsr, "discover_list_pages", return_value=(pages, "")).start()
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(setattr, dbsr, "_consecutive_exhausted_gotos", 0)
        dbsr.ABANDONED_LIST_PAGES.clear()
        self.addCleanup(dbsr.ABANDONED_LIST_PAGES.clear)

    def discover(self, outcomes: dict[str, list]):
        opened: list[str] = []

        def collect(_page, list_url, _timeout_ms, **_kwargs):
            opened.append(list_url)
            outcome = outcomes[list_url].pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            if callable(outcome):
                return outcome()
            return outcome

        mock.patch.object(dbsr, "collect_list_page_documents", side_effect=collect).start()
        report: dict = {}
        meetings = dbsr.discover_meeting_items(None, {"base_url": self.BASE}, 10_000, coverage_report=report)
        return opened, meetings, report

    @staticmethod
    def row(list_url: str, held_on: str) -> dbsr.DocumentRow:
        return dbsr.DocumentRow(title="本文", url=list_url + "&DocumentID=1", held_on=held_on)

    def test_list_is_opened_again_after_the_others(self) -> None:
        opened, meetings, report = self.discover({
            self.FEB: [dbsr.PlaywrightTimeoutError("Page.goto: Timeout 30000ms exceeded."), [self.row(self.FEB, "2025-02-17")]],
            self.JUN: [[self.row(self.JUN, "2025-06-23")]],
        })

        self.assertEqual(opened, [self.FEB, self.JUN, self.FEB])
        self.assertEqual({item.held_on for item in meetings}, {"2025-02-17", "2025-06-23"})
        self.assertEqual(report["failed_list_page_count"], 0)
        self.sleep.assert_called_once_with(dbsr.LIST_DEFERRED_RETRY_WAIT_SECONDS)

    def test_list_that_fails_again_is_counted_as_failed(self) -> None:
        destroyed = dbsr.PlaywrightError("Locator.count: Execution context was destroyed")
        opened, meetings, report = self.discover({
            self.FEB: [destroyed, destroyed],
            self.JUN: [[self.row(self.JUN, "2025-06-23")]],
        })

        self.assertEqual(opened, [self.FEB, self.JUN, self.FEB])
        self.assertEqual([item.held_on for item in meetings], ["2025-06-23"])
        self.assertEqual(report["failed_list_page_count"], 1)

    def test_time_limit_during_the_second_try_keeps_what_was_found(self) -> None:
        _opened, meetings, report = self.discover({
            self.FEB: [dbsr.PlaywrightTimeoutError("t"), dbsr.DiscoveryTimeoutError("制限時間")],
            self.JUN: [[self.row(self.JUN, "2025-06-23")]],
        })

        self.assertEqual([item.held_on for item in meetings], ["2025-06-23"])
        self.assertEqual(report["failed_list_page_count"], 1)

    def test_time_limit_in_the_first_pass_still_stops_discovery(self) -> None:
        with self.assertRaises(dbsr.DiscoveryTimeoutError):
            self.discover({self.FEB: [dbsr.DiscoveryTimeoutError("制限時間")], self.JUN: []})

    def stopped_partway(self, rows: list):
        """2 ページ目を開けずに、1 ページ目の行だけ返して降りた一覧。"""

        def outcome():
            dbsr.ABANDONED_LIST_PAGES.append(f"次のページを開けなかった: {self.FEB}&Page=2")
            return rows

        return outcome

    def test_list_that_stopped_partway_is_read_again(self) -> None:
        # 広島県は委員会の一覧の 2 ページ目が 429 で開けず、これ 1 件で取りこぼし扱いになった。
        first = self.row(self.FEB, "2025-02-17")
        second = dbsr.DocumentRow(title="本文", url=self.FEB + "&DocumentID=2", held_on="2025-02-18")
        opened, meetings, report = self.discover({
            self.FEB: [self.stopped_partway([first]), [first, second]],
            self.JUN: [[self.row(self.JUN, "2025-06-23")]],
        })

        self.assertEqual(opened, [self.FEB, self.JUN, self.FEB])
        self.assertEqual({item.held_on for item in meetings}, {"2025-02-17", "2025-02-18", "2025-06-23"})
        self.assertEqual(dbsr.ABANDONED_LIST_PAGES, [])
        self.assertEqual(report["failed_list_page_count"], 0)

    def test_day_split_across_pages_is_grouped_after_the_second_read(self) -> None:
        # 1 回目の行で先にまとめると、欠けた会議が入って読み直した側が同じ題で捨てられる。
        first = self.row(self.FEB, "2025-02-17")
        second = dbsr.DocumentRow(title="本文", url=self.FEB + "&DocumentID=2", held_on="2025-02-17")
        _opened, meetings, _report = self.discover({
            self.FEB: [self.stopped_partway([first]), [first, second]],
            self.JUN: [[self.row(self.JUN, "2025-06-23")]],
        })

        [meeting] = [item for item in meetings if item.held_on == "2025-02-17"]
        self.assertEqual(meeting.doc_urls, [first.url, second.url])

    def test_list_that_stops_partway_again_keeps_both_reads(self) -> None:
        first = self.row(self.FEB, "2025-02-17")
        second = dbsr.DocumentRow(title="本文", url=self.FEB + "&DocumentID=2", held_on="2025-02-18")
        _opened, meetings, _report = self.discover({
            self.FEB: [self.stopped_partway([first]), self.stopped_partway([second])],
            self.JUN: [[self.row(self.JUN, "2025-06-23")]],
        })

        self.assertEqual({item.held_on for item in meetings}, {"2025-02-17", "2025-02-18", "2025-06-23"})
        self.assertEqual(len(dbsr.ABANDONED_LIST_PAGES), 1)

    def test_rows_of_the_first_read_are_kept_when_the_second_cannot_open(self) -> None:
        _opened, meetings, report = self.discover({
            self.FEB: [self.stopped_partway([self.row(self.FEB, "2025-02-17")]), dbsr.PlaywrightTimeoutError("t")],
            self.JUN: [[self.row(self.JUN, "2025-06-23")]],
        })

        self.assertEqual({item.held_on for item in meetings}, {"2025-02-17", "2025-06-23"})
        # 落ちたのは 2 ページ目なので、1 回目の記録のまま 1 件と数える（一覧ごとの失敗には足さない）。
        self.assertEqual(len(dbsr.ABANDONED_LIST_PAGES), 1)
        self.assertEqual(report["failed_list_page_count"], 0)


class _Node:
    """テスト用の DOM 要素。セレクタごとに子要素を持たせる。"""

    def __init__(self, text: str = "", attrs: dict | None = None, children: dict | None = None) -> None:
        self.text = text
        self.attrs = attrs or {}
        self.children = children or {}


class _Locator:
    def __init__(self, nodes: list, log: list | None = None) -> None:
        self.nodes = nodes
        self.log = log if log is not None else []

    @property
    def first(self) -> "_Locator":
        return _Locator(self.nodes[:1], self.log)

    def nth(self, index: int) -> "_Locator":
        return _Locator(self.nodes[index:index + 1], self.log)

    def count(self) -> int:
        return len(self.nodes)

    def locator(self, selector: str) -> "_Locator":
        return _Locator([child for node in self.nodes for child in node.children.get(selector, [])], self.log)

    def inner_text(self, timeout=None) -> str:
        self.log.append(("inner_text", timeout))
        if not self.nodes:
            raise dbsr.PlaywrightTimeoutError("no element")
        return self.nodes[0].text

    def get_attribute(self, name: str, timeout=None):
        self.log.append(("get_attribute", timeout))
        if not self.nodes:
            raise dbsr.PlaywrightTimeoutError("no element")
        return self.nodes[0].attrs.get(name)

    def evaluate_all(self, _script: str) -> list:
        return [node.attrs.get("value") for node in self.nodes]


class _Page:
    def __init__(self, url: str, selectors: dict) -> None:
        self.url = url
        self.selectors = selectors

    def locator(self, selector: str) -> _Locator:
        return _Locator(self.selectors.get(selector, []))


def _fukuoka_item(number: int, held_on: str) -> _Node:
    # 福岡県の行は修飾子付きの .ans-title__item--name / --date で組まれている。
    anchor = _Node(f"第{number}回定例会 本文", {"href": f"index.php/1?Template=document&Id={number}#one"})
    return _Node(children={
        ".ans-title__item--name a": [anchor],
        ".ans-title__item--date": [_Node(f"開催日:{held_on}")],
    })


class FukuokaListMarkupTest(unittest.TestCase):
    """福岡県の一覧は 1 行ごとに既定の 10 秒を待ち、1 ページ 5 分かかっていた。"""

    URL = "https://www.pref.fukuoka.dbsr.jp/index.php/100000?Template=list"

    def test_rows_with_modifier_classes_are_read(self) -> None:
        page = _Page(self.URL, {
            "ul.result-document li.result-document__item": [_fukuoka_item(1, "2005-05-23"), _fukuoka_item(2, "2005-05-24")],
        })

        rows = dbsr.extract_document_rows_from_page(page)

        self.assertEqual([row.held_on for row in rows], ["2005-05-23", "2005-05-24"])
        self.assertEqual(rows[0].title, "第1回定例会 本文")
        self.assertIn("Id=1", rows[0].url)

    def test_missing_href_does_not_wait_the_page_default(self) -> None:
        log: list = []
        dbsr.safe_href(_Locator([], log))
        self.assertEqual(log, [("get_attribute", 1_500)])

    def test_last_page_is_read_from_page_buttons(self) -> None:
        # ページ送りが <a> ではなく <button name="Page" value="766"> で組まれている。
        buttons = [_Node(attrs={"value": value}) for value in ("2", "3", "766", "")]
        page = _Page(self.URL, {".pagination button[name='Page']": buttons})

        self.assertEqual(dbsr.last_page_number(page), 766)


class ListWalkCheckpointTest(unittest.TestCase):
    """歩いた位置は、そこまでに集めた行と対で残す。"""

    def setUp(self) -> None:
        import tempfile

        self.work_dir = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.work_dir, True)
        for name in (
            "LIST_WALK_RESUME", "LIST_WALK_REACHED", "LIST_WALK_ROWS", "LIST_WALK_CACHED_ROWS", "LIST_WALK_COMPLETED",
        ):
            getattr(dbsr, name).clear()
            self.addCleanup(getattr(dbsr, name).clear)
        mock.patch.object(dbsr, "LIST_WALK_PROGRESS_DIR", self.work_dir).start()
        self.addCleanup(mock.patch.stopall)

    def test_rows_are_saved_with_the_position(self) -> None:
        row = dbsr.DocumentRow(title="本文", url="https://x.dbsr.jp/index.php/1?Id=1", held_on="2005-05-23")
        dbsr.LIST_WALK_RESUME["k"] = 100
        dbsr.LIST_WALK_REACHED["k"] = 50
        dbsr.LIST_WALK_ROWS["k"] = [row]

        dbsr.save_list_walk_checkpoint()

        # 前回より手前の位置へは戻さない。
        self.assertEqual(dbsr.gijiroku_storage.load_list_walk_progress(self.work_dir), {"k": 100})
        self.assertEqual(
            dbsr.gijiroku_storage.load_list_walk_rows(self.work_dir),
            {"k": [{"title": "本文", "url": row.url, "held_on": "2005-05-23"}]},
        )

    def test_cached_rows_of_walks_not_visited_are_kept(self) -> None:
        cached = dbsr.DocumentRow(title="前回", url="https://x.dbsr.jp/index.php/1?Id=9", held_on="2001-01-01")
        dbsr.LIST_WALK_CACHED_ROWS["old"] = [cached]
        dbsr.LIST_WALK_REACHED["new"] = 25
        dbsr.LIST_WALK_ROWS["new"] = []

        dbsr.save_list_walk_checkpoint()

        self.assertEqual(list(dbsr.gijiroku_storage.load_list_walk_rows(self.work_dir)), ["old"])

    def test_clearing_rows_keeps_the_position(self) -> None:
        dbsr.LIST_WALK_REACHED["k"] = 30
        dbsr.LIST_WALK_ROWS["k"] = [dbsr.DocumentRow(title="t", url="u", held_on="2005-05-23")]
        dbsr.save_list_walk_checkpoint()

        dbsr.gijiroku_storage.clear_list_walk_rows(self.work_dir)

        self.assertEqual(dbsr.gijiroku_storage.load_list_walk_rows(self.work_dir), {})
        self.assertEqual(dbsr.gijiroku_storage.load_list_walk_progress(self.work_dir), {"k": 30})


class _WalkPage:
    """Page= で開くページが変わる一覧。最後のページはボタンの value で申告する。"""

    def __init__(self, url: str, rows_per_page: dict[int, list]) -> None:
        self.rows_per_page = rows_per_page
        self.opened: list[int] = []
        self.goto(url)

    def goto(self, url: str, **_kwargs) -> None:
        from urllib.parse import parse_qs, urlsplit

        self.url = url
        self.current = int(parse_qs(urlsplit(url).query).get("Page", ["1"])[0])
        self.opened.append(self.current)

    def wait_for_load_state(self, *_args, **_kwargs) -> None:
        return None

    def inner_text(self, *_args, **_kwargs) -> str:
        return ""

    def locator(self, selector: str) -> _Locator:
        if selector == "ul.result-document li.result-document__item":
            return _Locator(self.rows_per_page.get(self.current, []))
        if selector == ".pagination button[name='Page']":
            return _Locator([_Node(attrs={"value": str(max(self.rows_per_page))})])
        return _Locator([])


class ListWalkResumeTest(unittest.TestCase):
    URL = "https://www.pref.fukuoka.dbsr.jp/index.php/100000?Template=list&ListOrder=Asc"

    def setUp(self) -> None:
        for name in (
            "LIST_WALK_RESUME", "LIST_WALK_REACHED", "LIST_WALK_ROWS", "LIST_WALK_CACHED_ROWS",
            "LIST_WALK_RESUMED", "LIST_WALK_TIMED_OUT", "ABANDONED_LIST_PAGES", "REPEATED_LIST_PAGES",
            "DECLARED_DOCUMENT_TOTALS", "LIST_WALK_RETRY_FROM", "LIST_WALK_COMPLETED",
        ):
            getattr(dbsr, name).clear()
            self.addCleanup(getattr(dbsr, name).clear)

    def test_resumed_walk_keeps_rows_the_killed_run_had_not_written(self) -> None:
        # 前回は 3 ページ目まで歩いたが、meetings_index へ書く前に止まった。
        key = dbsr.list_walk_key(self.URL)
        dbsr.LIST_WALK_RESUME[key] = 3
        dbsr.LIST_WALK_CACHED_ROWS[key] = [
            dbsr.DocumentRow(title="第1回定例会 本文", url=f"https://www.pref.fukuoka.dbsr.jp/index.php/1?Template=document&Id={n}", held_on="2005-05-23")
            for n in (1, 2)
        ]
        page = _WalkPage(self.URL, {1: [_fukuoka_item(1, "2005-05-23")], 2: [_fukuoka_item(2, "2005-05-24")], 3: [_fukuoka_item(3, "2005-05-25")]})

        rows = dbsr.collect_document_rows_from_open_list(page, 1_000)

        self.assertEqual(page.opened, [1, 3])  # 1・2 ページ目は開き直さない
        self.assertEqual(sorted(row.url.split("Id=")[1] for row in rows), ["1", "2", "3"])
        self.assertEqual(dbsr.LIST_WALK_RESUMED, [key])
        self.assertIs(dbsr.LIST_WALK_ROWS[key], rows)

    def test_walk_from_the_start_ignores_cached_rows(self) -> None:
        key = dbsr.list_walk_key(self.URL)
        dbsr.LIST_WALK_CACHED_ROWS[key] = [dbsr.DocumentRow(title="古い行", url="https://x/old", held_on="2001-01-01")]
        page = _WalkPage(self.URL, {1: [_fukuoka_item(1, "2005-05-23")], 2: [_fukuoka_item(2, "2005-05-24")]})

        rows = dbsr.collect_document_rows_from_open_list(page, 1_000)

        self.assertEqual(page.opened, [1, 2])
        self.assertNotIn("https://x/old", [row.url for row in rows])


class FinishedWalkTest(unittest.TestCase):
    """歩き終えた一覧は、次の回に先頭から見る。最後のページから始めると新しい会議録を見落とす。"""

    URL = "https://x.dbsr.jp/index.php/100000?Template=list&QueryType=New"

    def setUp(self) -> None:
        for name in (
            "LIST_WALK_RESUME", "LIST_WALK_REACHED", "LIST_WALK_ROWS", "LIST_WALK_CACHED_ROWS", "LIST_WALK_COMPLETED",
            "LIST_WALK_RESUMED", "LIST_WALK_TIMED_OUT", "ABANDONED_LIST_PAGES", "REPEATED_LIST_PAGES",
            "DECLARED_DOCUMENT_TOTALS", "LIST_WALK_RETRY_FROM", "LIST_WALK_COMPLETED",
        ):
            getattr(dbsr, name).clear()
            self.addCleanup(getattr(dbsr, name).clear)
        self.key = dbsr.list_walk_key(self.URL)

    @staticmethod
    def _page(url: str, days: list[str]) -> "_WalkPage":
        return _WalkPage(url, {number: [_fukuoka_item(number, day)] for number, day in enumerate(days, start=1)})

    def _saved_progress(self) -> dict:
        import shutil
        import tempfile

        work_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work_dir, True)
        with mock.patch.object(dbsr, "LIST_WALK_PROGRESS_DIR", work_dir):
            dbsr.save_list_walk_checkpoint()
        return dbsr.gijiroku_storage.load_list_walk_progress(work_dir)

    def test_finished_walk_starts_over_and_reads_the_new_first_page(self) -> None:
        dbsr.collect_document_rows_from_open_list(self._page(self.URL, ["2026-03-03", "2026-03-02", "2026-03-01"]), 1_000)
        saved = self._saved_progress()
        self.assertEqual(saved, {f"done:{self.key}": 3})

        dbsr.LIST_WALK_RESUME.update(saved)
        page = self._page(self.URL, ["2026-03-04", "2026-03-03", "2026-03-02", "2026-03-01"])
        rows = dbsr.collect_document_rows_from_open_list(page, 1_000)

        self.assertEqual(page.opened, [1, 2, 3, 4])
        self.assertEqual(rows[0].held_on, "2026-03-04")
        self.assertEqual(dbsr.LIST_WALK_RESUMED, [])

    def test_position_saved_before_the_mark_existed(self) -> None:
        # 前回の収録が complete なら、残っている位置は「終わり」。途中で止まった回なら続きから。
        dbsr.LIST_WALK_RESUME[self.key] = 3
        with mock.patch.object(dbsr, "LIST_WALK_PREVIOUS_COMPLETE", True):
            page = self._page(self.URL, ["2026-03-03", "2026-03-02", "2026-03-01"])
            dbsr.collect_document_rows_from_open_list(page, 1_000)
        self.assertEqual(page.opened, [1, 2, 3])

        dbsr.LIST_WALK_RESUME.clear()
        dbsr.LIST_WALK_RESUME[self.key] = 3
        page = self._page(self.URL, ["2026-03-03", "2026-03-02", "2026-03-01"])
        dbsr.collect_document_rows_from_open_list(page, 1_000)
        self.assertEqual(page.opened, [1, 3])

    def test_long_walk_ends_where_everything_is_known_and_old(self) -> None:
        recent = dbsr.datetime.date.today().isoformat()
        days = [recent, recent, "2005-05-23", "2005-05-22", "2005-05-21"]
        known = {str(number) for number in range(1, 6)}
        dbsr.LIST_WALK_RESUME[f"done:{self.key}"] = 5
        page = self._page(self.URL, days)
        with mock.patch.object(dbsr, "LIST_FULL_REWALK_PAGES", 2):
            rows = dbsr.collect_document_rows_from_open_list(page, 1_000, known_ids=known)
        # 新しい日付のページは、知っている会議だけでも先へ進む（委員会の記録は遅れて載る）。
        self.assertEqual(page.opened, [1, 2, 3])
        self.assertEqual(len(rows), 3)
        self.assertEqual(dbsr.LIST_WALK_RESUMED, [self.key])

        # 歩き終えたことが無ければ、最後まで歩く。
        dbsr.LIST_WALK_RESUME.clear()
        page = self._page(self.URL, days)
        with mock.patch.object(dbsr, "LIST_FULL_REWALK_PAGES", 2):
            dbsr.collect_document_rows_from_open_list(page, 1_000, known_ids=known)
        self.assertEqual(page.opened, [1, 2, 3, 4, 5])

    def test_oldest_first_list_goes_back_a_tenth(self) -> None:
        self.assertEqual(dbsr.next_start_page(self.URL + "&ListOrder=Asc", 3897), 3507)
        self.assertEqual(dbsr.next_start_page(self.URL + "&ListOrder=Asc", 20), 1)
        self.assertEqual(dbsr.next_start_page(self.URL, 3897), 1)


class WholePeriodListTest(unittest.TestCase):
    """年度別の一覧に載らない会議を、全期間の一覧から拾う（京都府・長崎市・富山県）。"""

    BASE = "https://x.dbsr.jp/index.php/"

    def setUp(self) -> None:
        for name in ("LIST_WALK_RESUMED", "ABANDONED_LIST_PAGES", "LIST_WALK_TIMED_OUT"):
            getattr(dbsr, name).clear()
            self.addCleanup(getattr(dbsr, name).clear)

    def _row(self, number: int, title: str, day: str) -> "dbsr.DocumentRow":
        return dbsr.DocumentRow(title=title, url=f"{self.BASE}7?Template=document&Id={number}", held_on=day)

    def _missing(self, rows, walked_ids, *, found=None, walked_items=(), previous=(), report=None):
        page = mock.Mock()
        with mock.patch.object(dbsr, "goto_list_page"), \
                mock.patch.object(dbsr, "extract_document_rows_from_page", return_value=rows[:2]), \
                mock.patch.object(dbsr, "whole_period_document_count", return_value=len(rows) if found is None else found), \
                mock.patch.object(dbsr, "collect_document_rows_from_open_list", return_value=rows) as walk:
            items = dbsr.meetings_missing_from_lists(
                page, self.BASE, 1_000, 60, set(walked_ids), list(walked_items), list(previous), report
            )
        return items, walk

    def test_nothing_to_do_when_the_lists_already_have_every_document(self) -> None:
        rows = [self._row(1, "令和８年第１回定例会（第１号） 本文", "2026-03-01"), self._row(2, "令和８年第１回定例会（第１号） 名簿", "2026-03-01")]
        items, walk = self._missing(rows, {"1", "2"})
        self.assertEqual(items, [])
        walk.assert_not_called()

    def test_unknown_total_is_walked(self) -> None:
        rows = [self._row(1, "令和８年第１回定例会（第１号） 本文", "2026-03-01")]
        _items, walk = self._missing(rows, {"1"}, found=0)
        walk.assert_called_once()

    def test_only_meetings_missing_from_the_lists_are_added(self) -> None:
        rows = [
            self._row(1, "令和８年第１回定例会（第１号） 本文", "2026-03-01"),
            self._row(2, "令和８年第１回定例会（第１号） 名簿", "2026-03-01"),
            self._row(3, "長崎市：令和８年議会運営委員会 本文", "2026-03-01"),
            self._row(4, "長崎市：令和８年議会運営委員会 名簿", "2026-03-01"),
            self._row(5, "令和８年総務委員会 次第", "2026-03-02"),
            self._row(6, "令和８年第５回（９月）定例会（第10日目） 本文", "2026-09-10"),
        ]
        report: dict = {}
        items, _walk = self._missing(rows, {"1", "2"}, report=report)
        self.assertEqual(
            [(item.held_on, item.meeting_group, [dbsr.document_identity(url) for url in item.doc_urls]) for item in items],
            [("2026-03-01", "議会運営委員会", ["3"]), ("2026-09-10", "定例会", ["6"])],
        )
        self.assertEqual((report["whole_period_documents"], report["whole_period_added"]), (6, 2))

    def test_two_sittings_on_one_day_stay_together(self) -> None:
        rows = [self._row(1, "令和８年予算特別委員会（第１号） 本文", "2026-03-01"), self._row(2, "令和８年予算特別委員会（第２号） 本文", "2026-03-01")]
        items, _walk = self._missing(rows, set())
        self.assertEqual(len(items), 1)
        self.assertEqual([dbsr.document_identity(url) for url in items[0].doc_urls], ["1", "2"])

    def test_lists_without_document_numbers_are_compared_by_day(self) -> None:
        # 富山県の年度別一覧は「その日の本会議」というリンクで、文書番号を持たない。
        walked = dbsr.MeetingItem(
            title="02月24日－本文", url="u", year_label="令和8年", meeting_group="２月定例会", held_on="2026-02-24",
            doc_urls=[self.BASE + "1?Template=document&TermStart=2026-02-24&TermEnd=2026-02-24"],
        )
        rows = [
            self._row(1, "令和８年２月定例会", "2026-02-24"),
            self._row(2, "令和８年２月予算特別委員会", "2026-02-24"),
            self._row(3, "令和８年２月定例会", "2026-02-25"),
        ]
        items, _walk = self._missing(rows, {dbsr.document_identity(walked.doc_urls[0])}, walked_items=[walked])
        self.assertEqual([(item.held_on, item.meeting_group) for item in items], [("2026-02-24", "２月予算特別委員会"), ("2026-02-25", "２月定例会")])

    def test_resumed_lists_are_compared_with_the_previous_run_too(self) -> None:
        previous = dbsr.MeetingItem(title="03月01日－本文", url="u", year_label="令和8年", held_on="2026-03-01", doc_urls=[self.BASE + "9?Template=document&Id=1"])
        rows = [self._row(1, "令和８年第１回定例会（第１号） 本文", "2026-03-01"), self._row(3, "令和８年総務委員会 本文", "2026-03-02")]
        dbsr.LIST_WALK_RESUMED.append("k")
        items, _walk = self._missing(rows, {"3"}, previous=[previous])
        self.assertEqual(items, [])

    def test_which_lists_already_cover_everything(self) -> None:
        self.assertTrue(dbsr.covers_whole_period(self.BASE + "1?Template=list"))
        self.assertTrue(dbsr.covers_whole_period(dbsr.whole_period_list_url(self.BASE)))
        self.assertTrue(dbsr.covers_whole_period(self.BASE + "1?Template=list&Cabinet=&TermStart=1990-01-01"))
        self.assertFalse(dbsr.covers_whole_period(self.BASE + "1?Template=list&Cabinet=1&TermStart=1970-01-01"))
        self.assertFalse(dbsr.covers_whole_period(self.BASE + "1?Template=list&TermStart=2026-02-01&TermEnd=2026-03-31"))
        self.assertFalse(dbsr.covers_whole_period(self.BASE + "1?Template=mokuji.hon.2026"))

    def test_document_count_wordings(self) -> None:
        rows = [self._row(1, "本文", "2026-03-01")]
        for text, expected in (
            ("検索条件に 2,204 文書 （ 9,999 発言）", 2204),
            ("文書 5,664 件 ( 90,248 発言)", 5664),
            ("1,503 件中 1 - 10 件目を表示", 1503),
            ("1,697 文書、 90,248 発言がみつかりました。", 1697),
        ):
            page = mock.Mock()
            page.inner_text.return_value = text
            self.assertEqual(dbsr.whole_period_document_count(page, rows), expected, text)

    def test_document_count_without_a_number(self) -> None:
        rows = [self._row(number, "本文", "2026-03-01") for number in range(10)]

        def page_with(nodes):
            page = mock.Mock()
            page.inner_text.return_value = "文書一覧"
            page.locator.return_value = _Locator(nodes)
            return page

        last = _Node("最後 >>", attrs={"href": self.BASE + "1?Template=list&Page=572"})
        self.assertEqual(dbsr.whole_period_document_count(page_with([_Node("2", attrs={"href": self.BASE + "1?Page=2"}), last]), rows), 5711)
        # 「最後」が無ければ、見えている番号はこの先の数ページ分だけ。何件あるか分からない。
        self.assertEqual(dbsr.whole_period_document_count(page_with([_Node("5", attrs={"href": self.BASE + "1?Page=5"})]), rows), 0)
        self.assertEqual(dbsr.whole_period_document_count(page_with([]), rows), 10)

    def test_documents_that_are_not_minutes(self) -> None:
        for title in ("建設水道委員会 日程", "協議事項・名簿", "令和８年９月定例会〔資料〕", "議決等結果一覧", "出席者及び付議事件", "〔請願文書表〕", "３日目 表紙"):
            self.assertIsNotNone(dbsr.NON_BODY_TITLE_RE.search(title), title)
        for title in ("令和８年経営企画委員会", "令和８年 第３回定例会（第５号） 会議記録", "２月定例会 総括質問", "委員長報告、討論、採決", "（第６号）　本文"):
            self.assertIsNone(dbsr.NON_BODY_TITLE_RE.search(title), title)


class _NextButton(_Locator):
    def __init__(self, page) -> None:
        super().__init__([_Node("次へ")])
        self.page = page

    @property
    def first(self) -> "_NextButton":
        return self

    def is_disabled(self, timeout=None) -> bool:
        return False

    def click(self, timeout=None) -> None:
        self.page.click_next()


class _PostedWalkPage(_WalkPage):
    """「次へ」のボタンで送ると、条件の無い URL のトップページ（0 件）へ落ちる一覧。

    `first_url` に条件が無ければ、フォームで送った結果をいま開いているだけで、
    どの URL を開いてもトップページになる（国分寺市・鹿児島県）。
    """

    def __init__(self, url: str, rows_per_page: dict[int, list], *, ignores_page: bool = False) -> None:
        self.ignores_page = ignores_page
        self.clicked = 0
        super().__init__(url, rows_per_page)
        self.is_top = False

    def goto(self, url: str, **kwargs) -> None:
        super().goto(url, **kwargs)
        self.is_top = "Template=" not in url
        if self.ignores_page:
            self.current = 1

    def title(self) -> str:
        return "トップページ | 鳥取県議会"

    def click_next(self) -> None:
        self.clicked += 1
        self.goto("https://www.pref.tottori.dbsr.jp/994511")

    def locator(self, selector: str) -> _Locator:
        if self.is_top:
            return _Locator([])
        if selector == ".pagination button[aria-label='次のページ']" and self.current < max(self.rows_per_page):
            return _NextButton(self)
        return super().locator(selector)


class PostedPagerTest(unittest.TestCase):
    """2026-12、鳥取県・国分寺市・鹿児島県が「取りこぼし」のまま毎回止まっていた。"""

    URL = "https://www.pref.tottori.dbsr.jp/index.php/2298900?Template=list&Cabinet=1"
    ROWS = {n: [_fukuoka_item(n, f"2026-03-0{n}")] for n in (1, 2, 3)}

    def setUp(self) -> None:
        for name in (
            "LIST_WALK_RESUME", "LIST_WALK_REACHED", "LIST_WALK_ROWS", "LIST_WALK_CACHED_ROWS",
            "LIST_WALK_RESUMED", "LIST_WALK_TIMED_OUT", "ABANDONED_LIST_PAGES", "REPEATED_LIST_PAGES",
            "DECLARED_DOCUMENT_TOTALS", "LIST_WALK_RETRY_FROM", "LIST_WALK_COMPLETED",
        ):
            getattr(dbsr, name).clear()
            self.addCleanup(getattr(dbsr, name).clear)
        self.sleep = mock.patch.object(dbsr.time, "sleep").start()
        self.addCleanup(mock.patch.stopall)

    def test_pager_button_that_drops_to_the_top_page_is_replaced_by_the_url(self) -> None:
        page = _PostedWalkPage(self.URL, self.ROWS)

        rows = dbsr.collect_document_rows_from_open_list(page, 1_000)

        self.assertEqual([row.url.split("Id=")[1] for row in rows], ["1", "2", "3"])
        self.assertEqual(dbsr.ABANDONED_LIST_PAGES, [])
        # 一度分かれば、残りのページではボタンを押さず、待ちもしない。
        self.assertEqual(page.clicked, 1)
        self.sleep.assert_called_once()

    def test_a_source_that_ignores_page_is_a_failure_not_the_end(self) -> None:
        page = _PostedWalkPage(self.URL, self.ROWS, ignores_page=True)

        rows = dbsr.collect_document_rows_from_open_list(page, 1_000)

        self.assertEqual(len(rows), 1)
        self.assertEqual(len(dbsr.ABANDONED_LIST_PAGES), 1)

    def test_a_posted_result_is_not_resumed_by_url(self) -> None:
        # 前回 3 ページ目まで歩いた記録があっても、いま開いている結果をそのまま先頭から読む。
        url = "https://www.city.kokubunji.tokyo.dbsr.jp/index.php/100000"
        page = _PostedWalkPage(url, {1: self.ROWS[1], 2: self.ROWS[2]})
        dbsr.LIST_WALK_RESUME[dbsr.list_walk_key(url)] = 2
        page.click_next = lambda: setattr(page, "current", page.current + 1)

        rows = dbsr.collect_document_rows_from_open_list(page, 1_000)

        self.assertEqual([row.url.split("Id=")[1] for row in rows], ["1", "2"])
        self.assertEqual(page.opened, [1])
        self.assertEqual(dbsr.ABANDONED_LIST_PAGES, [])


class TottoriViewTemplateTest(unittest.TestCase):
    """鳥取県が 2026 年に作り直した画面。一覧も本文も前のクラス名では読めない。"""

    def test_row_is_built_from_the_view_link(self) -> None:
        row = _Node("#21 令和８年２月定例会（第10号）　本文 開催日: 2026-03-18 ヒット発言: なし")
        anchor = _Node(
            "令和８年２月定例会（第10号）　本文",
            {"href": "https://www.pref.tottori.dbsr.jp/index.php/898491?Template=view&Id=2633#all:"},
            {"xpath=..": [_Node("#21 令和８年２月定例会（第10号）　本文")], "xpath=../..": [row]},
        )
        page = _Page("https://www.pref.tottori.dbsr.jp/100000?Template=list&Cabinet=1", {dbsr.DOCUMENT_ANCHOR_SELECTOR: [anchor]})

        rows = dbsr.extract_document_rows_from_page(page)

        self.assertEqual([(item.held_on, item.title) for item in rows], [("2026-03-18", "令和８年２月定例会（第10号）　本文")])
        self.assertEqual(rows[0].url, "https://www.pref.tottori.dbsr.jp/index.php/898491?Template=view&Id=2633")

    def test_heading_is_the_document_title_not_the_page_name(self) -> None:
        html = (
            '<h1 class="visually-hidden">会議録文書閲覧ページ</h1>'
            '<p class="view__title mb-0">令和８年２月定例会（第10号）　本文</p>'
        )
        self.assertEqual(dbsr.extract_document_heading(html), "令和８年２月定例会（第10号） 本文")


class FullPeriodUrlLikeSubmittedTest(unittest.TestCase):
    MENU = "https://www.city.kokubunji.tokyo.dbsr.jp/index.php/100000?Template=search-document"

    def test_only_a_list_as_long_as_the_posted_one_is_used(self) -> None:
        page = _WalkPage(self.MENU, {n: [_fukuoka_item(n, "2026-03-01")] for n in range(1, 6)})

        found = dbsr.full_period_url_like_submitted(page, self.MENU, 1_000, 1, 5)

        self.assertIn("/index.php/100000?Template=list&", found)
        self.assertIn("TermStart=1970-01-01", found)
        # フォームの結果の方が長ければ、期間の外に文書がある。使わない。
        self.assertEqual(dbsr.full_period_url_like_submitted(page, self.MENU, 1_000, 1, 6), "")


class _FlakyWalkPage(_WalkPage):
    """決まったページだけ、開くときに時間切れになる一覧。"""

    def __init__(self, url: str, rows_per_page: dict[int, list], *, fail_once=(), fail_always=()) -> None:
        self.fail_once = set(fail_once)
        self.fail_always = set(fail_always)
        super().__init__(url, rows_per_page)

    def goto(self, url: str, **kwargs) -> None:
        from urllib.parse import parse_qs, urlsplit

        number = int(parse_qs(urlsplit(url).query).get("Page", ["1"])[0])
        if number in self.fail_always or number in self.fail_once:
            self.fail_once.discard(number)
            raise dbsr.PlaywrightTimeoutError(f"Page.goto: Timeout {kwargs.get('timeout')}ms exceeded.")
        super().goto(url, **kwargs)


class ListWalkPageRetryTest(unittest.TestCase):
    """ページ送りの時間切れ 1 回で、残りのページを捨てない（春日市・福岡市）。"""

    URL = "https://www.city.kasuga.fukuoka.dbsr.jp/index.php/100000?Template=list&ListOrder=Asc"

    def setUp(self) -> None:
        for name in (
            "LIST_WALK_RESUME", "LIST_WALK_REACHED", "LIST_WALK_ROWS", "LIST_WALK_CACHED_ROWS",
            "LIST_WALK_RESUMED", "LIST_WALK_TIMED_OUT", "ABANDONED_LIST_PAGES", "REPEATED_LIST_PAGES",
            "DECLARED_DOCUMENT_TOTALS", "LIST_WALK_RETRY_FROM", "LIST_WALK_COMPLETED",
        ):
            getattr(dbsr, name).clear()
            self.addCleanup(getattr(dbsr, name).clear)
        dbsr._consecutive_exhausted_gotos = 0
        self.addCleanup(setattr, dbsr, "_consecutive_exhausted_gotos", 0)
        mock.patch.object(dbsr.time, "sleep").start()
        self.addCleanup(mock.patch.stopall)

    def _pages(self) -> dict:
        return {n: [_fukuoka_item(n, f"2005-05-{20 + n}")] for n in (1, 2, 3)}

    def test_timeout_on_the_next_page_is_retried(self) -> None:
        page = _FlakyWalkPage(self.URL, self._pages(), fail_once={2})

        rows = dbsr.collect_document_rows_from_open_list(page, 1_000)

        self.assertEqual(len(rows), 3)
        self.assertEqual(dbsr.ABANDONED_LIST_PAGES, [])

    def test_page_that_never_opens_is_abandoned_and_keeps_earlier_rows(self) -> None:
        page = _FlakyWalkPage(self.URL, self._pages(), fail_always={2})

        rows = dbsr.collect_document_rows_from_open_list(page, 1_000)

        self.assertEqual(len(rows), 1)
        self.assertEqual(len(dbsr.ABANDONED_LIST_PAGES), 1)
        self.assertIn("次のページを開けなかった", dbsr.ABANDONED_LIST_PAGES[0])
        self.assertEqual(dbsr.LIST_WALK_REACHED[dbsr.list_walk_key(self.URL)], 1)

    def test_second_read_continues_from_the_last_page_that_opened(self) -> None:
        # ほかを見終えてから読み直すときは、先頭から歩き直さない。
        page = _FlakyWalkPage(self.URL, self._pages(), fail_always={3})
        dbsr.collect_document_rows_from_open_list(page, 1_000)
        page.fail_always.clear()
        page.opened.clear()
        page.goto(self.URL)

        rows = dbsr.collect_document_rows_from_open_list(page, 1_000)

        self.assertEqual(page.opened, [1, 2, 3])
        self.assertEqual(sorted(row.url.split("Id=")[1] for row in rows), ["1", "2", "3"])
        self.assertEqual(dbsr.LIST_WALK_RETRY_FROM, {})

    def test_position_from_an_earlier_run_does_not_skip_pages_this_run_missed(self) -> None:
        # 前回は 3 ページ目まで歩いたが、今回は 2 ページ目で落ちた。読み直しは 2 ページ目から。
        key = dbsr.list_walk_key(self.URL)
        dbsr.LIST_WALK_RESUME[key] = 3
        pages = {n: [_fukuoka_item(n, f"2005-05-{20 + n}")] for n in (1, 2, 3, 4)}
        page = _FlakyWalkPage(self.URL, pages, fail_once={3}, fail_always={2})
        dbsr.collect_document_rows_from_open_list(page, 1_000)
        page.fail_always.clear()
        page.opened.clear()
        page.goto(self.URL)

        rows = dbsr.collect_document_rows_from_open_list(page, 1_000)

        self.assertEqual(sorted(row.url.split("Id=")[1] for row in rows), ["1", "2", "3", "4"])


HIROSHIMA_LIST_URL = (
    "https://www.pref.hiroshima.dbsr.jp/index.php/100000?Template=list&Cabinet=1"
    "&QueryType=New&TermEnd=2026-10-20&TermStart=1970-01-01"
)


class _HiroshimaListPage:
    """広島県議会の一覧を真似た取得元。

    行は div.result-document、ページ送りは前後 5 ページの番号と「次 >」のリンク。
    リンクはセッション番号付きの `index.php/6398926?Template=list&Page=N` で、
    QueryType=New を付けると Page= を無視して 1 ページ目を返す（実物で確認）。
    `blank` に挙げたページは、その回数だけ中身の無いページを `blank_status` で返す。
    """

    ROWS_PER_PAGE = 2

    def __init__(self, total_pages: int, *, blank=None, blank_status: int = 200, next_on_last_page: bool = False) -> None:
        self.total_pages = total_pages
        self.blank = dict(blank or {})
        self.blank_status = blank_status
        self.next_on_last_page = next_on_last_page
        self.opened: list[int] = []
        self.goto(HIROSHIMA_LIST_URL)

    def goto(self, url: str, **_kwargs) -> _Response:
        from urllib.parse import parse_qs, urlsplit

        query = parse_qs(urlsplit(url).query)
        self.url = url
        self.current = 1 if "New" in query.get("QueryType", []) else int(query.get("Page", ["1"])[0])
        self.opened.append(self.current)
        self.is_blank = self.blank.get(self.current, 0) > 0
        if self.is_blank:
            self.blank[self.current] -= 1
            return _Response(self.blank_status)
        return _Response(200)

    def wait_for_load_state(self, *_args, **_kwargs) -> None:
        return None

    def inner_text(self, *_args, **_kwargs) -> str:
        return ""

    def title(self) -> str:
        return "Service Unavailable" if self.is_blank else "広島県議会 議事録の閲覧と検索：検索結果"

    def _has_content(self) -> bool:
        return not self.is_blank and self.current <= self.total_pages

    def _rows(self) -> list:
        rows = []
        for offset in range(self.ROWS_PER_PAGE):
            number = (self.current - 1) * self.ROWS_PER_PAGE + offset + 1
            anchor = _Node(
                f"令和８年２月定例会（第{number}日）　本文",
                {"href": f"/index.php/6398926?Template=document&VoiceType=all&DocumentID={number}"},
            )
            rows.append(_Node(children={"a": [anchor], ".result-document-date": [_Node("2026-02-26")]}))
        return rows

    def _links(self) -> list:
        links = [
            _Node(str(number), {"href": f"/index.php/6398926?Template=list&Page={number}"})
            for number in range(max(1, self.current - 5), min(self.total_pages, self.current + 5) + 1)
            if number != self.current
        ]
        if self.current < self.total_pages or self.next_on_last_page:
            links.append(_Node("次 >", {"href": f"/index.php/6398926?Template=list&Page={self.current + 1}"}))
        return links

    def locator(self, selector: str) -> _Locator:
        if not self._has_content():
            return _Locator([])
        if selector == ".result-document:not(.result-document__item)":
            return _Locator(self._rows())
        if selector == ".pagination a":
            return _Locator(self._links())
        return _Locator([])


class HiroshimaListWalkTest(unittest.TestCase):
    """広島県は 221 ページある一覧の 3 ページ目が 0 件で返り、毎回エラー停止になっていた。"""

    def setUp(self) -> None:
        for name in (
            "LIST_WALK_RESUME", "LIST_WALK_REACHED", "LIST_WALK_ROWS", "LIST_WALK_CACHED_ROWS",
            "LIST_WALK_RESUMED", "LIST_WALK_TIMED_OUT", "ABANDONED_LIST_PAGES", "REPEATED_LIST_PAGES",
            "DECLARED_DOCUMENT_TOTALS", "LIST_WALK_RETRY_FROM", "LIST_WALK_COMPLETED",
        ):
            getattr(dbsr, name).clear()
            self.addCleanup(getattr(dbsr, name).clear)
        dbsr._consecutive_exhausted_gotos = 0
        self.addCleanup(setattr, dbsr, "_consecutive_exhausted_gotos", 0)
        self.sleep = mock.patch.object(dbsr.time, "sleep").start()
        self.addCleanup(mock.patch.stopall)

    def test_page_that_came_back_empty_once_is_read_after_a_pause(self) -> None:
        page = _HiroshimaListPage(5, blank={3: 1})

        rows = dbsr.collect_document_rows_from_open_list(page, 1_000)

        self.assertEqual(len(rows), 10)
        self.assertEqual(dbsr.ABANDONED_LIST_PAGES, [])
        self.assertEqual(page.opened, [1, 2, 3, 3, 4, 5])
        # すぐ開き直すと同じものが返るので、間を置いてから開き直す。
        self.sleep.assert_called_once_with(dbsr.LIST_GOTO_RETRY_WAITS_SECONDS[0])

    def test_server_error_page_is_retried_instead_of_read_as_empty(self) -> None:
        page = _HiroshimaListPage(5, blank={3: 1}, blank_status=503)

        rows = dbsr.collect_document_rows_from_open_list(page, 1_000)

        self.assertEqual(len(rows), 10)
        self.assertEqual(dbsr.ABANDONED_LIST_PAGES, [])
        self.assertEqual(page.opened, [1, 2, 3, 3, 4, 5])

    def test_page_that_stays_empty_is_abandoned_with_what_came_back(self) -> None:
        page = _HiroshimaListPage(5, blank={3: 99})

        rows = dbsr.collect_document_rows_from_open_list(page, 1_000)

        self.assertEqual(len(rows), 4)
        self.assertEqual(page.opened, [1, 2, 3] + [3] * len(dbsr.LIST_GOTO_RETRY_WAITS_SECONDS))
        self.assertEqual(len(dbsr.ABANDONED_LIST_PAGES), 1)
        # 次の本番の記録で、取得元が何を返していたかが分かるようにする。
        self.assertIn("一覧が0件で返った(HTTP 200 Service Unavailable)", dbsr.ABANDONED_LIST_PAGES[0])
        self.assertIn("Page=3", dbsr.ABANDONED_LIST_PAGES[0])

    def test_empty_page_past_the_last_page_is_the_end_not_a_failure(self) -> None:
        # 最終ページにも「次 >」を残し、その先を 0 件で返す取得元。
        page = _HiroshimaListPage(5, next_on_last_page=True)

        rows = dbsr.collect_document_rows_from_open_list(page, 1_000)

        self.assertEqual(len(rows), 10)
        self.assertEqual(dbsr.ABANDONED_LIST_PAGES, [])
        self.assertEqual(page.opened, [1, 2, 3, 4, 5, 6])
        self.sleep.assert_not_called()

    def test_resume_on_a_source_that_ignores_page_walks_from_the_start(self) -> None:
        # QueryType=New と Page=3 を一緒に渡すと 1 ページ目が返る。3 ページ目と数えない。
        key = dbsr.list_walk_key(HIROSHIMA_LIST_URL)
        dbsr.LIST_WALK_RESUME[key] = 3
        page = _HiroshimaListPage(5)

        rows = dbsr.collect_document_rows_from_open_list(page, 1_000)

        self.assertEqual(len(rows), 10)
        self.assertEqual(dbsr.LIST_WALK_RESUMED, [])
        self.assertEqual(dbsr.ABANDONED_LIST_PAGES, [])
        self.assertEqual(dbsr.LIST_WALK_REACHED[key], 5)

    def test_walk_key_drops_host_and_session_number_on_purpose(self) -> None:
        # 本番の記録の `https:///index.php?...` はホスト名の抜けではなく、
        # 実行ごとに変わるセッション番号ごと落とした識別子。URL を開くのには使わない。
        self.assertEqual(
            dbsr.list_walk_key(HIROSHIMA_LIST_URL.replace("100000", "6398926") + "&Page=3"),
            "https:///index.php?Cabinet=1&QueryType=New&Template=list&TermEnd=2026-10-20&TermStart=1970-01-01",
        )


class ListWalkPastEndTest(unittest.TestCase):
    def test_beyond_the_last_page_number(self) -> None:
        self.assertTrue(dbsr.list_walk_past_end(6, 5, 10, 0))

    def test_inside_the_page_numbers(self) -> None:
        self.assertFalse(dbsr.list_walk_past_end(3, 7, 20, 0))

    def test_declared_total_already_collected(self) -> None:
        self.assertTrue(dbsr.list_walk_past_end(3, 0, 20, 20))
        self.assertFalse(dbsr.list_walk_past_end(3, 0, 19, 20))

    def test_unknown_end_is_not_the_end(self) -> None:
        self.assertFalse(dbsr.list_walk_past_end(3, 0, 20, 0))



class ToyamaContentsAsListTest(unittest.TestCase):
    """富山県は一覧が無く、会期の目次から日ごとの本文を開く。

    目次そのものを会議として保存し、182 会議の本文がすべて目次だった（第75）。
    """

    BASE = "https://www.pref.toyama.dbsr.jp/index.php/100000"
    ANCHORS = dbsr.DOCUMENT_ANCHOR_SELECTOR

    def day_link(self, cabinet: str, day: str) -> _Node:
        href = f"{self.BASE}?QueryType=new&Template=document&CabinetName={cabinet}&TermStart={day}&TermEnd={day}"
        return _Node("本文を開く", {"href": href}, {"xpath=..": [self.contents], "xpath=../..": [self.contents]})

    def voice_link(self, voice: str) -> _Node:
        href = f"{self.BASE}?QueryType=new&Template=document&VoiceExpand1={voice}"
        return _Node("石 井 知 事", {"href": href}, {"xpath=..": [self.contents], "xpath=../..": [self.contents]})

    def setUp(self) -> None:
        # 会期の目次は 1 つの <pre> で、日付は「６月１３日」のように年が無い。
        self.contents = _Node("平成２４年６月定例会 □ ６月１３日 ［提案理由説明］ 目次を開く 本文を開く 石 井 知 事")

    def test_each_day_is_read_from_the_document_url(self) -> None:
        page = _Page(f"{self.BASE}?Template=mokuji.hon.2012-h24-06t-mok", {self.ANCHORS: [
            self.day_link("t", "2012-06-13"),
            self.voice_link("h24-0613t_001"),
            self.day_link("t", "2012-06-15"),
            self.day_link("y", "2012-06-22"),
        ]})

        rows = dbsr.extract_document_rows_from_page(page)

        self.assertEqual([row.held_on for row in rows], ["2012-06-13", "2012-06-15", "2012-06-22"])
        self.assertTrue(all("VoiceExpand1" not in row.url for row in rows))

    def test_a_multi_day_link_is_not_taken_as_one_day(self) -> None:
        self.assertIsNone(dbsr.single_day_from_document_url(
            f"{self.BASE}?Template=document&TermStart=2012-06-13&TermEnd=2012-06-27"
        ))

    def test_dated_rows_keep_the_old_reading(self) -> None:
        # 行に開催日がある取得元は、URL の日付を見ない。
        dated = _Node("第1回定例会 本文", {"href": f"{self.BASE}?Template=document&Id=1"},
                      {"xpath=..": [_Node("開催日:2005-05-23")]})
        page = _Page(self.BASE, {self.ANCHORS: [dated, self.day_link("t", "2012-06-13")]})

        rows = dbsr.extract_document_rows_from_page(page)

        self.assertEqual([row.held_on for row in rows], ["2005-05-23"])

    def test_the_contents_used_as_the_list_is_not_kept_as_a_document(self) -> None:
        class TitledPage(_Page):
            def title(self) -> str:
                return "会議録閲覧 | 富山県議会"

        mokuji = _Node("平成24年６月定例会", {"href": f"{self.BASE}?Template=mokuji.hon.2012-h24-06t-mok"})
        entries = _Locator([_Node(children={"a": [mokuji]})])
        items: dict = {}

        dbsr.collect_list_page_entries(TitledPage(self.BASE, {}), entries, "平成24年", items)

        (list_page,) = items.values()
        self.assertIn("mokuji.hon.2012-h24-06t-mok", list_page.url)
        self.assertEqual(list_page.meeting_group, "６月定例会")
        self.assertEqual(list_page.auxiliary_docs, [])


class VoiceContentsTest(unittest.TestCase):
    """目次に発言ごとのリンクしか無い取得元（新城市）。160 会議の本文がすべて目次だった。"""

    BASE = "https://www.city.shinshiro.aichi.dbsr.jp/index.php/8811007"

    def link(self, voice: str, voice_type: str = "all") -> _Node:
        contents = _Node("９月９日（本会議第２日） ○長田議員の質問 佐宗市民福祉部長の答弁")
        href = f"{self.BASE}?Expand1={voice}&QueryType=New&Template=document&VoiceType={voice_type}#one"
        return _Node("○長田議員の質問", {"href": href}, {"xpath=..": [contents], "xpath=../..": [contents]})

    def test_one_document_for_each_day(self) -> None:
        page = _Page(f"{self.BASE}?Template=mokuji_2013-h25-09t-mok", {dbsr.DOCUMENT_ANCHOR_SELECTOR: [
            self.link("h25-0904_001"), self.link("h25-0904_002"), self.link("h25-0909_001"), self.link("h25-0909_029"),
        ]})

        rows = dbsr.extract_document_rows_from_page(page)

        self.assertEqual([(row.held_on, row.title) for row in rows], [("2013-09-04", "本文"), ("2013-09-09", "本文")])
        self.assertIn("Expand1=h25-0909_001", rows[1].url)

    def test_the_day_is_read_from_the_voice_key(self) -> None:
        def day(voice: str, voice_type: str = "all"):
            return dbsr.day_from_voice_url(f"{self.BASE}?Expand1={voice}&Template=document&VoiceType={voice_type}")

        self.assertEqual(day("r08-0310_001"), ("r08-0310", "2026-03-10"))
        self.assertEqual(day("h11-1208_033"), ("h11-1208", "1999-12-08"))
        self.assertIsNone(day("h25-1332_001"))
        self.assertIsNone(day("36969"))
        # 発言 1 つだけを出す URL は、その日の会議録ではない。
        self.assertIsNone(day("h25-0909_001", "OneHit"))

    def test_the_body_is_only_the_speeches(self) -> None:
        page_html = (
            '<main class="document__voice"><h2>発言者の表示切り替え</h2><span class="voice__name">◯夏目勝吾議長</span>'
            '<li class="page-text__voice"><p class="page-text__text textwrap">'
            '<span class="page-text__number VoiceAnchor">491:</span> ◯夏目勝吾議長　お諮りします。<br /></p></li>'
            '<p>発言が指定されていません。</p></main>'
        )
        self.assertEqual(dbsr.extract_document_body(page_html), "◯夏目勝吾議長　お諮りします。")


class FramesetOutputTest(unittest.TestCase):
    """枠だけを保存していたファイルは、取れていないものとして取り直す。"""

    def test_only_the_frame_note_is_fetched_again(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            note = "このページをご覧になるには、フレーム表示ができるブラウザが必要です。"
            plans = []
            for name, text in (("枠", note), ("本文", "◯議長　これより会議を開きます。"), ("長い", note + "".join(chr(0x4E00 + i) for i in range(3000)))):
                path = gijiroku_storage.write_text(Path(tmp) / f"{name}.txt", text, compress=True)
                plans.append({"existing_output": path, "needs_work": False})
            plans.append({"existing_output": None, "needs_work": True})

            self.assertEqual(dbsr.reopen_frameset_outputs(plans), 1)

        self.assertEqual([plan["needs_work"] for plan in plans], [True, False, False, True])
        self.assertIsNone(plans[0]["existing_output"])


class RenumberedDocumentTest(unittest.TestCase):
    """会議録を足すたびに文書番号を付け替える取得元（福岡市・三鷹市など 45 自治体）。"""

    @staticmethod
    def item(number: str, held_on: str = "2026-05-26", session: str = "1"):
        url = f"https://e.jp/index.php/{session}?Template=doc-one-frame&DocumentID={number}&VoiceType=OneHit"
        return dbsr.MeetingItem(
            title="05月26日－本文",
            url=url,
            year_label="2026年 総務委員会",
            meeting_group="総務委員会",
            list_url=f"https://e.jp/index.php/{session}?Template=list&Cabinet=3",
            held_on=held_on,
            doc_urls=[url],
            doc_kind="minutes",
        )

    def test_the_old_number_does_not_stay_as_another_meeting(self) -> None:
        merged = dbsr.merge_meeting_items([self.item("4124", session="7")], [self.item("4104", session="8")])
        self.assertEqual([item.url for item in merged], [self.item("4124", session="7").url])

    def test_the_doubled_rows_do_not_count_as_a_shrink(self) -> None:
        rows = [self.item("4124"), self.item("4104"), self.item("4000", held_on="2026-02-20")]
        self.assertEqual(dbsr.repeated_item_count(rows), 1)

    def test_a_meeting_missing_from_this_walk_is_kept(self) -> None:
        merged = dbsr.merge_meeting_items([self.item("4124")], [self.item("4000", held_on="2026-02-20")])
        self.assertEqual(len(merged), 2)

    def test_the_text_of_another_day_is_not_saved(self) -> None:
        item = self.item("4104")
        text = "2025年02月06日：令和７年文教委員会　本文\n\n◯委員長　おはようございます。"
        with mock.patch.object(dbsr, "request_text", return_value=text):
            with self.assertRaises(dbsr.OtherMeetingError):
                dbsr.fetch_meeting_text(None, item, 1000)
        same_day = text.replace("2025年02月06日", "2026年05月26日")
        with mock.patch.object(dbsr, "request_text", return_value=same_day):
            count, saved = dbsr.fetch_meeting_text(None, item, 1000)
        self.assertEqual(count, 1)
        self.assertIn("おはようございます", saved)


if __name__ == "__main__":
    unittest.main()
