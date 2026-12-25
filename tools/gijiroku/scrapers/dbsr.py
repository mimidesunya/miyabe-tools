#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""DBSR 系の会議録システム向けスクレイパ。

この形式では CGI parameter の奥に年度・一覧・詳細ページがある。
日付付きの文書行を列挙して印刷用本文を取得し、ファイル名や再開判断は
gijiroku_planning へ任せる。
"""

from __future__ import annotations

import argparse
import csv
import datetime
import html
import re
import sys
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

SCRAPER_DIR = Path(__file__).resolve().parent
MODULE_DIR = SCRAPER_DIR.parent
# `python tools/.../dbsr.py` の直接実行と、小さな結合確認からの import の両方で動かす。
# そのため、隣接モジュールを sys.path に明示的に入れる。
sys.path.append(str(MODULE_DIR))
sys.path.append(str(SCRAPER_DIR))
import document_stamp
import gijiroku_planning
import gijiroku_storage
import gijiroku_targets


DEFAULT_WAIT_MS = 10_000
DEFAULT_DISCOVERY_TIMEOUT_SECONDS = 900
# 会議一覧のページを開けなかったとき、この間隔を置いてやり直す。
LIST_GOTO_RETRY_WAITS_SECONDS = (5.0, 20.0)
# やり直しでは、最初の待ち時間（既定 10 秒）より長く待つ。
LIST_GOTO_RETRY_MIN_TIMEOUT_MS = 30_000
# やり直しても開けなかったページがこの数続いたら、取得元が落ちているとみる。
LIST_GOTO_RETRY_GIVE_UP_AFTER = 3
# 時間切れのあと、長い待ち時間なら開けたページがこの数になったら、その取得元は遅いとみて
# 初めから長く待つ。新城市は 1 頁に 11 秒ほどかかり、どの頁も 10 秒で切って開き直していた。
LIST_GOTO_SLOW_PAGES = 2
# 一覧を読む途中でページが移ったとき、開き直して読み直す回数。
LIST_READ_NAVIGATION_RETRIES = 2
# 開けなかった会議一覧は、ほかを見終えてからこの間を置いてもう一度だけ開く。
LIST_DEFERRED_RETRY_WAIT_SECONDS = 60.0
_consecutive_exhausted_gotos = 0
_slow_list_pages = 0
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
)


@dataclass
class MeetingItem:
    title: str
    url: str
    year_label: str
    meeting_group: str | None = None
    list_url: str | None = None
    held_on: str | None = None
    doc_urls: list[str] | None = None
    doc_kind: str | None = None


@dataclass
class ListPage:
    title: str
    year_label: str
    url: str
    meeting_group: str
    auxiliary_docs: list[dict[str, str]]
    # 検索フォームを送らないと一覧が出ず、その結果 URL を開き直せない
    # 取得元がある（国分寺市など。CSRF トークンがセッションに紐づく）。
    # その場で読み切った行をここに載せ、後段は再訪問せずに使う。
    documents: list["DocumentRow"] | None = None


@dataclass
class DayDocumentGroup:
    title: str
    year_label: str
    meeting_group: str
    list_url: str
    doc_urls: list[str]
    held_on: str


@dataclass
class DocumentRow:
    title: str
    url: str
    held_on: str


class DiscoveryTimeoutError(RuntimeError):
    pass


class ListPageStatusError(RuntimeError):
    """一覧のページが 5xx・429 で返った。

    page.goto は HTTP の失敗では例外を投げない。見ないと、取得元のエラー画面を
    「0 件の一覧」として読み、そこを一覧の終わりにしてしまう。
    """


def now_ts() -> str:
    return time.strftime("%Y%m%d_%H%M%S")


def emit_progress(
    current: int,
    total: int,
    state_path: Path | None = None,
    state: dict | None = None,
) -> None:
    print(f"[PROGRESS] unit=meeting current={max(0, current)} total={max(0, total)}", flush=True)
    if state_path is not None:
        if state is not None:
            state["progress_current"] = max(0, int(current))
            state["progress_total"] = max(0, int(total))
            state["progress_unit"] = "meeting"
            gijiroku_storage.save_state(state_path, state)
        else:
            gijiroku_storage.update_progress_state(state_path, current=current, total=total, unit="meeting")


def normalize_space(value: str) -> str:
    return re.sub(r"[ \t\u3000]+", " ", value).strip()


def html_to_text(raw_html: str) -> str:
    text = re.sub(r"<script[\s\S]*?</script>", "", raw_html, flags=re.I)
    text = re.sub(r"<style[\s\S]*?</style>", "", text, flags=re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</(p|div|li|tr|table|h[1-6]|pre|section|article)>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def safe_inner_text(locator, timeout_ms: int = 1_500) -> str:
    try:
        return (locator.inner_text(timeout=timeout_ms) or "").strip()
    except Exception:
        return ""


def safe_href(locator, timeout_ms: int = 1_500) -> str:
    # 時間切れを付けないと、要素が無いときにページの既定（10 秒）いっぱい待つ。
    # 一覧の 1 行ごとに待つと、福岡県は 1 ページに数分かかっていた。
    try:
        return locator.get_attribute("href", timeout=timeout_ms) or ""
    except Exception:
        return ""


def first_present(scope, selectors: tuple[str, ...]):
    """候補のセレクタのうち、要素があるものの最初の 1 つ。無ければ None（待たない）。"""
    for selector in selectors:
        locator = scope.locator(selector).first
        try:
            if locator.count() > 0:
                return locator
        except Exception:
            continue
    return None


def discovery_deadline(timeout_seconds: int) -> float | None:
    if timeout_seconds <= 0:
        return None
    return time.monotonic() + max(1, int(timeout_seconds))


def ensure_discovery_time(deadline: float | None, detail: str) -> None:
    if deadline is None:
        return
    if time.monotonic() > deadline:
        raise DiscoveryTimeoutError(f"会議一覧の収集が制限時間を超えました: {detail}")


def cleaned_query_pairs(url: str) -> list[tuple[str, str]]:
    return [(key, value) for key, value in parse_qsl(urlsplit(url).query, keep_blank_values=True)]


def query_value(url: str, key: str) -> str:
    for current_key, current_value in cleaned_query_pairs(url):
        if current_key == key:
            return current_value
    return ""


def canonicalize_template_url(url: str) -> str:
    parts = urlsplit(url)
    query = cleaned_query_pairs(url)
    template = ""
    others: list[tuple[str, str]] = []
    for key, value in query:
        if key == "Template":
            template = value
        else:
            others.append((key, value))
    others.sort()
    normalized_query: list[tuple[str, str]] = []
    if template:
        normalized_query.append(("Template", template))
    normalized_query.extend(others)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(normalized_query), ""))


def request_text(request_context, url: str, timeout_ms: int, referer: str | None = None) -> str:
    headers = {"referer": referer} if referer else None
    response = request_context.get(url, timeout=timeout_ms, headers=headers)
    if not response.ok:
        raise RuntimeError(f"HTTP {response.status}: {url}")
    body = response.body()
    for encoding in ("utf-8", "cp932", "shift_jis", "euc_jp"):
        try:
            return body.decode(encoding)
        except UnicodeDecodeError:
            continue
    return body.decode("utf-8", errors="ignore")


def clean_page_title(title_text: str) -> str:
    if "|" in title_text:
        return normalize_space(title_text.split("|", 1)[0])
    return normalize_space(title_text)


def dbsr_index_root(source_url: str) -> str:
    parts = urlsplit(source_url)
    path = parts.path or "/"
    if path.endswith("/"):
        base_path = path
    else:
        base_path = path.rsplit("/", 1)[0] + "/"
    return urlunsplit((parts.scheme or "https", parts.netloc, base_path, "", ""))


def find_search_library_url(page, source_url: str) -> str:
    # 入口が城下町のように別サイトへ飛ぶ取得元（三鷹市）は、一覧ページを
    # そのまま登録する。登録したページが一覧なら、それを使う。
    if "template=search-library" in source_url.lower():
        return source_url
    candidates: list[str] = []
    # 入口ページが読み終える前に別ページへ移る取得元がある（鳥取県）。
    # リンクを読めなくても下の推測 URL で先へ進めるので、ここで止めない。
    try:
        links = page.locator("a")
        for i in range(links.count()):
            href = safe_href(links.nth(i))
            # Template 名の大文字小文字は取得元によって違う（Template=List など）。
            if "template=search-library" not in href.lower():
                continue
            candidates.append(urljoin(page.url, href))
    except Exception:
        candidates = []
    if candidates:
        return candidates[0]

    base_url = dbsr_index_root(source_url)
    return urljoin(base_url, "100000?Template=search-library")


# 入口ページの一覧は「直近４年分または12年分」しか出さないテンプレートがある。
# それ以前の会議は期間を明示した文書一覧からしか辿れない。どの経路で
# 会議を見つけたかを呼び出し元へ返し、収録範囲の判定に使う。
# 年ラベルらしさ。「令和2年」「平成30年度」「2020年」など。
YEAR_LABEL_RE = re.compile(r"(令和|平成|昭和|大正|明治)\s*[0-9０-９元]+|[12][0-9]{3}\s*年")

DISCOVERY_SOURCE_LIBRARY = "search_library"
DISCOVERY_SOURCE_RECENT = "recent_fallback"
DISCOVERY_SOURCE_FULL_PERIOD = "full_period"


def detail_search_year_bounds(page) -> tuple[str, str]:
    """「くわしく検索」の期間指定から、選べる最小年と最大年を返す。

    入口ページが遅れて別ページへ移る取得元（鳥取県）では、読んでいる
    最中に DOM が入れ替わる。年が読めなくても後続の経路で会議一覧へ
    辿れるので、ここで探索ごと止めない。
    """
    years: list[int] = []
    try:
        options = page.locator("select[name='TermStartYear'] option")
        for index in range(options.count()):
            value = (options.nth(index).get_attribute("value") or "").strip()
            if value.isdigit():
                years.append(int(value))
    except Exception:
        return "", ""
    if not years:
        return "", ""
    return str(min(years)), str(max(years))


def full_period_list_url(source_url: str, start_year: str, end_year: str) -> str:
    """指定期間の文書一覧 URL を組み立てる。

    会議種別（Cabinet）を指定しないと全種別が対象になる。入口ページの
    「最近の会議録」に出ない古い会議も、この一覧なら辿れる。
    """
    base_url = dbsr_index_root(source_url)
    query = urlencode(
        [
            ("Template", "list"),
            ("ListOrder", "Asc"),
            ("QueryType", "New"),
            ("TermStart", f"{start_year}-01-01"),
            ("TermEnd", f"{end_year}-12-31"),
        ]
    )
    return urljoin(base_url, f"100000?{query}")


ERA_STARTS = (
    ("令和", (2019, 5, 1), 2018),
    ("平成", (1989, 1, 8), 1988),
    ("昭和", (1926, 12, 25), 1925),
)


def era_year_label(held_on: str | None) -> str:
    """開催日から「平成9年」のような年ラベルを作る。"""
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(held_on or ""))
    if not match:
        return "不明"
    year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
    for era, start, offset in ERA_STARTS:
        if (year, month, day) >= start:
            return f"{era}{year - offset}年"
    return f"{year}年"


def meeting_name_from_document_title(title: str) -> str:
    """文書の表題から会議名だけを取り出す。

    「平成９年第４回定例会（第５日目）　議事日程・名簿」→「平成９年第４回定例会（第５日目）」
    """
    normalized = normalize_space(title)
    match = re.match(r"^(.*?[）)])", normalized)
    if match and "会" not in match.group(1):
        # 「令和８年第５回（９月）定例会（第10日目）　名簿」。最初の括弧は月で、会議名はその後ろにある。
        match = re.match(r"^(.*?会.*?[）)])", normalized) or match
    if match:
        return normalize_space(match.group(1))
    for suffix in ("議事日程・名簿", "議事日程", "本文", "名簿", "署名", "一般質問", "〔資料〕", "資料"):
        if normalized.endswith(suffix):
            return normalize_space(normalized[: -len(suffix)]) or normalized
    return normalized


# 会議種別として使うために、会議名から年・回次・日別の番号を落とす。
#   「令和８年第１回定例会（第７号）」→「定例会」
#   「平成30年第2回総務委員会」      →「総務委員会」
# これを落とさないと会議ごとに別々の種別になり、種別での絞り込みができない。
MEETING_GROUP_TRIM_PATTERNS = (
    # 「長崎市：令和８年議会運営委員会」のように、頭に自治体名を付ける取得元がある。
    re.compile(r"^[^：:（(\s]{1,8}[都道府県市区町村][：:]\s*"),
    re.compile(r"^(明治|大正|昭和|平成|令和)\s*[元\d０-９]+\s*年度?\s*"),
    re.compile(r"^第\s*[\d０-９]+\s*回\s*(?:[（(]\s*[\d０-９]+\s*月\s*[）)])?\s*"),
    re.compile(r"[（(]\s*第?\s*[\d０-９]+\s*(?:号|回|日目|日)\s*[)）]\s*$"),
    re.compile(r"[\[［][^\]］]*[\]］]\s*$"),
    re.compile(r"[\d０-９]+\s*日目\s*$"),
    re.compile(r"\s*(?:目次|会期日程|提出議案一覧表|議事日程・名簿|議事日程|本文|名簿|署名)\s*$"),
)


def meeting_group_from_meeting_name(meeting_name: str) -> str:
    """会議名から会議種別を取り出す。落としきれなければ元の会議名を返す。"""
    label = normalize_space(meeting_name)
    for _ in range(4):
        before = label
        for pattern in MEETING_GROUP_TRIM_PATTERNS:
            label = normalize_space(pattern.sub("", label))
        if label == before:
            break
    return label or normalize_space(meeting_name)


def build_full_period_day_groups(list_url: str, rows: list[DocumentRow]) -> list[DayDocumentGroup]:
    """期間指定の文書一覧を、開催日と会議名の単位でまとめる。

    この一覧は会議種別が混ざるため、日付だけでまとめると別々の会議が
    ひとつに潰れる。表題から会議名を取り出して組にする。
    """
    grouped: dict[tuple[str, str], list[DocumentRow]] = {}
    ordered_keys: list[tuple[str, str]] = []
    for row in rows:
        key = (row.held_on, meeting_name_from_document_title(row.title))
        if key not in grouped:
            grouped[key] = []
            ordered_keys.append(key)
        grouped[key].append(row)

    groups: list[DayDocumentGroup] = []
    for held_on, meeting_name in ordered_keys:
        doc_rows = grouped[(held_on, meeting_name)]
        body_rows = [row for row in doc_rows if "本文" in normalize_space(row.title)]
        chosen_rows = body_rows or doc_rows
        suffix = document_suffix(chosen_rows[0].title)
        groups.append(
            DayDocumentGroup(
                title=f"{infer_day_title_from_held_on(held_on)}－{suffix}",
                year_label=era_year_label(held_on),
                meeting_group=meeting_group_from_meeting_name(meeting_name) or "会議",
                list_url=list_url,
                doc_urls=[row.url for row in chosen_rows],
                held_on=held_on,
            )
        )
    return groups


def held_on_from_text(value: str) -> str | None:
    match = re.search(r"(\d{4})-(\d{2})-(\d{2})", value)
    if match:
        return f"{match.group(1)}-{match.group(2)}-{match.group(3)}"

    match = re.search(r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日", value)
    if match:
        return f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"

    return None


def japanese_date_label(held_on: str | None) -> str | None:
    """開催日（YYYY-MM-DD）を「令和8年3月13日」にする。

    元号の年は開催日の西暦から出す。以前は年ラベルから取っていたので、
    「令和7年度」の 3 月議会（2026 年 3 月）が「令和7年3月13日」（2025 年）に
    なり、索引がこの行を開催日として読んで 1 年早く並べていた（福井県 445 件・
    福岡県川崎町 85 件）。
    """
    date_match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", str(held_on or ""))
    if not date_match:
        return None
    era_year = era_year_label(held_on)
    if not re.match(r"(昭和|平成|令和)", era_year):
        return None
    return f"{era_year}{int(date_match.group(2))}月{int(date_match.group(3))}日"


def detect_meeting_group(text: str, title_text: str) -> str:
    cleaned = normalize_space(text)
    if cleaned:
        cleaned = re.sub(r"^(昭和|平成|令和)\s*[元\d０-９]+年\s*", "", cleaned).strip()
        if cleaned:
            return cleaned

    page_title = clean_page_title(title_text)
    page_title = re.sub(r"\s*目次$", "", page_title)
    page_title = re.sub(r"\s*会議録一覧$", "", page_title)
    page_title = re.sub(r"\s*検索結果一覧$", "", page_title)
    page_title = re.sub(r"^(昭和|平成|令和)\s*[元\d０-９]+年\s*", "", page_title).strip()
    return normalize_space(page_title) or "会議録"


def is_keyword_list_url(list_url: str) -> bool:
    """キーワード検索の結果一覧（Phrase=）か。会議の一覧ではない。

    拾うと同じ会議が検索語の数だけ複製され、年ラベルに検索語が入る
    （桑名市・日南市など 10 自治体で 22,848 件）。荒尾市は検索語を
    `Phrase[]=` で渡すので、正規化した URL では `Phrase%5B%5D=` になり、
    `phrase=` の文字列照合をすり抜けていた。クエリのキー名で見る。
    """
    return any(key.lower().startswith("phrase") for key, _ in cleaned_query_pairs(list_url))


def collect_list_page_entries(page, entries, year_label: str, items: dict[str, ListPage]) -> None:
    for entry_index in range(entries.count()):
        entry = entries.nth(entry_index)
        anchors = entry.locator("a")
        list_url = ""
        meeting_group = ""
        auxiliary_docs: list[dict[str, str]] = []

        for anchor_index in range(anchors.count()):
            anchor = anchors.nth(anchor_index)
            text = safe_inner_text(anchor)
            href = safe_href(anchor)
            if not href:
                continue
            absolute_url = canonicalize_template_url(urljoin(page.url, href))

            href_lower = href.lower()
            if "template=list" in href_lower and list_url == "":
                if is_keyword_list_url(absolute_url):
                    continue
                list_url = absolute_url
                meeting_group = detect_meeting_group(text, page.title())
                continue

            if "template=mokuji" in href_lower:
                auxiliary_docs.append(
                    {
                        "title": normalize_space(text) or "補助資料",
                        "url": absolute_url,
                    }
                )

        if not list_url and auxiliary_docs:
            # 一覧を持たず目次だけの取得元がある（富山県）。目次ページに
            # 本文リンクが並ぶので、目次をそのまま一覧として扱う。一覧にした
            # 目次は補助資料に残さない（目次そのものが会議として保存される）。
            promoted = auxiliary_docs.pop(0)
            list_url = str(promoted.get("url") or "")
            meeting_group = detect_meeting_group(str(promoted.get("title") or ""), page.title())
        if not list_url:
            continue

        items.setdefault(
            list_url,
            ListPage(
                title=meeting_group,
                year_label=year_label,
                url=list_url,
                meeting_group=meeting_group,
                auxiliary_docs=auxiliary_docs,
            ),
        )


def collect_template_list_links(
    page, items: dict[str, ListPage], deadline: float | None, label: str
) -> int:
    """いま開いているページから会議一覧（Template=list）へのリンクを集める。"""
    added = 0
    links = page.locator("a[href*='Template=list' i]")
    total = links.count()
    # 一覧リンクが数百並ぶ取得元があるので、ページ全体で変わらない値は
    # ループの外で 1 回だけ取る。
    page_url = page.url
    page_title = page.title()
    for index in range(total):
        ensure_discovery_time(deadline, f"{label} {index + 1}/{total}")
        link = links.nth(index)
        href = safe_href(link)
        if not href:
            continue
        list_url = canonicalize_template_url(urljoin(page_url, href))
        # キーワード検索の結果一覧（Phrase=）は会議の一覧ではない。
        if is_keyword_list_url(list_url):
            continue
        if list_url in items:
            continue
        text = safe_inner_text(link)
        meeting_group = detect_meeting_group(text, page_title)
        year_label = normalize_space(text) or "不明"
        if not YEAR_LABEL_RE.search(year_label):
            # 年の見出しを持たず会期名だけを並べる search-library がある
            # （小金井市・三鷹市）。期間の年を年ラベルに入れないと、
            # キーワード一覧と区別できずに一覧ごと捨てられる。
            term_year = re.search(r"TermStart=(\d{4})", list_url)
            if term_year:
                year_label = f"{term_year.group(1)}年 {year_label}"
        items[list_url] = ListPage(
            title=meeting_group or text,
            year_label=year_label,
            url=list_url,
            meeting_group=meeting_group,
            auxiliary_docs=[],
        )
        added += 1
    return added


RECENT_ONLY_YEAR_SPAN = 4


def list_links_cover_recent_years_only(items: dict[str, ListPage]) -> bool:
    """集めた一覧リンクが直近数年しか指していないかを見る。

    期間を URL に持つ取得元では、そこに書かれた年の幅で判断できる。
    期間を持たないリンクが混ざっていれば、全期間かどうかは判断できない
    ので、狭いとは決めつけない。
    """
    years: set[int] = set()
    for list_url in items:
        found = re.findall(r"Term(?:Start|End)(?:Year)?=(\d{4})", list_url)
        if not found:
            return False
        years.update(int(value) for value in found)
    if not years:
        return False
    return (max(years) - min(years)) < RECENT_ONLY_YEAR_SPAN


# 会議録が始まる前まで遡れば、その取得元の全期間になる。
WIDENED_PERIOD_START = "1970-01-01"
# 全期間の一覧から作った ListPage の年ラベル。年度別一覧と区別するために使う。
WIDENED_PERIOD_LABEL = "全期間"


# 検索フォームの会議種別（本会議・各委員会）の選択肢を読む JS。
# 取得元によって CabinetName（名前）と Cabinet（番号）に分かれる。
CABINET_OPTIONS_EVAL = r"""
() => {
  const out = [];
  const push = (key, value, text) => {
    const v = (value || '').trim();
    if (!v) return;
    out.push({key: key, value: v, text: (text || '').trim()});
  };
  const isCabinet = (raw) => /^Cabinet(Name)?$/i.test((raw || '').replace(/\[\]$/, ''));
  document.querySelectorAll('select').forEach(sel => {
    const raw = sel.name || sel.id || '';
    if (!isCabinet(raw)) return;
    const key = raw.replace(/\[\]$/, '');
    Array.from(sel.options).forEach(o => push(key, o.value, o.text));
  });
  // 福岡市のようにチェックボックスで会議種別を出す取得元がある。
  // ラベルは for 属性か、囲んでいる label 要素から拾う。
  document.querySelectorAll('input[type=checkbox], input[type=radio]').forEach(input => {
    const raw = input.name || input.id || '';
    if (!isCabinet(raw)) return;
    const key = raw.replace(/\[\]$/, '');
    let text = '';
    if (input.id) {
      const label = document.querySelector('label[for="' + input.id + '"]');
      if (label) text = label.innerText;
    }
    if (!text) {
      const wrapper = input.closest('label');
      if (wrapper) text = wrapper.innerText;
    }
    if (!text && input.parentElement) text = input.parentElement.innerText;
    push(key, input.value, text);
  });
  return out;
}
"""


def read_cabinet_options(page) -> list[dict]:
    """会議種別の選択肢を返す。メニューに並ばない委員会もここから拾える。"""
    try:
        return page.evaluate(CABINET_OPTIONS_EVAL) or []
    except Exception:
        return []


def record_offered_types(sink: list[str] | None, options: list[dict]) -> None:
    """取得元が「こういう会議種別がある」と自分で示している一覧を控える。

    収録できたかどうかとは別に、**取得元が何を持っていると言っているか**を
    残しておくと、「委員会が無いのは公開していないからか、こちらの見落としか」
    を後から機械で判定できる。
    """
    if sink is None:
        return
    for option in options:
        text = normalize_space(str(option.get("text") or option.get("value") or ""))
        if text and text not in sink:
            sink.append(text)


def expand_cabinet_values(options: list[dict]) -> list[dict]:
    """`1,2` のようにまとめられた会議種別を、番号ごとにばらす。

    福岡市のトップは会議種別を `Cabinet[]=1,2` のように束ねて出す。束ねたまま
    一覧 URL に入れると、既存の `Cabinet=1` と別物として扱われ、要らない補完
    URL を作ってしまう。番号に分けておけば既存の一覧と突き合う。
    """
    expanded: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for option in options:
        key = str(option.get("key") or "").strip()
        text = str(option.get("text") or "").strip()
        for value in str(option.get("value") or "").split(","):
            value = value.strip()
            if not value or (key, value) in seen:
                continue
            seen.add((key, value))
            expanded.append({"key": key, "value": value, "text": text})
    return expanded


def collect_cabinet_options(page, source_url: str, timeout_ms: int) -> list[dict]:
    """会議種別の選択肢を、載っていそうなページを順に開いて集める。

    検索フォームがどのページにあるかは取得元によって違う。同じ取得元でもページに
    よって粗さが違う（福岡市はトップが 4 グループ、会議名検索が 34 種別）ので、
    最初に見つかったもので止めず **いちばん細かいもの** を採る。
    見つけたページへ移動するので、一覧を読み終えてから呼ぶこと。
    """
    best = expand_cabinet_values(read_cabinet_options(page))

    candidates: list[str] = []
    try:
        candidates.append(find_search_library_url(page, source_url))
    except Exception:
        pass
    try:
        links = page.locator(MENU_TEMPLATE_SELECTOR)
        for index in range(links.count()):
            href = safe_href(links.nth(index))
            if not href:
                continue
            menu_url = canonicalize_template_url(urljoin(source_url, href))
            if menu_url not in candidates:
                candidates.append(menu_url)
    except Exception:
        pass

    for candidate in candidates:
        if not candidate:
            continue
        try:
            page.goto(candidate, wait_until="domcontentloaded", timeout=timeout_ms)
        except Exception:
            continue
        options = expand_cabinet_values(read_cabinet_options(page))
        if len(options) > len(best):
            best = options
    return best


# 一覧ページの見出しをそのまま会議種別にしている取得元がある。見出しが
# 「トップページ」のような案内文言だと、会議種別として使えない値が入る
# （千代田区は 6100 会議のうち 2421 件がこれだった）。
NAVIGATION_GROUP_PATTERN = re.compile(
    r"^(トップ|ホーム|メニュー|検索|一覧|目次|索引|サイト)"
)


def relabel_navigation_groups(
    items: dict[str, ListPage], cabinet_options: list[dict] | None
) -> int:
    """会議種別が案内文言になっている一覧を、URL の会議種別で名づけ直す。

    一覧 URL は Cabinet / CabinetName で会議種別を持っているので、検索フォームの
    選択肢と突き合わせれば正しい名前が付く。突き合わない一覧はそのままにする。
    空にすると保存先（`downloads/<年>/<種別>/`）が変わり、次の取得で旧ファイルが
    孤児になって索引に二重に載るため。
    """
    labels = {
        str(option.get("value") or "").strip(): normalize_space(
            str(option.get("text") or "")
        )
        for option in (cabinet_options or [])
    }
    fixed = 0
    for list_url, page in items.items():
        group = normalize_space(page.meeting_group or "")
        if not group or not NAVIGATION_GROUP_PATTERN.match(group):
            continue
        label = labels.get(cabinet_of(list_url), "")
        if not label:
            continue
        items[list_url] = replace(page, meeting_group=label)
        fixed += 1
    return fixed


def cabinet_of(list_url: str) -> str:
    """一覧 URL が指している会議種別を返す。指定が無ければ空。"""
    query = dict(cleaned_query_pairs(list_url))
    return query.get("CabinetName", query.get("Cabinet", ""))


def missing_cabinet_list_pages(
    items: dict[str, ListPage], cabinet_options: list[dict] | None
) -> list[ListPage]:
    """一覧に出てこない会議種別ぶんの、全期間一覧を作る。

    年度別の一覧が全期間そろっていても、それが本会議だけということがある。
    愛知県は `Cabinet=1`（本会議）の一覧だけで 1996 年から 2026 年まで揃うので、
    「全部取れた」ように見えて委員会が丸ごと欠けていた。検索フォームに並ぶ
    会議種別のうち一覧に出てこないものを、期間を全期間にして補う。
    """
    if not items or not cabinet_options:
        return []
    seen = {cabinet_of(url) for url in items}
    template_url = next(
        (
            url
            for url in items
            if "TermStart" in dict(cleaned_query_pairs(url))
            or "TermEnd" in dict(cleaned_query_pairs(url))
        ),
        "",
    )
    if not template_url:
        return []

    parts = urlsplit(template_url)
    base_query = dict(cleaned_query_pairs(template_url))
    base_query["TermStart"] = WIDENED_PERIOD_START
    # 年度別一覧が年内の先の日付を含むことがあるので、終端は年末にそろえる。
    base_query["TermEnd"] = datetime.date(datetime.date.today().year, 12, 31).isoformat()

    pages: list[ListPage] = []
    for option in cabinet_options:
        key = str(option.get("key") or "").strip()
        value = str(option.get("value") or "").strip()
        if not key or not value or value in seen:
            continue
        seen.add(value)
        query = dict(base_query)
        query.pop("CabinetName", None)
        query.pop("Cabinet", None)
        query[key] = value
        url = canonicalize_template_url(
            urlunsplit(
                (parts.scheme, parts.netloc, parts.path, urlencode(sorted(query.items())), "")
            )
        )
        label = normalize_space(str(option.get("text") or value))
        pages.append(
            ListPage(
                title=f"全期間（{label}）",
                year_label=WIDENED_PERIOD_LABEL,
                url=url,
                # 会議種別が分かっているので必ず渡す。空にすると収録した会議が
                # 種別なしになり、委員会を取れているかどうかを後から判定できない。
                meeting_group=meeting_group_from_meeting_name(label),
                auxiliary_docs=[],
            )
        )
    return pages


def widened_period_list_pages(
    items: dict[str, ListPage], cabinet_options: list[dict] | None = None
) -> list[ListPage]:
    """直近しか指していない一覧リンクを、全期間を指す形に組み替える。

    期間は URL の TermStart / TermEnd で決まるので、そこだけ広げれば同じ
    会議種別のまま古い会議録まで辿れる。種別（CabinetName）ごとに 1 本に
    まとめる。広げられる形のリンクが無ければ空を返す。
    """
    by_cabinet: dict[str, str] = {}
    today = datetime.date.today().isoformat()
    for list_url in items:
        parts = urlsplit(list_url)
        query = dict(cleaned_query_pairs(list_url))
        if "TermStart" not in query and "TermEnd" not in query:
            continue
        query["TermStart"] = WIDENED_PERIOD_START
        query["TermEnd"] = today
        # 会議種別は取得元によって CabinetName（名前）と Cabinet（番号）に
        # 分かれる。どちらで区切っているかを見て、種別ごとに 1 本ずつ作る。
        cabinet = query.get("CabinetName", query.get("Cabinet", ""))
        if cabinet in by_cabinet:
            continue
        widened = urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(sorted(query.items())), "")
        )
        by_cabinet[cabinet] = canonicalize_template_url(widened)

    # メニューに並ぶのは本会議だけ、という取得元がある（福岡県など）。
    # 検索フォームには委員会も並んでいるので、同じ形の URL を種別ぶん作る。
    if by_cabinet and cabinet_options:
        template_url = next(iter(by_cabinet.values()))
        parts = urlsplit(template_url)
        base_query = dict(cleaned_query_pairs(template_url))
        for option in cabinet_options:
            key = str(option.get("key") or "").strip()
            value = str(option.get("value") or "").strip()
            if not key or not value or value in by_cabinet:
                continue
            query = dict(base_query)
            query.pop("CabinetName", None)
            query.pop("Cabinet", None)
            query[key] = value
            widened = urlunsplit(
                (parts.scheme, parts.netloc, parts.path, urlencode(sorted(query.items())), "")
            )
            by_cabinet[value] = canonicalize_template_url(widened)

    return [
        ListPage(
            title=f"全期間（{cabinet or '全種別'}）",
            year_label=WIDENED_PERIOD_LABEL,
            url=url,
            meeting_group="",
            auxiliary_docs=[],
        )
        for cabinet, url in sorted(by_cabinet.items())
    ]


def oldest_term_year(items: dict[str, ListPage]) -> int | None:
    """一覧リンクが期間で指している、いちばん古い年。期間つきが無ければ None。"""
    years = [
        int(value)
        for list_url in items
        for value in re.findall(r"Term(?:Start|End)(?:Year)?=(\d{4})", list_url)
    ]
    return min(years) if years else None


def oldest_source_document_year(
    page, source_url: str, timeout_ms: int, deadline: float | None = None
) -> tuple[int | None, str]:
    """取得元の全期間の文書一覧を古い順に開き、いちばん古い文書の年を返す。

    読めなければ年は None。開いた一覧の URL も返す（そのまま歩く一覧に使える）。
    """
    end_year = str(datetime.date.today().year)
    url = full_period_list_url(source_url, WIDENED_PERIOD_START[:4], end_year)
    ensure_discovery_time(deadline, "全期間一覧の最古年")
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        try:
            page.wait_for_load_state("networkidle", timeout=3_000)
        except Exception:
            pass
        rows = extract_document_rows_from_page(page)
    except DiscoveryTimeoutError:
        raise
    except Exception:
        return None, url
    years = [
        int(row.held_on[:4])
        for row in rows
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(row.held_on or ""))
    ]
    return (min(years) if years else None), url


def recent_or_widened(
    items: dict[str, ListPage],
    page=None,
    source_url: str = "",
    timeout_ms: int = DEFAULT_WAIT_MS,
    deadline: float | None = None,
) -> tuple[list[ListPage], str]:
    """直近分しか無い一覧なら、期間を広げた一覧に差し替えて返す。"""
    if list_links_cover_recent_years_only(items):
        widened = widened_period_list_pages(items)
        if widened:
            print("[INFO] 直近分の一覧しか無いので、期間を全期間へ広げます", flush=True)
            return widened, DISCOVERY_SOURCE_FULL_PERIOD
        print("[INFO] 直近分の会議一覧しか見つかりませんでした", flush=True)
        return list(items.values()), DISCOVERY_SOURCE_RECENT

    # 年の幅だけでは直近分かどうか決められない。「直近４年分」の窓は暦年で
    # 5 年にまたがり（宮若市は 2022〜2026 年、取得元は 2006 年から）、全期間を
    # 並べる入口もある（生駒市は 2006〜2026 年で取得元の最古と一致、千代田区は
    # 1974 年から）。以前は判断できないものをすべて直近分扱いにしていたので、
    # 全部取れている千代田区・生駒市も「取得元が直近分しか出していません」と
    # 出ていた。取得元の全期間一覧でいちばん古い文書の年と突き合わせる。
    oldest_link_year = oldest_term_year(items)
    if page is not None and oldest_link_year is not None:
        oldest_source_year, full_url = oldest_source_document_year(
            page, source_url, timeout_ms, deadline
        )
        if oldest_source_year is not None:
            if oldest_source_year >= oldest_link_year:
                print(
                    f"[INFO] 一覧リンクが取得元の最古の会議（{oldest_source_year}年）まで届いています",
                    flush=True,
                )
                return list(items.values()), DISCOVERY_SOURCE_LIBRARY
            print(
                f"[INFO] 一覧リンクは {oldest_link_year}年から、取得元の文書は "
                f"{oldest_source_year}年からあります。全期間の文書一覧を使います",
                flush=True,
            )
            return (
                [
                    ListPage(
                        title=f"{oldest_source_year}年〜",
                        year_label=WIDENED_PERIOD_LABEL,
                        url=full_url,
                        meeting_group="",
                        auxiliary_docs=[],
                    )
                ],
                DISCOVERY_SOURCE_FULL_PERIOD,
            )
    return list(items.values()), DISCOVERY_SOURCE_RECENT


# 入口ページに会議一覧を置かず、閲覧メニューや会議名検索の先に置く
# テンプレートがある。どれも一覧へ辿り着く中継ページなので順に開く。
MENU_TEMPLATE_SELECTOR = ", ".join(
    (
        "a[href*='Template=perusal-' i]",
        "a[href*='Template=search-top' i]",
        "a[href*='Template=search-meeting' i]",
        "a[href*='Template=search-document' i]",
    )
)


def select_every_search_condition(form, deadline: float | None) -> None:
    """絞り込み条件をすべて選ぶ。

    会議種別をチェックボックスで選ばせる形（福岡市など）と、複数選択の
    リストで選ばせる形（鹿児島県など）がある。単一選択のときは既定の
    「選択なし」がそのまま全件を指すので触らない。
    """
    boxes = form.locator("input[type='checkbox']")
    try:
        total = boxes.count()
    except Exception:
        total = 0
    for box_index in range(total):
        ensure_discovery_time(deadline, f"検索条件 {box_index + 1}/{total}")
        try:
            boxes.nth(box_index).check(timeout=2_000)
        except Exception:
            continue

    selects = form.locator("select[multiple]")
    try:
        total = selects.count()
    except Exception:
        total = 0
    for select_index in range(total):
        ensure_discovery_time(deadline, f"検索条件の一覧 {select_index + 1}/{total}")
        select = selects.nth(select_index)
        options = select.locator("option")
        values: list[str] = []
        for option_index in range(options.count()):
            value = (options.nth(option_index).get_attribute("value") or "").strip()
            if value:
                values.append(value)
        if not values:
            continue
        try:
            select.select_option(values, timeout=5_000)
        except Exception:
            continue


def full_period_url_like_submitted(
    page, menu_url: str, timeout_ms: int, posted_rows: int, posted_last_page: int
) -> str:
    """フォームで送った検索と同じだけの文書が並ぶ、開き直せる全期間一覧の URL。無ければ空。

    開き直せない一覧は毎回先頭から全ページを歩くしかない（鹿児島県は 731 ページ）。
    期間を URL に書いた一覧なら続きのページから歩けて、古い順なので増えた分だけで済む。
    """
    full_url = full_period_list_url(menu_url, WIDENED_PERIOD_START[:4], str(datetime.date.today().year))
    try:
        page.goto(full_url, wait_until="domcontentloaded", timeout=timeout_ms)
        rows = len(extract_document_rows_from_page(page))
        last_page = last_page_number(page)
    except Exception:
        return ""
    if rows == 0 or last_page < posted_last_page or (last_page <= 1 and rows < posted_rows):
        return ""
    return full_url


def submit_all_conditions_search(
    page, menu_url: str, timeout_ms: int, deadline: float | None, items: dict[str, ListPage]
) -> bool:
    """検索フォームしか入口が無い取得元で、条件をすべて選んで送信する。

    送信結果の URL は別のセッションから開いても同じ一覧が返るので、
    そのまま全期間の会議一覧として扱える。
    """
    forms = page.locator("form")
    try:
        total_forms = forms.count()
    except Exception:
        return False

    # 送信先が一覧と分かるフォームを先に試す。取得元によっては送信先が
    # 入口 URL のままで、Template は hidden 側に入っている。
    order: list[int] = []
    for index in range(total_forms):
        form = forms.nth(index)
        try:
            if form.locator("input[type='checkbox'], select").count() == 0:
                continue
        except Exception:
            continue
        if "template=list" in (form.get_attribute("action") or "").lower():
            order.insert(0, index)
        else:
            order.append(index)

    for index in order:
        ensure_discovery_time(deadline, "検索フォームの送信")
        if page.url != menu_url:
            try:
                page.goto(menu_url, wait_until="domcontentloaded", timeout=timeout_ms)
            except DiscoveryTimeoutError:
                raise
            except Exception:
                return False
        form = page.locator("form").nth(index)
        select_every_search_condition(form, deadline)
        try:
            form.locator("input[type='submit'], button[type='submit']").first.click(timeout=timeout_ms)
            page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
        except Exception:
            continue
        # 「ことばで探す」のように一覧へ繋がらないフォームもあるので、
        # 実際に文書の行が出たときだけ会議一覧として採用する。
        posted_rows = len(extract_document_rows_from_page(page))
        if not posted_rows:
            continue
        posted_last_page = last_page_number(page)
        list_url = canonicalize_template_url(page.url)
        title = normalize_space(page.title()) or "会議録一覧"
        # 送信結果を後から開き直せる取得元（福岡市など）は、URL だけ控えて
        # 後段に任せる。開き直すと結果が消える取得元（国分寺市など。CSRF
        # トークンがセッションに紐づく）は、この場で最後まで読み切る。
        documents: list[DocumentRow] | None = None
        try:
            page.goto(list_url, wait_until="domcontentloaded", timeout=timeout_ms)
            reopened = bool(extract_document_rows_from_page(page))
        except DiscoveryTimeoutError:
            raise
        except Exception:
            reopened = False
        if not reopened:
            full_url = full_period_url_like_submitted(page, menu_url, timeout_ms, posted_rows, posted_last_page)
            if full_url:
                print("[INFO] フォームの結果は開き直せないので、同じ範囲の全期間一覧を使います", flush=True)
                list_url, reopened = full_url, True
        if not reopened:
            try:
                page.goto(menu_url, wait_until="domcontentloaded", timeout=timeout_ms)
                form = page.locator("form").nth(index)
                select_every_search_condition(form, deadline)
                form.locator("input[type='submit'], button[type='submit']").first.click(timeout=timeout_ms)
                page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
                documents = collect_document_rows_from_open_list(page, timeout_ms, deadline)
            except DiscoveryTimeoutError:
                raise
            except Exception:
                documents = None
            if not documents:
                continue

        if list_url not in items:
            items[list_url] = ListPage(
                title=title,
                year_label=WIDENED_PERIOD_LABEL,
                url=list_url,
                meeting_group="",
                auxiliary_docs=[],
                documents=documents,
            )
        return True
    return False


def discover_via_menu_pages(
    page,
    timeout_ms: int,
    deadline: float | None,
    items: dict[str, ListPage],
    offered_types: list[str] | None = None,
) -> str:
    """閲覧メニュー・会議名検索を順に開いて会議一覧を探す。"""
    entry_url = page.url
    menu_urls: list[str] = []
    links = page.locator(MENU_TEMPLATE_SELECTOR)
    for index in range(links.count()):
        href = safe_href(links.nth(index))
        if not href:
            continue
        menu_url = canonicalize_template_url(urljoin(entry_url, href))
        if menu_url not in menu_urls:
            menu_urls.append(menu_url)

    source = DISCOVERY_SOURCE_LIBRARY
    for menu_index, menu_url in enumerate(menu_urls):
        ensure_discovery_time(deadline, f"メニュー {menu_index + 1}/{len(menu_urls)}")
        try:
            page.goto(menu_url, wait_until="domcontentloaded", timeout=timeout_ms)
        except DiscoveryTimeoutError:
            raise
        except Exception:
            continue
        # 直近数年分しか並べないメニューがある（福岡県の search-top）。
        # それを拾って満足すると古い会議録に辿り着けない。期間つきの
        # リンクなら期間だけ広げれば同じ経路で全期間を辿れる。
        added = collect_template_list_links(page, items, deadline, "メニューのリンク")
        if added:
            if not list_links_cover_recent_years_only(items):
                continue
            cabinet_options = read_cabinet_options(page)
            record_offered_types(offered_types, cabinet_options)
            widened = widened_period_list_pages(items, cabinet_options)
            if widened:
                print(
                    "[INFO] 直近分の一覧しか無いので、期間を全期間へ広げます"
                    f"（会議種別 {len(widened)} 件）",
                    flush=True,
                )
                items.clear()
                items.update({page_item.url: page_item for page_item in widened})
                return DISCOVERY_SOURCE_FULL_PERIOD
            continue
        if submit_all_conditions_search(page, menu_url, timeout_ms, deadline, items):
            # 全条件での検索結果なので、収録範囲は全期間とみなせる。
            source = DISCOVERY_SOURCE_FULL_PERIOD
    return source


def discover_list_pages(
    page,
    target: dict,
    timeout_ms: int,
    deadline: float | None = None,
    offered_types: list[str] | None = None,
) -> tuple[list[ListPage], str]:
    ensure_discovery_time(deadline, "開始ページ")
    page.goto(str(target["source_url"]), wait_until="domcontentloaded", timeout=timeout_ms)
    try:
        page.wait_for_load_state("networkidle", timeout=3_000)
    except Exception:
        pass

    ensure_discovery_time(deadline, "検索ページ")
    search_library_url = find_search_library_url(page, str(target["source_url"]))
    # 年度別一覧のページが取得元のエラー画面で返ると、入口の「直近分」へ落ちる。
    # 本番の広島県は 163 会期の並ぶ本会議の一覧を読めず、全期間に広げた本会議の
    # 2 種別だけを歩いていた（委員会は前回の一覧との併合で残っていただけ）。
    # 一覧のページと同じく 5xx・429・時間切れはやり直す。それでも 5xx なら
    # これまでどおり次の経路を試す。
    try:
        goto_list_page(page, search_library_url, timeout_ms, deadline=deadline)
    except ListPageStatusError as exc:
        print(f"[WARN] 年度別一覧のページを開けませんでした: {exc}", flush=True)
    try:
        page.wait_for_load_state("networkidle", timeout=3_000)
    except Exception:
        pass
    items: dict[str, ListPage] = {}

    def looks_like_year_library(pages: dict[str, ListPage]) -> bool:
        """読んだ一覧が、本当に年度別一覧かを確かめる。

        入口に一覧へのリンクが無い取得元では、推測 URL が**キーワード一覧**を
        返すことがある。その画面も同じ DOM 構造なので、そのまま読むと
        年ラベルの位置に検索語（「ガス」「いじめ」など）が入り、同じ会議が
        検索語の数だけ複製される。桑名市・日南市など 10 自治体で起きていた。

        年ラベルが 1 つも年に見えないなら、それは年度別一覧ではない。
        """
        labels = {str(page.year_label or "") for page in pages.values()}
        if not labels:
            return False
        return any(YEAR_LABEL_RE.search(label) for label in labels)

    def finish_library(source: str) -> tuple[list[ListPage], str]:
        """年度別一覧を読み終えたあと、一覧に出てこない会議種別を補う。"""
        options = collect_cabinet_options(page, str(target["source_url"]), timeout_ms)
        record_offered_types(offered_types, options)
        relabeled = relabel_navigation_groups(items, options)
        if relabeled:
            print(
                f"[INFO] 会議種別が案内文言だった一覧 {relabeled} 件を付け直しました",
                flush=True,
            )
        extra = missing_cabinet_list_pages(items, options)
        if extra:
            print(
                f"[INFO] 一覧に出てこない会議種別 {len(extra)} 件を全期間で補います",
                flush=True,
            )
        return list(items.values()) + extra, source

    cells = page.locator("div.LibraryTable dl.cell")
    if cells.count() > 0:
        for cell_index in range(cells.count()):
            ensure_discovery_time(deadline, f"年度一覧 {cell_index + 1}/{cells.count()}")
            cell = cells.nth(cell_index)
            year_label = safe_inner_text(cell.locator("dt.cell__title").first) or "不明"
            collect_list_page_entries(page, cell.locator("dd.cell__item"), year_label, items)
        if not looks_like_year_library(items):
            # 年ラベルが 1 つも年に見えない。キーワード一覧を掴んでいる。
            # このまま読むと同じ会議が検索語の数だけ複製される。
            print(
                "[WARN] 年度別一覧ではなくキーワード一覧を読んでいます。"
                f"別の経路を試します（ラベルの例: "
                f"{sorted({str(p.year_label) for p in items.values()})[:4]}）",
                flush=True,
            )
            items.clear()
        else:
            return finish_library(DISCOVERY_SOURCE_LIBRARY)

    cells = page.locator("div.LibraryTable dl")
    if cells.count() > 0:
        for cell_index in range(cells.count()):
            ensure_discovery_time(deadline, f"年度一覧 {cell_index + 1}/{cells.count()}")
            cell = cells.nth(cell_index)
            year_label = safe_inner_text(cell.locator("dt").first) or "不明"
            collect_list_page_entries(page, cell.locator("dd"), year_label, items)
        if not looks_like_year_library(items):
            # 年ラベルが 1 つも年に見えない。キーワード一覧を掴んでいる。
            # このまま読むと同じ会議が検索語の数だけ複製される。
            print(
                "[WARN] 年度別一覧ではなくキーワード一覧を読んでいます。"
                f"別の経路を試します（ラベルの例: "
                f"{sorted({str(p.year_label) for p in items.values()})[:4]}）",
                flush=True,
            )
            items.clear()
        else:
            return finish_library(DISCOVERY_SOURCE_LIBRARY)

    # 新しい DBSR テンプレートは table--all を付けず table 系のクラスを使うが、
    # 自治体によってタグ名が異なる。クラス名は共通なのでタグ名は指定しない。
    #   香川県など:   ul.table  > li.table__cell      > dt.table__header + dd.table__item
    #   かほく市など: div.table > section.table__cell > h3.table__header + ul.table__item
    #                 （会議は ul.table__item > li.table__sub-item に入れ子になる）
    cells = page.locator(".table > .table__cell")
    if cells.count() == 0:
        cells = page.locator(".table__cell")
    for cell_index in range(cells.count()):
        ensure_discovery_time(deadline, f"年度一覧 {cell_index + 1}/{cells.count()}")
        cell = cells.nth(cell_index)
        year_label = safe_inner_text(cell.locator(".table__header:not(.visually-hidden)").first)
        if not year_label:
            year_label = safe_inner_text(cell.locator(".table__header").first) or "不明"
        # 入れ子テンプレートでは table__item が年度のまとまりなので、
        # そのまま渡すと 1 年度 = 1 会議に潰れてしまう。会議単位の
        # table__sub-item があるときはそちらを会議として数える。
        entries = cell.locator(".table__sub-item")
        if entries.count() == 0:
            entries = cell.locator(".table__item")
        collect_list_page_entries(page, entries, year_label, items)

    if items:
        if not looks_like_year_library(items):
            # 年ラベルが 1 つも年に見えない。キーワード一覧を掴んでいる。
            # このまま読むと同じ会議が検索語の数だけ複製される。
            print(
                "[WARN] 年度別一覧ではなくキーワード一覧を読んでいます。"
                f"別の経路を試します（ラベルの例: "
                f"{sorted({str(p.year_label) for p in items.values()})[:4]}）",
                flush=True,
            )
            items.clear()
        else:
            return finish_library(DISCOVERY_SOURCE_LIBRARY)

    # 年度ごとのまとまりを組まず、会議一覧へのリンクをそのまま並べる
    # search-library がある（小金井市・福岡県など）。構造セレクタでは
    # 何も拾えないので、ページ内の一覧リンクを直接集める。
    if collect_template_list_links(page, items, deadline, "検索ページのリンク"):
        # ただし直近数年分しか並べない取得元がある（福岡県）。その分だけ
        # 取って完了と記録すると、公開されている古い会議録が抜けたまま
        # 「全部取れた」ように見える。期間指定つきのリンクしか無いときは、
        # 検索フォームから全期間を出せないか先に試す。
        # 年ラベルの確認を先にする。キーワード一覧は「直近数年分だけ」の
        # 判定にも引っかからず、そのまま通ってしまう（桑名市）。
        if not looks_like_year_library(items):
            # 年ラベルが 1 つも年に見えない。キーワード一覧を掴んでいる。
            # このまま読むと同じ会議が検索語の数だけ複製される。
            print(
                "[WARN] 年度別一覧ではなくキーワード一覧を読んでいます。"
                f"別の経路を試します（ラベルの例: "
                f"{sorted({str(p.year_label) for p in items.values()})[:4]}）",
                flush=True,
            )
            items.clear()
        elif list_links_cover_recent_years_only(items):
            return recent_or_widened(items)
        else:
            return finish_library(DISCOVERY_SOURCE_LIBRARY)

    # search-library ページを持たないテンプレート（あきる野市・大野城市など）は
    # 入口ページ自体に会議一覧が並ぶ。この形では search-library が 404 になる。
    ensure_discovery_time(deadline, "入口ページ")
    page.goto(str(target["source_url"]), wait_until="domcontentloaded", timeout=timeout_ms)
    try:
        page.wait_for_load_state("networkidle", timeout=3_000)
    except Exception:
        pass

    # 入口ページの一覧は「直近４年分または12年分」しか出さない。それ以前は
    # 「くわしく検索」でしか辿れないので、まず期間を最大に広げた文書一覧を試す。
    start_year, end_year = detail_search_year_bounds(page)
    if start_year and end_year:
        full_url = full_period_list_url(str(target["source_url"]), start_year, end_year)
        ensure_discovery_time(deadline, "全期間一覧")
        try:
            page.goto(full_url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=3_000)
            except Exception:
                pass
            has_rows = bool(extract_document_rows_from_page(page))
        except DiscoveryTimeoutError:
            raise
        except Exception:
            has_rows = False
        if has_rows:
            print(f"[INFO] 全期間の文書一覧を使います（{start_year}年〜{end_year}年）", flush=True)
            return (
                [
                    ListPage(
                        title=f"{start_year}年〜{end_year}年",
                        year_label=f"{start_year}年〜{end_year}年",
                        url=full_url,
                        meeting_group="",
                        auxiliary_docs=[],
                    )
                ],
                DISCOVERY_SOURCE_FULL_PERIOD,
            )
        page.goto(str(target["source_url"]), wait_until="domcontentloaded", timeout=timeout_ms)
        try:
            page.wait_for_load_state("networkidle", timeout=3_000)
        except Exception:
            pass

    # 全期間一覧が使えないときだけ、入口ページの「最近の会議録」を拾う。
    # ここで取れるのは直近分だけのことが多いので、取得元の最古の文書まで
    # 届いていると確かめられない限り、収録範囲は complete とみなさない。
    groups = page.locator("ul.recent__links")
    for group_index in range(groups.count()):
        ensure_discovery_time(deadline, f"入口ページ一覧 {group_index + 1}/{groups.count()}")
        group = groups.nth(group_index)
        year_label = safe_inner_text(
            group.locator("xpath=preceding-sibling::*[contains(@class,'recent__lib-header')][1]")
        ) or "不明"
        collect_list_page_entries(page, group.locator("li"), year_label, items)

    source_url = str(target["source_url"])
    if items:
        return recent_or_widened(items, page, source_url, timeout_ms, deadline)

    # 入口ページに会議一覧へのリンクが直接並ぶ取得元がある（宇佐市・多摩市）。
    # search-library 側に一覧が無いだけなので、入口ページのリンクを拾う。
    if collect_template_list_links(page, items, deadline, "入口ページのリンク"):
        return recent_or_widened(items, page, source_url, timeout_ms, deadline)

    # 入口ページにも一覧が無く、閲覧メニューや会議名検索の先にしか
    # 一覧を置かない取得元がある（碧南市・福岡市など）。
    menu_source = discover_via_menu_pages(page, timeout_ms, deadline, items, offered_types)
    if items:
        return list(items.values()), menu_source
    return [], DISCOVERY_SOURCE_LIBRARY


def list_url_with_origin(list_url: str, origin_base: str) -> str:
    joined = urljoin(origin_base, list_url)
    return canonicalize_template_url(joined)


def single_day_from_document_url(url: str) -> str | None:
    """1 日分の文書を開く URL（TermStart と TermEnd が同じ日）なら、その日を返す。"""
    start = query_value(url, "TermStart")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start) or query_value(url, "TermEnd") != start:
        return None
    return start


# 発言の印。`h25-0909_003` は平成 25 年 9 月 9 日の 3 番目の発言（新城市）。
_VOICE_DAY_RE = re.compile(r"((r|h|s)(\d{2})-(\d{2})(\d{2})[a-z]*)_\d+", re.I)
_VOICE_ERA_BASE = {"r": 2018, "h": 1988, "s": 1925}


def day_from_voice_url(url: str) -> tuple[str, str] | None:
    """その日の全発言を出す URL（VoiceType=all）なら、発言の印から（日の印, 開催日）を返す。

    目次に発言ごとのリンクしか無い取得元がある。1 つの発言だけを出す URL は
    1 日分にならないので使わない。
    """
    if query_value(url, "VoiceType").lower() != "all":
        return None
    match = _VOICE_DAY_RE.fullmatch(query_value(url, "Expand1"))
    if not match:
        return None
    day_key, era, year, month, day = match.groups()
    try:
        held_on = datetime.date(_VOICE_ERA_BASE[era.lower()] + int(year), int(month), int(day))
    except ValueError:
        return None
    return day_key.lower(), held_on.isoformat()


def infer_day_title_from_held_on(held_on: str) -> str:
    match = re.fullmatch(r"\d{4}-(\d{2})-(\d{2})", held_on)
    if match:
        return f"{match.group(1)}月{match.group(2)}日"
    return held_on


def document_suffix(title: str) -> str:
    normalized = normalize_space(title)
    for suffix in ("本文", "名簿", "署名", "一般質問"):
        if suffix in normalized:
            return suffix

    tail = re.sub(r"^.*?[）)]\s*", "", normalized)
    return tail or "会議録"


def is_disabled(locator) -> bool:
    try:
        return locator.is_disabled(timeout=1_000)
    except Exception:
        aria_disabled = (locator.get_attribute("aria-disabled") or "").strip().lower()
        disabled = locator.get_attribute("disabled")
        return aria_disabled == "true" or disabled is not None


ANS_TITLE_ANCHOR_SELECTORS = (".ans-title__name a", "a.ans-title__name", ".ans-title__item--name a")
ANS_TITLE_DATE_SELECTORS = (".ans-title__date", ".ans-title__item--date")


DOCUMENT_ANCHOR_SELECTOR = (
    "a[href*='Template=doc-one-frame' i], a[href*='Template=doc-all-frame' i], "
    "a[href*='Template=document' i], a[href*='Template=view&' i]"
)


def extract_document_rows_from_page(page) -> list[DocumentRow]:
    rows: list[DocumentRow] = []
    # 行の中身（.ans-title__name / .ans-title__date）は共通だが、外側の
    # コンテナ名が取得元によって違う（東京都議会は .result__item）。
    items = page.locator("ul.result-document li.result-document__item")
    if items.count() == 0:
        items = page.locator(".result__item")
    for index in range(items.count()):
        item = items.nth(index)
        # 見出しのクラスが入れ物に付く取得元と、リンクそのものに付く
        # 取得元がある（八王子市は a.ans-title__name）。福岡県は修飾子付きの
        # .ans-title__item--name / --date で、どれにも当たらないまま 1 行ごとに
        # 待っていた。無い要素は数えて飛ばし、待たない。
        anchor = first_present(item, ANS_TITLE_ANCHOR_SELECTORS)
        if anchor is None:
            continue
        title = safe_inner_text(anchor)
        href = safe_href(anchor)
        if not title or not href:
            continue

        date_node = first_present(item, ANS_TITLE_DATE_SELECTORS)
        date_text = safe_inner_text(date_node) if date_node is not None else ""
        held_on = held_on_from_text(date_text or title)
        if not held_on:
            continue

        rows.append(
            DocumentRow(
                title=title,
                url=canonicalize_template_url(urljoin(page.url, href)),
                held_on=held_on,
            )
        )
    if rows:
        return rows

    # ハイフン区切りのクラス名を使う取得元（広島県など）。
    #   div.result-list > div.result-document
    #     > span.result-document-date + a
    items = page.locator(".result-document:not(.result-document__item)")
    for index in range(items.count()):
        item = items.nth(index)
        anchor = item.locator("a").first
        title = safe_inner_text(anchor)
        href = safe_href(anchor)
        if not title or not href:
            continue

        date_text = safe_inner_text(item.locator(".result-document-date").first)
        held_on = held_on_from_text(date_text or title)
        if not held_on:
            continue

        rows.append(
            DocumentRow(
                title=title,
                url=canonicalize_template_url(urljoin(page.url, href)),
                held_on=held_on,
            )
        )
    if rows:
        return rows

    # 同じ 2 つのクラスでも入れ子の向きが逆の取得元がある（山口市は
    # div.title > div.recordcol）。どちらでも行を拾えるようにする。
    items = page.locator("div.recordcol div.title")
    if items.count() == 0:
        items = page.locator("div.title div.recordcol")
    for index in range(items.count()):
        item = items.nth(index)
        anchor = item.locator("a").first
        title = safe_inner_text(anchor)
        href = safe_href(anchor)
        if not title or not href:
            continue

        # 開催日をクラスなしの span で出す取得元がある（桜井市など）。
        # span.date が無いときは行全体の文字列から拾う。
        date_text = safe_inner_text(item.locator("span.date").first)
        if not date_text:
            date_text = safe_inner_text(item)
        held_on = held_on_from_text(date_text or title)
        if not held_on:
            continue

        rows.append(
            DocumentRow(
                title=title,
                url=canonicalize_template_url(urljoin(page.url, href)),
                held_on=held_on,
            )
        )
    if rows:
        return rows

    # ここまでのどのクラス構成にも当てはまらないテンプレート向けの受け皿。
    # 取得元ごとにクラス名や入れ子が違っても、文書リンクと同じ行に開催日が
    # 出る点は共通なので、リンクを起点に行を組み立てる。
    # 文書を開くテンプレート名は取得元で違う。1 発言ずつ出す doc-one-frame、
    # 全文を出す doc-all-frame（泉南市）、document、作り直した鳥取県の view のいずれか。
    anchors = page.locator(DOCUMENT_ANCHOR_SELECTOR)
    seen_urls: set[str] = set()
    undated: list[tuple[str, str]] = []
    for index in range(anchors.count()):
        anchor = anchors.nth(index)
        href = safe_href(anchor)
        title = safe_inner_text(anchor)
        if not href or not title:
            continue
        absolute = canonicalize_template_url(urljoin(page.url, href))
        if absolute in seen_urls:
            continue
        # 直近の親 2 階層までを行とみなして開催日を探す。
        row_text = ""
        for depth in ("xpath=..", "xpath=../.."):
            row_text = safe_inner_text(anchor.locator(depth).first)
            if held_on_from_text(row_text):
                break
        held_on = held_on_from_text(row_text) or held_on_from_text(title)
        if not held_on:
            undated.append((title, absolute))
            continue
        seen_urls.add(absolute)
        rows.append(DocumentRow(title=title, url=absolute, held_on=held_on))
    if rows:
        return rows

    # 目次を一覧として読む取得元（富山県）。会期の全日分の「本文を開く」が
    # 1 つの <pre> に並び、行から開催日が取れない。日付は文書の URL の
    # TermStart と TermEnd にしか無いので、1 日分の文書に限りそこから取る。
    # 取れないと目次そのものを会議として保存し、182 会議の本文がすべて
    # 目次だった（第75）。発言ごとのリンク（VoiceExpand1）は日付を持たない。
    for title, absolute in undated:
        held_on = single_day_from_document_url(absolute)
        if not held_on or absolute in seen_urls:
            continue
        seen_urls.add(absolute)
        rows.append(DocumentRow(title=title, url=absolute, held_on=held_on))
    if rows:
        return rows

    # 目次に「本文を開く」が無く、発言ごとのリンクだけが並ぶ取得元（新城市）。
    # リンクを開くとその日の全発言が出るので、日ごとに最初の 1 本だけを取る。
    # 表題は発言者の名前なので使わない。
    seen_days: set[str] = set()
    for _title, absolute in undated:
        voice_day = day_from_voice_url(absolute)
        if voice_day is None or voice_day[0] in seen_days:
            continue
        seen_days.add(voice_day[0])
        rows.append(DocumentRow(title="本文", url=absolute, held_on=voice_day[1]))
    if rows:
        return rows

    # 文書一覧が document-list 形式のテンプレート（あきる野市・大野城市など）。
    # 表題に西暦が入らないので、開催日は .document-list__date の <time> から取る。
    items = page.locator(".document-list")
    for index in range(items.count()):
        item = items.nth(index)
        anchor = item.locator(".document-list__title a").first
        title = safe_inner_text(anchor)
        href = safe_href(anchor)
        if not title or not href:
            continue

        date_text = safe_inner_text(item.locator(".document-list__date").first)
        held_on = held_on_from_text(date_text or title)
        if not held_on:
            continue

        rows.append(
            DocumentRow(
                title=title,
                url=canonicalize_template_url(urljoin(page.url, href)),
                held_on=held_on,
            )
        )
    if rows:
        return rows

    # 単文表示テンプレート（彦根市・石岡市など）。本文は doc-one-frame の
    # フレーム内にあり、開催日は .result-title__date に「開催日: YYYY-MM-DD」で入る。
    items = page.locator(".result-doc")
    for index in range(items.count()):
        item = items.nth(index)
        anchor = item.locator("a.result-title__name").first
        title = safe_inner_text(anchor)
        href = safe_href(anchor)
        if not title or not href:
            continue

        date_text = safe_inner_text(item.locator(".result-title__date").first)
        held_on = held_on_from_text(date_text or title)
        if not held_on:
            continue

        rows.append(
            DocumentRow(
                title=title,
                url=canonicalize_template_url(urljoin(page.url, href)),
                held_on=held_on,
            )
        )
    return rows


def is_transient_goto_error(exc: BaseException) -> bool:
    """やり直せば開ける見込みのある失敗か。時間切れ・接続の切断・5xx・429 だけ。"""
    if isinstance(exc, (PlaywrightTimeoutError, ListPageStatusError)):
        return True
    return isinstance(exc, PlaywrightError) and "net::ERR_" in str(exc)


def response_status(response) -> int | None:
    status = getattr(response, "status", None)
    return status if isinstance(status, int) else None


def open_list_url(page, list_url: str, timeout_ms: int):
    """一覧のページを 1 回開く。5xx・429 は時間切れと同じく例外にする。"""
    response = page.goto(list_url, wait_until="domcontentloaded", timeout=timeout_ms)
    status = response_status(response)
    if status is not None and (status == 429 or status >= 500):
        raise ListPageStatusError(f"HTTP {status}: {list_url}")
    return response


def goto_list_page(page, list_url: str, timeout_ms: int, *, deadline: float | None = None) -> None:
    """会議一覧のページを開く。時間切れなら待ち時間を延ばしてやり直す。

    1 ページが 10 秒の時間切れ 1 回で落ちると、その会議種別がまるごと見えなく
    なり、自治体全体が「エラー停止」になる（島根県・橿原市・今治市）。
    取得元が落ちているときに 1 ページごと 1 分以上待たないよう、やり直しても
    開けなかったページが続いたらやり直しをやめる。
    取得元が 5xx・429 を返したときも同じようにやり直す。dbsr は 170 自治体が
    同じサーバーに乗っていて、中身の無いページが続けて返ることがある（広島県）。
    """
    global _consecutive_exhausted_gotos, _slow_list_pages
    if _slow_list_pages >= LIST_GOTO_SLOW_PAGES:
        timeout_ms = max(timeout_ms, LIST_GOTO_RETRY_MIN_TIMEOUT_MS)
    timed_out = False
    waits = () if _consecutive_exhausted_gotos >= LIST_GOTO_RETRY_GIVE_UP_AFTER else LIST_GOTO_RETRY_WAITS_SECONDS
    attempt_timeout_ms = timeout_ms
    for wait in waits:
        try:
            open_list_url(page, list_url, attempt_timeout_ms)
        except Exception as exc:
            if not is_transient_goto_error(exc):
                raise
            print(f"[INFO] 会議一覧を開き直します: {list_url} ({str(exc).splitlines()[0]})", flush=True)
            timed_out = timed_out or isinstance(exc, PlaywrightTimeoutError)
            time.sleep(wait)
            ensure_discovery_time(deadline, list_url)
            attempt_timeout_ms = max(timeout_ms, LIST_GOTO_RETRY_MIN_TIMEOUT_MS)
        else:
            _consecutive_exhausted_gotos = 0
            _slow_list_pages += timed_out
            return
    try:
        open_list_url(page, list_url, attempt_timeout_ms)
    except Exception as exc:
        if is_transient_goto_error(exc):
            _consecutive_exhausted_gotos += 1
        raise
    _consecutive_exhausted_gotos = 0
    _slow_list_pages += timed_out


def is_navigation_during_read(exc: BaseException) -> bool:
    """読んでいる途中で、取得元が自分でページを移したか。"""
    return isinstance(exc, PlaywrightError) and "Execution context was destroyed" in str(exc)


def collect_list_page_documents(
    page,
    list_url: str,
    timeout_ms: int,
    *,
    known_urls: set[str] | None = None,
    stop_after_known_page: bool = False,
    known_ids: set[str] | None = None,
    deadline: float | None = None,
) -> list[DocumentRow]:
    # 読み込みが済んだあとで、取得元がもう一度ページを移すことがある（広島県）。
    # 読んでいる文書が消えて落ち、163 会期のうち 13 の一覧が抜けて、自治体ごと
    # 取りこぼし扱いになっていた。移り終わるのを待ち、開き直して読み直す。
    for attempt in range(LIST_READ_NAVIGATION_RETRIES + 1):
        ensure_discovery_time(deadline, list_url)
        goto_list_page(page, list_url, timeout_ms, deadline=deadline)
        try:
            page.wait_for_load_state("networkidle", timeout=3_000)
        except Exception:
            pass
        try:
            return collect_document_rows_from_open_list(
                page,
                timeout_ms,
                deadline,
                known_urls=known_urls,
                stop_after_known_page=stop_after_known_page,
                known_ids=known_ids,
            )
        except PlaywrightError as exc:
            if not is_navigation_during_read(exc) or attempt >= LIST_READ_NAVIGATION_RETRIES:
                raise
            try:
                page.wait_for_load_state("load", timeout=10_000)
            except Exception:
                pass
            # 何がページを移すのかはまだ分かっていない。一覧のページに自分で移る仕掛けは
            # 無く、移る前には必ず開くのが時間切れになっている。移った先を残しておく。
            print(f"[INFO] 一覧を読む途中でページが移りました（移った先: {page.url}）。開き直します: {list_url}", flush=True)
            time.sleep(LIST_GOTO_RETRY_WAITS_SECONDS[0])
    raise AssertionError("unreachable")


# ページ送りを途中で諦めた回数。「次へ」が押せなかった、次のページを開けなかった、
# 同じページが返ってきた、のいずれか。歩き切れなかったのに complete と
# 記録しないために、走査の外まで持ち上げる必要がある。呼ぶ側に数えさせると
# 必ずどこかで忘れるので、ここで数える。
ABANDONED_LIST_PAGES: list[str] = []
# 同じページが返ってきて止まった箇所。最終ページでも「次へ」を残す取得元が
# あるので、これが異常だという証拠はまだ無い。失敗には数えず、記録だけ残す。
REPEATED_LIST_PAGES: list[str] = []
# 取得元が申告した文書総数。「検索条件に 19,325 文書が該当しました」の数。
# 歩いた件数がこれに届かないのに complete と記録しないための照合用。
DECLARED_DOCUMENT_TOTALS: list[int] = []

_DECLARED_TOTAL_RE = re.compile(r"検索条件に\s*([0-9,，]+)\s*文書")
# ページ送りの「最後 >>」が指す Page 番号。何ページあるかを取得元自身に言わせる。
_PAGE_PARAM_RE = re.compile(r"[?&]Page=([0-9]+)")


def declared_total_from_page(page) -> int:
    """一覧が申告する文書総数。読めなければ 0。"""
    try:
        text = page.inner_text("body", timeout=2_000)
    except Exception:
        return 0
    matched = _DECLARED_TOTAL_RE.search(text or "")
    if matched is None:
        return 0
    try:
        return int(matched.group(1).replace(",", "").replace("，", ""))
    except ValueError:
        return 0


# 一覧のページ送りをどこまで歩けたか。実行をまたいで引き継ぐ。
# 仙台市の全期間一覧は 1,933 ページで、1 ページ 4 秒台。1 回の制限時間では
# 歩き切れないので、毎回先頭からやり直すと永久に後半へ届かない。
LIST_WALK_RESUME: dict[str, int] = {}
LIST_WALK_REACHED: dict[str, int] = {}
# 制限時間で一覧の途中で降りた箇所。集めた分は捨てないが、complete でもない。
LIST_WALK_TIMED_OUT: list[str] = []
# 途中のページから歩き始めた一覧。先頭を飛ばしているので、
# 今回の結果だけで meetings_index を上書きすると一覧が縮む。
LIST_WALK_RESUMED: list[str] = []
# 歩いた位置を途中でも書き残す置き場（自治体の作業ディレクトリ）。歩き終えてから
# 1 回だけ書くと、途中で止まった・止めた実行の分がまるごと消える（福岡県は
# 31 時間歩いて 1 ページも残らなかった）。
LIST_WALK_PROGRESS_DIR: Path | None = None
LIST_WALK_CHECKPOINT_PAGES = 25
# 位置と対で残す行。前回の実行が meetings_index へ書く前に止まった分
# （LIST_WALK_CACHED_ROWS）と、今回歩いて集めている分（LIST_WALK_ROWS）。
LIST_WALK_CACHED_ROWS: dict[str, list[DocumentRow]] = {}
LIST_WALK_ROWS: dict[str, list[DocumentRow]] = {}
# この実行の中でページ送りの途中に落ちた一覧の、読めた最後のページとそこまでの行。
# ほかを見終えてから読み直すときは、先頭からではなくここから続ける。
# LIST_WALK_RESUME（前回までの位置）とは混ぜない。混ぜると、前回の位置が今回より
# 先にあるとき、今回読めていない間のページを飛ばす。
LIST_WALK_RETRY_FROM: dict[str, tuple[int, list[DocumentRow]]] = {}
# 今回、終わりまで歩いた一覧と、次の回に歩き始めるページ。位置を残したままにすると、
# 次の回が最後のページから始まり、先頭に載る新しい会議録を二度と見ない（2026-12-25）。
LIST_WALK_COMPLETED: dict[str, int] = {}
# 歩き終えたことがある一覧の印。位置と同じ記録に、この頭を付けて入れる。値はページ数。
LIST_WALK_DONE_PREFIX = "done:"
# 印ができる前の記録は、前回の収録が complete なら歩き終えたとみなす（main で決める）。
LIST_WALK_PREVIOUS_COMPLETE = False
# 歩き終えたことがある長い一覧は、知っている会議ばかりのページが続き、しかもこの日数より
# 前まで来たら終える。委員会の記録は開催から何か月も遅れて載るので、最初の
# 「全部知っているページ」では止めない。
LIST_FULL_REWALK_PAGES = 60
LIST_SETTLED_AFTER_DAYS = 730


def document_identity(url: str) -> str:
    """文書の番号。番号を持たない URL なら、開くたびに変わる部分を落とした URL。"""
    return query_value(url, "Id") or query_value(url, "DocumentID") or url_identity(url)


def next_start_page(list_url: str, final_page: int) -> int:
    """歩き終えた一覧を、次の回にどのページから見るか。

    新しい順の一覧は先頭から。古い順の長い一覧（仙台市は 3,897 ページ）は終わりの手前から
    でよいが、遅れて載る記録があるので 1 割戻る。
    """
    if final_page > LIST_FULL_REWALK_PAGES and query_value(list_url, "ListOrder").lower() == "asc":
        return max(1, int(final_page * 0.9))
    return 1


def is_settled_page(page_rows: list[DocumentRow], known_ids: set[str]) -> bool:
    """もう変わらないとみてよいページか。知っている会議だけで、十分に前の日付。"""
    if not page_rows or not known_ids:
        return False
    border = (datetime.date.today() - datetime.timedelta(days=LIST_SETTLED_AFTER_DAYS)).isoformat()
    if max(row.held_on for row in page_rows) >= border:
        return False
    # 会議として控えているのは本文の行だけなので、名簿などの行では比べない。
    bodies = [row for row in page_rows if "本文" in normalize_space(row.title)] or [
        row for row in page_rows if NON_BODY_TITLE_RE.search(normalize_space(row.title)) is None
    ]
    return all(document_identity(row.url) in known_ids for row in bodies)


def save_list_walk_checkpoint() -> None:
    """ここまで歩いた位置を、そこまでに集めた行と一緒に書き残す。

    位置は前回より手前には戻さない。行を先に書くので、間で止まっても
    「位置だけ進んで行が無い」にはならない。
    """
    if LIST_WALK_PROGRESS_DIR is None:
        return
    walks = {key: [asdict(row) for row in rows] for key, rows in LIST_WALK_CACHED_ROWS.items()}
    walks.update({key: [asdict(row) for row in rows] for key, rows in LIST_WALK_ROWS.items()})
    progress = dict(LIST_WALK_RESUME)
    for key, reached in LIST_WALK_REACHED.items():
        progress[key] = max(progress.get(key, 0), reached)
    for key, start in LIST_WALK_COMPLETED.items():
        progress[LIST_WALK_DONE_PREFIX + key] = max(LIST_WALK_REACHED.get(key, 0), 2)
        progress[key] = start
    try:
        gijiroku_storage.save_list_walk_rows(LIST_WALK_PROGRESS_DIR, walks)
        gijiroku_storage.save_list_walk_progress(LIST_WALK_PROGRESS_DIR, progress)
    except Exception as exc:
        print(f"[WARN] 一覧の歩いた位置を書き残せませんでした: {exc}", flush=True)


def list_walk_key(url: str) -> str:
    """ページ番号を除いた一覧の識別子。"""
    parts = urlsplit(url)
    pairs = [(key, value) for key, value in cleaned_query_pairs(url) if key != "Page"]
    pairs.sort()
    return urlunsplit((parts.scheme, "", parts.path.rsplit("/", 1)[0], urlencode(pairs), ""))


def replace_page_number(url: str, number: int) -> str:
    """一覧 URL の Page= を差し替える。無ければ足す。"""
    parts = urlsplit(url)
    pairs = [(key, value) for key, value in cleaned_query_pairs(url) if key != "Page"]
    pairs.append(("Page", str(number)))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), ""))


def carries_list_conditions(url: str) -> bool:
    """この URL を開き直せば、同じ一覧が返るか。フォームで送った結果の URL には条件が載らない。"""
    return query_value(url, "Template") != ""


def last_page_number(page) -> int:
    """ページ送りが申告する最終ページ番号。読めなければ 0。

    「次へ」を1つずつ辿ると、リンクを1回見失っただけで静かに終端になる。
    最終ページ番号が分かれば、Page= を直に指定して歩き切れる。
    """
    largest = 0
    try:
        links = page.locator(".pagination a")
        total = links.count()
    except Exception:
        return 0
    for index in range(total):
        href = safe_href(links.nth(index))
        matched = _PAGE_PARAM_RE.search(href or "")
        if matched is None:
            continue
        try:
            largest = max(largest, int(matched.group(1)))
        except ValueError:
            continue
    # ページ送りをフォームのボタン（name="Page" value="766"）で組む取得元がある
    # （福岡県）。リンクだけを見ると 0 になり、続きから歩く仕組みが働かなかった。
    try:
        buttons = page.locator(".pagination button[name='Page']")
        values = buttons.evaluate_all("nodes => nodes.map(node => node.value)")
    except Exception:
        values = []
    for value in values or []:
        try:
            largest = max(largest, int(str(value).strip()))
        except ValueError:
            continue
    return largest


def list_walk_past_end(page_number: int, numbered_last: int, collected_count: int, declared_total: int) -> bool:
    """0 件で返ったページが、取得元の申告した一覧の終わりより先か。

    ページ送りの番号のリンク（「次へ」は除く）が指す最大のページより先、または
    申告された文書総数をもう集め終えていれば、終わりの先にいる。どちらも
    分からなければ先とは決めない。
    """
    if declared_total > 0 and collected_count >= declared_total:
        return True
    return numbered_last > 0 and page_number > numbered_last


def reload_empty_list_page(
    page, url: str, timeout_ms: int, deadline: float | None
) -> tuple[list[DocumentRow] | None, str]:
    """0 件で返った一覧のページを、間を置いて開き直す。

    行と、最後に開いたときの様子（HTTP の状態とページの題）を返す。制限時間に
    当たったら行は None。広島県は 2,204 文書（221 ページ）ある一覧の 3 ページ目が
    0 件で返り、すぐ開き直しても 0 件だったので、毎回エラー停止になっていた。
    手元から同じ URL を開くと 10 件出る。続けてすぐ開き直すと同じものが返るので、
    ページを開くときのやり直しと同じ間隔を置く。
    """
    reason = ""
    for wait in LIST_GOTO_RETRY_WAITS_SECONDS:
        time.sleep(wait)
        if deadline is not None and time.monotonic() > deadline:
            return None, reason
        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        except Exception as exc:
            reason = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            continue
        try:
            page.wait_for_load_state("networkidle", timeout=3_000)
        except Exception:
            pass
        rows = extract_document_rows_from_page(page)
        if rows:
            return rows, ""
        status = response_status(response)
        try:
            title = normalize_space(page.title())[:40]
        except Exception:
            title = ""
        reason = " ".join(part for part in (f"HTTP {status}" if status else "", title) if part)
    return [], reason or "理由不明"


def collect_document_rows_from_open_list(
    page,
    timeout_ms: int,
    deadline: float | None = None,
    *,
    known_urls: set[str] | None = None,
    stop_after_known_page: bool = False,
    known_ids: set[str] | None = None,
) -> list[DocumentRow]:
    """いま開いている一覧を、ページ送りの終わりまで読む。"""
    collected: list[DocumentRow] = []
    seen_urls: set[str] = set()
    seen_page_signatures: set[tuple[str, int]] = set()
    declared_total = declared_total_from_page(page)
    if declared_total:
        DECLARED_DOCUMENT_TOTALS.append(declared_total)
    # 「最後 >>」が何ページあるか言ってくれる取得元では、それを終端の根拠にする。
    # 「次へ」を1つずつ辿る方式は、リンクを1回見失うだけで静かに終端になる。
    final_page = last_page_number(page)
    # ページ送りの番号のリンクが指す最大の Page。「次へ」の行き先は数えない。
    numbered_last = 0
    page_number = 1

    # 前回どこまで歩けたかが残っていれば、その手前から続ける。この実行の中で
    # 途中まで読んだ一覧の読み直しなら、読めた最後のページから続ける。
    walk_key = list_walk_key(page.url)
    LIST_WALK_ROWS[walk_key] = collected
    first_page_url = page.url
    abandoned_before = len(ABANDONED_LIST_PAGES)
    timed_out_before = len(LIST_WALK_TIMED_OUT)
    done_key = LIST_WALK_DONE_PREFIX + walk_key
    if LIST_WALK_PREVIOUS_COMPLETE and done_key not in LIST_WALK_RESUME and LIST_WALK_RESUME.get(walk_key, 0) > 1:
        # 印ができる前の記録。最後のページが残っているだけなので、歩き直しの始まりに替える。
        LIST_WALK_RESUME[done_key] = LIST_WALK_RESUME[walk_key]
        LIST_WALK_RESUME[walk_key] = next_start_page(first_page_url, LIST_WALK_RESUME[walk_key])
    walked_before = done_key in LIST_WALK_RESUME
    resume_page, cached_rows = LIST_WALK_RETRY_FROM.pop(walk_key, None) or (
        LIST_WALK_RESUME.get(walk_key, 0),
        LIST_WALK_CACHED_ROWS.get(walk_key, []),
    )
    # 条件の載っていない URL に Page= だけ足すとトップページが返り、先頭のページへも戻れない
    # （国分寺市・鹿児島県。一度歩き切ったあと、毎回ここで一覧を見失っていた）。
    if final_page > 1 and resume_page > 1 and carries_list_conditions(first_page_url):
        resume_page = min(resume_page, final_page)
        first_rows = extract_document_rows_from_page(page)
        try:
            page.goto(
                canonicalize_template_url(replace_page_number(page.url, resume_page)),
                wait_until="domcontentloaded",
                timeout=timeout_ms,
            )
            try:
                page.wait_for_load_state("networkidle", timeout=3_000)
            except Exception:
                pass
            resumed_rows = extract_document_rows_from_page(page)
            if resumed_rows and first_rows and url_identity(resumed_rows[0].url) == url_identity(first_rows[0].url):
                # QueryType=New と Page= を一緒に渡すと Page= を無視して 1 ページ目を
                # 返す取得元がある（広島県）。開いたのは 1 ページ目なので、そこから歩く。
                # 途中のページ番号として数えると、終わりの判定がずれる。
                print("[INFO] 取得元が Page= を受け付けないので、一覧の先頭から歩きます", flush=True)
            elif resumed_rows:
                page_number = resume_page
                LIST_WALK_RESUMED.append(walk_key)
                # 前回が meetings_index へ書く前に止まっていれば、飛ばす手前の行はここにしかない。
                for row in cached_rows:
                    if row.url not in seen_urls:
                        seen_urls.add(row.url)
                        collected.append(row)
                print(f"[INFO] 一覧の {resume_page}/{final_page} ページ目から続けます", flush=True)
            else:
                page.goto(first_page_url, wait_until="domcontentloaded", timeout=timeout_ms)
        except Exception:
            try:
                page.goto(first_page_url, wait_until="domcontentloaded", timeout=timeout_ms)
            except Exception:
                pass
            page_number = 1

    # 「次へ」のボタンを押すとトップページへ落ちる取得元で、URL から次のページを開く。
    walk_by_url = False
    while True:
        LIST_WALK_REACHED[walk_key] = max(LIST_WALK_REACHED.get(walk_key, 0), page_number)
        # 制限時間で降りるときも、ここまで集めた行は返す。全部捨てて例外を
        # 投げると、1,933 ページある一覧はいつまでも 1 行も残らない。
        # 途中で降りたことは LIST_WALK_TIMED_OUT に残すので complete にはならない。
        if deadline is not None and time.monotonic() > deadline:
            LIST_WALK_TIMED_OUT.append(f"{page_number}/{final_page}: {page.url}")
            break
        page_rows = extract_document_rows_from_page(page)
        if not page_rows and page_number > 1:
            if list_walk_past_end(page_number, numbered_last, len(collected), declared_total):
                # 最終ページにも「次へ」を残し、その先を 0 件で返す取得元がある。
                # 申告された最終ページ・文書総数より先の 0 件は終端で、取りこぼしではない。
                break
            # 描画前に読んだだけのことも、取得元が一時的に中身の無いページを
            # 返したこともある。0 件をそのまま終端にすると、歩き残したまま
            # complete になる。間を置いて開き直して確かめる。
            retry_url = page.url
            rebuilt = not carries_list_conditions(retry_url) and carries_list_conditions(first_page_url)
            if rebuilt:
                # ボタンで送った後の URL は一覧の条件を持たない。そのまま開き直しても
                # トップページしか返らない（鳥取県で 279 の一覧のうち 126）。
                retry_url = canonicalize_template_url(replace_page_number(first_page_url, page_number))
            page_rows, reason = reload_empty_list_page(page, retry_url, timeout_ms, deadline)
            if rebuilt and page_rows:
                if (page_rows[0].url, len(page_rows)) in seen_page_signatures:
                    ABANDONED_LIST_PAGES.append(f"Page= を付けても前のページが返った: {retry_url}")
                    break
                walk_by_url = True
            if page_rows is None:
                LIST_WALK_TIMED_OUT.append(f"{page_number}/{final_page}: {retry_url}")
                break
            if not page_rows:
                ABANDONED_LIST_PAGES.append(f"一覧が0件で返った({reason}): {retry_url}")
                break
        signature = (page_rows[0].url if page_rows else page.url, len(page_rows))
        if signature in seen_page_signatures:
            REPEATED_LIST_PAGES.append(page.url)
            break
        seen_page_signatures.add(signature)
        if page_number == 1 or page_number % 5 == 0:
            # 見張りは無出力が続くと故障とみなして打ち切る。福岡県の 1,933 ページの
            # 一覧は黙って歩いている間に 60 分で殺され、12 時間分が無駄になっていた。
            print(f"[INFO] 一覧 {page_number}/{final_page} ページ目（{len(collected)} 行）", flush=True)
        if page_number % LIST_WALK_CHECKPOINT_PAGES == 0:
            save_list_walk_checkpoint()

        # known_urls はセッション番号を落とした形で持っている。比べる側も
        # 揃えないと、毎回すべてが「初見」になり quick update が働かない。
        page_is_known = (
            bool(page_rows)
            and bool(known_urls)
            and all(url_identity(row.url) in known_urls for row in page_rows)
        )

        for row in page_rows:
            if row.url in seen_urls:
                continue
            seen_urls.add(row.url)
            collected.append(row)

        if stop_after_known_page and page_is_known:
            break
        if walked_before and final_page > LIST_FULL_REWALK_PAGES and is_settled_page(page_rows, known_ids or set()):
            # 残りは前に歩いた。今回の結果だけで一覧を上書きしない印を付けて終える。
            print(f"[INFO] 前に歩いた所まで来ました（{page_number}/{final_page} ページ目）", flush=True)
            LIST_WALK_RESUMED.append(walk_key)
            break

        # ページ送りを nav で囲む取得元と ul のまま置く取得元がある
        # （宮崎市など）。クラス名は共通なのでタグ名は指定しない。
        next_button = page.locator(".pagination button[aria-label='次のページ']").first
        if not walk_by_url and next_button.count() > 0 and not is_disabled(next_button):
            try:
                next_button.click(timeout=timeout_ms)
                page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
                try:
                    page.wait_for_load_state("networkidle", timeout=3_000)
                except Exception:
                    pass
                page_number += 1
                continue
            except Exception:
                # ボタンのページ送りはフォームの POST だが、GET の Page= でも開ける
                # （福岡県で確認）。1 回押せなかっただけで残りのページを捨てない。
                if page_number >= final_page:
                    ABANDONED_LIST_PAGES.append(f"「次へ」を押せなかった: {page.url}")
                    break
                fallback_url = canonicalize_template_url(replace_page_number(first_page_url, page_number + 1))
                outcome = open_next_list_page(page, fallback_url, timeout_ms, deadline, page_number, final_page)
                if outcome != "opened":
                    if outcome == "abandoned":
                        ABANDONED_LIST_PAGES.append(f"「次へ」を押せなかった: {page.url}")
                    break
                page_number += 1
                continue

        final_page = max(final_page, last_page_number(page))

        next_url = ""
        links = page.locator(".pagination a")
        for index in range(links.count()):
            link = links.nth(index)
            text = safe_inner_text(link)
            href = safe_href(link)
            if href and "次" in text:
                next_url = canonicalize_template_url(urljoin(page.url, href))
                break
            # 「次へ」より前に並ぶ番号のリンク。最終ページにも「次へ」を残す取得元が
            # あるので、一覧の終わりの判定には「次へ」の行き先を入れない。
            numbered = _PAGE_PARAM_RE.search(href or "")
            if numbered:
                numbered_last = max(numbered_last, int(numbered.group(1)))
        if next_url == "" and page_number < final_page:
            # 「次へ」を見失っても、最終ページ番号がまだ先なら歩き終えていない。
            # Page= を直に組んで続ける。ボタンで送った後の page.url は一覧の
            # 条件を持たない（index.php/821106）ので、歩き始めの URL から組む。
            next_url = canonicalize_template_url(
                replace_page_number(first_page_url, page_number + 1)
            )
        if next_url == "":
            if page_number < final_page:
                ABANDONED_LIST_PAGES.append(
                    f"ページ送りを見失った({page_number}/{final_page}): {page.url}"
                )
            break
        outcome = open_next_list_page(page, next_url, timeout_ms, deadline, page_number, final_page)
        if outcome != "opened":
            if outcome == "abandoned":
                ABANDONED_LIST_PAGES.append(f"次のページを開けなかった: {next_url}")
            break
        page_number += 1

    if len(ABANDONED_LIST_PAGES) > abandoned_before:
        LIST_WALK_RETRY_FROM[walk_key] = (page_number, list(collected))
    elif len(LIST_WALK_TIMED_OUT) == timed_out_before:
        LIST_WALK_COMPLETED[walk_key] = next_start_page(first_page_url, max(page_number, final_page))
    return collected


def open_next_list_page(
    page, next_url: str, timeout_ms: int, deadline: float | None, page_number: int, final_page: int
) -> str:
    """一覧の次のページを開く。opened・timed_out・abandoned のどれかを返す。

    以前は 1 回の時間切れで残りのページを捨てていた（春日市は申告 4,254 件の
    うち 2,125 件、福岡市は 501 ページ目で止まった）。入口を開くときと同じく
    待ち時間を延ばしてやり直し、制限時間に当たったら集めた分を残して降りる。
    """
    try:
        goto_list_page(page, next_url, timeout_ms, deadline=deadline)
    except DiscoveryTimeoutError:
        LIST_WALK_TIMED_OUT.append(f"{page_number}/{final_page}: {next_url}")
        return "timed_out"
    except Exception:
        return "abandoned"
    try:
        page.wait_for_load_state("networkidle", timeout=3_000)
    except Exception:
        pass
    return "opened"


def meeting_item_from_dict(payload: dict) -> MeetingItem | None:
    try:
        title = normalize_space(str(payload.get("title", "") or ""))
        url = str(payload.get("url", "") or "").strip()
        year_label = normalize_space(str(payload.get("year_label", "") or ""))
        if not title or not url:
            return None
        doc_urls = payload.get("doc_urls")
        if not isinstance(doc_urls, list):
            doc_urls = [url]
        return MeetingItem(
            title=title,
            url=url,
            year_label=year_label or "不明",
            meeting_group=payload.get("meeting_group"),
            list_url=payload.get("list_url"),
            held_on=payload.get("held_on"),
            doc_urls=[str(value) for value in doc_urls if str(value or "").strip()],
            doc_kind=payload.get("doc_kind"),
        )
    except Exception:
        return None


def load_previous_meeting_items(index_json: Path) -> list[MeetingItem]:
    loaded = gijiroku_storage.load_json(index_json, [])
    if not isinstance(loaded, list):
        return []
    items: list[MeetingItem] = []
    for entry in loaded:
        if not isinstance(entry, dict):
            continue
        item = meeting_item_from_dict(entry)
        if item is not None:
            items.append(item)
    return items


# `/index.php/9217913?…` の数字は、開くたびに変わる。取得には要るが、
# 同一性の一部ではない。含めたまま比べると、同じ会議が実行のたびに
# 別物として増える。香美町では同じ DocumentID の会議が 2 件ずつ入り、
# 保存名も `…－本文-862eff4d` と `…－本文-bf400e30` に分かれていた。
_SESSION_PATH_RE = re.compile(r"/index\.php/\d+")


def url_identity(url: str) -> str:
    """URL から、開くたびに変わる部分を落とした同一性を返す。"""
    return _SESSION_PATH_RE.sub("/index.php", str(url or ""))


def meeting_merge_key(item: MeetingItem) -> tuple[str, str, str, str, str]:
    """前回の一覧と今回の一覧で、同じ会議かを見る鍵。URL は入れない。

    会議録を足すたびに文書番号を付け替える取得元がある（document_stamp の説明）。
    番号込みで比べていたときは、付け替え前の行が別の会議として残り、`…－本文-862eff4d`
    という名前で毎回取り直した。その番号はもう別の会議を指すので、題名と違う会議の
    本文が 43 自治体に 28,023 件たまった（2026-12-24）。
    一覧の読み取りも（年, 会議, 題名）で 1 件にしているので、これで足りる。
    """
    return (
        str(item.year_label or ""),
        str(item.meeting_group or ""),
        str(item.title or ""),
        str(item.held_on or ""),
        str(item.doc_kind or ""),
    )


def merge_meeting_items(new_items: list[MeetingItem], previous_items: list[MeetingItem]) -> list[MeetingItem]:
    merged: list[MeetingItem] = []
    seen: set[tuple[str, str, str, str, str]] = set()
    # 今回の一覧を先に見る。番号は今回のものが正しい。
    for item in [*new_items, *previous_items]:
        key = meeting_merge_key(item)
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)
    return merged


def repeated_item_count(items: list[MeetingItem]) -> int:
    """付け替え前の番号のまま二重に残っている会議の数。

    直す前の一覧は、この分だけ水増しされている（三鷹市は 4,219 件のうち約 1,500 件）。
    消えたのは会議ではないので、一覧が縮んだときの見張りにはこの件数を伝える。
    """
    return len(items) - len(merge_meeting_items([], items))


def previous_doc_urls_by_list_url(previous_items: list[MeetingItem]) -> dict[str, set[str]]:
    urls_by_list_url: dict[str, set[str]] = {}
    for item in previous_items:
        list_url = url_identity(item.list_url).strip()
        if not list_url:
            continue
        urls = urls_by_list_url.setdefault(list_url, set())
        for doc_url in item.doc_urls or []:
            if doc_url:
                urls.add(url_identity(doc_url))
    return urls_by_list_url


def should_quick_update_from_state(state: dict) -> bool:
    # 本番の巡回では効かない（batch.py の remove_stale_scrape_state が実行の頭で
    # scrape_state.json を消すので plan_summary が無い）。取り切った自治体は 30 日に
    # 1 回しか回らないので、その回は一覧を全部歩いて確かめる方がよく、意図して
    # このままにしている（2026-10-09）。手で続けて走らせるときだけ効く。
    summary = state.get("plan_summary")
    if not isinstance(summary, dict):
        return False
    try:
        missing_total = int(summary.get("missing_total") or 0)
    except Exception:
        return False
    return (
        missing_total == 0
        and bool(summary.get("source_order_trustworthy"))
        and str(summary.get("source_date_order") or "") == "descending"
        and str(summary.get("date_precision") or "") in {"day", "mixed"}
    )


def build_day_groups(list_page: ListPage, list_url: str, rows: list[DocumentRow]) -> list[DayDocumentGroup]:
    """1 つの一覧ページの文書を、開催日ごとの会議にまとめる。

    全期間の一覧から作ったページは年ラベルを持たないので、開催日から組み直す。
    「全期間」のままにすると、呼び出し側が (年ラベル, 会議種別, 表題) で重複を
    除くときに、同じ委員会の同じ月日が年をまたいで 1 件に潰れてしまう。
    """
    grouped: dict[str, list[DocumentRow]] = {}
    ordered_dates: list[str] = []
    for row in rows:
        if row.held_on not in grouped:
            grouped[row.held_on] = []
            ordered_dates.append(row.held_on)
        grouped[row.held_on].append(row)

    groups: list[DayDocumentGroup] = []
    for held_on in ordered_dates:
        doc_rows = grouped[held_on]
        body_rows = [row for row in doc_rows if "本文" in normalize_space(row.title)]
        chosen_rows = body_rows or doc_rows
        suffix = document_suffix(chosen_rows[0].title if chosen_rows else doc_rows[0].title)
        title = f"{infer_day_title_from_held_on(held_on)}－{suffix}"
        year_label = (
            era_year_label(held_on)
            if list_page.year_label == WIDENED_PERIOD_LABEL
            else list_page.year_label
        )
        groups.append(
            DayDocumentGroup(
                title=title,
                year_label=year_label,
                meeting_group=list_page.meeting_group,
                list_url=list_url,
                doc_urls=[row.url for row in chosen_rows],
                held_on=held_on,
            )
        )
    return groups


def title_from_heading_or_filename(page_html: str, fallback: str) -> str:
    match = re.search(r"<h1[^>]*>(.*?)</h1>", page_html, flags=re.I | re.S)
    if match:
        text = html_to_text(match.group(1))
        if text:
            return text
    return fallback


# 本文ではない文書。会議にまとめたとき、これだけの組は会議録ではない。題は足りなかった
# 48 自治体の全期間の一覧から集めた（「協議事項・名簿」「議決等結果一覧」「〔請願文書表〕」など）。
NON_BODY_TITLE_RE = re.compile(
    r"(?:名簿|日程表?|次第|目次|索引|資料|附録|付録|告示等?|結果|結果一覧|一覧表?|事項|事項書|一般質問表|表紙"
    r"|出席者|議題|付議事件|審査順序|意見書案|決議案|議案|正誤表|会期表|付託表|文書表|取り下げ願|報告書等?|署名)"
    r"\s*[〕］\]）)]*\s*$"
)
# 「検索条件に 2,204 文書」「文書 5,664 件」「1,503 件中 1 - 10 件目」。書き方は取得元ごとに違う。
_FOUND_DOCUMENTS_RE = re.compile(r"([0-9][0-9,]*)\s*(?:文書|件(?!目))")


def whole_period_list_url(base_url: str) -> str:
    """会議種別を絞らない、全期間の一覧。"""
    query = urlencode(
        [
            ("Template", "list"),
            ("QueryType", "New"),
            ("TermStart", WIDENED_PERIOD_START),
            ("TermEnd", datetime.date(datetime.date.today().year, 12, 31).isoformat()),
        ]
    )
    return canonicalize_template_url(urljoin(dbsr_index_root(base_url), f"100000?{query}"))


def covers_whole_period(list_url: str) -> bool:
    """会議種別も期間も絞らない一覧か。"""
    pairs = {key.lower(): value for key, value in cleaned_query_pairs(list_url)}
    if pairs.get("template", "").lower() != "list":
        return False
    if any(value and key not in {"template", "querytype", "listorder", "termstart", "termend", "page"} for key, value in pairs.items()):
        return False
    start, end = pairs.get("termstart", ""), pairs.get("termend", "")
    return (not start or start <= "1990-12-31") and (not end or end[:4] >= str(datetime.date.today().year))


def whole_period_document_count(page, first_rows: list[DocumentRow]) -> int:
    """いま開いている全期間の一覧に、少なくとも何文書あるか。分からなければ 0。"""
    try:
        text = page.inner_text("body", timeout=2_000) or ""
    except Exception:
        text = ""
    counts = [int(value.replace(",", "")) for value in _FOUND_DOCUMENTS_RE.findall(text)]
    if counts and max(counts) >= len(first_rows):
        return max(counts)
    # 件数を出さない取得元は、「最後」のリンクの番号から数える（最後のページに 1 件以上はある）。
    # 「最後」が無いと、見えている番号はこの先の数ページ分だけなので、何件あるか分からない。
    try:
        links = page.locator(".pagination a, .pagination button")
        for index in range(links.count()):
            link = links.nth(index)
            if "最後" not in safe_inner_text(link):
                continue
            number = _PAGE_PARAM_RE.search(safe_href(link) or "")
            value = number.group(1) if number else (link.get_attribute("value") or "")
            if value.isdigit():
                return (int(value) - 1) * len(first_rows) + 1
        return 0 if links.count() else len(first_rows)
    except Exception:
        return 0


def is_committee_group(meeting_group: str | None) -> bool:
    return re.search(r"委員会|協議会|分科会|審査会|連合会|代表者会議|世話人会|懇談会", str(meeting_group or "")) is not None


def meetings_missing_from_lists(
    page,
    base_url: str,
    timeout_ms: int,
    discovery_timeout_seconds: int,
    walked_ids: set[str],
    walked_items: list[MeetingItem],
    previous_items: list[MeetingItem],
    coverage_report: dict | None = None,
) -> list[MeetingItem]:
    """年度別などの一覧に載らない会議を、全期間の一覧から拾う。

    年度別一覧が本会議だけ・最近の年だけの取得元があり、そこを歩き終えると「全部集めた」に
    なっていた。京都府は 20,891 文書のうち本会議の 968 件、長崎市は 5,664 文書のうち 838 件
    しか取れていなかった（2026-12-25、172 自治体のうち約 40）。取得元が申告する総数と比べ、
    足りているなら歩かない。
    """
    list_url = whole_period_list_url(base_url)
    try:
        goto_list_page(page, list_url, timeout_ms)
        try:
            page.wait_for_load_state("networkidle", timeout=3_000)
        except Exception:
            pass
        first_rows = extract_document_rows_from_page(page)
    except Exception as exc:
        print(f"[WARN] 全期間の一覧を開けませんでした: {exc}", flush=True)
        return []
    if not first_rows:
        print("[INFO] 全期間の一覧が無い取得元です", flush=True)
        return []
    found = whole_period_document_count(page, first_rows)
    if coverage_report is not None:
        coverage_report["whole_period_documents"] = found
    # 続きから歩いた一覧があると、今回見た行だけでは足りているか決められない。前に控えた会議も数える。
    known_ids = set(walked_ids)
    if LIST_WALK_RESUMED:
        known_ids.update(document_identity(url) for item in previous_items for url in item.doc_urls or [])
    elif found and len(walked_ids) >= found:
        print(f"[INFO] 全期間の一覧と突き合わせました: {found} 文書、足りています", flush=True)
        return []
    print(f"[INFO] 全期間の一覧は {found or '何件か分からない'} 文書、見つけた一覧は {len(walked_ids)} 文書です。残りを探します", flush=True)
    previous_ids = {document_identity(url) for item in previous_items for url in item.doc_urls or []}
    try:
        rows = collect_document_rows_from_open_list(
            page, timeout_ms, discovery_deadline(discovery_timeout_seconds), known_ids=known_ids | previous_ids
        )
    except Exception as exc:
        ABANDONED_LIST_PAGES.append(f"全期間の一覧を読めなかった({str(exc)[:80]}): {list_url}")
        return []

    if coverage_report is not None:
        coverage_report["whole_period_documents"] = max(found, len(rows))
    titles = {document_identity(row.url): normalize_space(row.title) for row in rows}
    covered_days: set[tuple[str, bool]] = set()
    if walked_ids and not walked_ids & set(titles):
        # 年度別の側に文書番号が無い取得元（富山県は「その日の本会議」という形のリンク）。
        # 番号では比べられないので、開催日と、本会議か委員会かで比べる。
        covered_days = {(str(item.held_on or ""), is_committee_group(item.meeting_group)) for item in walked_items}
    meetings: dict[tuple[str, str, str], MeetingItem] = {}
    for group in build_full_period_day_groups(list_url, rows):
        if (str(group.held_on or ""), is_committee_group(group.meeting_group)) in covered_days:
            continue
        doc_urls = [url for url in group.doc_urls if document_identity(url) not in known_ids]
        doc_urls = [url for url in doc_urls if NON_BODY_TITLE_RE.search(titles.get(document_identity(url), "")) is None]
        if not doc_urls:
            continue
        key = (group.year_label, group.meeting_group, group.title)
        if key in meetings:
            # 同じ日の同じ委員会（第１号・第２号など）。1 つの会議にまとめる。
            meetings[key].doc_urls = [*(meetings[key].doc_urls or []), *doc_urls]
            continue
        meetings[key] = MeetingItem(
            title=group.title,
            url=doc_urls[0],
            year_label=group.year_label,
            meeting_group=group.meeting_group,
            list_url=group.list_url,
            held_on=group.held_on,
            doc_urls=doc_urls,
            doc_kind="minutes",
        )
    if coverage_report is not None:
        coverage_report["whole_period_added"] = len(meetings)
    print(f"[INFO] ほかの一覧に載っていない会議 {len(meetings)} 件を足します", flush=True)
    return list(meetings.values())


def discover_meeting_items(
    page,
    target: dict,
    timeout_ms: int,
    max_meetings: int = 0,
    *,
    previous_items: list[MeetingItem] | None = None,
    quick_update: bool = False,
    discovery_timeout_seconds: int = DEFAULT_DISCOVERY_TIMEOUT_SECONDS,
    coverage_report: dict | None = None,
) -> list[MeetingItem]:
    deadline = discovery_deadline(discovery_timeout_seconds)
    base_url = str(target["base_url"])
    offered_types: list[str] = []
    list_pages, discovery_source = discover_list_pages(
        page, target, timeout_ms, deadline, offered_types
    )
    print(f"[INFO] 会議一覧ページ {len(list_pages)} 件", flush=True)
    if coverage_report is not None:
        coverage_report.clear()
        coverage_report.update(
            {
                "list_page_count": len(list_pages),
                "failed_list_page_count": 0,
                "limit_reached": False,
                "discovery_source": discovery_source,
                "offered_meeting_types": list(offered_types),
            }
        )

    meetings: list[MeetingItem] = []
    seen_titles: set[tuple[str, str, str]] = set()
    walked_ids: set[str] = set()
    previous_ids = {document_identity(url) for item in previous_items or [] for url in item.doc_urls or []}
    known_urls_by_list_url = previous_doc_urls_by_list_url(previous_items or []) if quick_update else {}

    # 開けなかった一覧は、ほかを見終えてから間を置いてもう一度だけ開く。取得元が
    # 混んでいる間は、その場で何度開き直しても同じように落ちる（広島県で 227 のうち 5）。
    # 回しながら後ろへ足すので、足した分もこの for で回る。
    #
    # ページ送りの途中で落ちた一覧も同じように読み直す（広島県は 2 ページの委員会の
    # 一覧で 2 ページ目が 429 で開けず、これ 1 件だけで取りこぼし扱いになった）。
    # 1 回目に読めた行はその場では会議にまとめない。同じ日の文書がページをまたぐと、
    # 欠けたまままとめた会議が先に入り、読み直した側が同じ題で捨てられる。
    global _consecutive_exhausted_gotos
    worklist = [(list_index, list_page, False) for list_index, list_page in enumerate(list_pages, start=1)]
    partial_reads: dict[int, tuple[list[DocumentRow], list[str]]] = {}
    waited_for_retry = False
    for list_index, list_page, is_retry in worklist:
        if is_retry and not waited_for_retry:
            waited_for_retry = True
            print(
                f"[INFO] 開けなかった・読み切れなかった会議一覧 {len(worklist) - len(list_pages)} 件を、"
                f"{LIST_DEFERRED_RETRY_WAIT_SECONDS:.0f} 秒置いてもう一度開きます",
                flush=True,
            )
            time.sleep(LIST_DEFERRED_RETRY_WAIT_SECONDS)
            _consecutive_exhausted_gotos = 0
        if not is_retry:
            ensure_discovery_time(deadline, f"{list_index}/{len(list_pages)} {list_page.title}")
        print(
            f"[INFO] 会議一覧を{'もう一度' if is_retry else ''}確認中 {list_index}/{len(list_pages)} "
            f"{list_page.year_label} {list_page.meeting_group}",
            flush=True,
        )
        abandoned_before = len(ABANDONED_LIST_PAGES)
        try:
            list_url = list_url_with_origin(list_page.url, base_url)
            if list_page.documents is not None:
                # 開き直せない一覧は探索時に読み切ってある。
                rows = list_page.documents
            else:
                rows = collect_list_page_documents(
                    page,
                    list_url,
                    timeout_ms,
                    known_urls=known_urls_by_list_url.get(list_url),
                    stop_after_known_page=quick_update,
                    known_ids=previous_ids,
                    deadline=deadline,
                )
        except Exception as exc:
            if not is_retry:
                if isinstance(exc, DiscoveryTimeoutError):
                    raise
                print(f"[INFO] 会議一覧を開けませんでした。あとでもう一度開きます: {list_page.title} ({exc})", flush=True)
                worklist.append((list_index, list_page, True))
                continue
            # もう一度開いても開けなかった一覧（開く前に制限時間が来たものも）。
            # 見つけ終えた会議は捨てずに、この一覧だけ失敗に数える。
            print(f"[WARN] 会議一覧の確認に失敗: {list_page.title} ({exc})", flush=True)
            if list_index not in partial_reads:
                if coverage_report is not None:
                    coverage_report["failed_list_page_count"] = int(
                        coverage_report.get("failed_list_page_count") or 0
                    ) + 1
                continue
            # 1 回目に途中まで読めていれば、その分を使う。落ちたページは 1 回目の記録で数える。
            rows, abandoned = partial_reads.pop(list_index)
            ABANDONED_LIST_PAGES.extend(abandoned)
        else:
            if not is_retry and len(ABANDONED_LIST_PAGES) > abandoned_before:
                abandoned = ABANDONED_LIST_PAGES[abandoned_before:]
                del ABANDONED_LIST_PAGES[abandoned_before:]
                partial_reads[list_index] = (rows, abandoned)
                print(f"[INFO] 会議一覧を読み切れませんでした。あとで続きを読みます: {list_page.title} ({abandoned[0]})", flush=True)
                worklist.append((list_index, list_page, True))
                continue
            if list_index in partial_reads:
                first_rows, _abandoned = partial_reads.pop(list_index)
                seen_row_urls = {row.url for row in first_rows}
                rows = first_rows + [row for row in rows if row.url not in seen_row_urls]

        walked_ids.update(document_identity(row.url) for row in rows)
        if discovery_source == DISCOVERY_SOURCE_FULL_PERIOD:
            # 全期間の一覧は会議種別も年度も混ざるので、表題から会議名を、
            # 開催日から年ラベルを組み直す。
            day_groups = build_full_period_day_groups(list_url, rows)
        else:
            day_groups = build_day_groups(list_page, list_url, rows)

        for group in day_groups:
            key = (group.year_label, group.meeting_group, group.title)
            if key in seen_titles:
                continue
            seen_titles.add(key)
            meetings.append(
                MeetingItem(
                    title=group.title,
                    url=group.doc_urls[0] if group.doc_urls else group.list_url,
                    year_label=group.year_label,
                    meeting_group=group.meeting_group,
                    list_url=group.list_url,
                    held_on=group.held_on,
                    doc_urls=group.doc_urls,
                    doc_kind="minutes",
                )
            )
            if max_meetings > 0 and len(meetings) >= max_meetings:
                if coverage_report is not None:
                    coverage_report["limit_reached"] = True
                return meetings

        for auxiliary_doc in list_page.auxiliary_docs:
            aux_title = normalize_space(auxiliary_doc.get("title", "")) or "補助資料"
            aux_url = str(auxiliary_doc.get("url", "")).strip()
            if not aux_url:
                continue
            title = f"{list_page.meeting_group}－{aux_title}"
            key = (list_page.year_label, list_page.meeting_group, title)
            if key in seen_titles:
                continue
            seen_titles.add(key)
            meetings.append(
                MeetingItem(
                    title=title,
                    url=aux_url,
                    year_label=list_page.year_label,
                    meeting_group=list_page.meeting_group,
                    list_url=list_url,
                    held_on=None,
                    doc_urls=[aux_url],
                    doc_kind="toc" if aux_title == "目次" else "aux",
                )
            )
            if max_meetings > 0 and len(meetings) >= max_meetings:
                if coverage_report is not None:
                    coverage_report["limit_reached"] = True
                return meetings

    walked_all = not (
        ABANDONED_LIST_PAGES
        or LIST_WALK_TIMED_OUT
        or (coverage_report is not None and coverage_report.get("failed_list_page_count"))
    )
    if walked_all and not quick_update and not any(covers_whole_period(list_page.url) for list_page in list_pages):
        for item in meetings_missing_from_lists(
            page, base_url, timeout_ms, discovery_timeout_seconds, walked_ids, list(meetings), previous_items or [], coverage_report
        ):
            key = (item.year_label, str(item.meeting_group or ""), item.title)
            if key in seen_titles:
                # 同じ日の同じ名前の会議がもうある。上書きも取りこぼしもしないよう、別の名前で残す。
                item.meeting_group = f"{item.meeting_group}（追加）"
            seen_titles.add(key)
            meetings.append(item)

    if previous_items and (
        quick_update or LIST_WALK_RESUMED or LIST_WALK_TIMED_OUT or ABANDONED_LIST_PAGES
    ):
        # 一覧を歩き切れなかった回は、その一部しか見ていない。そのまま
        # 上書きすると、前回まで見つけていた会議が消える。仙台市では
        # 1,169 件の一覧が 117 件へ縮んだ。**歩き切った回だけが上書きしてよい。**
        return merge_meeting_items(meetings, previous_items)
    return meetings


def extract_document_body(page_html: str) -> str:
    # 発言の段落のクラスは voice__text か page-text__text（新城市）。拾わないと <main> 全体になり、
    # 発言者の一覧と画面のボタンの文字が本文に混ざる。
    voice_paragraphs = re.findall(r'<p[^>]*class="[^"]*(?:voice|page-text)__text[^"]*"[^>]*>(.*?)</p>', page_html, flags=re.I | re.S)
    # 発言の番号（「42: 」）は本文ではない。印刷のときだけ出る形（鳥取県）と、いつも出る形（新城市）がある。
    voice_paragraphs = [re.sub(r'<span[^>]*(?:d-print-block|page-text__number)[^>]*>.*?</span>', "", fragment, flags=re.I | re.S) for fragment in voice_paragraphs]
    voice_sections = [html_to_text(fragment) for fragment in voice_paragraphs]
    voice_sections = [section for section in voice_sections if section]
    if voice_sections:
        return "\n\n".join(voice_sections).strip()

    preferred_patterns = [
        r"<pre[^>]*>(.*?)</pre>",
        r'<main[^>]*>(.*?)</main>',
        r'<div[^>]*class="[^"]*content[^"]*"[^>]*>(.*?)</div>',
    ]
    for pattern in preferred_patterns:
        match = re.search(pattern, page_html, flags=re.I | re.S)
        if not match:
            continue
        text = html_to_text(match.group(1))
        if text:
            return text

    return html_to_text(page_html)


def extract_document_heading(page_html: str) -> str:
    # h1 が「会議録文書閲覧ページ」という案内で、題は別の行にある（鳥取県）。
    titled = re.search(r'<p[^>]*class="[^"]*view__title[^"]*"[^>]*>(.*?)</p>', page_html, flags=re.I | re.S)
    if titled and html_to_text(titled.group(1)):
        return normalize_space(html_to_text(titled.group(1)))
    title = title_from_heading_or_filename(page_html, "")
    if title:
        return title
    text = html_to_text(page_html)
    lines = [normalize_space(line) for line in text.splitlines() if normalize_space(line)]
    return lines[0] if lines else ""


def document_date_label(page_html: str, meeting_item: MeetingItem) -> str | None:
    explicit = japanese_date_label(meeting_item.held_on)
    if explicit:
        return explicit

    heading = extract_document_heading(page_html)
    match = re.search(r"(\d{4})-(\d{2})-(\d{2})", heading)
    if match:
        return f"{match.group(1)}年{int(match.group(2))}月{int(match.group(3))}日"
    return None


# 表示テンプレートは本文をフレーム内に出すため、文書 URL を辿っても
# 本文にならない。辿ると「このページをご覧になるには、フレーム表示が
# できるブラウザが必要です。」だけが返る。画面の「全文表示」と同じ
# download を使う。
#
# `doc-one-frame`（単文表示）だけを対象にしていたので、`doc-all-frame`
# （全文表示）の自治体は枠の文言を本文として保存していた。宗像市 589 件・
# 香美町 3,234 件がその形で、**件数も題名も開催日も正しく、本文だけが
# 「フレーム表示ができるブラウザが必要です」だった。**
def full_text_download_url(url: str) -> str:
    lowered = url.lower()
    if "template=doc-" not in lowered or "-frame" not in lowered:
        return ""
    document_id = query_value(url, "DocumentID")
    if document_id == "":
        return ""
    parts = urlsplit(url)
    query = urlencode(
        [
            ("Template", "download"),
            ("Download", "yes"),
            ("VoiceType", "all"),
            ("DocumentID", document_id),
        ]
    )
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


# フレーム枠を辿ったときだけ出る文言。本文ではない。
_NOFRAMES_MARKERS = (
    "フレーム表示ができるブラウザが必要です",
    "フレームに対応したブラウザ",
    "frames を表示できる",
)


def is_frameset_placeholder(page_html: str) -> bool:
    """フレームの外枠だけを掴んだかを返す。"""
    if not page_html:
        return False
    lowered = page_html.lower()
    if "<frameset" in lowered or "<noframes" in lowered:
        return True
    return any(marker in page_html for marker in _NOFRAMES_MARKERS)


# 枠だけの保存ファイルは 450 字ほど、圧縮して 500 バイト前後になる。
FRAMESET_OUTPUT_MAX_BYTES = 1200


def reopen_frameset_outputs(plans: list[dict]) -> int:
    """枠だけを保存してしまったファイルを「まだ取れていない」に戻す。

    枠を本文として保存しないように直したあとも、その前に保存した分は「もうある」と
    数えられ、取り直されなかった。宗像市は 655 件のうち 298 日分、6 自治体で 2,600 件
    余りの会議録が、題名と開催日だけで本文が無いまま検索に出ていた（2026-12-24）。
    """
    reopened = 0
    for plan in plans:
        existing = plan.get("existing_output")
        if existing is None:
            continue
        try:
            if existing.stat().st_size > FRAMESET_OUTPUT_MAX_BYTES:
                continue
            text = gijiroku_storage.read_text_auto(existing)
        except OSError:
            continue
        if any(marker in text for marker in _NOFRAMES_MARKERS):
            plan["existing_output"] = None
            plan["needs_work"] = True
            reopened += 1
    return reopened


class OtherMeetingError(RuntimeError):
    """開いた文書が、一覧の開催日と違う日の会議だった。"""


def ensure_same_day(section: str, item: MeetingItem, doc_url: str) -> None:
    """掴んだ本文が別の日の会議なら止める。保存すると「もうある」になり、直らない。

    文書番号が付け替わった直後は、控えた番号で別の会議が返る。次の巡回が一覧から
    新しい番号を拾うので、ここでは保存しないで取れなかったことにする。
    """
    if not document_stamp.document_number(doc_url):
        return
    stamp = document_stamp.stamped_date(section)
    if document_stamp.is_other_day(stamp, item.held_on or "", doc_url):
        raise OtherMeetingError(
            f"開いた文書は {stamp} の会議で、一覧の {item.held_on} と違います"
            f"（文書番号の付け替え）: {doc_url}"
        )


def fetch_meeting_text(request_context, item: MeetingItem, timeout_ms: int) -> tuple[int, str]:
    if not item.doc_urls:
        return 0, ""

    sections: list[str] = []
    fragment_count = 0
    for doc_url in item.doc_urls:
        download_url = full_text_download_url(doc_url)
        if download_url:
            text = request_text(request_context, download_url, timeout_ms, referer=doc_url).strip()
            if text:
                ensure_same_day(text, item, doc_url)
                sections.append(text)
                fragment_count += 1
            continue
        page_html = request_text(request_context, doc_url, timeout_ms, referer=item.list_url or item.url)
        if is_frameset_placeholder(page_html):
            # 枠だけを本文として保存しない。中身が無いのに「取得できた」に
            # なると、件数も題名も日付も正しいまま本文だけが失われる。
            continue
        body_text = extract_document_body(page_html)
        heading = extract_document_heading(page_html)
        section_lines: list[str] = []
        if heading and normalize_space(heading) != normalize_space(item.meeting_group or ""):
            section_lines.append(heading)
            section_lines.append("-" * min(max(len(normalize_space(heading)), 8), 40))
        if body_text:
            section_lines.append(body_text)
        section_text = "\n".join(section_lines).strip()
        if section_text:
            ensure_same_day(section_text, item, doc_url)
            sections.append(section_text)
            fragment_count += 1

    if not sections:
        return 0, ""

    header_lines = [item.title]
    if item.meeting_group:
        header_lines.append(item.meeting_group)
    header_lines.append(item.year_label)

    sample_url = item.doc_urls[0]
    if full_text_download_url(sample_url):
        # download はテキストなので、日付は一覧から拾った開催日を使う。
        held_on_label = japanese_date_label(item.held_on) or item.held_on
    else:
        sample_html = request_text(request_context, sample_url, timeout_ms, referer=item.list_url or item.url)
        held_on_label = document_date_label(sample_html, item)
    if held_on_label:
        header_lines.append(f"開催日: {held_on_label}")
    header_lines.append(f"Source URL: {item.url}")
    if item.list_url and item.list_url != item.url:
        header_lines.append(f"List URL: {item.list_url}")
    header_lines.append("")
    header_lines.append("\n\n".join(sections).strip())
    return fragment_count, "\n".join(header_lines).strip() + "\n"


def build_parser() -> argparse.ArgumentParser:
    default_slug = gijiroku_targets.default_slug_for_system("dbsr")
    parser = argparse.ArgumentParser(
        description="dbsr / db-search / kaigiroku-indexphp 系の議会会議録一覧を巡回し、日程単位の本文テキストを保存します。"
    )
    parser.add_argument(
        "--slug",
        default=default_slug,
        help="自治体slug。data/municipalities から対象を解決します。",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="取得データの保存先ディレクトリ（未指定時は slug 規約から自動決定）",
    )
    parser.add_argument(
        "--headful",
        action="store_true",
        help="ブラウザを表示して実行（デフォルトはヘッドレス）",
    )
    parser.add_argument(
        "--delay-seconds",
        type=float,
        default=1.5,
        help="各会議アクセス間の待機秒数（サーバー負荷軽減）",
    )
    parser.add_argument(
        "--max-meetings",
        type=int,
        default=0,
        help="処理件数上限（0は無制限）",
    )
    parser.add_argument(
        "--timeout-ms",
        type=int,
        default=DEFAULT_WAIT_MS,
        help="Playwright / HTTP 操作タイムアウト（ミリ秒）",
    )
    parser.add_argument(
        "--discovery-timeout-seconds",
        type=int,
        default=DEFAULT_DISCOVERY_TIMEOUT_SECONDS,
        help="会議一覧収集の最大秒数（0 は無制限）",
    )
    parser.add_argument(
        "--save-html",
        action="store_true",
        help="取得失敗時や調査用に HTML を保存する",
    )
    parser.add_argument(
        "--no-resume",
        action="store_true",
        help="既存の保存結果を無視して最初から取り直す",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    target = gijiroku_targets.load_gijiroku_target(args.slug, expected_system="dbsr")

    output_dir: Path = (args.output_dir or target["work_dir"]).resolve()
    work_dir: Path = (args.output_dir or target["work_dir"]).resolve()
    downloads_dir = (
        (output_dir / "downloads").resolve()
        if args.output_dir is not None
        else Path(target["downloads_dir"]).resolve()
    )
    index_json = (
        (output_dir / "meetings_index.json").resolve()
        if args.output_dir is not None
        else Path(target["index_json_path"]).resolve()
    )
    pages_dir = work_dir / "pages"
    result_csv = work_dir / f"run_result_{now_ts()}.csv"
    state_path = work_dir / "scrape_state.json"
    state = gijiroku_storage.load_state(state_path)

    output_dir.mkdir(parents=True, exist_ok=True)
    downloads_dir.mkdir(parents=True, exist_ok=True)
    if args.save_html:
        pages_dir.mkdir(parents=True, exist_ok=True)

    # state は実行の頭で消えているので、そこから読むと前回の記録は必ず空になる。
    # 「もう全部歩けている」という判断が毎回できず、殺された実行が
    # partial_planned を残したままになる。実行をまたぐ記録は別ファイルから読む。
    previous_source_coverage = gijiroku_storage.load_source_coverage(
        state_path.parent, state
    )
    gijiroku_storage.mark_walk_started(
        state_path.parent, previous_source_coverage, now_ts()
    )
    previous_source_state = str(previous_source_coverage.get("state") or "").strip()
    if args.max_meetings <= 0 and index_json.exists() and previous_source_state != "complete":
        state["source_coverage"] = {
            "mode": "source_discovery_coverage",
            "state": "partial_planned",
            "discovered_count": len(load_previous_meeting_items(index_json)),
            "list_page_count": 0,
            "failed_list_page_count": 0,
            "limit": 0,
            "updated_at": now_ts(),
        }
        gijiroku_storage.save_state(state_path, state)

    print(f"[INFO] Target: {target['name']} ({target['slug']}, {target['system_type']})")
    print(f"[INFO] Source URL: {target['source_url']}")
    print(f"[INFO] Base URL: {target['base_url']}")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not args.headful)
        context = browser.new_context(accept_downloads=False, locale="ja-JP", user_agent=DEFAULT_USER_AGENT)
        page = context.new_page()
        page.set_default_timeout(args.timeout_ms)

        print("[INFO] 会議一覧を収集中...")
        previous_items = [] if args.no_resume or args.max_meetings > 0 else load_previous_meeting_items(index_json)
        quick_update = bool(previous_items) and should_quick_update_from_state(state)
        if quick_update:
            print(
                f"[INFO] Quick update listing enabled: previous_index={len(previous_items)}",
                flush=True,
            )
        coverage_report: dict[str, int | bool] = {}
        # 前回どこまで一覧を歩けたかを引き継ぐ。state は実行のたびに消されるので
        # 別ファイルに置いてある。
        LIST_WALK_RESUME.clear()
        LIST_WALK_RESUME.update(gijiroku_storage.load_list_walk_progress(state_path.parent))
        LIST_WALK_CACHED_ROWS.clear()
        LIST_WALK_RETRY_FROM.clear()
        for key, rows in gijiroku_storage.load_list_walk_rows(state_path.parent).items():
            LIST_WALK_CACHED_ROWS[key] = [DocumentRow(**row) for row in rows]
        global LIST_WALK_PROGRESS_DIR, LIST_WALK_PREVIOUS_COMPLETE
        LIST_WALK_PROGRESS_DIR = state_path.parent
        LIST_WALK_PREVIOUS_COMPLETE = previous_source_state == "complete"
        meeting_items = discover_meeting_items(
            page,
            target,
            args.timeout_ms,
            args.max_meetings,
            previous_items=previous_items,
            quick_update=quick_update,
            discovery_timeout_seconds=args.discovery_timeout_seconds,
            coverage_report=coverage_report,
        )
        # 今回は前回より手前までしか歩けなかった、ということが起きる。
        # そのまま書くと進捗が後退して、次回はもっと手前から始まる。
        save_list_walk_checkpoint()
        print(f"[INFO] 会議候補 {len(meeting_items)} 件")
        if not meeting_items:
            raise RuntimeError(
                "会議候補を1件も取得できませんでした。"
                "取得元の画面構造変更または一時的な取得エラーとして扱います: "
                f"{target['source_url']}"
            )

        limit_reached = bool(coverage_report.get("limit_reached"))
        failed_list_page_count = max(0, int(coverage_report.get("failed_list_page_count") or 0))
        # ページ送りを途中で諦めた分も失敗として数える。数えないと、
        # 後半のページを丸ごと落としたまま complete になる。
        abandoned = list(ABANDONED_LIST_PAGES)
        failed_list_page_count += len(abandoned)
        discovery_source = str(coverage_report.get("discovery_source") or "")
        if limit_reached:
            source_coverage_state = "partial_limit"
        elif LIST_WALK_TIMED_OUT:
            # 一覧を歩き切る前に制限時間で降りた。次の実行が続きから歩く。
            source_coverage_state = "partial_time"
        elif failed_list_page_count > 0:
            source_coverage_state = "partial_error"
        elif discovery_source == DISCOVERY_SOURCE_RECENT:
            # 入口ページの「最近の会議録」は直近４年分または12年分しか出さない。
            # ここで取れた分を完了とみなすと、部分収録を完了と誤表示することになる。
            source_coverage_state = "partial_recent_only"
        else:
            source_coverage_state = "complete"
        state["source_coverage"] = {
            "mode": "source_discovery_coverage",
            "state": source_coverage_state,
            "discovered_count": len(meeting_items),
            "list_page_count": max(0, int(coverage_report.get("list_page_count") or 0)),
            "failed_list_page_count": failed_list_page_count,
            "abandoned_list_pages": abandoned[:20],
            "repeated_list_pages": len(REPEATED_LIST_PAGES),
            # 取得元が申告した文書総数。歩いた件数と比べれば、
            # ページ送りが途中で終わったことを台帳側で検出できる。
            "declared_total": max(DECLARED_DOCUMENT_TOTALS) if DECLARED_DOCUMENT_TOTALS else 0,
            "timed_out_list_pages": LIST_WALK_TIMED_OUT[:20],
            "list_walk_pages": dict(sorted(LIST_WALK_REACHED.items())[:20]),
            "discovery_source": discovery_source,
            # 会議種別も期間も絞らない一覧の文書数と、そこからだけ見つかった会議の数。
            "whole_period_documents": int(coverage_report.get("whole_period_documents") or 0),
            "whole_period_added": int(coverage_report.get("whole_period_added") or 0),
            "limit": max(0, int(args.max_meetings)),
            "updated_at": now_ts(),
        }
        gijiroku_storage.save_state(state_path, state)
        # 会議種別は scrape_state.json ではなく別ファイルへ。state は実行のたびに
        # 消される（batch.py の remove_stale_scrape_state）ので、ここに置くと残らない。
        gijiroku_storage.save_offered_meeting_types(
            state_path.parent, list(coverage_report.get("offered_meeting_types") or [])
        )

        index_json.parent.mkdir(parents=True, exist_ok=True)
        gijiroku_storage.save_meetings_index(
            index_json,
            [asdict(item) for item in meeting_items],
            explained_drop_count=repeated_item_count(previous_items),
        )
        # 歩いた行は meetings_index に入ったので、位置だけ残せば足りる。
        gijiroku_storage.clear_list_walk_rows(state_path.parent)
        LIST_WALK_CACHED_ROWS.clear()
        LIST_WALK_ROWS.clear()
        emit_progress(0, len(meeting_items), state_path, state)

        with result_csv.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=["title", "year", "url", "status", "output", "error", "documents", "fragments"],
            )
            writer.writeheader()

            planned_items = [
                gijiroku_planning.attach_text_output(plan)
                for plan in gijiroku_planning.build_base_plans(meeting_items, downloads_dir)
            ]
            reopened = reopen_frameset_outputs(planned_items)
            if reopened:
                print(f"[INFO] 枠だけを保存していた会議録を取り直します: {reopened} 件", flush=True)
            previous_missing = gijiroku_planning.previous_missing_count(state)
            planned_items, work_items, missing_count = gijiroku_planning.select_work_items(
                planned_items,
                no_resume=args.no_resume,
                previous_missing_count=previous_missing,
            )
            date_range = gijiroku_planning.describe_date_range(planned_items)
            if date_range:
                print(f"[INFO] Discovered meeting date range: {date_range}", flush=True)
            gijiroku_planning.save_plan_summary(state_path, state, planned_items, missing_count, previous_missing)
            if missing_count > 0:
                work_mode = gijiroku_planning.work_mode_label(missing_count, previous_missing)
                if work_mode == "update_check":
                    print(f"[INFO] Update check found new outputs: {missing_count}/{len(planned_items)}", flush=True)
                else:
                    print(f"[INFO] Resume missing outputs first: {missing_count}/{len(planned_items)}", flush=True)
            if not args.no_resume and not work_items:
                print("[INFO] All expected outputs already exist; skipping download loop.", flush=True)
                emit_progress(len(meeting_items), len(meeting_items), state_path, state)

            for idx, plan in enumerate(work_items, start=1):
                item = plan["item"]
                print(f"[{idx}/{len(work_items)}] {item.year_label} {item.title}")
                status = ""
                output_path = ""
                error_msg = ""
                document_count = len(item.doc_urls or [])
                fragment_count = 0
                year_dir_name = plan["year_dir_name"]
                meeting_group_dir = plan["meeting_group_dir"]
                stem = plan["stem"]
                resume_key = plan["resume_key"]
                dest_base = plan["dest_base"]
                existing_output = plan["existing_output"]

                if not args.no_resume and existing_output is not None:
                    output_path = str(existing_output)
                    status = "skipped_existing"
                    state["items"][resume_key] = {
                        "title": item.title,
                        "year_label": item.year_label,
                        "url": item.url,
                        "status": "saved_text",
                        "output_rel_path": str(existing_output.relative_to(downloads_dir)),
                        "updated_at": now_ts(),
                    }
                    gijiroku_storage.save_state(state_path, state)
                    writer.writerow(
                        {
                            "title": item.title,
                            "year": item.year_label,
                            "url": item.url,
                            "status": status,
                            "output": output_path,
                            "error": "",
                            "documents": len(item.doc_urls or []),
                            "fragments": 0,
                        }
                    )
                    handle.flush()
                    emit_progress(len(meeting_items) - len(work_items) + idx, len(meeting_items), state_path, state)
                    continue

                try:
                    fragment_count, meeting_text = fetch_meeting_text(context.request, item, args.timeout_ms)
                    if not meeting_text:
                        status = "not_found"
                    else:
                        dest = gijiroku_storage.write_text(dest_base, meeting_text, compress=True)
                        output_path = str(dest)
                        status = "saved_text"
                except PlaywrightTimeoutError as exc:
                    status = "timeout"
                    error_msg = str(exc)
                except Exception as exc:
                    status = "error"
                    error_msg = str(exc)
                    if args.save_html and item.doc_urls:
                        debug_path = pages_dir / year_dir_name
                        if meeting_group_dir:
                            debug_path = debug_path / meeting_group_dir
                        try:
                            sample_html = request_text(context.request, item.doc_urls[0], args.timeout_ms, referer=item.url)
                            gijiroku_storage.write_text(
                                debug_path / (stem + ".html"),
                                sample_html,
                                compress=True,
                            )
                        except Exception:
                            pass

                state["items"][resume_key] = {
                    "title": item.title,
                    "year_label": item.year_label,
                    "url": item.url,
                    "status": status,
                    "output_rel_path": str(Path(output_path).relative_to(downloads_dir)) if output_path else "",
                    "updated_at": now_ts(),
                }
                gijiroku_storage.save_state(state_path, state)

                writer.writerow(
                    {
                        "title": item.title,
                        "year": item.year_label,
                        "url": item.url,
                        "status": status,
                        "output": output_path,
                        "error": error_msg,
                        "documents": document_count,
                        "fragments": fragment_count,
                    }
                )
                handle.flush()
                emit_progress(len(meeting_items) - len(work_items) + idx, len(meeting_items), state_path, state)
                if args.delay_seconds > 0 and idx < len(work_items):
                    time.sleep(args.delay_seconds)

            downloaded_count = 0
            status_counts: dict[str, int] = {}
            for plan in planned_items:
                if gijiroku_storage.existing_output(plan["dest_base"]) is not None:
                    downloaded_count += 1
                    continue
                item_state = state.get("items", {}).get(plan["resume_key"], {})
                status = str(item_state.get("status") or "").strip() or "not_found"
                status_counts[status] = status_counts.get(status, 0) + 1
            validation = gijiroku_storage.apply_classified_scrape_validation(
                state_path,
                state,
                discovered_count=len(meeting_items),
                downloaded_count=downloaded_count,
                status_counts=status_counts,
            )
            emit_progress(
                int(validation["progress_current"]),
                int(validation["progress_total"]),
                state_path,
                state,
            )

        browser.close()

    print(f"[DONE] Saved index: {index_json}")
    print(f"[DONE] Result log : {result_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
