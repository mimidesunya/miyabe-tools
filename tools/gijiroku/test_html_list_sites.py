import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.gijiroku.scrapers import html_list_sites


ZENBUN_URL = "https://www3.pref.iwate.jp/gikai/user/www/Zenbun/"

# 入口のツリー。年 → 定例会 → 会議種別（目次へのリンク）の順に並ぶ。
ZENBUN_INDEX = """
<ul><li><a class="noline" href="#" onclick="clickTree(&#39;令和8年&#39;);"><span>令和8年</span></a>
  <span id="令和8年Children"><ul>
    <li><a class="noline" href="#" onclick="clickTree(&#39;令和8年2月定例会&#39;);"><span>令和8年2月定例会</span></a>
      <span><ul><li><a href="/gikai/user/www/Zenbun/mokuji/351" shape="rect"><span>予算特別委員会</span></a></li></ul>
      <ul><li><a href="/gikai/user/www/Zenbun/mokuji/352" shape="rect"><span>本会議</span></a></li></ul></span>
    </li></ul></span></li></ul>
<ul><li><a class="noline" href="#" onclick="clickTree(&#39;平成7年&#39;);"><span>平成7年</span></a>
  <span><ul><li><a class="noline" href="#" onclick="clickTree(&#39;平成7年12月定例会&#39;);"><span>平成7年12月定例会</span></a>
    <span><ul><li><a href="/gikai/user/www/Zenbun/mokuji/92" shape="rect"><span>本会議</span></a></li></ul></span>
  </li></ul></span></li></ul>
"""

# 目次。日の見出しのあとに、その日の発言者ごとの範囲が続く。
MOKUJI_352 = """
<a href="/gikai/user/www/Zenbun/page/352/1180240/1180270">第１号（２月13日）</a>
<a href="/gikai/user/www/Zenbun/page/352/1180271/1180293">佐々木（朋）議員</a>
<a href="/gikai/user/www/Zenbun/page/352/1180294/1180299">佐藤教育委員会教育長</a>
<a href="/gikai/user/www/Zenbun/page/352/1180300/1180310">第２号（２月19日）</a>
<a href="/gikai/user/www/Zenbun/page/352/1180311/1180432">臼澤議員</a>
"""
MOKUJI_351 = '<a href="/gikai/user/www/Zenbun/page/351/1172774/1173098">第１号<br>３月４日（水）</a>'
MOKUJI_92 = '<a href="/gikai/user/www/Zenbun/page/92/10/20">第１号（12月１日）</a>'

PAGE_HTML = """<html><body>
<table><tr><td>令和8年2月定例会　第15回岩手県議会定例会会議録</td></tr></table>
<table><tr><td>前へ</td><td><a href="/gikai/user/www/Zenbun/page/352/1180271/1180293">次へ</a></td></tr></table>
<div style="width:600px;max-width:600px;word-break:break-all;">第 15 回 岩 手 県 議 会 定 例 会 会 議 録（第１号）<br>〇議長（城内愛彦君）　これより本日の会議を開きます。<br></div>
<table><tr><td>前へ</td><td>次へ</td></tr></table>
</body></html>"""


class IwateKengikaiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.original_fetch = html_list_sites.fetch
        self.original_sleep = html_list_sites.time.sleep
        html_list_sites.time.sleep = lambda _seconds: None
        pages = {
            ZENBUN_URL: ZENBUN_INDEX,
            ZENBUN_URL + "mokuji/351": MOKUJI_351,
            ZENBUN_URL + "mokuji/352": MOKUJI_352,
            ZENBUN_URL + "mokuji/92": MOKUJI_92,
            ZENBUN_URL + "page/352/1180240/1180299": PAGE_HTML,
        }

        def fetch(_session, url, **_kwargs):
            if url not in pages:
                raise RuntimeError(f"404: {url}")
            return pages[url]

        html_list_sites.fetch = fetch

    def tearDown(self) -> None:
        html_list_sites.fetch = self.original_fetch
        html_list_sites.time.sleep = self.original_sleep

    def test_one_meeting_per_day_spanning_its_speakers(self) -> None:
        days = html_list_sites.IwateKengikai.day_ranges(MOKUJI_352, ZENBUN_URL + "mokuji/352")

        self.assertEqual(
            days,
            [
                ("第１号（２月13日）", ZENBUN_URL + "page/352/1180240/1180299"),
                ("第２号（２月19日）", ZENBUN_URL + "page/352/1180300/1180432"),
            ],
        )

    def test_tree_gives_session_kind_and_year(self) -> None:
        walk: dict = {}

        items = html_list_sites.IwateKengikai().discover(None, ZENBUN_URL, 1_000, walk)

        self.assertEqual(
            [(item.title, item.year_label, item.meeting_group) for item in items],
            [
                ("令和8年2月定例会 予算特別委員会 第１号 ３月４日（水）", "令和8年", "予算特別委員会"),
                ("令和8年2月定例会 本会議 第１号（２月13日）", "令和8年", "本会議"),
                ("令和8年2月定例会 本会議 第２号（２月19日）", "令和8年", "本会議"),
                ("平成7年12月定例会 本会議 第１号（12月１日）", "平成7年", "本会議"),
            ],
        )
        self.assertEqual(walk["missed_pages"], 0)

    def test_unopened_table_of_contents_is_counted(self) -> None:
        # 目次を開けなければ、その会議の日はまるごと見えない。数えて残す。
        del_url = ZENBUN_URL + "mokuji/92"
        original = html_list_sites.fetch

        def fetch(session, url, **kwargs):
            if url == del_url:
                raise RuntimeError("timeout")
            return original(session, url, **kwargs)

        html_list_sites.fetch = fetch
        walk: dict = {}

        items = html_list_sites.IwateKengikai().discover(None, ZENBUN_URL, 1_000, walk)

        self.assertEqual(len(items), 3)
        self.assertEqual(walk["missed_pages"], 1)

    def test_body_is_the_minutes_without_navigation(self) -> None:
        item = html_list_sites.MeetingItem(
            title="令和8年2月定例会 本会議 第１号（２月13日）",
            url=ZENBUN_URL + "page/352/1180240/1180299",
            year_label="令和8年",
            meeting_group="本会議",
        )

        text = html_list_sites.IwateKengikai().fetch_text(None, item, 1_000)

        self.assertTrue(text.startswith("第 15 回 岩 手 県 議 会 定 例 会 会 議 録（第１号）"))
        self.assertIn("これより本日の会議を開きます。", text)
        self.assertNotIn("次へ", text)


class _FakeResponse:
    def __init__(self, status: int, text: str = "") -> None:
        import requests

        self.status_code = status
        self.text = text
        self.encoding = "utf-8"
        self.apparent_encoding = "utf-8"
        self._requests = requests

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise self._requests.HTTPError(f"{self.status_code}", response=self)


class _FakeSession:
    def __init__(self, outcomes: list) -> None:
        self.outcomes = outcomes
        self.timeouts: list[float] = []

    def get(self, url, headers=None, timeout=None):
        self.timeouts.append(timeout)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class FetchRetryTest(unittest.TestCase):
    """時間切れ・接続断 1 回で一覧のページを諦めない（出水市）。"""

    def setUp(self) -> None:
        from unittest import mock

        html_list_sites._consecutive_exhausted_fetches = 0
        self.addCleanup(setattr, html_list_sites, "_consecutive_exhausted_fetches", 0)
        patcher = mock.patch.object(html_list_sites.time, "sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_timeout_is_retried_with_a_longer_wait(self) -> None:
        import requests

        session = _FakeSession([requests.Timeout("read timed out"), _FakeResponse(200, "ok")])

        self.assertEqual(html_list_sites.fetch(session, "https://example.jp/detail_select/1", timeout_ms=10_000), "ok")
        self.assertEqual(session.timeouts, [10.0, html_list_sites.FETCH_RETRY_MIN_TIMEOUT_MS / 1000.0])

    def test_not_found_is_not_retried(self) -> None:
        import requests

        session = _FakeSession([_FakeResponse(404)])

        with self.assertRaises(requests.HTTPError):
            html_list_sites.fetch(session, "https://example.jp/detail_select/9999", timeout_ms=10_000)
        self.assertEqual(len(session.timeouts), 1)


VOICETECHNO_URL = "https://www.voicetechno.net/MinutesSystem/Kama/"
H29_MARCH = [f"平成29年 第１回嘉麻市議会定例会会議録（第{d}日：平成29年３月{d + 1}日）" for d in (1, 2, 3)]
H29_MAY = ["平成29年 第１回嘉麻市議会臨時会会議録（第１日：平成29年５月９日）"]
H29_JUNE = [f"平成29年 第２回嘉麻市議会定例会会議録（第{d}日：平成29年６月{d + 8}日）" for d in (1, 2)]
# 年 → 種別 → 開催回数 → 会議名。嘉麻市の平成29年と同じく、会議 1 件だけの臨時会が
# 定例会に挟まる。
VOICETECHNO_SITE = {
    "2016(平成28年)": {"本会議": {"第01回(３月定例会)": ["平成28年 第１回嘉麻市議会定例会会議録（第１日：平成28年３月１日）"]}},
    "2017(平成29年)": {
        "本会議": {
            "第01回(３月定例会)": H29_MARCH,
            "第01回(５月臨時会)": H29_MAY,
            "第02回(６月定例会)": H29_JUNE,
        }
    },
}


class _FakeVoicetechnoPage:
    """voicetechno の画面のまね。項目を押すと UpdatePanel の postback が始まり、
    描き直しは wait_for_function で待つか、決め打ちの待ち時間が取得元の応答
    （latency_ms）を超えたときに終わる。選んである項目を押しても postback は
    起きない（DevExpress は選択が変わらないと SelectedIndexChanged を出さない）。"""

    ORDER = ("year", "kind", "kaisu", "name")

    def __init__(self, *, latency_ms: int = 2_000, failing_waits: int = 0) -> None:
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        self.timeout_error = PlaywrightTimeoutError
        self.adapter = html_list_sites.Voicetechno
        self.key_by_cid = {cid: key for key, cid in self.adapter.IDS.items()}
        self.latency_ms = latency_ms
        self.failing_waits = failing_waits
        self.clicks: list[tuple[str, int]] = []
        self.gotos = 0
        self._reset()

    def _reset(self) -> None:
        # 開いた直後は最新の年が選ばれ、種別は「選択してください」。
        self.selected = {"year": len(VOICETECHNO_SITE) - 1, "kind": -1, "kaisu": -1, "name": -1}
        self.postbacks = None
        self.pending = None
        self.dropped = ""

    def _branch(self, key: str):
        node = VOICETECHNO_SITE
        for upper in self.ORDER[: self.ORDER.index(key)]:
            index = self.selected[upper]
            if index < 0:
                return {}
            node = node[list(node)[index]]
        return node

    def items(self, key: str) -> list[str]:
        return list(self._branch(key))

    def _apply_pending(self) -> None:
        if self.pending is None:
            return
        key, index = self.pending[:2]
        self.selected[key] = index
        for lower in self.ORDER[self.ORDER.index(key) + 1 :]:
            self.selected[lower] = -1
        self.postbacks += 1
        self.pending = None

    # ---- Playwright の page のうち、アダプタが使う分 ----
    def goto(self, url, **_kwargs):
        self.gotos += 1
        self._reset()

    def set_default_timeout(self, _timeout_ms):
        pass

    def wait_for_load_state(self, *_args, **_kwargs):
        pass

    def evaluate(self, script, arg=None):
        adapter = self.adapter
        if script == adapter.HOOK_JS:
            self.postbacks = 0 if self.postbacks is None else self.postbacks
            return None
        if script == adapter.POSTBACKS_JS:
            return self.postbacks
        key = self.key_by_cid[arg]
        if script == adapter.ITEMS_JS:
            return self.items(key)
        if script == adapter.SELECTED_JS:
            return self.selected[key]
        if script == adapter.OPEN_JS:
            self.dropped = key
            return None
        raise AssertionError(f"知らない script: {script}")

    def query_selector(self, selector):
        import re

        match = re.fullmatch(r"#(\w+?)_DDD_L_LBI(\d+)T0", selector)
        key = self.key_by_cid[match.group(1)]
        return object() if int(match.group(2)) < len(self.items(key)) else None

    def click(self, selector, **_kwargs):
        import re

        match = re.fullmatch(r"#(\w+?)_DDD_L_(?:LBI(\d+)T0|LBT tr:nth-child\((\d+)\) td)", selector)
        key = self.key_by_cid[match.group(1)]
        index = int(match.group(2)) if match.group(2) is not None else int(match.group(3)) - 1
        if self.dropped != key or index >= len(self.items(key)):
            raise self.timeout_error(f'Page.click: Timeout exceeded. waiting for locator("{selector}")')
        self.dropped = ""
        self.clicks.append((key, index))
        if index != self.selected[key]:
            self.pending = [key, index, 0]

    def wait_for_timeout(self, ms):
        if self.pending is not None:
            self.pending[2] += ms
            if self.pending[2] >= self.latency_ms:
                self._apply_pending()

    def wait_for_function(self, script, arg=None, timeout=None):
        assert script == self.adapter.DONE_JS
        if self.failing_waits > 0:
            self.failing_waits -= 1
            raise self.timeout_error(f"Timeout {timeout}ms exceeded.")
        self._apply_pending()
        before, cid, index = arg
        if not (self.postbacks > before and self.selected[self.key_by_cid[cid]] == index):
            raise self.timeout_error(f"Timeout {timeout}ms exceeded.")

    def inner_text(self, selector):
        assert selector == self.adapter.PANEL
        if self.selected["name"] < 0:
            return ""
        title = self.items("name")[self.selected["name"]]
        return f"閲覧する\n{title}\n\n○議長　ただいまから本日の会議を開きます。\n" + "発言。" * 100 + f"\n{self.adapter.TRAILER}"


class VoicetechnoTest(unittest.TestCase):
    """コンボの描き直しを待ってから次を読む（嘉麻市 平成29年）。"""

    def setUp(self) -> None:
        from unittest import mock

        patcher = mock.patch.object(html_list_sites.time, "sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)

    def adapter_on(self, page: _FakeVoicetechnoPage) -> html_list_sites.Voicetechno:
        adapter = html_list_sites.Voicetechno()
        adapter._page = page
        adapter._needs_reload = True
        return adapter

    def item(self, title: str, fragment: str) -> html_list_sites.MeetingItem:
        return html_list_sites.MeetingItem(title=title, url=VOICETECHNO_URL + fragment, year_label="平成29年", meeting_group="本会議")

    def test_names_belong_to_the_session_picked_even_when_the_redraw_is_slow(self) -> None:
        # 応答が 2 秒かかっても、臨時会の位置に定例会の会議名を控えない。
        page = _FakeVoicetechnoPage(latency_ms=2_000)
        walk: dict = {}

        items = self.adapter_on(page).discover(None, VOICETECHNO_URL, 10_000, walk)

        self.assertEqual(
            [(item.url.split("#")[1], item.title) for item in items if item.year_label == "平成29年"],
            [(f"y=1&k=0&s=0&n={n}", title) for n, title in enumerate(H29_MARCH)]
            + [("y=1&k=0&s=1&n=0", H29_MAY[0])]
            + [(f"y=1&k=0&s=2&n={n}", title) for n, title in enumerate(H29_JUNE)],
        )
        self.assertEqual(walk["missed_pages"], 0)

    def test_meeting_body_follows_the_title(self) -> None:
        page = _FakeVoicetechnoPage()

        text = self.adapter_on(page).fetch_text(None, self.item(H29_MARCH[1], "#y=1&k=0&s=0&n=1"), 10_000)

        self.assertTrue(text.startswith(H29_MARCH[1]))
        self.assertNotIn(html_list_sites.Voicetechno.TRAILER, text)

    def test_already_selected_year_is_not_clicked(self) -> None:
        # 開いた直後に選ばれている年を押しても postback は来ない。待たずに次へ進む。
        page = _FakeVoicetechnoPage()

        self.adapter_on(page).fetch_text(None, self.item(H29_MAY[0], "#y=1&k=0&s=1&n=0"), 10_000)

        self.assertEqual(page.clicks, [("kind", 0), ("kaisu", 1), ("name", 0)])

    def test_moved_position_is_found_again_by_title(self) -> None:
        page = _FakeVoicetechnoPage()

        text = self.adapter_on(page).fetch_text(None, self.item(H29_MARCH[2], "#y=1&k=0&s=0&n=0"), 10_000)

        self.assertTrue(text.startswith(H29_MARCH[2]))

    def test_title_missing_from_the_session_stops_instead_of_saving_another_meeting(self) -> None:
        # 前の一覧がずれて控えた「５月臨時会の 2 件目 = ３月定例会 第２日」。
        # 臨時会の 1 件目を押してその本文を保存してはいけない。
        page = _FakeVoicetechnoPage()

        with self.assertRaisesRegex(RuntimeError, "会議名のコンボに"):
            self.adapter_on(page).fetch_text(None, self.item(H29_MARCH[1], "#y=1&k=0&s=1&n=1"), 10_000)
        self.assertNotIn("name", [key for key, _index in page.clicks])
        self.sleep.assert_not_called()

    def test_timeout_reopens_the_page_and_retries(self) -> None:
        page = _FakeVoicetechnoPage(failing_waits=1)

        text = self.adapter_on(page).fetch_text(None, self.item(H29_JUNE[1], "#y=1&k=0&s=2&n=1"), 10_000)

        self.assertTrue(text.startswith(H29_JUNE[1]))
        self.assertEqual(page.gotos, 2)
        self.sleep.assert_called_once_with(html_list_sites.FETCH_RETRY_WAITS_SECONDS[0])

    def test_year_that_keeps_timing_out_is_counted_as_missed(self) -> None:
        page = _FakeVoicetechnoPage(failing_waits=99)
        walk: dict = {}

        items = self.adapter_on(page).discover(None, VOICETECHNO_URL, 10_000, walk)

        # 平成28年は押すたびに時間切れ。平成29年は開いた直後から選ばれていて押さずに済むが、
        # 種別で時間切れになる。どちらも数えて残す。
        self.assertEqual(items, [])
        self.assertEqual(walk["missed_pages"], 2)


TONAMI = "https://info.city.tonami.lg.jp/"


def tonami_post(body: str) -> str:
    return (
        '<h1 class="entry-title">題名</h1><div class="article-content" style="">\n'
        + body
        + '\n</div><!-- .entry-content --><footer>投稿日: 2025年8月25日</footer>'
    )


class TonamiKaigirokuTest(unittest.TestCase):
    """砺波市。1 日の会議が「議事日程・名簿」と「本文」の 2 つの記事に分かれている。"""

    def setUp(self) -> None:
        pages = {
            # 今年の会議は入口にだけ、去年までの会議はライブラリにだけ並ぶ。
            TONAMI: (
                '<a href="/134-2/">会議録ライブラリ</a><a href="/909-2/">使い方の説明</a>'
                '<a href="/8021-2/">８月定例会</a><a href="/134-2/">これより過去の会議録一覧</a>'
            ),
            TONAMI + "134-2/": '<a href="/909-2/">使い方の説明</a><a href="/8003-2/">６月定例会</a>',
            TONAMI + "8021-2/": (
                "<title>【本会議】令和７年８月定例会一覧 | 砺波市議会会議録</title>"
                '<a href="/8027/">令和７年８月 本会議 定例会　目次</a>'
                '<a href="/8028/">令和７年８月 本会議 定例会（第１号） 議事日程・名簿</a>'
                '<a href="/8029/">令和７年８月 本会議 定例会（第１号）　本文</a>'
            ),
            # 同じ会期に 2 回開いた委員会は、題名が同じ。
            TONAMI + "8003-2/": (
                "<title>【常任委員会】令和７年６月定例会一覧 | 砺波市議会会議録</title>"
                '<a href="/8013/">令和７年６月 文教民生病院常任委員会 定例会 議事日程・名簿</a>'
                '<a href="/8014/">令和７年６月 文教民生病院常任委員会 定例会 本文</a>'
                '<a href="/8017/">令和７年６月 文教民生病院常任委員会 定例会 議事日程・名簿</a>'
                '<a href="/8018/">令和７年６月 文教民生病院常任委員会 定例会 本文</a>'
            ),
            TONAMI + "8028/": tonami_post("１．開議及び閉議の日時<br />８月２５日　　午前１０時０５分　　開会"),
            TONAMI + "8029/": tonami_post("<p>○議長（有若　隆君）　ただいまの出席議員は１５名であります。</p>"),
        }

        def fetch(_session, url, **_kwargs):
            if url not in pages:
                raise RuntimeError(f"404: {url}")
            return pages[url]

        for target, name, value in (
            (html_list_sites, "fetch", fetch),
            (html_list_sites.time, "sleep", lambda _seconds: None),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.adapter = html_list_sites.TonamiKaigiroku()
        self.walk: dict = {}
        self.items = self.adapter.discover(None, TONAMI, 1_000, self.walk)

    def test_one_meeting_per_body_article(self) -> None:
        self.assertEqual(
            [(item.title, item.year_label, item.meeting_group) for item in self.items],
            [
                ("令和７年８月 本会議 定例会（第１号）", "令和7年", "本会議"),
                ("令和７年６月 文教民生病院常任委員会 定例会", "令和7年", "常任委員会"),
                ("令和７年６月 文教民生病院常任委員会 定例会", "令和7年", "常任委員会"),
            ],
        )
        self.assertEqual(self.walk["missed_pages"], 0)

    def test_an_entry_without_the_library_is_reported(self) -> None:
        walk: dict = {}
        with mock.patch.object(html_list_sites, "fetch", lambda *_args, **_kwargs: "<html></html>"):
            html_list_sites.TonamiKaigiroku().discover(None, TONAMI, 1_000, walk)

        self.assertEqual(walk["missed_pages"], 1)

    def test_the_roster_is_the_one_just_before_the_body(self) -> None:
        self.assertEqual(
            [self.adapter.rosters[item.url] for item in self.items],
            [TONAMI + "8028/", TONAMI + "8013/", TONAMI + "8017/"],
        )

    def test_the_date_comes_from_the_roster(self) -> None:
        item = self.items[0]
        text = html_list_sites.build_meeting_text(item, self.adapter.fetch_text(None, item, 1_000))

        self.assertIn("Held-On: 2025-08-25", text)
        self.assertLess(text.index("開議及び閉議の日時"), text.index("ただいまの出席議員"))
        self.assertNotIn("投稿日", text)


YAWATAHAMA = "https://www.city.yawatahama.ehime.jp/gikai/2022111000029/"
YAWATAHAMA_OLD = "https://www.city.yawatahama.ehime.jp/gikai/2016111600051/"


class YawatahamaGikaiTest(unittest.TestCase):
    """八幡浜市。会期 1 つが表の 1 行で、開いた日が会議録の頁へのリンクになっている。"""

    ENTRY = (
        "<table><tr><td>令和8年</td><td>12月</td><td></td><td><a href='file_contents/nittei.pdf'>日程</a></td>"
        "<td><a href='/gikai/2026112400017/'>議案</a></td><td></td></tr>"
        "<tr><td>９月</td><td>&nbsp;</td><td></td><td><a href='/gikai/2026082500014/'>議案</a></td>"
        "<td><a href='/gikai/2026112700025/'><span>9/1</span></a></td>"
        "<td><a href='/gikai/2026112700063/'>9/18</a> <a href='/gikai/2026112700070'>10/9</a></td>"
        "<td><a href='file_contents/sokuho.pdf'>9/9</a></td></tr>"
        "<tr><td>4/21</td><td>臨時</td><td><a href='/gikai/2026052600011/'>4/21</a></td></tr>"
        "<tr><td>31年</td><td>３月</td><td></td><td><a href='/gikai/2019052600011/'>2/26</a></td></tr></table>"
        f"<a href='{YAWATAHAMA_OLD}'>平成21年8月28日～平成25年8月27日</a>"
    )
    OLD = "<table><tr><td>25</td><td>6月</td><td></td><td><a href='/gikai/2014092400677/'>6/4</a></td></tr></table>"

    def _discover(self, pages: dict[str, str]):
        def fetch(_session, url, **_kwargs):
            if url not in pages:
                raise RuntimeError(f"404: {url}")
            return pages[url]

        walk: dict = {}
        with mock.patch.object(html_list_sites, "fetch", fetch), mock.patch.object(
            html_list_sites.time, "sleep", lambda _seconds: None
        ):
            return html_list_sites.YawatahamaGikai().discover(None, YAWATAHAMA, 1_000, walk), walk

    def test_each_day_is_one_meeting(self) -> None:
        items, walk = self._discover({YAWATAHAMA: self.ENTRY, YAWATAHAMA_OLD: self.OLD})
        self.assertEqual(
            [(item.title, item.year_label, item.held_on, item.url.rsplit("/", 2)[1]) for item in items],
            [
                ("令和8年9月定例会（9月1日）", "令和8年", "2026-09-01", "2026112700025"),
                ("令和8年9月定例会（9月18日）", "令和8年", "2026-09-18", "2026112700063"),
                ("令和8年9月定例会（10月9日）", "令和8年", "2026-10-09", "2026112700070"),
                ("令和8年4月臨時会（4月21日）", "令和8年", "2026-04-21", "2026052600011"),
                ("平成31年3月定例会（2月26日）", "平成31年", "2019-02-26", "2019052600011"),
                ("平成25年6月定例会（6月4日）", "平成25年", "2013-06-04", "2014092400677"),
            ],
        )
        self.assertEqual(walk["missed_pages"], 0)

    def test_lost_terms_are_reported(self) -> None:
        _items, walk = self._discover({YAWATAHAMA: self.ENTRY})
        self.assertEqual(walk["missed_pages"], 1)
        _items, walk = self._discover({YAWATAHAMA: self.ENTRY.split("<a href='https")[0]})
        self.assertEqual(walk["missed_pages"], 1)

    def test_the_body_is_cut_at_the_contact_box(self) -> None:
        page = (
            '<nav>議会だより</nav><div class="text-beginning"><p>○議長（菊池　彰君）　お問い合わせの件ですが、開会いたします。</p></div>'
            '<div class="inquiry"><h2>お問い合わせ</h2>議会事務局</div>'
        )
        item = html_list_sites.MeetingItem(title="x", url=YAWATAHAMA, year_label="令和8年")
        with mock.patch.object(html_list_sites, "fetch", lambda *_args, **_kwargs: page):
            text = html_list_sites.YawatahamaGikai().fetch_text(None, item, 1_000)
        self.assertEqual(text, "○議長（菊池　彰君）　お問い合わせの件ですが、開会いたします。")
        with mock.patch.object(html_list_sites, "fetch", lambda *_args, **_kwargs: "<p>メンテナンス</p>"):
            with self.assertRaises(RuntimeError):
                html_list_sites.YawatahamaGikai().fetch_text(None, item, 1_000)


def discover_from(adapter, start: str, pages: dict[str, str]):
    """pages にある頁だけが開けるものとして一覧を歩く。"""

    def fetch(_session, url, **_kwargs):
        if url not in pages:
            raise RuntimeError(f"404: {url}")
        return pages[url]

    walk: dict = {}
    with (
        mock.patch.object(html_list_sites, "fetch", fetch),
        mock.patch.object(html_list_sites.time, "sleep", lambda _seconds: None),
    ):
        return adapter.discover(None, start, 1_000, walk), walk


class FrameKaigirokuTest(unittest.TestCase):
    """小鹿野町・明和町。会議の頁がフレームで組まれ、題名と日ごとのリンクは目次の枠にある。"""

    BASE = "https://www.town.ogano.lg.jp/menyu/gikai/sinkaigiroku/"

    def test_days_come_from_the_contents_frame(self) -> None:
        base = self.BASE
        frameset = '<frameset><frame src="{0}-m.html" name="m"><frame src="{0}-1.html" name="main"></frameset>'
        items, walk = discover_from(
            html_list_sites.FrameKaigiroku(),
            base + "index.html",
            {
                base + "index.html": (
                    '<a href="r8-1.html">令和８年第１回定例会</a><a href="r8-2.html">令和８年第２回臨時会</a>'
                    '<a href="annai.html">定例会の傍聴の案内</a><a href="https://example.test/x.html">臨時会</a>'
                ),
                base + "r8-1.html": frameset.format("r8-1"),
                base + "r8-1-m.html": (
                    "<title>令和８年第１回（３月）定例会会議録　目次</title>"
                    '<a href="r8-1-1.html" target="main">第１日</a><a href="r8-1-6.html" target="main">第６日</a>'
                    '<a href="r8-1-1.html#s1" target="main">１番　議員</a>'
                ),
                base + "r8-2.html": frameset.format("r8-2"),
                base + "r8-2-m.html": "<title>令和８年第２回臨時会会議録</title>",
                base + "annai.html": "<p>傍聴の案内</p>",
            },
        )
        self.assertEqual(
            [(item.title, item.year_label, item.url[len(base):]) for item in items],
            [
                ("令和８年第１回（３月）定例会会議録 第1日", "令和8年", "r8-1-1.html"),
                ("令和８年第１回（３月）定例会会議録 第6日", "令和8年", "r8-1-6.html"),
                ("令和８年第２回臨時会会議録", "令和8年", "r8-2-1.html"),
            ],
        )
        self.assertEqual(walk["missed_pages"], 0)


class KochiGijirokuTest(unittest.TestCase):
    """高知県内の市町の「議会議事録」。年度の表 → 会期 → 文書と辿る。"""

    def discover(self, host: str, documents: str, session: str = "令和８年 第448回市議会定例会&nbsp;（開会日：2026/09/04）"):
        start = f"https://{host}/gijiroku/"
        adapter = html_list_sites.KochiGijiroku()
        items, walk = discover_from(
            adapter,
            start,
            {
                start: "<a href=\"#\" onClick=\"fncYearSet('令和', '8')\">令和８年度表示</a>",
                start + "index.php?hdngo=%E4%BB%A4%E5%92%8C&hdnYear=8": f'<a href="./giji_kaisai.php?hdnID=138">{session}</a>',
                start + "giji_kaisai.php?hdnID=138": documents,
            },
        )
        self.assertEqual(walk["missed_pages"], 0)
        return adapter, items

    @staticmethod
    def links(*labels: str) -> str:
        return "".join(f'<a href="giji_dtl.php?hdnID={n}">{label}</a>' for n, label in enumerate(labels, start=1))

    def test_a_day_is_joined_from_its_agenda_to_the_next(self) -> None:
        adapter, items = self.discover(
            "www.city.aki.kochi.jp",
            self.links("平成23年12月19日 議事日程", "一般質問 １番", "平成23年12月20日 議事日程", "採決"),
            session="平成23年第4回定例会",
        )
        self.assertEqual(
            [(item.title, item.held_on) for item in items],
            [
                ("平成23年第4回定例会 平成23年12月19日", "2011-12-19"),
                ("平成23年第4回定例会 平成23年12月20日", "2011-12-20"),
            ],
        )
        self.assertEqual([url[-1] for url in adapter.parts[items[0].url]], ["1", "2"])

    def test_nankoku_groups_the_questioners_by_day(self) -> None:
        _adapter, items = self.discover(
            "www.city.nankoku.lg.jp",
            self.links("開会・提案理由の説明", "一般質問１日目 甲議員", "一般質問１日目 乙議員", "一般質問２日目 丙議員", "議案質疑", "採決"),
        )
        self.assertEqual(
            [(item.title.split("定例会 ", 1)[1], item.held_on) for item in items],
            [
                ("開会・提案理由の説明", "2026-09-04"),
                ("一般質問1日目", None),
                ("一般質問2日目", None),
                ("会議録(議案質疑・採決)", None),
            ],
        )

    def test_only_the_minutes_are_taken_where_other_papers_are_listed(self) -> None:
        _adapter, items = self.discover(
            "www.city.susaki.lg.jp",
            self.links("第496回9月定例会（議会日程）", "第496回9月定例会（本会議会議録）", "第496回9月定例会（委員会会議録）"),
            session="第496回 9月定例会（開会日：2026/09/01）",
        )
        self.assertEqual(
            [(item.title, item.year_label) for item in items],
            [
                ("令和8年 第496回 9月定例会 本会議会議録", "令和8年"),
                ("令和8年 第496回 9月定例会 委員会会議録", "令和8年"),
            ],
        )
        _adapter, items = self.discover("www.city.susaki.lg.jp", self.links("議案書", "一般質問通告書"), session="令和7年第1回定例会")
        self.assertEqual(items, [])

    def test_shimanto_reads_the_minutes_shelf_of_each_year(self) -> None:
        """文書名に「会議録」が無い年も、会議録の区分から採る。議案書の区分は見ない。"""
        start = "https://www.town.shimanto.lg.jp/gijiroku/"
        terms = "".join(f"<a onClick=\"fncYearSet('{era}', '{year}')\">表示</a>" for era, year in (("令和", 8), ("平成", 28)))
        detail = '<a href="/gijiroku/giji_dtl.php?hdnKatugi=130&hdnID={}">{}</a>'
        items, walk = discover_from(
            html_list_sites.KochiGijiroku(),
            start,
            {
                start: terms + '<a href="./giji_kaisai.php?hdnID=9">令和8年第4回臨時会</a>',
                start + "index.php?hdnKatugi=130&hdngo=%E4%BB%A4%E5%92%8C&hdnYear=8": detail.format(5273, "令和8年第4回臨時会10月26日"),
                start + "index.php?hdnKatugi=130&hdngo=%E5%B9%B3%E6%88%90&hdnYear=28": (
                    detail.format(2, "平成２８年第１回定例会（3/9）") + detail.format(3, "平成29年第1回臨時会（2/2）")
                    + detail.format(4, "平成28年第1回定例会会議録(1)")
                ),
            },
        )
        self.assertEqual(
            [(item.title, item.year_label, item.held_on) for item in items],
            [
                ("令和8年第4回臨時会10月26日 会議録", "令和8年", "2026-10-26"),
                ("平成28年第1回定例会（3/9） 会議録", "平成28年", "2016-03-09"),
                ("平成29年第1回臨時会（2/2） 会議録", "平成29年", "2017-02-02"),
                ("平成28年第1回定例会会議録(1)", "平成28年", None),
            ],
        )
        self.assertEqual(walk["missed_pages"], 0)

    def test_a_term_written_only_as_a_month_belongs_to_the_next_calendar_year(self) -> None:
        self.assertEqual(html_list_sites.KochiGijiroku.year_label("第365回 3月定例会", "平成", 17), "平成18年")
        self.assertEqual(html_list_sites.KochiGijiroku.year_label("第363回 12月定例会", "平成", 17), "平成17年")

    def test_a_scanned_attachment_waits_for_the_ocr_sweep(self) -> None:
        url = "https://www.town.nakatosa.lg.jp/gijiroku/giji_dtl.php?hdnID=7"
        page = '<h2>１日目</h2>○添付ファイル<a href="downfile.php?f=1">a.pdf</a><form name="form">'
        item = html_list_sites.MeetingItem(title="x", url=url, year_label="平成20年")
        with tempfile.TemporaryDirectory() as work:
            adapter = html_list_sites.KochiGijiroku()
            adapter.work_dir = Path(work)
            with (
                mock.patch.object(html_list_sites, "fetch", lambda *_args, **_kwargs: page),
                mock.patch.object(html_list_sites.time, "sleep", lambda _seconds: None),
                mock.patch("kami_city_pdf.request_pdf_bytes", return_value=b"%PDF-scan"),
                mock.patch("kami_city_pdf.extract_document_text", return_value=""),
                mock.patch("kami_city_pdf.ocr_pdf_when_enabled", return_value=("", "")),
            ):
                with self.assertRaises(html_list_sites.EmptyPdfText) as raised:
                    adapter.fetch_text(None, item, 1_000)
            # 結果の表に書く PDF の置き場所。OCR の掃き取りが、読んだかどうかをこれで見る。
            self.assertEqual(raised.exception.paths, [Path(work) / "pdfs/scans/7-1.pdf"])
            # OCR の掃き取りが読む所に、PDF が置いてある。
            self.assertEqual((Path(work) / "pdfs/scans/7-1.pdf").read_bytes(), b"%PDF-scan")

    def test_a_garbled_attachment_is_read_by_ocr(self) -> None:
        """字の化けた PDF は、数字と記号だけが残る。短すぎる失敗にせず、写しと同じく OCR に回す。"""
        url = "https://www.town.nakatosa.lg.jp/gijiroku/giji_dtl.php?hdnFlg=9&hdnID=99"
        page = '<h2>１日目</h2>○添付ファイル<a href="downfile.php?f=1">a.pdf</a><form name="form">'
        item = html_list_sites.MeetingItem(title="x", url=url, year_label="平成23年")
        for ocr, expected in (("", None), ("議長 これより開会します。" * 5, "議長 これより開会します。" * 5)):
            with self.subTest(ocr=bool(ocr)), tempfile.TemporaryDirectory() as work:
                adapter = html_list_sites.KochiGijiroku()
                adapter.work_dir = Path(work)
                with (
                    mock.patch.object(html_list_sites, "fetch", lambda *_args, **_kwargs: page),
                    mock.patch.object(html_list_sites.time, "sleep", lambda _seconds: None),
                    mock.patch("kami_city_pdf.request_pdf_bytes", return_value=b"%PDF-garbled"),
                    mock.patch("kami_city_pdf.extract_document_text", return_value="1 2 3 4 5 6 7 8 9 10"),
                    mock.patch("kami_city_pdf.ocr_pdf_when_enabled", return_value=(ocr, "")),
                ):
                    if expected is None:
                        with self.assertRaises(html_list_sites.EmptyPdfText):
                            adapter.fetch_text(None, item, 1_000)
                    else:
                        self.assertEqual(adapter.fetch_text(None, item, 1_000), expected)
                self.assertEqual((Path(work) / "pdfs/scans/99-1.pdf").read_bytes(), b"%PDF-garbled")


class ZenbunKaigirokuTest(unittest.TestCase):
    """1 日分の会議録が 1 枚の HTML になっている議会（和歌山県・江別市・清水町）。"""

    def test_wakayama_takes_the_whole_day_and_the_committees(self) -> None:
        host = "https://www.pref.wakayama.lg.jp"
        items, walk = discover_from(
            html_list_sites.ZenbunKaigiroku(),
            host + "/gijiroku/d00203238.html",
            {
                host + "/gijiroku/d00203238.html": '<a href="/gijiroku/d1.html">2月定例会</a><a href="/gijiroku/d2.html">９月定例会</a>',
                host + "/gijiroku2/test.html": '<a href="/gijiroku2/d3.html">12月定例会</a>',
                host + "/gijiroku/d1.html": (
                    "<title>令和8年２月 和歌山県議会定例会会議録 目次 | 和歌山県議会</title>"
                    '<a href="/gijiroku/d11.html">◎第１号全文</a><a href="/gijiroku/d12.html">議員 甲</a>'
                    '<a href="/gijiroku/d13.html">◎第２号全文</a>'
                ),
                # 平成21年9月の目次は、頁の題に会議の名前が無い。
                host + "/gijiroku/d2.html": (
                    "<title>和歌山県議会</title><p>平成21年9月 和歌山県議会定例会会議録</p>"
                    '<a href="/gijiroku/d21.html">◎第１号全文</a>'
                ),
                host + "/gijiroku2/d3.html": (
                    "<title>令和5年12月和歌山県議会定例会（委員会） | 和歌山県議会</title>"
                    '<a href="/gijiroku2/d31.html">総務委員会</a>'
                ),
            },
        )
        self.assertEqual(
            [(item.title, item.year_label) for item in items],
            [
                ("令和8年2月 和歌山県議会定例会会議録 第1号", "令和8年"),
                ("令和8年2月 和歌山県議会定例会会議録 第2号", "令和8年"),
                ("平成21年9月 和歌山県議会定例会会議録 第1号", "平成21年"),
                ("令和5年12月和歌山県議会総務委員会会議記録", "令和5年"),
            ],
        )
        self.assertEqual(walk["missed_pages"], 0)

    def test_tottori_names_the_committee_and_the_day_it_met(self) -> None:
        host = "https://www.pref.tottori.lg.jp"
        items, _walk = discover_from(
            html_list_sites.ZenbunKaigiroku(),
            host + "/88112.htm",
            {
                host + "/88112.htm": (
                    '<a href="https://www.pref.tottori.dbsr.jp/">本会議会議録(外部リンク)</a>'
                    '<a href="/297060.htm">令和3年度委員会会議録・活動報告</a><a href="/88205.htm">平成18年度委員会会議録・活動報告</a>'
                ),
                host + "/297060.htm": (
                    '<a href="/297060.htm">令和3年度委員会会議録・活動報告</a><a href="/297978.htm">総務教育常任委員会</a>'
                ),
                host + "/88205.htm": '<a href="/dd.aspx?menuid=88135">総務警察常任委員会</a>',
                host + "/297978.htm": (
                    "<title>令和3年度総務教育常任委員会議事録/とりネット/鳥取県公式サイト</title><h3>令和4年3月22日会議録</h3>"
                    '<a href="/item/1307212.htm#itemid1307212">令和4年3月22日会議録（確定版）</a>'
                    '<a href="/item/1.htm">令和4年1月25～26日・所管事項に係る県外調査</a>'
                ),
                host + "/dd.aspx?menuid=88135": (
                    "<title>総務警察常任委員会会議録・活動報告/とりネット/鳥取県公式サイト</title><h3>平成19年3月6(火)</h3>"
                    '<a href="/item/277954.htm">平成19年3月6(火)（開会中）</a>'
                    '<a href="/item/277946.htm">平成18年10月16日（月）～18日(水)</a>'
                ),
            },
        )
        self.assertEqual(
            [(item.title, item.year_label, item.held_on) for item in items],
            [
                ("令和4年総務教育常任委員会（3月22日）", "令和4年", "2022-03-22"),
                ("平成19年総務警察常任委員会（3月6日）", "平成19年", "2007-03-06"),
            ],
        )

    def test_a_link_that_names_the_meeting_is_enough(self) -> None:
        def listed(url: str, page: str) -> list[tuple[str, str, str | None]]:
            adapter = html_list_sites.ZenbunKaigiroku()
            pages = dict.fromkeys(adapter.site(url).entries, "")
            items, _walk = discover_from(adapter, url, {**pages, url: page})
            return [(item.title, item.year_label, item.held_on) for item in items]

        self.assertEqual(
            listed(
                "https://www.pref.gunma.jp/site/gikai/174362.html",
                '<a href="/site/gikai/24837.html">総務企画常任委員会（企画部関係：平成29年度）平成29年3月13日（月曜日）</a>',
            ),
            [("平成29年総務企画常任委員会（企画部関係）（3月13日）", "平成29年", "2017-03-13")],
        )
        self.assertEqual(
            listed(
                "https://www.city.uda.lg.jp/site/gikai/list11-47.html",
                '<a href="/site/gikai/1295.html">平成26年12月定例会(第5日目)議事録</a>',
            ),
            [("平成26年12月定例会(第5日目)", "平成26年", None)],
        )
        self.assertEqual(
            listed(
                "https://www.tomiya-city.miyagi.jp/shisei/shigikai/gijiroku/",
                '<a href="/shisei/shigikai/gijiroku/2020/06/sigikai2020220.html">'
                "令和２年第１回富谷市議会定例会（開催日：2月20日～3月13日）</a>",
            ),
            [("令和2年第1回富谷市議会定例会（2月20日～3月13日）", "令和2年", "2020-02-20")],
        )

    def test_dates_written_in_kanji_are_read(self) -> None:
        read = html_list_sites.ZenbunKaigiroku.kanji_day
        self.assertEqual(read("平成十四年九月十九日（木曜日）午前十時開議"), "2002-09-19")
        self.assertEqual(read("平成元年三月二十日"), "1989-03-20")
        self.assertIsNone(read("平成14年9月19日"))

    def test_ebetsu_names_the_day_after_the_heading_and_joins_the_pages(self) -> None:
        base = "https://www.city.ebetsu.hokkaido.jp/site/gijiroku1/"
        body = '<div id="main_body">{}</div><div id="section_footer">{}</div>'
        pages = {
            base: f'<a href="{base}100.html">平成14年分の目次</a>',
            base + "100.html": (
                "<h2>&nbsp;第1回定例会</h2><ul><li><a href='/site/gijiroku1/101.html'>平成14年2月20日（初日）</a></li></ul>"
                "<h2>&nbsp;第2回定例会</h2><ul><li><a href='/site/gijiroku1/102.html'>平成14年6月5日（一般質問）</a></li>"
                "<li>平成14年6月6日（一般質問）</li></ul>"
            ),
            base + "102.html": body.format("○議長 開議いたします。", "") + "<a href='/site/gijiroku1/103.html'>次ページ</a>",
            base + "103.html": body.format("○議長 散会いたします。", "") + "<a href='/site/gijiroku1/102.html'>前ページ</a>",
        }
        adapter = html_list_sites.ZenbunKaigiroku()
        items, _walk = discover_from(adapter, base, pages)
        self.assertEqual(
            [(item.title, item.held_on) for item in items],
            [
                ("平成14年第1回定例会（2月20日・初日）", "2002-02-20"),
                ("平成14年第2回定例会（6月5日・一般質問）", "2002-06-05"),
            ],
        )
        with (
            mock.patch.object(html_list_sites, "fetch", lambda _session, url, **_kwargs: pages[url]),
            mock.patch.object(html_list_sites.time, "sleep", lambda _seconds: None),
        ):
            text = adapter.fetch_text(None, items[1], 1_000)
        self.assertEqual(text, "○議長 開議いたします。\n\n○議長 散会いたします。")

    def test_shimizu_uses_the_agenda_page_of_a_one_day_session_itself(self) -> None:
        host = "https://www.town.shimizu.hokkaido.jp/gikai/"
        body = '<div class="page-title"></div>{}<div class="inquiry-box"></div>'
        items, walk = discover_from(
            html_list_sites.ZenbunKaigiroku(),
            host + "proceeding/",
            {
                host + "proceeding/": (
                    '<a href="/gikai/proceeding/details/1.html">令和8年第8回清水町議会臨時会（11月27日） 議事日程表</a>'
                    '<a href="/gikai/proceeding/details/2.html">令和8年第6回清水町議会定例会（9月3日～15日） 議事日程表</a>'
                ),
                host + "committee/": '<a href="/gikai/committee/27/">平成27年</a>',
                host + "committee/27/": '<a href="/gikai/committee/details/3.html">議会運営委員会 会議録</a>',
                host + "past/kaigiroku/index.html": "",
                host + "past/kaigiroku2/index.html": "",
                host + "proceeding/details/1.html": (
                    "<title>令和8年第8回清水町議会臨時会（11月27日） 議事日程表 | 清水町議会</title>"
                    + body.format("<p>○議長（甲）これより開会します。</p>")
                ),
                host + "proceeding/details/2.html": (
                    "<title>令和8年第6回清水町議会定例会（9月3日～15日） 議事日程表 | 清水町議会</title>"
                    + body.format(
                        '<p>9月3日</p><a href="a.html">当日の全会議録へ</a><p>9月14日</p><a href="b.html">当日の全会議録へ</a>'
                    )
                ),
                host + "committee/details/3.html": (
                    "<title>議会運営委員会 会議録 | 清水町議会</title>"
                    + body.format('<p>12月1日</p><a href="/file/c.pdf">会議録</a>')
                ),
            },
        )
        self.assertEqual(
            [(item.title, item.held_on) for item in items],
            [
                ("令和8年第8回清水町議会臨時会（11月27日）", "2026-11-27"),
                ("令和8年第6回清水町議会定例会（9月3日）", "2026-09-03"),
                ("令和8年第6回清水町議会定例会（9月14日）", "2026-09-14"),
                # 平成27年の委員会は、題に年が無い。棚の年を付ける。
                ("平成27年 議会運営委員会 会議録（12月1日）", "2015-12-01"),
            ],
        )
        self.assertEqual(walk["missed_pages"], 0)


if __name__ == "__main__":
    unittest.main()
