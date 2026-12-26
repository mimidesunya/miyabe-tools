#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""年別の一覧から文書ページへ辿るだけの、自治体独自の会議録サイト向けスクレイパ。

「対応するスクレイパが無い独自検索」として除外していた取得元のうち、
中身を開くと**年を選ぶ → 文書の一覧 → 文書ページ**の三段しか無いものが
いくつもあった。検索フォームは飾りで、一覧は年ごとに素直な HTML で返る。
製品名は付いていないが、構造は kensakusystem や voices より単純である。

取得元ごとの違いは「年をどう列挙するか」「一覧のどのリンクが文書か」
「本文をどこから切り出すか」の三つだけなので、それをアダプタにして、
計画・保存・再開・進捗は他のスクレイパと同じ共通層に任せる。

| system_type | 取得元 | 年の列挙 | 文書 |
| --- | --- | --- | --- |
| shizuoka-notes | 静岡県議会（Lotus Notes） | 展開ビュー 1 枚に全部 | `?OpenDocument` |
| chuo-kugikai | 中央区議会 | `index.cgi` の年セレクト | `kaigiroku.cgi/rNN/*.html` |
| nakano-kugikai | 中野区議会 | `search.html` の年チェック | `view.html?gijiroku_id=` |
| echizen-search | 越前市議会（poseidon） | `Record/?treedepth=年` | `Document4/index.exe` |
| yoshinogawa-asp | 吉野川市議会（ASP） | `index.asp` の年見出し | 日ごとの枠の発言ページを連結 |
| iwate-kengikai | 岩手県議会（県の会議録システム） | `Zenbun/` のツリー（年 → 定例会 → 種別） | 目次の日の範囲 `page/<id>/<開始>/<終了>` |
| tonami-kaigiroku | 砺波市議会（WordPress） | 入口（今年）と会議録ライブラリ（去年まで）→ 会議ごとの一覧 | 「議事日程・名簿」と「本文」の記事を連結 |
| kochi-gijiroku | 安芸市・南国市・須崎市・中土佐町・四万十町 | `index.php?hdngo=令和&hdnYear=5` → 会期 `giji_kaisai.php` | `giji_dtl.php`（日ごとにつなぐ。添付だけの頁は PDF） |
| frame-kaigiroku | 明和町・小鹿野町 | 一覧 1 枚に会議が全部 | 会議ごとのフレームの目次に並ぶ日ごとの頁 |
| zenbun-kaigiroku | 和歌山県・江別市・清水町（北海道） | 年ごと・会期ごとの目次 | 1 日分の全文の頁（委員会の一部は PDF） |

使い方:
    python3 tools/gijiroku/scrapers/html_list_sites.py --slug 13102-chuo-ku --max-meetings 3
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import os
import re
import sys
import time
import unicodedata
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, quote, urljoin, urlsplit

import requests

SCRAPER_DIR = Path(__file__).resolve().parent
MODULE_DIR = SCRAPER_DIR.parent
sys.path.append(str(MODULE_DIR))
sys.path.append(str(SCRAPER_DIR))

import gijiroku_planning  # noqa: E402
import gijiroku_storage  # noqa: E402
import gijiroku_targets  # noqa: E402
import minutes_kind  # noqa: E402

USER_AGENT = "Mozilla/5.0 (compatible; miyabe-tools/1.0; +https://tools.miya.be)"
ERA_YEAR_RE = re.compile(r"(昭和|平成|令和)\s*([元\d０-９]+)\s*年")


@dataclass
class MeetingItem:
    title: str
    url: str
    year_label: str
    meeting_group: str | None = None
    # 取得元の書き方から開催日が決まるアダプタだけが入れる。空なら本文から探す。
    held_on: str | None = None


def now_ts() -> str:
    return time.strftime("%Y%m%d_%H%M%S")


def normalize_space(value: str) -> str:
    return re.sub(r"[ \t　]+", " ", value or "").strip()


def to_ascii_digits(value: str) -> str:
    return value.translate(str.maketrans("０１２３４５６７８９", "0123456789"))


def html_to_text(raw_html: str) -> str:
    text = re.sub(r"<script[\s\S]*?</script>", "", raw_html, flags=re.I)
    text = re.sub(r"<style[\s\S]*?</style>", "", text, flags=re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</(p|div|li|tr|table|h[1-6]|pre|font|title|dd|dt)>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def anchors(page_html: str, base_url: str) -> list[tuple[str, str]]:
    """(絶対 URL, アンカー文言)。"""
    found: list[tuple[str, str]] = []
    for href, body in re.findall(r'<a\b[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', page_html, flags=re.S | re.I):
        found.append((urljoin(base_url, html.unescape(href)), normalize_space(html_to_text(body))))
    return found


def year_label_from(text: str) -> str:
    match = ERA_YEAR_RE.search(text or "")
    if not match:
        return ""
    digits = to_ascii_digits(match.group(2))
    if digits == "元":
        digits = "1"
    return f"{match.group(1)}{int(digits)}年"


def era_from_western(year: int) -> str:
    if year >= 2019:
        return f"令和{year - 2018}年"
    if year >= 1989:
        return f"平成{year - 1988}年"
    return f"昭和{year - 1925}年"


# 時間切れ・接続断・5xx・429 だけ、間を置いて待ち時間を延ばしてやり直す
# （kami_city_pdf・kensakusystem と同じ規則）。出水市は 1 周で一覧のページを
# 3 件開けず、そのたびにエラー停止になっていた（2026-10-09）。404 などの
# やり直しても結果が変わらない失敗は繰り返さない。
FETCH_RETRY_WAITS_SECONDS = (5.0, 20.0)
FETCH_RETRY_MIN_TIMEOUT_MS = 30_000
# やり直しても通らない取得が続いたら、取得元が落ちているとみてやり直しをやめる。
FETCH_RETRY_GIVE_UP_AFTER = 3
_consecutive_exhausted_fetches = 0


def is_transient_fetch_error(exc: BaseException) -> bool:
    """やり直せば通る見込みのある失敗か。"""
    if isinstance(exc, requests.HTTPError):
        response = exc.response
        status = response.status_code if response is not None else 0
        return status == 429 or status >= 500
    return isinstance(
        exc,
        (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError),
    )


def is_transient_browser_error(exc: BaseException) -> bool:
    """ブラウザ操作の失敗のうち、やり直せば通る見込みのあるもの（時間切れ・接続断）。"""
    try:
        from playwright.sync_api import Error as PlaywrightError  # noqa: WPS433
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError  # noqa: WPS433
    except ImportError:
        return False
    if isinstance(exc, PlaywrightTimeoutError):
        return True
    return isinstance(exc, PlaywrightError) and "net::ERR_" in str(exc)


def fetch(session: requests.Session, url: str, *, timeout_ms: int, data: dict | None = None, referer: str = "") -> str:
    global _consecutive_exhausted_fetches
    waits = () if _consecutive_exhausted_fetches >= FETCH_RETRY_GIVE_UP_AFTER else FETCH_RETRY_WAITS_SECONDS
    attempt_timeout_ms = timeout_ms
    for wait in waits:
        try:
            text = _fetch_once(session, url, timeout_ms=attempt_timeout_ms, data=data, referer=referer)
        except Exception as exc:
            if not is_transient_fetch_error(exc):
                raise
            time.sleep(wait)
            attempt_timeout_ms = max(timeout_ms, FETCH_RETRY_MIN_TIMEOUT_MS)
        else:
            _consecutive_exhausted_fetches = 0
            return text
    try:
        text = _fetch_once(session, url, timeout_ms=attempt_timeout_ms, data=data, referer=referer)
    except Exception as exc:
        if is_transient_fetch_error(exc):
            _consecutive_exhausted_fetches += 1
        raise
    _consecutive_exhausted_fetches = 0
    return text


def _fetch_once(session: requests.Session, url: str, *, timeout_ms: int, data: dict | None, referer: str) -> str:
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "ja,en;q=0.8"}
    if referer:
        headers["Referer"] = referer
    timeout = max(timeout_ms / 1000.0, 5.0)
    if data is None:
        response = session.get(url, headers=headers, timeout=timeout)
    else:
        response = session.post(url, data=data, headers=headers, timeout=timeout)
    response.raise_for_status()
    if not response.encoding or response.encoding.lower() in {"iso-8859-1", "ascii"}:
        response.encoding = response.apparent_encoding or "utf-8"
    return response.text


def slice_between(page_html: str, start_markers: list[str], end_markers: list[str]) -> str:
    """本文の前後のサイト共通部分を落とす。印が無ければ全体を返す。"""
    body = page_html
    for marker in start_markers:
        index = body.find(marker)
        if index >= 0:
            body = body[index:]
            break
    for marker in end_markers:
        index = body.find(marker)
        if index >= 0:
            body = body[:index]
            break
    return body


# ---------------------------------------------------------------- adapters


class EmptyPdfText(RuntimeError):
    """添付の PDF が紙を写しただけで、文字を持たない。取り損ねではない。"""

    def __init__(self, url: str, paths: list[Path]) -> None:
        super().__init__(url)
        self.paths = paths


# これより短い本文は会議録と見なさない。
MIN_BODY_CHARS = 40


def has_readable_text(texts: list[str]) -> bool:
    """PDF から読める字が取れたか。

    字の化けた PDF は、読めない字を除くと数字や記号だけが残る（中土佐町の平成23年の
    5 件は 16〜27 字）。空ではないので写しの PDF と見分けられず、毎回「本文が短すぎます」の
    失敗になって、取れている 309 件まで検索に出ていなかった（2026-12-26）。
    """
    return sum(len(text.strip()) for text in texts) >= MIN_BODY_CHARS


class Adapter:
    system_type = ""
    # 自治体ごとの作業場所。本体が入れる。手元の PDF を置くアダプタだけが使う。
    work_dir: Path | None = None

    def discover(self, session: requests.Session, source_url: str, timeout_ms: int, walk: dict) -> list[MeetingItem]:
        raise NotImplementedError

    def fetch_text(self, session: requests.Session, item: MeetingItem, timeout_ms: int) -> str:
        raise NotImplementedError

    # 紙を写しただけの PDF（中土佐町の平成23年度までなど）は、手元に置いて OCR の掃き取りのときに字にする。
    def scan_path(self, key: str, number: int) -> Path:
        return self.work_dir / "pdfs" / "scans" / f"{key}-{number}.pdf"

    def kept_scans(self, key: str) -> list[Path]:
        """前の周で取った、字の無い PDF。新しいうちは取り直さない。"""
        import kami_city_pdf  # noqa: WPS433

        paths: list[Path] = []
        while self.work_dir is not None and kami_city_pdf.local_pdf_is_fresh(self.scan_path(key, len(paths) + 1)):
            paths.append(self.scan_path(key, len(paths) + 1))
        return paths

    def keep_scans(self, key: str, documents: list[bytes]) -> list[Path]:
        if self.work_dir is None:
            return []
        paths = [self.scan_path(key, number) for number in range(1, len(documents) + 1)]
        for path, raw in zip(paths, documents):
            gijiroku_storage.write_bytes(path, raw, compress=False)
        return paths

    @staticmethod
    def scanned_text(paths: list[Path], url: str) -> str:
        import kami_city_pdf  # noqa: WPS433

        texts = [text for text in (kami_city_pdf.ocr_pdf_when_enabled(path)[0] for path in paths) if text]
        if not texts:
            raise EmptyPdfText(url, paths)
        return "\n\n".join(texts)


class ShizuokaNotes(Adapter):
    """静岡県議会の本会議会議録（Lotus Notes の Web ビュー）。

    `WebView1?OpenView&ExpandView` で開催別のビューを全部展開すると、
    定例会ごとの見出し行と文書行（発言・議案説明ごと）が 1 枚に並ぶ。
    """

    system_type = "shizuoka-notes"

    def discover(self, session, source_url, timeout_ms, walk):
        base = source_url.rstrip("/")
        view_url = f"{base}/WebView1?OpenView&ExpandView&Count=9999"
        page_html = fetch(session, view_url, timeout_ms=timeout_ms)
        items: list[MeetingItem] = []
        category = ""
        seen: set[str] = set()
        for row in re.findall(r"<tr\b[\s\S]*?</tr>", page_html, flags=re.I):
            links = [(u, t) for u, t in anchors(row, view_url) if "OpenDocument" in u]
            if not links:
                heading = normalize_space(html_to_text(row))
                if ERA_YEAR_RE.search(heading) and ("定例会" in heading or "臨時会" in heading):
                    category = heading
                continue
            for url, text in links:
                if url in seen or not text or "目次" in text:
                    continue
                seen.add(url)
                items.append(MeetingItem(title=text, url=url, year_label=year_label_from(category) or "不明", meeting_group=category or None))
        walk["declared_total"] = len(items)
        return items

    def fetch_text(self, session, item, timeout_ms):
        page_html = fetch(session, item.url, timeout_ms=timeout_ms)
        body = slice_between(page_html, ['<main id="page"', "ここから本文です"], ['class="pagetop2"', '<div id="reference"', '<footer'])
        # 本文は `<div id="notes">` の中にある。タブ画像の段落だけを落とす。
        body = re.sub(r"<h2>議会補足文書</h2>\s*<p>[\s\S]*?</p>", "", body, flags=re.I)
        return html_to_text(body)


class ChuoKugikai(Adapter):
    """中央区議会。`index.cgi` に年を POST すると、その年の会議録が並ぶ。"""

    system_type = "chuo-kugikai"

    def discover(self, session, source_url, timeout_ms, walk):
        form_url = urljoin(source_url, "index.cgi")
        form_html = fetch(session, form_url, timeout_ms=timeout_ms)
        options = re.findall(r'<option value="(\d+)"[^>]*>([^<]+)</option>', form_html)
        items: list[MeetingItem] = []
        seen: set[str] = set()
        missed: list[str] = []
        for value, label in options:
            try:
                listing = fetch(
                    session,
                    form_url,
                    timeout_ms=timeout_ms,
                    data={"term": "date", "sel_year": value, "sort_day": "desc", "searchlist": "表示"},
                    referer=form_url,
                )
            except Exception as exc:
                missed.append(f"{label}: {exc}")
                continue
            year_label = year_label_from(label + "年") or normalize_space(label)
            for url, text in anchors(listing, form_url):
                if "/kaigiroku.cgi/" not in url or url in seen or not text:
                    continue
                if "目次" in text:
                    continue
                seen.add(url)
                items.append(MeetingItem(title=text, url=url, year_label=year_label_from(text) or year_label))
            time.sleep(0.5)
        walk["missed_pages"] = len(missed)
        walk["missed_examples"] = missed[:10]
        return items

    def fetch_text(self, session, item, timeout_ms):
        page_html = fetch(session, item.url, timeout_ms=timeout_ms)
        body = slice_between(page_html, ['id="mainContentsStart"', '<div class="content">'], ['<footer', '<!-- /#container'])
        heading = body.find("<h1")
        if heading >= 0:
            body = body[heading:]
        return html_to_text(body)


class NakanoKugikai(Adapter):
    """中野区議会。`search.html` に年を POST すると `view.html?gijiroku_id=` が並ぶ。"""

    system_type = "nakano-kugikai"

    def discover(self, session, source_url, timeout_ms, walk):
        form_html = fetch(session, source_url, timeout_ms=timeout_ms)
        years = sorted({int(v) for v in re.findall(r'name="s1"[^>]*value="(\d{4})"', form_html)})
        items: list[MeetingItem] = []
        seen: set[str] = set()
        missed: list[str] = []
        for year in years:
            try:
                listing = fetch(session, source_url, timeout_ms=timeout_ms, data={"flg": "check", "s1": str(year)}, referer=source_url)
            except Exception as exc:
                missed.append(f"{year}: {exc}")
                continue
            for url, text in anchors(listing, source_url):
                if "gijiroku_id=" not in url:
                    continue
                doc_id = parse_qs(urlsplit(url).query).get("gijiroku_id", [""])[0]
                if not doc_id or doc_id in seen:
                    continue
                # 同じ文書へ題名と日付の 2 本のリンクがある。長い方が題名。
                if len(text) < 12:
                    continue
                seen.add(doc_id)
                clean = urljoin(source_url, f"view.html?gijiroku_id={doc_id}")
                items.append(MeetingItem(title=text, url=clean, year_label=year_label_from(text) or era_from_western(year)))
            time.sleep(0.5)
        walk["missed_pages"] = len(missed)
        walk["missed_examples"] = missed[:10]
        return items

    def fetch_text(self, session, item, timeout_ms):
        page_html = fetch(session, item.url + "&flg=print", timeout_ms=timeout_ms)
        return html_to_text(page_html)


class EchizenSearch(Adapter):
    """越前市議会（poseidon）。kensakusystem の親戚だが入口が全部違う。

    `Record/?Code=poseidon&treedepth=<年>` がその年の文書一覧、
    本文は `Document4/index.exe?<code>/<fileName>/-1/10/1//0/0` にある。
    """

    system_type = "echizen-search"

    def discover(self, session, source_url, timeout_ms, walk):
        parts = urlsplit(source_url)
        root = f"{parts.scheme}://{parts.netloc}"
        record_url = f"{root}/Record/?Code=poseidon"
        record_html = fetch(session, record_url, timeout_ms=timeout_ms)
        select = re.search(r"<select[^>]*viewyear[^>]*>([\s\S]*?)</select>", record_html, flags=re.I)
        years = re.findall(r"<option[^>]*value=[\"']([^\"']+)[\"']", select.group(1) if select else "", flags=re.I)
        years = [html.unescape(y) for y in years if y and y != "all"]
        items: list[MeetingItem] = []
        seen: set[str] = set()
        missed: list[str] = []
        for year in years:
            try:
                # 年は Shift_JIS で URL エンコードしないと通じない。UTF-8 で送ると
                # 黙って既定の年（最新）に落ち、どの年を頼んでも同じ 11 件が返る。
                listing = fetch(session, f"{record_url}&treedepth={requests.utils.quote(year, encoding='cp932')}", timeout_ms=timeout_ms)
            except Exception as exc:
                missed.append(f"{year}: {exc}")
                continue
            for url, text in anchors(listing, record_url):
                if "fileName=" not in url or "Document0" not in url:
                    continue
                file_name = parse_qs(urlsplit(url).query).get("fileName", [""])[0]
                if not file_name or file_name in seen or "目次" in text:
                    continue
                seen.add(file_name)
                items.append(MeetingItem(title=text, url=url, year_label=year_label_from(text) or year_label_from(year) or "不明"))
            time.sleep(0.5)
        walk["missed_pages"] = len(missed)
        walk["missed_examples"] = missed[:10]
        return items

    def fetch_text(self, session, item, timeout_ms):
        parts = urlsplit(item.url)
        root = f"{parts.scheme}://{parts.netloc}"
        file_name = parse_qs(parts.query).get("fileName", [""])[0]
        code = parse_qs(parts.query).get("Code", ["poseidon"])[0]
        for suffix in ("PRINT_ALL/0/0", "/0/0"):
            url = f"{root}/Document4/index.exe?{code}/{file_name}/-1/10/1/{suffix}"
            page_html = fetch(session, url, timeout_ms=timeout_ms, referer=item.url)
            text = html_to_text(re.sub(r"<head[\s\S]*?</head>", "", page_html, flags=re.I))
            if len(text) > 200:
                return text
        return text


class YoshinogawaAsp(Adapter):
    """吉野川市議会（ASP）。定例会 → 日 → 発言ごとのページ。

    `index.asp` に定例会（`proc_list.asp?cid=`）が並び、定例会ごとに日の文書
    （`proc_disp2.asp?cid=&id=`）がある。本文は日の枠の中の一覧フレーム
    （`proc_disp_list2.asp`）が指す発言ページ（`proc_disp_remark2.asp?id=`）に
    1 発言ずつ分かれているので、全部読んで繋ぐ。セッション無しで文書を開くと
    エラーページになるので、入口から順に開く。
    """

    system_type = "yoshinogawa-asp"

    def __init__(self) -> None:
        # 文書は定例会の一覧を踏んだセッションでしか開けない。どの一覧から来たかを控える。
        self.list_url_by_doc: dict[str, str] = {}

    def _base(self, source_url: str) -> str:
        return source_url.rsplit("/", 1)[0] + "/"

    def discover(self, session, source_url, timeout_ms, walk):
        base = self._base(source_url)
        index_html = fetch(session, base + "index.asp", timeout_ms=timeout_ms)
        items: list[MeetingItem] = []
        seen: set[str] = set()
        missed: list[str] = []
        # 年見出し（<strong>令和６年</strong>）の下に定例会が並ぶ。
        year = ""
        for chunk in re.split(r"(?=<strong>)", index_html):
            heading = re.match(r"<strong>([^<]+)</strong>", chunk)
            if heading:
                year = year_label_from(heading.group(1)) or year
            for url, text in anchors(chunk, base):
                if "proc_list.asp?cid=" not in url or url in seen:
                    continue
                seen.add(url)
                try:
                    listing = fetch(session, url, timeout_ms=timeout_ms, referer=base + "index.asp")
                except Exception as exc:
                    missed.append(f"{text}: {exc}")
                    continue
                for doc_url, doc_text in anchors(listing, url):
                    if "proc_disp2.asp?cid=" not in doc_url or doc_url in seen or not doc_text:
                        continue
                    seen.add(doc_url)
                    self.list_url_by_doc[doc_url] = url
                    items.append(MeetingItem(title=doc_text, url=doc_url, year_label=year_label_from(doc_text) or year or "不明", meeting_group=text or None))
                time.sleep(0.5)
        # 入口に並ぶのは直近 3 年だけ。「期間でさがす」は 1 ページ目しか返さず
        # （2010 年を丸ごと引いても最後の定例会 4 日分だけ）、月で切っても
        # 日ごとに欠ける。2005 年からの過去分はここでは取れていない。
        walk["missed_pages"] = len(missed)
        walk["missed_examples"] = missed[:10]
        return items

    def fetch_text(self, session, item, timeout_ms):
        base = self._base(item.url)
        # 入口を踏んでからでないと文書がエラーページになる。
        fetch(session, base + "index.asp", timeout_ms=timeout_ms)
        list_url = self.list_url_by_doc.get(item.url) or f"{base}proc_list.asp?cid={parse_qs(urlsplit(item.url).query).get('cid', [''])[0]}"
        fetch(session, list_url, timeout_ms=timeout_ms, referer=base + "index.asp")
        frame_html = fetch(session, item.url, timeout_ms=timeout_ms, referer=list_url)
        list_src = next((src for src in re.findall(r"<(?:frame|iframe)[^>]+src=[\"']([^\"']+)", frame_html, flags=re.I) if "proc_disp_list2" in src), "")
        if not list_src:
            raise RuntimeError(f"発言一覧のフレームが見つかりません: {item.url}")
        list_html = fetch(session, urljoin(item.url, list_src), timeout_ms=timeout_ms, referer=item.url)
        remark_ids: list[str] = []
        for url, _text in anchors(list_html, item.url):
            match = re.search(r"proc_disp_remark2\.asp\?id=(\d+)", url)
            if match and match.group(1) not in remark_ids:
                remark_ids.append(match.group(1))
        if not remark_ids:
            raise RuntimeError(f"発言が 1 件も見つかりません: {item.url}")
        parts: list[str] = []
        for index, remark_id in enumerate(remark_ids):
            page_html = fetch(session, f"{base}proc_disp_remark2.asp?id={remark_id}", timeout_ms=timeout_ms, referer=item.url)
            body = slice_between(page_html, ["<body"], ["</body>"])
            text = html_to_text(body)
            if index > 0:
                # 各ページ先頭の「令和６年１２月定例会第４日目(2024.12.20)」の見出しは 1 回でよい。
                text = re.sub(r"^[^\n]*\n", "", text, count=1)
            parts.append(text)
            time.sleep(0.3)
        return "\n\n".join(parts)


class IzumiCake(Adapter):
    """出水市。CakePHP の検索フォームは Security トークンで requests を弾くが、
    1 日分の会議録は `detail_select/{id}` の GET で開ける（id は 1 から連番）。
    検索を使わず id を順に開き、404 が続いたところで終わる。開いたページは
    本文取得で使い回す。"""

    system_type = "izumi-cake"
    # 連番の切れ目。欠番は数件しか無いので、これだけ続けば終端とみなす。
    STOP_AFTER_MISSES = 25
    MAX_ID = 20000

    def __init__(self) -> None:
        self._pages: dict[str, str] = {}

    def discover(self, session, source_url, timeout_ms, walk):
        base = source_url if source_url.endswith("/") else source_url + "/"
        items: list[MeetingItem] = []
        missed: list[str] = []
        misses = 0
        doc_id = 0
        while doc_id < self.MAX_ID:
            doc_id += 1
            url = urljoin(base, f"detail_select/{doc_id}")
            try:
                page_html = fetch(session, url, timeout_ms=timeout_ms)
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else 0
                if status == 404:
                    misses += 1
                    if misses >= self.STOP_AFTER_MISSES:
                        break
                    continue
                missed.append(f"{url}: {exc}")
                continue
            except Exception as exc:
                missed.append(f"{url}: {exc}")
                continue
            misses = 0
            title_match = re.search(r'<h3 class="detail-subttl">(.*?)</h3>', page_html, flags=re.S)
            title = normalize_space(html_to_text(title_match.group(1))) if title_match else ""
            if not title:
                continue
            self._pages[url] = page_html
            items.append(MeetingItem(title=title, url=url, year_label=year_label_from(title) or "不明"))
            if doc_id % 50 == 0:
                print(f"[INFO] 連番 {doc_id} まで確認（会議 {len(items)} 件）", flush=True)
            time.sleep(0.3)
        walk["missed_pages"] = len(missed)
        walk["missed_examples"] = missed[:10]
        return items

    def fetch_text(self, session, item, timeout_ms):
        page_html = self._pages.pop(item.url, None)
        if page_html is None:
            page_html = fetch(session, item.url, timeout_ms=timeout_ms)
        # 本文は `<p id="text_N">` の連なり。区切りの印が無いので範囲で切ると、
        # 後ろに付く発言者ジャンプ一覧とサイト共通部分まで拾ってしまう。
        blocks = re.findall(r'<p id="text_\d+">(.*?)</p>', page_html, flags=re.S)
        if blocks:
            return "\n".join(html_to_text(block) for block in blocks)
        # 本文の後ろには発言者ジャンプ一覧とサイト共通部分が続く。`link-btn`
        # から先は本文ではない（古い版は段落を閉じないので `</p>` では切れない）。
        body = slice_between(
            page_html,
            ['<div class="minutes-area">'],
            ['<div class="link-btn"', '<div id="side"', '<div id="footer'],
        )
        return html_to_text(body)


class OumuDbpocket(Adapter):
    """雄武町。db-POCKET（HokkaidoRicoh）のフォルダ画面は JS で開閉するだけで、
    1 件の記録は `phpdb.php?table=minutes&skin=details&sid=N` の GET で読める。
    フォルダ画面に見える最大の sid まで連番で開く（欠番は空ページが返る）。"""

    system_type = "oumu-dbpocket"
    ID_MARGIN = 200

    def __init__(self) -> None:
        self._pages: dict[str, str] = {}

    @staticmethod
    def _field(page_html: str, label: str) -> str:
        match = re.search(
            r">\s*" + re.escape(label) + r"\s*<.*?<td[^>]*>(.*?)</td>", page_html, flags=re.S
        )
        return normalize_space(html_to_text(match.group(1))) if match else ""

    def discover(self, session, source_url, timeout_ms, walk):
        folder_html = fetch(session, source_url, timeout_ms=timeout_ms)
        sids = [int(v) for v in re.findall(r"skin=details&sid=(\d+)", folder_html)]
        if not sids:
            raise RuntimeError("フォルダ画面に記録へのリンクがありません")
        detail_base = re.sub(r"skin=folder", "skin=details", source_url)
        items: list[MeetingItem] = []
        missed: list[str] = []
        upper = max(sids) + self.ID_MARGIN
        for sid in range(1, upper + 1):
            url = f"{detail_base}&sid={sid}"
            try:
                page_html = fetch(session, url, timeout_ms=timeout_ms)
            except Exception as exc:
                missed.append(f"{url}: {exc}")
                continue
            council = self._field(page_html, "議会名")
            title = self._field(page_html, "タイトル")
            if not council:
                continue
            self._pages[url] = page_html
            items.append(
                MeetingItem(
                    title=f"{council} {title}".strip(),
                    url=url,
                    year_label=year_label_from(council) or "不明",
                )
            )
            if sid % 50 == 0:
                print(f"[INFO] 連番 {sid}/{upper} まで確認（記録 {len(items)} 件）", flush=True)
            time.sleep(0.2)
        walk["missed_pages"] = len(missed)
        walk["missed_examples"] = missed[:10]
        return items

    def fetch_text(self, session, item, timeout_ms):
        page_html = self._pages.pop(item.url, None)
        if page_html is None:
            page_html = fetch(session, item.url, timeout_ms=timeout_ms)
        body = slice_between(page_html, ["<body"], ["Copyright"])
        return html_to_text(body)


class KinJsp(Adapter):
    """金武町。検索は JSP のセッションに条件を置く形で、`pageControl.jsp` に
    EUC-JP のフォームを POST してから `search.jsp` を開くと会議一覧が並ぶ。
    1 会議は発言ごとの記録（record_listid）に分かれ、10 件ずつの一覧から
    1 件ずつ開くしかない。"""

    system_type = "kin-jsp"
    PAGE_SIZE = 10

    def _post_search(self, session, base: str, timeout_ms: int) -> None:
        fetch(session, base, timeout_ms=timeout_ms)
        fields = [
            ("year1", "1921"), ("month1", "01"), ("day1", "01"),
            ("year2", "2099"), ("month2", "12"), ("day2", "31"),
            ("property1", ""), ("property2", "選択して下さい"),
            ("division", "両方"), ("category", "全会議"),
            ("keyword", ""), ("action", "changeSelect"), ("button", "検 索"),
        ]
        payload = "&".join(f"{k}={quote(v.encode('euc-jp'))}" for k, v in fields)
        headers = {
            "User-Agent": USER_AGENT,
            "Referer": base,
            "Content-Type": "application/x-www-form-urlencoded",
        }
        response = session.post(
            urljoin(base, "system/pageControl.jsp"), data=payload.encode("ascii"),
            headers=headers, timeout=max(timeout_ms / 1000.0, 5.0), allow_redirects=True,
        )
        response.raise_for_status()

    def discover(self, session, source_url, timeout_ms, walk):
        base = source_url if source_url.endswith("/") else source_url + "/"
        self._post_search(session, base, timeout_ms)
        items: list[MeetingItem] = []
        seen: set[str] = set()
        missed: list[str] = []
        start = 0
        while True:
            url = urljoin(base, f"search.jsp?sort=&order=asc&pageStart={start}")
            try:
                listing = fetch(session, url, timeout_ms=timeout_ms)
            except Exception as exc:
                missed.append(f"{url}: {exc}")
                break
            found = 0
            for href, body in re.findall(
                r'href="(search_detail\.jsp\?mode=detail&(?:amp;)?conferenceid=(?:\d+))"[^>]*>(.*?)</a>', listing, flags=re.S
            ):
                cid = re.search(r"conferenceid=(\d+)", href).group(1)
                if cid in seen:
                    continue
                seen.add(cid)
                found += 1
                title = normalize_space(html_to_text(body))
                items.append(
                    MeetingItem(
                        title=title,
                        url=urljoin(base, f"search_detail.jsp?mode=detail&conferenceid={cid}"),
                        year_label=year_label_from(title) or "不明",
                    )
                )
            if found == 0:
                break
            start += self.PAGE_SIZE
            if start % 100 == 0:
                print(f"[INFO] 一覧 {start} 件目まで確認（会議 {len(items)} 件）", flush=True)
            time.sleep(0.3)
        if not items:
            raise RuntimeError("検索結果に会議が 1 件もありません（検索条件の送信に失敗した可能性）")
        walk["missed_pages"] = len(missed)
        walk["missed_examples"] = missed[:10]
        return items

    def _download(self, session, base: str, rid: str, timeout_ms: int) -> str:
        """記録 1 件を `FileDownload.jsp` の EUC-JP テキストで受け取る。
        画面より軽く、サイト共通部分も付かない。"""
        url = urljoin(base, f"system/FileDownload.jsp?record_listid={rid}&sort_no=0")
        response = session.get(
            url, headers={"User-Agent": USER_AGENT}, timeout=max(timeout_ms / 1000.0, 5.0)
        )
        response.raise_for_status()
        # ヘッダは EUC-JP と言うが、中身は Shift_JIS で返る。宣言を信じると
        # 保存した本文が全部化ける。
        for encoding in ("cp932", "euc-jp"):
            try:
                return response.content.decode(encoding)
            except UnicodeDecodeError:
                continue
        return response.content.decode("cp932", errors="replace")

    def fetch_text(self, session, item, timeout_ms):
        base = item.url.split("search_detail.jsp")[0]
        first = fetch(session, item.url, timeout_ms=timeout_ms)
        match = re.search(r"ページ\s*1/(\d+)", html_to_text(first))
        pages = int(match.group(1)) if match else 1
        record_ids: list[str] = []
        listing = first
        for page_no in range(pages):
            if page_no > 0:
                listing = fetch(
                    session,
                    f"{item.url}&record_listid={record_ids[0]}&sort_no=0&pageStart={page_no * self.PAGE_SIZE}",
                    timeout_ms=timeout_ms,
                )
                time.sleep(0.3)
            block = slice_between(listing, ["<!-- NameList"], ["<!-- /NameList", '<div id="alpha"'])
            for rid in re.findall(r"record_listid=(\d+)", block):
                if rid not in record_ids:
                    record_ids.append(rid)
        parts: list[str] = []
        for index, rid in enumerate(record_ids):
            text = self._download(session, base, rid, timeout_ms)
            if index > 0:
                # 各記録の先頭に付く会議名と日付の行は 1 度だけでよい。
                text = re.sub(r"^[^\n]*\[\d{4}\.\d{2}\.\d{2}\]\s*\n?", "", text, count=1)
            parts.append(text.strip())
            if (index + 1) % 50 == 0:
                print(f"[INFO] {item.title[:20]}: 発言 {index + 1}/{len(record_ids)}", flush=True)
            time.sleep(0.3)
        return "\n\n".join(p for p in parts if p)


class Voicetechno(Adapter):
    """voicetechno の会議録検索（朝来市・嘉麻市）。ASP.NET + DevExpress で、
    年 → 種別 → 開催回数 → 会議名 のコンボを順に選ぶと `UpdatePanel1` に
    本文が描かれる。コンボは選ぶたびに UpdatePanel の非同期 postback で
    描き直されるので、ブラウザで実際にクリックする。会議の識別は各コンボの
    並び位置で持つ（同じ実行の中でしか意味を持たないが、一覧と本文取得は同じ実行）。

    描き直しを待たずに下のコンボを読むと、前の開催回の会議名を今の開催回の
    ものとして控えてしまう。嘉麻市の平成29年は「５月臨時会」（会議 1 件）の
    位置に「３月定例会」の会議名を控え、2 件目以降を押せずに毎回エラー停止に
    なっていた（2026-09〜10）。決め打ちの待ち時間ではなく、postback の終わりを
    数えて待つ。どこまで選んだかも手元に控えず、画面のコンボから読む。
    """

    system_type = "voicetechno"
    IDS = {
        "year": "ASPxPageControl_ASPxComboBYearL",
        "kind": "ASPxPageControl_ASPxComboBKind",
        "kaisu": "ASPxPageControl_ASPxComboBKaisuL",
        "name": "ASPxPageControl_ASPxComboBNameL",
    }
    PANEL = "#UpdatePanel1"
    TRAILER = "閲覧内容を保存する"
    # postback の終わりを数える。部分更新では window は残るので、開き直したときだけ付ける。
    HOOK_JS = (
        "() => { if (window.__miyabePostbacks !== undefined) return; window.__miyabePostbacks = 0;"
        " Sys.WebForms.PageRequestManager.getInstance().add_endRequest(() => { window.__miyabePostbacks++; }); }"
    )
    POSTBACKS_JS = "() => window.__miyabePostbacks"
    ITEMS_JS = (
        "(n) => { const c = window[n]; if (!c) return []; const out = [];"
        " for (let i = 0; i < c.GetItemCount(); i++) out.push(c.GetItem(i).text); return out; }"
    )
    SELECTED_JS = "(n) => { const c = window[n]; return c ? c.GetSelectedIndex() : -1; }"
    OPEN_JS = "(n) => window[n].ShowDropDown()"
    # 押したあとの postback が終わり、描き直したコンボが押した項目を選んでいる。
    DONE_JS = (
        "([before, n, index]) => window.__miyabePostbacks > before"
        " && !Sys.WebForms.PageRequestManager.getInstance().get_isInAsyncPostBack()"
        " && !!window[n] && window[n].GetSelectedIndex() === index"
    )
    # 会議名を選ぶと本文ごと返る。コンボだけの postback より重い。
    BODY_MIN_TIMEOUT_MS = 30_000

    def __init__(self) -> None:
        self._pw = None
        self._browser = None
        self._page = None
        self._source_url = ""
        self._needs_reload = False
        self._exhausted = 0

    # ---- browser -------------------------------------------------------
    def _open(self, source_url: str, timeout_ms: int):
        """画面を開く。前の操作が途中で失敗していたら、開き直して初めから選ぶ。"""
        if self._page is not None and not self._needs_reload:
            self._page.set_default_timeout(timeout_ms)
            return self._page
        if self._page is None:
            from playwright.sync_api import sync_playwright  # noqa: WPS433

            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch(headless=True)
            context = self._browser.new_context(locale="ja-JP", user_agent=USER_AGENT)
            self._page = context.new_page()
        page = self._page
        page.set_default_timeout(timeout_ms)
        page.goto(source_url, wait_until="domcontentloaded", timeout=timeout_ms)
        try:
            page.wait_for_load_state("networkidle", timeout=10_000)
        except Exception:
            pass
        page.evaluate(self.HOOK_JS)
        self._source_url = source_url
        self._needs_reload = False
        return page

    def _items(self, key: str) -> list[str]:
        return self._page.evaluate(self.ITEMS_JS, self.IDS[key]) or []

    def _select(self, key: str, index: int, timeout_ms: int) -> None:
        """コンボの index 番目を選び、描き直しが終わるまで待つ。

        選んであるものは押さない（押しても postback が起きず、待ちが終わらない）。
        上のコンボを選び直すと、下のコンボは「選択してください」に戻る。
        """
        cid = self.IDS[key]
        page = self._page
        if page.evaluate(self.SELECTED_JS, cid) == index:
            return
        count = len(self._items(key))
        if index >= count:
            raise RuntimeError(f"{key} のコンボに {index + 1} 番目がありません（{count} 件）")
        before = page.evaluate(self.POSTBACKS_JS)
        page.evaluate(self.OPEN_JS, cid)
        selector = f"#{cid}_DDD_L_LBI{index}T0"
        if page.query_selector(selector) is None:
            selector = f"#{cid}_DDD_L_LBT tr:nth-child({index + 1}) td"
        page.click(selector)
        page.wait_for_function(self.DONE_JS, arg=[before, cid, index], timeout=timeout_ms)

    def _retrying(self, label: str, timeout_ms: int, action):
        """時間切れ・接続断なら、間を置いて画面を開き直し、やり直す。

        規則は fetch と同じ（5 秒・20 秒置く、やり直しでは 30 秒まで待つ、
        やり直しても通らないのが 3 回続いたらやめる）。失敗した画面は開いた
        ままのドロップダウンや途中の postback を残すので、次へ持ち越さない。
        """
        waits = () if self._exhausted >= FETCH_RETRY_GIVE_UP_AFTER else FETCH_RETRY_WAITS_SECONDS
        attempt_timeout_ms = timeout_ms
        for wait in waits:
            try:
                result = action(attempt_timeout_ms)
            except Exception as exc:
                self._needs_reload = True
                if not is_transient_browser_error(exc):
                    raise
                print(f"[INFO] {label}: 画面を開き直して読み直します（{str(exc).splitlines()[0]}）", flush=True)
                time.sleep(wait)
                attempt_timeout_ms = max(timeout_ms, FETCH_RETRY_MIN_TIMEOUT_MS)
            else:
                self._exhausted = 0
                return result
        try:
            result = action(attempt_timeout_ms)
        except Exception as exc:
            self._needs_reload = True
            if is_transient_browser_error(exc):
                self._exhausted += 1
            raise
        self._exhausted = 0
        return result

    def _discover_year(self, source_url: str, years: list[str], yi: int, timeout_ms: int, counted: int) -> list[MeetingItem]:
        self._open(source_url, timeout_ms)
        self._select("year", yi, timeout_ms)
        found: list[MeetingItem] = []
        kinds = self._items("kind")
        for ki in range(len(kinds)):
            self._select("kind", ki, timeout_ms)
            sessions = self._items("kaisu")
            for si in range(len(sessions)):
                self._select("kaisu", si, timeout_ms)
                for ni, name in enumerate(self._items("name")):
                    title = normalize_space(name)
                    if not title:
                        continue
                    found.append(
                        MeetingItem(
                            title=title,
                            url=f"{source_url}#y={yi}&k={ki}&s={si}&n={ni}",
                            year_label=year_label_from(title) or year_label_from(years[yi]) or "不明",
                            meeting_group=kinds[ki],
                        )
                    )
            print(
                f"[INFO] {years[yi]} {kinds[ki]}: 開催 {len(sessions)} 回（会議 {counted + len(found)} 件）",
                flush=True,
            )
        return found

    # ---- adapter -------------------------------------------------------
    def discover(self, session, source_url, timeout_ms, walk):
        self._retrying("入口", timeout_ms, lambda attempt_ms: self._open(source_url, attempt_ms))
        years = self._items("year")
        if not years:
            raise RuntimeError("年のコンボが空です。画面の形が変わった可能性があります。")
        limit_years = int(os.environ.get("MIYABE_VOICETECHNO_YEARS") or 0)
        year_indexes = list(range(len(years)))
        if limit_years > 0:
            year_indexes = year_indexes[-limit_years:]
        items: list[MeetingItem] = []
        missed: list[str] = []
        for yi in year_indexes:
            try:
                found = self._retrying(
                    years[yi],
                    timeout_ms,
                    lambda attempt_ms, yi=yi: self._discover_year(source_url, years, yi, attempt_ms, len(items)),
                )
            except Exception as exc:
                missed.append(f"{years[yi]}: {exc}")
                print(f"[WARN] {years[yi]} を読めませんでした: {exc}", flush=True)
                continue
            items.extend(found)
        walk["missed_pages"] = len(missed)
        walk["missed_examples"] = missed[:10]
        return items

    def fetch_text(self, session, item, timeout_ms):
        return self._retrying(item.title, timeout_ms, lambda attempt_ms: self._read_meeting(item, attempt_ms))

    def _read_meeting(self, item: MeetingItem, timeout_ms: int) -> str:
        self._open(self._source_url or item.url.split("#")[0], timeout_ms)
        params = parse_qs(item.url.split("#", 1)[1]) if "#" in item.url else {}
        yi, ki, si, ni = (int(params.get(k, ["0"])[0]) for k in ("y", "k", "s", "n"))
        self._select("year", yi, timeout_ms)
        self._select("kind", ki, timeout_ms)
        self._select("kaisu", si, timeout_ms)
        # 位置は一覧を読んだときのもの。並びが違えば題名で探し直し、見当たら
        # なければ止める（別の会議の本文をこの題名で保存しない）。
        title = normalize_space(item.title)
        names = [normalize_space(name) for name in self._items("name")]
        if ni >= len(names) or names[ni] != title:
            if title not in names:
                raise RuntimeError(f"会議名のコンボに「{item.title}」がありません（{len(names)} 件）")
            ni = names.index(title)
        self._select("name", ni, max(timeout_ms, self.BODY_MIN_TIMEOUT_MS))
        page = self._page
        deadline = time.monotonic() + max(timeout_ms / 1000.0, 10.0)
        text = ""
        while time.monotonic() < deadline:
            text = page.inner_text(self.PANEL)
            if item.title[:20] in normalize_space(text) and len(text) > len(item.title) + 200:
                break
            page.wait_for_timeout(700)
        head = text.find(item.title[:20])
        if head > 0:
            text = text[head:]
        tail = text.rfind(self.TRAILER)
        if tail > 0:
            text = text[:tail]
        return text.strip()


class IwateKengikai(Adapter):
    """岩手県議会の会議録（県の会議録システム `www3.pref.iwate.jp/gikai/user/www/Zenbun/`）。

    県議会サイト（iwatekengikai.gijiroku.com）の voices は廃止され、`voices/CGI/`
    は 404 を返す。県議会トップの「本会議会議録」「予算・決算特別委員会会議記録」
    はこちらを指している（平成7年から、2026-10 時点で目次 234 件）。

    入口のツリーに 年 → 定例会 → 会議種別（本会議・予算特別委員会…）が並び、
    種別ごとの目次（`mokuji/<id>`）に日（「第１号（２月13日）」）と発言者ごとの
    範囲（`page/<id>/<開始>/<終了>`）が並ぶ。範囲は日の頭から次の日の頭の手前まで
    まとめて指定しても 1 枚で返るので、日ごとに 1 件の会議にする。
    """

    system_type = "iwate-kengikai"
    # ツリーの枝（年・定例会）と、目次へのリンク（会議種別）を文書の順に拾う。
    TREE_RE = re.compile(
        r"clickTree\(&#39;([^&]+)&#39;\)"
        r"|href=[\"']([^\"']*/Zenbun/mokuji/\d+)[\"'][^>]*>\s*<span>([^<]+)</span>"
    )
    RANGE_RE = re.compile(
        r"<a\b[^>]*href=[\"']([^\"']*/Zenbun/page/(\d+)/(\d+)/(\d+))[\"'][^>]*>(.*?)</a>",
        re.S,
    )
    DAY_RE = re.compile(r"^第\s*[0-9０-９]+\s*号")
    # 本文は前後の「前へ／次へ」の表に挟まれた 1 つの div にある。
    BODY_START = '<div style="width:600px'

    @classmethod
    def day_ranges(cls, mokuji_html: str, mokuji_url: str) -> list[tuple[str, str]]:
        """目次から (日の見出し, その日全体を指す URL) を返す。

        日の見出しの後ろに発言者ごとの範囲が続くので、次の日の見出しまでを
        その日の範囲に含める。
        """
        days: list[list] = []
        for path, doc_id, start, end, body in cls.RANGE_RE.findall(mokuji_html):
            # 委員会の目次は「第１号<br>３月４日（水）」と改行を挟む。題名は 1 行にする。
            text = normalize_space(re.sub(r"\s+", " ", html_to_text(body)))
            if cls.DAY_RE.match(text) or not days:
                days.append([text, path.rsplit("/", 3)[0], doc_id, int(start), int(end)])
            elif doc_id == days[-1][2]:
                days[-1][4] = max(days[-1][4], int(end))
        return [
            (text, urljoin(mokuji_url, f"{prefix}/{doc_id}/{start}/{end}"))
            for text, prefix, doc_id, start, end in days
        ]

    def discover(self, session, source_url, timeout_ms, walk):
        index_html = fetch(session, source_url, timeout_ms=timeout_ms)
        items: list[MeetingItem] = []
        missed: list[str] = []
        year = ""
        meeting = ""
        opened = 0
        for match in self.TREE_RE.finditer(index_html):
            branch, mokuji_path, kind = match.groups()
            if branch:
                branch = normalize_space(html.unescape(branch))
                if ERA_YEAR_RE.fullmatch(branch):
                    year = year_label_from(branch)
                else:
                    meeting = branch
                continue
            kind = normalize_space(html.unescape(kind or ""))
            mokuji_url = urljoin(source_url, mokuji_path)
            opened += 1
            if opened % 20 == 0:
                # 目次は 200 件を超える。黙って歩くと見張りに止まったと見なされる。
                print(f"[INFO] 目次 {opened} 件目（{meeting} {kind}）/ 会議 {len(items)} 件", flush=True)
            try:
                mokuji_html = fetch(session, mokuji_url, timeout_ms=timeout_ms, referer=source_url)
            except Exception as exc:
                missed.append(f"{mokuji_url}: {exc}")
                continue
            days = self.day_ranges(mokuji_html, mokuji_url)
            if not days:
                missed.append(f"{mokuji_url}: 日の範囲が見つかりません")
            for day_title, url in days:
                items.append(
                    MeetingItem(
                        title=normalize_space(f"{meeting} {kind} {day_title}"),
                        url=url,
                        year_label=year_label_from(meeting) or year or "不明",
                        meeting_group=kind or None,
                    )
                )
            time.sleep(0.5)
        walk["missed_pages"] = len(missed)
        walk["missed_examples"] = missed[:10]
        return items

    def fetch_text(self, session, item, timeout_ms):
        page_html = fetch(session, item.url, timeout_ms=timeout_ms)
        return html_to_text(slice_between(page_html, [self.BODY_START], ["</div>"]))


class TonamiKaigiroku(Adapter):
    """砺波市議会の会議録（`https://info.city.tonami.lg.jp/`、平成7年から）。

    入口に今年の会議、「会議録ライブラリ」（`134-2/`）の 1 枚に去年までの会議
    （本会議・常任委員会・特別委員会）が並ぶ。
    会議ごとの一覧に 1 日 1 組の記事「…（第１号） 議事日程・名簿」「…（第１号）　本文」が
    並ぶ。発言は本文の記事、開催日と出席者は名簿の記事にしか無いので、2 つをつないで
    1 件にする（2026-12-25 時点で会議ごとの一覧 260 枚）。
    """

    system_type = "tonami-kaigiroku"
    LISTING_RE = re.compile(r"/\d+-2/$")
    POST_RE = re.compile(r"/\d+/$")
    BODY_LABEL_RE = re.compile(r"\s*本文$")
    ROSTER_LABEL_RE = re.compile(r"\s*(?:議事日程・)?名簿$")
    GROUP_RE = re.compile(r"<title>[^<]*?【([^】]+)】")
    HELD_RE = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*午[前後][^\n]*?開[会議]")

    def __init__(self) -> None:
        # 本文の記事 → 名簿の記事。
        self.rosters: dict[str, str] = {}

    def discover(self, session, source_url, timeout_ms, walk):
        links = anchors(fetch(session, source_url, timeout_ms=timeout_ms), source_url)
        libraries = [url for url, text in links if text == "会議録ライブラリ" and url != source_url]
        for library_url in dict.fromkeys(libraries):
            links += anchors(fetch(session, library_url, timeout_ms=timeout_ms, referer=source_url), library_url)
        # 使い方・お問い合わせも同じ形の URL なので、会議の名前が付いたものだけを開く。
        listings = list(
            dict.fromkeys(
                url
                for url, text in links
                if self.LISTING_RE.search(url) and re.search(r"定例会|臨時会|委員会|協議会", text)
            )
        )
        items: list[MeetingItem] = []
        seen: set[str] = set()
        # 入口からライブラリへのリンクが無くなったら、去年までの会議を丸ごと見失っている。
        missed: list[str] = [] if libraries else [f"{source_url}: 会議録ライブラリへのリンクが見つかりません"]
        for index, listing_url in enumerate(listings, start=1):
            if index % 20 == 0:
                # 一覧は 260 枚ある。黙って歩くと見張りに止まったと見なされる。
                print(f"[INFO] 一覧 {index}/{len(listings)} 枚目 / 会議 {len(items)} 件", flush=True)
            try:
                listing = fetch(session, listing_url, timeout_ms=timeout_ms, referer=source_url)
            except Exception as exc:
                missed.append(f"{listing_url}: {exc}")
                continue
            time.sleep(1.0)
            group = self.GROUP_RE.search(listing)
            posts = [(url, text) for url, text in anchors(listing, listing_url) if self.POST_RE.search(url)]
            # 名簿は本文のすぐ前に並ぶ。同じ会期に 2 回開いた委員会は題名も同じなので、
            # 題名だけで引くと別の日の名簿が付く（令和7年6月の文教民生病院常任委員会など）。
            rosters: dict[str, str] = {}
            found = 0
            for url, text in posts:
                if self.ROSTER_LABEL_RE.search(text):
                    rosters[self.ROSTER_LABEL_RE.sub("", text)] = url
                if not self.BODY_LABEL_RE.search(text):
                    continue
                found += 1
                title = self.BODY_LABEL_RE.sub("", text)
                if url in seen or not title:
                    continue
                seen.add(url)
                self.rosters[url] = rosters.pop(title, "")
                items.append(
                    MeetingItem(
                        title=title,
                        url=url,
                        year_label=year_label_from(title) or "不明",
                        meeting_group=normalize_space(html.unescape(group.group(1))) if group else None,
                    )
                )
            if not found:
                missed.append(f"{listing_url}: 本文の記事が見つかりません")
        walk["missed_pages"] = len(missed)
        walk["missed_examples"] = missed[:10]
        return items

    @staticmethod
    def article_text(page_html: str) -> str:
        return html_to_text(slice_between(page_html, ['<div class="article-content"'], ["<!-- .entry-content -->"]))

    def fetch_text(self, session, item, timeout_ms):
        roster = ""
        roster_url = self.rosters.get(item.url, "")
        if roster_url:
            roster = self.article_text(fetch(session, roster_url, timeout_ms=timeout_ms, referer=item.url))
            time.sleep(1.0)
            item.held_on = self.held_on(item.title, roster)
        body = self.article_text(fetch(session, item.url, timeout_ms=timeout_ms))
        return "\n\n".join(part for part in (roster, body) if part)

    @classmethod
    def held_on(cls, title: str, roster: str) -> str | None:
        """名簿の「８月２５日　午前１０時０５分　開会」に、題名の年を付ける。"""
        year = minutes_kind.gregorian_year_from_label(title, None)
        match = cls.HELD_RE.search(to_ascii_digits(roster))
        if year is None or match is None:
            return None
        try:
            return date(year, int(match.group(1)), int(match.group(2))).isoformat()
        except ValueError:
            return None


class YawatahamaGikai(Adapter):
    """八幡浜市議会の本会議（平成17年の合併から）。

    「本会議」の頁の表に、会期 1 つが 1 行、開いた日「9/1」が 1 つずつ会議録の頁へのリンクとして並ぶ。
    前の任期の分は、同じ形の別の頁（「平成21年8月28日～平成25年8月27日」など）にある。
    日程・議案・賛否の欄は会議録ではないので採らない（2026-12-25 時点で 4 枚・427 件）。
    """

    system_type = "yawatahama-gikai"
    TERM_RE = re.compile(r"平成\d+年\d+月\d+日\s*[～~〜]")
    # 年の欄は「令和8年」「31年」「25」。元号の無いものは平成。
    YEAR_RE = re.compile(r"(令和|平成)?\s*(元|\d{1,2})\s*年?")
    SESSION_RE = re.compile(r"(\d{1,2})(?:月|/\d{1,2})")
    DAY_RE = re.compile(r"(\d{1,2})/(\d{1,2})")

    def discover(self, session, source_url, timeout_ms, walk):
        entry = fetch(session, source_url, timeout_ms=timeout_ms)
        pages = [(source_url, entry)]
        missed: list[str] = []
        for url, text in dict(anchors(entry, source_url)).items():
            if not self.TERM_RE.search(to_ascii_digits(text)):
                continue
            time.sleep(1.0)
            try:
                pages.append((url, fetch(session, url, timeout_ms=timeout_ms, referer=source_url)))
            except Exception as exc:
                missed.append(f"{url}: {exc}")
        if len(pages) + len(missed) == 1:
            missed.append(f"{source_url}: 前の任期の頁へのリンクが見つかりません")
        items: dict[str, MeetingItem] = {}
        for url, page_html in pages:
            found = self.rows(page_html, url)
            if not found:
                missed.append(f"{url}: 会議録へのリンクが見つかりません")
            for item in found:
                items.setdefault(item.url, item)
        walk["missed_pages"] = len(missed)
        walk["missed_examples"] = missed[:10]
        return list(items.values())

    @classmethod
    def rows(cls, page_html: str, page_url: str) -> list[MeetingItem]:
        items: list[MeetingItem] = []
        year: tuple[str, int] | None = None
        for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", page_html, flags=re.S | re.I):
            cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row, flags=re.S | re.I)
            texts = [to_ascii_digits(normalize_space(html_to_text(cell))) for cell in cells]
            written = cls.YEAR_RE.fullmatch(texts[0]) if texts else None
            if written:
                year = (written.group(1) or "平成", 1 if written.group(2) == "元" else int(written.group(2)))
                cells, texts = cells[1:], texts[1:]
            month = cls.SESSION_RE.fullmatch(texts[0]) if texts else None
            if year is None or month is None:
                continue
            year_label = f"{year[0]}{year[1]}年"
            kind = "臨時会" if any(text == "臨時" for text in texts) else "定例会"
            meeting = f"{year_label}{int(month.group(1))}月{kind}"
            for cell in cells[1:]:
                for url, text in anchors(cell, page_url):
                    day = cls.DAY_RE.fullmatch(to_ascii_digits(text))
                    if day is None or url.lower().endswith(".pdf"):
                        continue
                    try:
                        held_on = date(
                            (2018 if year[0] == "令和" else 1988) + year[1], int(day.group(1)), int(day.group(2))
                        ).isoformat()
                    except ValueError:
                        held_on = None
                    items.append(
                        MeetingItem(
                            title=f"{meeting}（{int(day.group(1))}月{int(day.group(2))}日）",
                            # 末尾の「/」が抜けたリンクが混ざる。
                            url=url.rstrip("/") + "/",
                            year_label=year_label,
                            meeting_group=meeting,
                            held_on=held_on,
                        )
                    )
        return items

    def fetch_text(self, session, item, timeout_ms):
        page_html = fetch(session, item.url, timeout_ms=timeout_ms)
        start = '<div class="text-beginning"'
        if start not in page_html:
            raise RuntimeError(f"本文の枠が見つかりません: {item.url}")
        return html_to_text(slice_between(page_html, [start], ['<div class="inquiry']))


class FrameKaigiroku(Adapter):
    """1 回の会議がフレームで組まれた HTML の会議録（群馬県明和町・埼玉県小鹿野町）。

    一覧の頁に会議が全部並び、リンク先は「目次」と「本文」の 2 枠に分かれている。目次の枠に
    「第１日」「第６日」と日ごとの頁へのリンクがあれば日ごとに、無ければ本文の枠を 1 件に
    採る（小鹿野町は 1 会期が 1 頁）。明和町の平成24年までは日ごとに枠が別で、上の枠に
    「１号」「２号（一般質問）」と並ぶ。題名も目次の枠にしかない（2026-12-25）。
    汎用の PDF 巡回では、フレームの中の HTML を会議録として拾えない。
    """

    system_type = "frame-kaigiroku"
    MEETING_RE = re.compile(r"定例会|臨時会|特別委員会")
    DAY_RE = re.compile(r"^第?\s*\d+\s*[日号]")
    FRAME_RE = re.compile(r"<frame\b[^>]*\bsrc=[\"']([^\"']+)[\"'][^>]*>", re.I)
    TITLE_RE = re.compile(r"<title>(.*?)</title>", re.I | re.S)

    def discover(self, session, source_url, timeout_ms, walk):
        entry = fetch(session, source_url, timeout_ms=timeout_ms)
        host = urlsplit(source_url).netloc
        meetings = list(
            dict.fromkeys(
                url.split("#", 1)[0]
                for url, text in anchors(entry, source_url)
                if self.MEETING_RE.search(text)
                and urlsplit(url).netloc == host
                and urlsplit(url).path.lower().endswith((".html", ".htm"))
            )
        )
        items: list[MeetingItem] = []
        missed: list[str] = []
        for index, url in enumerate(meetings, start=1):
            if index % 20 == 0:
                print(f"[INFO] 会議 {index}/{len(meetings)} / 会議録 {len(items)} 件", flush=True)
            try:
                found = self.frames(session, url, timeout_ms)
            except Exception as exc:
                missed.append(f"{url}: {exc}")
                continue
            items.extend(found)
        walk["missed_pages"] = len(missed)
        walk["missed_examples"] = missed[:10]
        return list({item.url: item for item in items}.values())

    def frames(self, session, url: str, timeout_ms: int) -> list[MeetingItem]:
        """1 回の会議の、日ごとの頁。"""
        time.sleep(1.0)
        frames = [urljoin(url, html.unescape(src)) for src in self.FRAME_RE.findall(fetch(session, url, timeout_ms=timeout_ms))]
        if len(frames) < 2:
            # 同じ一覧に並ぶ傍聴の案内など。会議録はどれも 2 つ以上の枠を持つ。
            return []
        # 枠は 上（題）・目次・本文 の順に並び、本文が最後。
        main = frames[-1]
        title = ""
        days: dict[str, str] = {}
        for frame in frames[:-1]:
            time.sleep(1.0)
            page_html = fetch(session, frame, timeout_ms=timeout_ms, referer=url)
            named = self.TITLE_RE.search(page_html)
            if named and self.MEETING_RE.search(named.group(1)):
                title = title or normalize_space(html.unescape(named.group(1)))
            for link, text in anchors(page_html, frame):
                if self.DAY_RE.match(to_ascii_digits(text)) and "#" not in link:
                    # 平成24年までの「１号」は、枠をもう一度組んだ頁（…-1-n.html）へ飛ぶ。
                    days.setdefault(re.sub(r"-n\.html$", ".html", link), to_ascii_digits(text))
        title = re.sub(r"\s*【.*$|\s*目次$", "", title)
        return [
            MeetingItem(
                title=normalize_space(f"{title} {day}"),
                url=link,
                year_label=year_label_from(title) or "不明",
                meeting_group=title or None,
            )
            for link, day in (days or {main: ""}).items()
        ]

    def fetch_text(self, session, item, timeout_ms):
        return html_to_text(self.TITLE_RE.sub("", fetch(session, item.url, timeout_ms=timeout_ms)))


class KochiGijiroku(Adapter):
    """高知県内の市町が使う「議会議事録」（安芸市・南国市・須崎市・中土佐町・四万十町）。

    `/gijiroku/` に年度の表があり、`index.php?hdngo=令和&hdnYear=5` でその年度の会議、
    `giji_kaisai.php?hdnID=` で 1 会期の文書、`giji_dtl.php?hdnID=` で本文が出る。
    入口の頁に並ぶのは今年度の分だけで、年度の切り替えは画面では送信フォームになっている
    ため、汎用の巡回では今年度しか取れていなかった（2026-12-25。南国市は平成18年度から
    載せているのに 42 件）。添付の PDF は URL が巡回のたびに変わる（`downfile`）ので、
    1 件の URL には本文の頁を使う。

    文書の分け方は自治体ごとに違う。
    - 安芸市: 「平成23年12月19日 議事日程」に続けて、その日の質問・採決が 1 つずつ並ぶ。
      1 日分をつないで 1 件にする。
    - 南国市: 「議事録データ（一般質問１日目）」の PDF がある会期はそれを採る。
      無い会期は、質問者ごとの頁を日ごとにつなぐ。
    - 須崎市: 議案書・通告・議決一覧と並んだ「会議録」だけを採る。
    - 四万十町: 「会議録」の区分（`hdnKatugi=130`）に、年ごとに 1 日 1 件で並ぶ。平成24年からの
      文書名は「令和8年第4回臨時会10月26日」で「会議録」と書いていないため、会期の頁からは
      議案書と見分けられない。
    - 中土佐町: 「１日目 行政報告」と、日ごとに PDF が付く。
    """

    system_type = "kochi-gijiroku"
    TERM_RE = re.compile(r"fncYearSet\('([^']+)',\s*'(\d+)'\)")
    OPENED_RE = re.compile(r"[（(]\s*開[会催]日\s*[:：]\s*(\d{4})/(\d{1,2})/(\d{1,2})\s*[）)]")
    # 南国市の「（一般質問）」「（その他）」、須崎市の「（本会議会議録）」。
    CATEGORY_RE = re.compile(r"\s*[（(](一般質問|市長提案|議員提案|その他|議会日程|本会議会議録|委員会会議録)[）)]$")
    # 会議録と同じ列に並ぶ、会議録でない文書。
    SIDE_DOCUMENT_RE = re.compile(r"目次|会期日程|付託表|文書表|通告|議決一覧|議決結果")
    MINUTES_LABEL_RE = re.compile(r"会議録|議事録")
    DAY_HEAD_RE = re.compile(r"^((?:令和|平成)\s*(?:元|\d+)年\s*\d+月\s*\d+日)\s*議事日程$")
    QUESTION_DAY_RE = re.compile(r"^(一般質問\s*\d+日目)")
    # 質問者ごとの頁に分かれている自治体（南国市）。
    QUESTIONER_HOST = "www.city.nankoku.lg.jp"
    # 会議録と名の付いた文書だけを採る自治体。
    MINUTES_ONLY_HOSTS = ("www.city.susaki.lg.jp",)
    # 会議録の区分があり、年ごとの一覧に会議録だけが並ぶ自治体。
    MINUTES_SHELVES = {"www.town.shimanto.lg.jp": "130"}
    MONTH_DAY_RE = re.compile(r"(\d{1,2})\s*[月/]\s*(\d{1,2})")

    def __init__(self) -> None:
        # 1 件の URL → つなぐ頁の URL。
        self.parts: dict[str, list[str]] = {}

    def discover(self, session, source_url, timeout_ms, walk):
        entry = fetch(session, source_url, timeout_ms=timeout_ms)
        terms = list(dict.fromkeys(self.TERM_RE.findall(entry)))
        missed: list[str] = [] if terms else [f"{source_url}: 年度の一覧が見つかりません"]
        sessions: dict[str, tuple[str, str, int]] = {}
        shelf = self.MINUTES_SHELVES.get(urlsplit(source_url).netloc)
        shelved: dict[str, MeetingItem] = {}
        for era, number in terms:
            query = f"hdngo={quote(era)}&hdnYear={number}"
            term_url = urljoin(source_url, f"index.php?hdnKatugi={shelf}&{query}" if shelf else f"index.php?{query}")
            time.sleep(1.0)
            try:
                listing = fetch(session, term_url, timeout_ms=timeout_ms, referer=source_url)
            except Exception as exc:
                missed.append(f"{term_url}: {exc}")
                continue
            for url, text in anchors(listing, term_url):
                if shelf and "giji_dtl.php" in url:
                    shelved.setdefault(url, self.shelved_item(url, text, era, int(number)))
                elif not shelf and "giji_kaisai.php" in url:
                    sessions.setdefault(url, (text, era, int(number)))
        items: list[MeetingItem] = list(shelved.values())
        for index, (url, (name, era, number)) in enumerate(sessions.items(), start=1):
            if index % 20 == 0:
                print(f"[INFO] 会期 {index}/{len(sessions)} / 会議 {len(items)} 件", flush=True)
            time.sleep(1.0)
            try:
                page_html = fetch(session, url, timeout_ms=timeout_ms, referer=source_url)
            except Exception as exc:
                missed.append(f"{url}: {exc}")
                continue
            documents = [(link, text) for link, text in anchors(page_html, url) if "giji_dtl.php" in link]
            items.extend(self.meetings(name, self.year_label(name, era, number), documents))
        walk["missed_pages"] = len(missed)
        walk["missed_examples"] = missed[:10]
        return items

    @classmethod
    def shelved_item(cls, url: str, text: str, era: str, number: int) -> MeetingItem:
        """会議録の区分に並ぶ 1 件（四万十町）。"""
        label = to_ascii_digits(normalize_space(text))
        year_label = cls.year_label(label, era, number)
        day = cls.MONTH_DAY_RE.search(label)
        return MeetingItem(
            title=label if cls.MINUTES_LABEL_RE.search(label) else f"{label} 会議録",
            url=url,
            year_label=year_label,
            meeting_group=normalize_space(re.split(r"会議録|[（(]|\d{1,2}月", label)[0]) or None,
            held_on=cls.iso_day(f"{year_label}{day.group(1)}月{day.group(2)}日") if day else None,
        )

    @classmethod
    def year_label(cls, name: str, era: str, number: int) -> str:
        """会期の年。名前に無ければ開会日、それも無ければ年度と月から決める（須崎市の古い会期）。"""
        plain = to_ascii_digits(name)
        written = year_label_from(plain)
        if written:
            return written
        opened = cls.OPENED_RE.search(plain)
        if opened:
            return era_from_western(int(opened.group(1)))
        western = {"昭和": 1925, "平成": 1988, "令和": 2018}.get(era, 0) + number
        month = re.search(r"(\d{1,2})月", plain)
        return era_from_western(western + (1 if month and int(month.group(1)) <= 3 else 0))

    def meetings(self, name: str, year_label: str, documents: list[tuple[str, str]]) -> list[MeetingItem]:
        """1 会期に並ぶ文書を、1 件ずつの会議録にまとめる。"""
        plain_name = to_ascii_digits(name)
        opened = self.OPENED_RE.search(plain_name)
        opened_on = "-".join([opened.group(1), *(part.zfill(2) for part in opened.groups()[1:])]) if opened else None
        meeting = normalize_space(self.OPENED_RE.sub("", plain_name))
        rows = []
        for url, text in documents:
            label = to_ascii_digits(normalize_space(text.replace("\u00a0", " ")))
            category = self.CATEGORY_RE.search(label)
            label = self.CATEGORY_RE.sub("", label)
            if category and category.group(1).endswith("会議録"):
                label = f"{label} {category.group(1)}"
            if not self.SIDE_DOCUMENT_RE.search(label):
                rows.append((url, label))
        named = [row for row in rows if self.MINUTES_LABEL_RE.search(row[1])]
        host = urlsplit(documents[0][0]).netloc if documents else ""
        if named or host in self.MINUTES_ONLY_HOSTS:
            rows = named
        groups: list[tuple[str, str | None, list[str]]] = []
        if any(self.DAY_HEAD_RE.match(label) for _url, label in rows):
            for url, label in rows:
                day = self.DAY_HEAD_RE.match(label)
                if day or not groups:
                    groups.append((day.group(1).replace(" ", "") if day else label, self.iso_day(label), [url]))
                else:
                    groups[-1][2].append(url)
        elif host == self.QUESTIONER_HOST and not named:
            groups = self.question_days(rows, opened_on)
        else:
            groups = [(label, None, [url]) for url, label in rows]
        items = []
        for label, held_on, urls in groups:
            self.parts[urls[0]] = urls
            items.append(
                MeetingItem(
                    title=self.title(meeting, year_label, label),
                    url=urls[0],
                    year_label=year_label,
                    meeting_group=meeting,
                    held_on=held_on,
                )
            )
        return items

    @classmethod
    def question_days(
        cls, rows: list[tuple[str, str]], opened_on: str | None
    ) -> list[tuple[str, str | None, list[str]]]:
        """南国市の古い会期。初日・一般質問の日ごと・その後の質疑と採決に分ける。

        質疑や採決の頁には日付が無く、何日目かも書いていないので、最後の一般質問より
        後ろは 1 件にまとめる。
        """
        groups: list[tuple[str, str | None, list[str]]] = []
        questions = [index for index, (_url, label) in enumerate(rows) if cls.QUESTION_DAY_RE.match(label)]
        for index, (url, label) in enumerate(rows):
            question = cls.QUESTION_DAY_RE.match(label)
            heading = question.group(1).replace(" ", "") if question else ""
            if not groups:
                groups.append((heading or label, None if question else opened_on, [url]))
            elif question and groups[-1][0] != heading:
                groups.append((heading, None, [url]))
            elif questions and index == questions[-1] + 1:
                names = "・".join(dict.fromkeys(name for _url, name in rows[index:]))
                groups.append((f"会議録（{names}）", None, [url]))
            else:
                groups[-1][2].append(url)
        return groups

    @staticmethod
    def title(meeting: str, year_label: str, label: str) -> str:
        """「令和7年 第440回市議会定例会 一般質問1日目」の形にする。"""
        if ERA_YEAR_RE.search(label) and "会" in label:
            return label
        label = re.sub(r"^(?:PDF)?", "", unicodedata.normalize("NFKC", label))
        head = meeting if ERA_YEAR_RE.search(meeting) else f"{year_label} {meeting}"
        # 須崎市の文書名は会期の名前で始まる。南国市の「第440回市議会定例会初日」も同じ。
        for part in sorted(re.split(r"[\s・]+", meeting), key=len, reverse=True):
            if len(part) > 4 and part in label:
                label = label.replace(part, "")
        label = label.strip(" ・")
        return normalize_space(f"{head} {label}") if label and label not in head else head

    @staticmethod
    def iso_day(value: str) -> str | None:
        match = re.search(r"(令和|平成)\s*(元|\d+)年\s*(\d+)月\s*(\d+)日", value)
        if match is None:
            return None
        year = {"平成": 1988, "令和": 2018}[match.group(1)] + (1 if match.group(2) == "元" else int(match.group(2)))
        try:
            return date(year, int(match.group(3)), int(match.group(4))).isoformat()
        except ValueError:
            return None

    def fetch_text(self, session, item, timeout_ms):
        texts = []
        for index, url in enumerate(self.parts.get(item.url) or [item.url]):
            if index:
                time.sleep(1.0)
            texts.append(self.document_text(session, url, timeout_ms))
        return "\n\n".join(text for text in texts if text)

    def document_text(self, session, url: str, timeout_ms: int) -> str:
        """本文の頁の字。字が無く PDF だけが付いた頁は、PDF の字を読む。"""
        import kami_city_pdf  # noqa: WPS433

        key = parse_qs(urlsplit(url).query).get("hdnID", ["0"])[0]
        scans = self.kept_scans(key)
        if not scans:
            page_html = fetch(session, url, timeout_ms=timeout_ms)
            block = slice_between(page_html, ["<h2"], ['<form name="form"'])
            body, _mark, _files = html_to_text(block).partition("○添付ファイル")
            attached = list(dict.fromkeys(link for link, _text in anchors(block, url) if "downfile" in link))
            if len(body) >= 400 or not attached:
                return body.strip()
            documents = []
            for link in attached:
                time.sleep(1.0)
                documents.append(kami_city_pdf.request_pdf_bytes(session, link, timeout_ms))
            texts = [text for text in map(kami_city_pdf.extract_document_text, documents) if text]
            if has_readable_text(texts):
                return "\n\n".join([body.strip(), *texts]).strip()
            scans = self.keep_scans(key, documents)
        return self.scanned_text(scans, url)


@dataclass(frozen=True)
class ZenbunSite:
    """1 日分の全文の頁を持つ議会の、入口からの辿り方。正規表現は「リンク文字列 URL」に当てる。"""

    # 登録した入口のほかに見る一覧（委員会、古い年など）。
    entries: tuple[str, ...]
    # 1 日分の全文（または 1 回分の PDF）へのリンク。
    day: str
    # 本文の始まりと終わりの印。
    body: tuple[tuple[str, ...], tuple[str, ...]]
    # 年ごとに分かれた一覧の頁。
    shelf: str = r"(?!)"
    # 会期の頁。空なら、一覧の頁に日ごとのリンクがそのまま並ぶ。
    session: str = ""
    # 会期の名前にする見出し。空なら、会期の頁の題か、（会期の頁が無ければ）日ごとのリンクの文字を使う。
    heading: str = ""
    # 会期の頁の題（日ごとのリンクの文字）から落とす字。
    title_trim: str = r"(?!)"
    # 日ごとのリンクが無くても、会期の頁そのものが会議録になっている印（本文に当てる）。
    whole: str = r"(?!)"
    # 1 日分が何枚かに分かれているとき、続きの頁へのリンク。
    following: str = r"(?!)"


class ZenbunKaigiroku(Adapter):
    """1 日分の会議録が 1 枚の HTML になっている議会（和歌山県・北海道江別市・北海道清水町）。

    どこも PDF ではないので、汎用の PDF 巡回では議会だよりや委員会の要点しか取れていなかった
    （2026-12-25）。議題や質問者ごとに切り出した頁も並ぶが、同じ中身なので全文だけを採る。

    - 和歌山県: 目次の頁（会期ごと）に「◎第１号全文」が並ぶ。平成元年2月の分から。
      委員会の会議記録（令和5年から）は別の一覧にあり、1 委員会が 1 頁。
    - 江別市: 年ごとの目次に、会期の見出しと「令和7年3月3日（一般質問）」が並ぶ。
      本会議は平成12年、委員会は令和4年から。まだ書いている途中の回は文字だけでリンクが無い。
      平成20年代までは 1 日分が質問者ごとに分かれ、「次ページ」でつながっている。
    - 清水町: 年 → 会期の議事日程表 →「当日の全会議録へ」。1 日だけの臨時会は、議事日程表の
      頁がそのまま会議録になっている。委員会は表の「会議録」の PDF。平成28年までは別の棚。

    次の 4 つは、会議録検索より前の年や委員会を、検索とは別に自分のサイトに置いている
    （`tools/gijiroku/second_sources.py`）。

    - 鳥取県: 委員会。年度 → 委員会 →「令和4年3月22日会議録」。平成18年度から。
    - 群馬県: 平成28・29年度の委員会。リンクの文字が委員会の名前と日付。
    - 宇陀市: 平成18〜26年の本会議。リンクの文字に日付は無く、本文の始めの「開会」の日を使う。
    - 富谷市: 平成14年〜令和2年の本会議。会期の全部の日が 1 頁にある。
    """

    system_type = "zenbun-kaigiroku"
    SITES = {
        "www.pref.wakayama.lg.jp": ZenbunSite(
            entries=("https://www.pref.wakayama.lg.jp/gijiroku2/test.html",),
            session=r"^\S*(?:定例会|臨時会|特別委員会|議員初総会|全員協議会)\S* \S*/gijiroku2?/[dp]\d+\.html$",
            day=r"第\d+号\s*全文|^\S*委員会\S* \S*/gijiroku2/",
            title_trim=r"^県議会の活動[:：]|\s*目次$|[（(]委員会[)）]$",
            whole=r"全員協議会記録|議員初総会|会議記録",
            body=(('<div class="article"', '<div class="title"'), ("<!-- article -->", '<div id="footer"')),
        ),
        "www.city.ebetsu.hokkaido.jp": ZenbunSite(
            entries=(),
            shelf=r"^(?:令和|平成)\S*年分の目次 ",
            day=r"^(?:令和|平成)(?:\d+|元)年\d+月\d+日.*(?:/site/gijiroku1/\d+\.html|\.pdf)$",
            heading=r"h2",
            following=r"^次ページ ",
            body=(('<div id="main_body"',), ('<div id="section_footer"',)),
        ),
        "www.town.shimizu.hokkaido.jp": ZenbunSite(
            entries=(
                "https://www.town.shimizu.hokkaido.jp/gikai/committee/",
                "https://www.town.shimizu.hokkaido.jp/gikai/past/kaigiroku/index.html",
                "https://www.town.shimizu.hokkaido.jp/gikai/past/kaigiroku2/index.html",
            ),
            shelf=r"^(?:令和|平成)\S*年 \S*/(?:proceeding|committee|kaigiroku2?)/\d+/",
            session=r"(?:日程表|会議録) \S*/details/",
            day=r"^当日の全会議録|^会議録 \S*\.pdf$",
            title_trim=r"\s*(?:議事日程表|会議日程表|会議録)$|[（(][^（()）]*月[^（()）]*[)）]\s*(?:議事|会議)日程表$",
            whole=r"[○〇◯]\s*議長|[○〇◯]\s*委員長",
            body=(('<div class="page-title"', '<div id="contents_in"'), ('<div class="inquiry-box"', "<!--main end-->")),
        ),
        "www.pref.tottori.lg.jp": ZenbunSite(
            entries=(),
            shelf=r"^\S*年度委員会会議録",
            session=r"^(?!\S*年度)\S*(?:委員会|協議会) \S*/(?:dd\.aspx\?menuid=\d+|\d+\.htm)$",
            # 平成18年度だけ「平成19年3月8日(木)（開会中）」と書く。「日」の抜けたものもある。
            day=r"^(?:令和|平成)(?:\d+|元)年\d+月(?:\d+日\S*会議録\S*|\d+日?[（(].[)）][（(][開閉]会中[)）]) ",
            title_trim=r"^(?:平成|令和)[^度]*度|/とりネット.*$|(?:会議録・活動報告|議事録|会議録)(?=$|/とりネット)",
            body=(('<div class="Contents"',), ("<!-- ページ送り -->", '<div id="FooterPane"')),
        ),
        "www.pref.gunma.jp": ZenbunSite(
            entries=("https://www.pref.gunma.jp/site/gikai/175648.html",),
            day=r"^\S*委員会\S*(?:平成|令和)(?:\d+|元)年\d+月\d+日",
            title_trim=r"[:：](?:平成|令和)[^度]*度",
            body=(('<div id="main_body"',), ('<div id="section_footer"',)),
        ),
        "www.city.uda.lg.jp": ZenbunSite(
            entries=(),
            day=r"^(?:平成|令和)\S*(?:定例会|臨時会)\S*議事録 ",
            title_trim=r"議事録$",
            body=(('<div id="main_body"',), ('<div id="section_footer"',)),
        ),
        "www.tomiya-city.miyagi.jp": ZenbunSite(
            entries=(),
            shelf=r"^(?:平成|令和)\S*年 \S*/gijiroku/\d{4}/$",
            day=r"(?:定例会|臨時会)\S* \S*/gijiroku/\d{4}/",
            title_trim=r"開催日[:：]",
            body=(('<div class="article__inner"',), ('<div class="article__contact"', '<aside class="sidebar"')),
        ),
    }
    TITLE_RE = re.compile(r"<title>(.*?)</title>", re.I | re.S)
    PAGE_HEADING_RE = re.compile(r"<h3[^>]*>(.*?)</h3>", re.I | re.S)
    MEETING_NAME_RE = re.compile(r"(?:令和|平成|昭和)(?:\d+|元)年\d+月\s*\S*(?:定例会|臨時会)会議録")
    # 和歌山県の平成14年までは「平成十四年九月十九日」と漢数字で書く。
    KANJI_DAY_RE = re.compile(r"(昭和|平成)([元一二三四五六七八九十]+)年([一二三四五六七八九十]+)月([一二三四五六七八九十]+)日")
    FULL_DAY_RE = re.compile(r"(令和|平成|昭和)\s*(元|\d+)年\s*(\d+)月\s*(\d+)日")
    SHORT_DAY_RE = re.compile(r"(\d+)月\s*(\d+)日")
    NUMBER_RE = re.compile(r"第\d+号")
    ANCHOR_RE = re.compile(r"<a\b[^>]*?\bhref\s*=\s*[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", re.I | re.S)

    def site(self, url: str) -> ZenbunSite:
        site = self.SITES.get(urlsplit(url).netloc)
        if site is None:
            raise RuntimeError(f"辿り方の決まりがありません: {url}")
        return site

    @classmethod
    def links(cls, page_html: str, page_url: str, pattern: str) -> list[tuple[str, str, int]]:
        """「リンク文字列 URL」に当たるリンクと、頁の中の位置。頁の中の位置への飛び先は同じ頁とみなす。"""
        found: dict[str, tuple[str, str, int]] = {}
        host = urlsplit(page_url).netloc
        for match in cls.ANCHOR_RE.finditer(page_html):
            url = urljoin(page_url, html.unescape(match.group(1)).strip()).split("#", 1)[0]
            text = cls.plain(match.group(2))
            if urlsplit(url).netloc == host and text and re.search(pattern, f"{text} {url}"):
                found.setdefault(url, (url, text, match.start()))
        return list(found.values())

    @staticmethod
    def plain(raw_html: str) -> str:
        # 江別市の曜日には幅の無い空白（U+200B）が混ざる。
        text = to_ascii_digits(html_to_text(raw_html)).replace(chr(0x200B), "")
        return re.sub(r"\s+", " ", text).strip()

    def discover(self, session, source_url, timeout_ms, walk):
        site = self.site(source_url)
        missed: list[str] = []
        # 一覧の頁 → (中身, その頁の年)。清水町の平成27年の委員会は、題に年が無い。
        listings: dict[str, tuple[str, str]] = {}

        def open_page(url: str) -> str:
            time.sleep(1.0)
            try:
                return fetch(session, url, timeout_ms=timeout_ms, referer=source_url)
            except Exception as exc:
                missed.append(f"{url}: {exc}")
                return ""

        for entry in (source_url, *site.entries):
            page_html = open_page(entry)
            listings[entry] = (page_html, "")
            for url, text, _at in self.links(page_html, entry, site.shelf):
                if url not in listings:
                    listings[url] = (open_page(url), year_label_from(text))
        items: dict[str, MeetingItem] = {}
        if site.session:
            sessions: dict[str, str] = {}
            for url, (page_html, shelf_year) in listings.items():
                for link, _text, _at in self.links(page_html, url, site.session):
                    sessions.setdefault(link, shelf_year)
            for index, (url, shelf_year) in enumerate(sessions.items(), start=1):
                if index % 20 == 0:
                    print(f"[INFO] 会期 {index}/{len(sessions)} / 会議録 {len(items)} 件", flush=True)
                page_html = open_page(url)
                if page_html:
                    for item in self.session_items(site, page_html, url, shelf_year):
                        items.setdefault(item.url, item)
        else:
            for url, (page_html, _shelf_year) in listings.items():
                for item in self.listed_items(site, page_html, url):
                    items.setdefault(item.url, item)
        walk["missed_pages"] = len(missed)
        walk["missed_examples"] = missed[:10]
        return list(items.values())

    def session_items(
        self, site: ZenbunSite, page_html: str, page_url: str, shelf_year: str = ""
    ) -> list[MeetingItem]:
        """会期の頁に並ぶ、日ごとの会議録。"""
        named = self.TITLE_RE.search(page_html)
        # 清水町の平成28年までは、頁の題が「北海道清水町議会」で、会期の名前は見出しにある。
        title = re.split(r"\s*[|｜]\s*", self.plain(named.group(1)))[0] if named else ""
        committee = normalize_space(re.sub(site.title_trim, "", title))
        if not ERA_YEAR_RE.search(title):
            heading = self.PAGE_HEADING_RE.search(page_html)
            title = self.plain(heading.group(1)) if heading else title
        if not ERA_YEAR_RE.search(title):
            # 和歌山県の平成21年9月〜22年2月の目次は、題が「和歌山県議会」だけ。
            written = self.MEETING_NAME_RE.search(self.plain(page_html))
            title = written.group(0) if written else title
        meeting = normalize_space(re.sub(site.title_trim, "", title))
        if shelf_year and not ERA_YEAR_RE.search(meeting):
            meeting = f"{shelf_year} {meeting}"
        year_label = year_label_from(meeting)
        items = []
        for url, text, at in self.links(page_html, page_url, site.day):
            text = re.sub(r"(月\d+)(?=[（(])", r"\1日", text)
            if self.FULL_DAY_RE.search(text):
                # 鳥取県: 委員会の頁に「令和4年3月22日会議録」が並ぶ。頁の題の年度ではなく、開いた日の年を付ける。
                items.append(self.day_item(committee, url, self.last_day(text, "")))
                continue
            number = self.NUMBER_RE.search(text)
            before = self.plain(page_html[max(0, at - 1500):at])
            if number:
                name, held_on = f"{meeting} {number.group(0)}", None
            elif text.endswith("委員会") and "/gijiroku2/" in url:
                name, held_on = f"{re.sub(r'定例会$|臨時会$', '', meeting)}{text}会議記録", None
            else:
                held_on = self.last_day(before, year_label)
                name = f"{meeting} 会議録" if urlsplit(url).path.lower().endswith(".pdf") else meeting
                name += f"（{int(held_on[5:7])}月{int(held_on[8:10])}日）" if held_on else ""
            items.append(self.item(name, url, meeting, year_label, held_on))
        if not items and re.search(site.whole, self.body(site, page_html, page_url)):
            # 1 日だけの会期は、題に開いた日がある（「令和7年第6回清水町議会臨時会（11月27日）」）。
            held_on = self.last_day(title, year_label) if len(self.SHORT_DAY_RE.findall(title)) == 1 else None
            day = f"（{int(held_on[5:7])}月{int(held_on[8:10])}日）" if held_on and "日" not in meeting else ""
            items.append(self.item(f"{meeting}{day}", page_url, meeting, year_label, held_on))
        return items

    def listed_items(self, site: ZenbunSite, page_html: str, page_url: str) -> list[MeetingItem]:
        """見出しの下に日ごとのリンクが並ぶ目次の頁。"""
        if not site.heading:
            return [
                self.named_item(normalize_space(re.sub(site.title_trim, "", text)), url)
                for url, text, _at in self.links(page_html, page_url, site.day)
            ]
        headings = [
            (match.start(), self.plain(match.group(1)))
            for match in re.finditer(rf"<{site.heading}\b[^>]*>(.*?)</{site.heading}>", page_html, flags=re.I | re.S)
        ]
        items = []
        for url, text, at in self.links(page_html, page_url, site.day):
            meeting = next((name for start, name in reversed(headings) if start < at), "")
            year_label = year_label_from(text)
            held_on = self.last_day(text, year_label)
            rest = re.sub(
                r"[（(][日月火水木金土](?:曜日?)?[)）]|\[PDF.*$", "", self.FULL_DAY_RE.sub("", text, count=1)
            )
            detail = "・".join(re.findall(r"[^（()）\s]+", rest))
            day = f"{int(held_on[5:7])}月{int(held_on[8:10])}日" if held_on else text
            name = f"{year_label}{meeting}（{day}{'・' + detail if detail else ''}）"
            items.append(self.item(name, url, f"{year_label}{meeting}", year_label, held_on))
        return items

    def named_item(self, text: str, url: str) -> MeetingItem:
        """リンクの文字がそのまま会議の名前になっている会議録。"""
        written = self.FULL_DAY_RE.search(text)
        if written:  # 群馬県「総務企画常任委員会（総務部関係）平成29年12月8日（金曜日）」
            name = re.sub(r"\s*[（(][日月火水木金土]曜日?[)）]\s*$", "", self.FULL_DAY_RE.sub("", text, count=1))
            return self.day_item(name, url, self.last_day(written.group(0), ""))
        year_label = year_label_from(text)
        opened = self.SHORT_DAY_RE.search(text)  # 富谷市「平成14年第4回富谷町議会定例会（12月12日～12月18日）」
        held_on = self.last_day(opened.group(0), year_label) if opened else None
        return self.item(text, url, re.sub(r"\s*[（(].*$", "", text), year_label, held_on)

    def day_item(self, meeting: str, url: str, held_on: str | None) -> MeetingItem:
        """会議の名前と開いた日だけが分かっている会議録。"""
        if held_on is None:
            return self.item(meeting, url, meeting, "", None)
        item = self.item(meeting, url, meeting, "", held_on)
        item.title = f"{item.year_label}{meeting}（{int(held_on[5:7])}月{int(held_on[8:10])}日）"
        return item

    @staticmethod
    def item(title: str, url: str, meeting: str, year_label: str, held_on: str | None) -> MeetingItem:
        if held_on:
            # 「平成31年・令和元年」とまとめた頁の会議も、開いた日の元号にする。
            year, month = int(held_on[:4]), int(held_on[5:7])
            year_label = "平成31年" if year == 2019 and month < 5 else era_from_western(year)
        return MeetingItem(
            title=normalize_space(title),
            url=url,
            year_label=year_label or "不明",
            meeting_group=meeting or None,
            held_on=held_on,
        )

    @classmethod
    def last_day(cls, text: str, year_label: str) -> str | None:
        """文の中で最後に書いてある日。年が無ければ会期の年とみなす。"""
        full = list(cls.FULL_DAY_RE.finditer(text))
        short = list(cls.SHORT_DAY_RE.finditer(text))
        if not short:
            return None
        written = full[-1].groups() if full and full[-1].end() >= short[-1].end() else None
        if written is None:
            year = ERA_YEAR_RE.search(year_label)
            if year is None:
                return None
            written = (*year.groups(), *short[-1].groups())
        western = {"昭和": 1925, "平成": 1988, "令和": 2018}[written[0]] + (1 if written[1] == "元" else int(written[1]))
        try:
            return date(western, int(written[2]), int(written[3])).isoformat()
        except ValueError:
            return None

    @classmethod
    def kanji_day(cls, text: str) -> str | None:
        written = cls.KANJI_DAY_RE.search(text)
        if written is None:
            return None
        digits = {"元": 1, **{char: index for index, char in enumerate("一二三四五六七八九", start=1)}}
        numbers = []
        for value in written.groups()[1:]:
            tens, ten, ones = value.rpartition("十")
            numbers.append((digits.get(tens, 1) * 10 if ten else 0) + digits.get(ones, 0))
        try:
            return date({"昭和": 1925, "平成": 1988}[written.group(1)] + numbers[0], *numbers[1:]).isoformat()
        except ValueError:
            return None

    @staticmethod
    def body(site: ZenbunSite, page_html: str, page_url: str) -> str:
        text = html_to_text(slice_between(page_html, list(site.body[0]), list(site.body[1])))
        if not text:
            raise RuntimeError(f"本文の枠が見つかりません: {page_url}")
        return text

    def fetch_text(self, session, item, timeout_ms):
        if not urlsplit(item.url).path.lower().endswith(".pdf"):
            site = self.site(item.url)
            texts: dict[str, str] = {}
            url = item.url
            while url and url not in texts:
                if texts:
                    time.sleep(1.0)
                page_html = fetch(session, url, timeout_ms=timeout_ms)
                texts[url] = self.body(site, page_html, url)
                url = next((link for link, _text, _at in self.links(page_html, url, site.following)), "")
            item.held_on = item.held_on or self.kanji_day(texts[item.url][:600])
            return "\n\n".join(texts.values())
        import kami_city_pdf  # noqa: WPS433

        key = hashlib.sha1(item.url.encode("utf-8")).hexdigest()[:16]
        scans = self.kept_scans(key)
        if not scans:
            raw = kami_city_pdf.request_pdf_bytes(session, item.url, timeout_ms)
            text = kami_city_pdf.extract_document_text(raw)
            if has_readable_text([text]):
                return text
            scans = self.keep_scans(key, [raw])
        return self.scanned_text(scans, item.url)


ADAPTERS: dict[str, Adapter] = {
    adapter.system_type: adapter
    for adapter in (
        ShizuokaNotes(), ChuoKugikai(), NakanoKugikai(), EchizenSearch(), YoshinogawaAsp(),
        IzumiCake(), OumuDbpocket(), KinJsp(), Voicetechno(), IwateKengikai(), TonamiKaigiroku(),
        YawatahamaGikai(), KochiGijiroku(), FrameKaigiroku(), ZenbunKaigiroku(),
    )
}


def emit_progress(current: int, total: int, state_path: Path, state: dict) -> None:
    print(f"[PROGRESS] unit=meeting current={max(0, current)} total={max(0, total)}", flush=True)
    state["progress_current"] = max(0, int(current))
    state["progress_total"] = max(0, int(total))
    state["progress_unit"] = "meeting"
    gijiroku_storage.save_state(state_path, state)


def build_meeting_text(item: MeetingItem, body_text: str) -> str:
    held_on = item.held_on or minutes_kind.extract_plausible_held_on(
        body_text, title=item.title, year_label=item.year_label, filename=item.url
    )
    header = [item.title]
    if item.meeting_group:
        header.append(item.meeting_group)
    header.append(item.year_label)
    header.extend(minutes_kind.held_on_header_lines(held_on))
    header.append(f"Source URL: {item.url}")
    header.append("")
    header.append(body_text)
    return "\n".join(header).strip() + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--delay-seconds", type=float, default=1.0)
    parser.add_argument("--max-meetings", type=int, default=0)
    parser.add_argument("--timeout-ms", type=int, default=30_000)
    parser.add_argument("--no-resume", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    target = gijiroku_targets.load_gijiroku_target(args.slug)
    system_type = str(target.get("system_type") or "")
    adapter = ADAPTERS.get(system_type)
    if adapter is None:
        print(f"[ERROR] この取得元の形は扱えません: {system_type}（対応: {', '.join(ADAPTERS)}）")
        return 2
    output_dir: Path = (args.output_dir or target["work_dir"]).resolve()
    work_dir = output_dir
    downloads_dir = (output_dir / "downloads").resolve() if args.output_dir is not None else Path(target["downloads_dir"]).resolve()
    index_json = (output_dir / "meetings_index.json").resolve() if args.output_dir is not None else Path(target["index_json_path"]).resolve()
    result_csv = work_dir / f"run_result_{now_ts()}.csv"
    state_path = work_dir / "scrape_state.json"
    state = gijiroku_storage.load_state(state_path)
    output_dir.mkdir(parents=True, exist_ok=True)
    downloads_dir.mkdir(parents=True, exist_ok=True)

    print(f"[INFO] Target: {target['name']} ({target['slug']}, {system_type})")
    print(f"[INFO] Source URL: {target['source_url']}")

    session = requests.Session()
    adapter.work_dir = work_dir
    print("[INFO] 会議一覧を収集中...")
    walk: dict = {}
    meeting_items = adapter.discover(session, str(target["source_url"]), args.timeout_ms, walk)
    limit_reached = False
    if args.max_meetings > 0 and len(meeting_items) > args.max_meetings:
        meeting_items = meeting_items[: args.max_meetings]
        limit_reached = True
    # 縮みは「本文を取れていた会議録を見失ったか」で判断する（gikai_pdf と同じ）。
    accepted_urls = gijiroku_storage.previous_accepted_urls(work_dir, state)
    plan_shrank = gijiroku_storage.meetings_index_would_shrink(
        index_json, [asdict(item) for item in meeting_items], accepted_urls=accepted_urls
    )
    gijiroku_storage.record_catalog_walk(
        work_dir,
        discovered=len(meeting_items),
        plan_shrank=plan_shrank,
        missed_pages=int(walk.get("missed_pages") or 0),
        missed_examples=walk.get("missed_examples") or [],
        limit_reached=limit_reached,
        extra={"declared_total": int(walk.get("declared_total") or 0)} if walk.get("declared_total") else None,
    )
    print(f"[INFO] 会議候補 {len(meeting_items)} 件")
    if not meeting_items:
        raise RuntimeError("会議候補が 0 件でした。一覧の形が変わったか、取得元が応えていません。")

    index_json.parent.mkdir(parents=True, exist_ok=True)
    gijiroku_storage.save_meetings_index(
        index_json, [asdict(item) for item in meeting_items], accepted_urls=accepted_urls
    )
    emit_progress(0, len(meeting_items), state_path, state)

    with result_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["title", "year", "url", "status", "output", "pdf", "error", "documents", "fragments"])
        writer.writeheader()
        planned_items = [gijiroku_planning.attach_text_output(plan) for plan in gijiroku_planning.build_base_plans(meeting_items, downloads_dir)]
        previous_missing = gijiroku_planning.previous_missing_count(state)
        planned_items, work_items, missing_count = gijiroku_planning.select_work_items(
            planned_items, no_resume=args.no_resume, previous_missing_count=previous_missing
        )
        date_range = gijiroku_planning.describe_date_range(planned_items)
        if date_range:
            print(f"[INFO] Discovered meeting date range: {date_range}", flush=True)
        gijiroku_planning.save_plan_summary(state_path, state, planned_items, missing_count, previous_missing)
        if missing_count > 0:
            print(f"[INFO] Missing outputs: {missing_count}/{len(planned_items)}", flush=True)
        if not args.no_resume and not work_items:
            print("[INFO] All expected outputs already exist; skipping download loop.", flush=True)
        saved_count = sum(1 for plan in planned_items if plan.get("existing_output") is not None)
        empty_count = error_count = 0
        emit_progress(saved_count, len(meeting_items), state_path, state)

        for idx, plan in enumerate(work_items, start=1):
            item = plan["item"]
            print(f"[{idx}/{len(work_items)}] {item.year_label} {item.title}")
            status = ""
            output_path = pdf_output = ""
            error_msg = ""
            resume_key = plan["resume_key"]
            existing_output = plan["existing_output"]
            if not args.no_resume and existing_output is not None:
                output_path = str(existing_output)
                status = "skipped_existing"
                saved_count += 1
            else:
                try:
                    body_text = adapter.fetch_text(session, item, args.timeout_ms)
                    if len(body_text) < MIN_BODY_CHARS:
                        raise RuntimeError(f"本文が短すぎます（{len(body_text)} 字）: {item.url}")
                    dest = gijiroku_storage.write_text(plan["dest_base"], build_meeting_text(item, body_text), compress=True)
                    output_path = str(dest)
                    status = "saved_text"
                    saved_count += 1
                except EmptyPdfText as exc:
                    status = "empty_pdf_text"
                    error_msg = str(exc)
                    pdf_output = "|".join(map(str, exc.paths))
                    empty_count += 1
                except Exception as exc:
                    status = "error"
                    error_msg = str(exc)
                    error_count += 1
            state["items"][resume_key] = {
                "title": item.title,
                "year_label": item.year_label,
                "url": item.url,
                "status": "saved_text" if status in {"saved_text", "skipped_existing"} else status,
                "output_rel_path": str(Path(output_path).relative_to(downloads_dir)) if output_path else "",
                "updated_at": now_ts(),
            }
            gijiroku_storage.save_state(state_path, state)
            writer.writerow({"title": item.title, "year": item.year_label, "url": item.url, "status": status, "output": output_path, "pdf": pdf_output, "error": error_msg, "documents": 1, "fragments": 0})
            handle.flush()
            emit_progress(saved_count, len(meeting_items), state_path, state)
            if status == "saved_text" and args.delay_seconds > 0 and idx < len(work_items):
                time.sleep(args.delay_seconds)

    previous_counts = (state.get("validation") or {}).get("status_counts") or {}
    if empty_count or previous_counts.get("empty_pdf_text"):
        # 字の無い PDF を取り損ねに数えると、その自治体はいつまでも「未完了」のままになる。
        # 前の周にあって今は無いとき（全部読めた）も書き直す。残すと OCR の掃き取りが選び続ける。
        gijiroku_storage.apply_classified_scrape_validation(
            state_path,
            state,
            discovered_count=len(meeting_items),
            downloaded_count=saved_count,
            status_counts={"saved_text": saved_count, "empty_pdf_text": empty_count, "error": error_count},
        )
    print(f"[DONE] Saved index: {index_json}")
    print(f"[DONE] Result log : {result_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
