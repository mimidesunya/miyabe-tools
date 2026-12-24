#!/usr/bin/env python3
"""予算書・決算書・住民監査請求・情報公開審査会の答申・政務活動費を公開している頁を探す。

どれも共通のベンダ系システムは無く、各自治体が自前のページに PDF を置く。
包括外部監査（`tools/kansa/discover_kansa_urls.py`）と同じく、ホームページから
言葉でリンクを選んで降り、頁の題名・リンク文字・添付の数で見分ける。
1 つの自治体を 1 回の巡回で種類をまとめて探す（財政・監査・情報公開・議会の区画を
一度ずつ通れば済み、相手の負担が少ない）。

種類と、だいたいの置き場:

- `yosan` 予算書: 市政 → 財政 → 予算 → 年度ごとの当初予算・補正予算（予算書、
  予算説明書、予算の概要）
- `kessan` 決算書: 市政 → 財政 → 決算 → 年度ごとの決算書（歳入歳出決算書、
  事項別明細書、主要な施策の成果説明書）
- `jumin_kansa` 住民監査請求: 市政 → 監査委員 → 住民監査請求（請求の要旨と
  監査結果）
- `toshin` 情報公開審査会の答申: 市政 → 情報公開 → 審査会 → 答申（情報公開・
  個人情報保護審査会。行政不服審査会や計画の審議会の答申とは別）
- `seimu` 政務活動費: 議会 → 政務活動費 → 年度・会派ごとの収支報告書（領収書・
  活動報告書・交付条例・手引も並ぶ。2013 年より前は政務調査費）

確信度（種類ごと）:

- `high`: 題名かリンク文字に種類の言葉があり、PDF などの添付か、種類の言葉の
  リンクが 2 本以上ある（年度の一覧の頁）
- `medium`: 題名かリンク文字に種類の言葉はあるが添付が無い、または本文に
  種類の言葉と添付がある
- `low`: 入口（財政・監査委員・情報公開）までは来たが、言い切れない
- `none`: 見つからない

    python tools/municipal_docs/discover_docs.py --codes 14130 20202 --verbose
    python tools/municipal_docs/discover_docs.py --all --workers 16 --save-out work/municipal_docs/discovery.csv
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import requests

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = WORKSPACE_ROOT / "data" / "municipalities"
sys.path.append(str(Path(__file__).resolve().parents[1]))

from document_crawl import SiteOwners, page_links, page_title, same_organization  # noqa: E402

USER_AGENT = "Mozilla/5.0 (compatible; miyabe-tools/1.0; +https://tools.miya.be/)"

ATTACHMENT_RE = re.compile(r"\.(pdf|xlsx?|docx?|zip)(?:$|\?)", re.I)
ASSET_RE = re.compile(r"\.(jpg|jpeg|png|gif|svg|css|js|ico|mp4|mp3|rss|xml)(?:$|\?)", re.I)


@dataclass(frozen=True)
class Kind:
    key: str
    name: str
    # 種類そのものを指す言葉。題名かリンク文字にあれば根拠になる。
    strong: tuple[str, ...]
    # 入口。ここから 1〜2 段降りると種類の頁がある。
    hub: tuple[str, ...]
    # 年度や「の」で種類を名乗る緩い言葉（「令和3年度予算」）。別のものの言葉が同じ文に
    # あれば根拠にしない（「平成26年度決算に基づく健全化判断比率」「決算財務諸表」）。
    loose: tuple[str, ...] = ()
    # 入口より弱い道しるべ（「審査会」だけ、など）。
    hub_weak: tuple[str, ...] = ()
    # 同じ言葉を含むが別のもの。これだけを根拠に数えない。
    negative: tuple[str, ...] = ()
    # 種類の言葉と一緒に無いと根拠にならない言葉（答申は情報公開の文脈が要る）。
    context: tuple[str, ...] = ()
    # context のある種類は、種類の言葉と文脈の言葉がこの近さで並ぶときだけ根拠にする。
    # 頁の頭にはサイトの案内（「情報公開」など）が並ぶので、同じ頁にあるだけでは足りない。
    strong_re: str = ""
    url_strong: str = ""
    url_hub: str = ""
    fallback_paths: tuple[str, ...] = ()
    # 種類を名乗らないリンクで降りた先の頁にも種類を引き継ぐか。引き継がない種類は、
    # 降りた先の題名が名乗るか、年度だけのリンク（「令和5年度」）で降りたときだけ引き継ぐ。
    pass_down: bool = True
    # 別のドメインでも辿ってよい入口のリンク文字（議会のサイトが自治体のドメインの外にある団体）。
    # この文字のリンクで入ったホストは、同じ組織と見なす。
    off_site_label: str = ""


KINDS: tuple[Kind, ...] = (
    Kind(
        key="yosan",
        name="予算書",
        strong=("予算書", "当初予算", "補正予算", "予算説明書", "予算に関する説明書", "予算の概要",
                "予算概要", "予算案の概要", "予算案", "予算参考資料", "予算の状況"),
        loose=("年度予算", "年度当初予算", "年度一般会計予算", "の予算", "予算について"),
        hub=("予算", "財政", "財務"),
        negative=("予算執行", "予算編成過程", "予算要求", "予算議会", "予算特別委員会", "予算審査特別委員会",
                  "ふるさと納税"),
        url_strong=r"yosan|budget",
        url_hub=r"zaisei|zaimu|finance|yosan|kessan",
        fallback_paths=("/zaisei/", "/shisei/zaisei/", "/kensei/zaisei/", "/zaisei/yosan/"),
    ),
    Kind(
        key="kessan",
        name="決算書",
        strong=("決算書", "歳入歳出決算", "決算事項別明細", "主要な施策の成果", "主要施策の成果",
                "施策の成果", "決算の概要", "決算概要", "決算説明", "決算附属書類", "決算参考資料",
                "決算の状況", "決算状況"),
        loose=("年度決算", "年度一般会計決算", "の決算", "決算について"),
        hub=("決算", "財政", "財務"),
        negative=("決算審査意見", "決算審査", "決算意見", "健全化判断比率", "財務書類", "財務諸表",
                  "決算特別委員会", "決算審査特別委員会", "決算カード", "決算統計", "固定資産台帳"),
        url_strong=r"kessan|settlement",
        url_hub=r"zaisei|zaimu|finance|yosan|kessan",
        fallback_paths=("/zaisei/", "/shisei/zaisei/", "/kensei/zaisei/", "/zaisei/kessan/"),
    ),
    Kind(
        key="jumin_kansa",
        name="住民監査請求",
        strong=("住民監査請求", "職員措置請求", "措置請求"),
        hub=("監査委員", "監査事務局", "監査", "監査結果", "監査公表"),
        negative=("包括外部監査", "指導監査", "実地指導", "例月出納検査", "健全化"),
        url_strong=r"jumin[-_]?kansa|juminkansa|jyumin",
        url_hub=r"kansa|audit",
        fallback_paths=("/kansa/", "/shisei/kansa/", "/kensei/kansa/", "/soshiki/kansa/"),
    ),
    Kind(
        key="toshin",
        name="情報公開審査会の答申",
        strong=("答申",),
        hub=("情報公開", "個人情報保護", "公文書公開", "公文書開示"),
        hub_weak=("審査会", "附属機関", "行政不服"),
        # 情報公開の不服を行政不服審査会（岡山県は「行政不服等審査会」）で扱う団体があるので、
        # 行政不服審査会の答申は落とさない（取得のときに情報公開の答申かを見分ける）。
        negative=("審議会の答申", "総合計画", "報酬等審議会", "都市計画審議会",
                  "環境審議会", "社会福祉審議会", "国民健康保険", "介護保険", "公共事業評価"),
        context=("情報公開", "個人情報", "公文書公開", "公文書開示", "情報公開・個人情報保護", "行政不服"),
        strong_re=r"(情報公開|個人情報|公文書|情報)[^。\n]{0,30}審査会[^。\n]{0,40}答申"
                  r"|答申[^。\n]{0,15}(情報公開|個人情報|公文書)"
                  r"|行政不服[^。\n]{0,6}審査会[^。\n]{0,40}答申"
                  r"|(開示|公開)請求[^。\n]{0,15}答申",
        url_strong=r"toshin|tousin",
        url_hub=r"joho[-_]?kokai|jouhou[-_]?koukai|johokokai|kokai|koukai|kaiji|disclosure|privacy|kojin",
        fallback_paths=("/jouhoukoukai/", "/johokokai/", "/shisei/johokokai/", "/kensei/johokokai/"),
    ),
    Kind(
        key="seimu",
        name="政務活動費",
        # 2013 年の地方自治法の改正の前は政務調査費。古い年度の報告書はその名で残っている。
        strong=("政務活動費", "政務調査費"),
        # 横浜・名古屋・京都・大阪・神戸は「市会」。
        hub=("議会", "市会"),
        # 「審議会」「協議会」にも「議会」の字がある。議員の選挙の頁は選挙管理委員会。
        negative=("審議会", "協議会", "議会だより", "議会中継", "会議録", "選挙"),
        url_strong=r"seimu",
        url_hub=r"gikai|shikai|kengikai|council|assembly",
        fallback_paths=("/gikai/", "/shigikai/", "/kengikai/", "/shikai/"),
        # 議会の頁の横の欄に「【令和8年度】年末年始のごみ収集日」「地域防災計画（令和7年6月修正）」
        # のような年度入りの新着が並び、引き継ぐとその頁の PDF まで取ってしまう（名古屋市・座間市）。
        pass_down=False,
        # 千代田区議会 gikai-chiyoda-tokyo.jp・渋谷区議会 shibukugi.tokyo・滋賀県議会 shigaken-gikai.jp。
        # 「全国市議会議長会」などはこの形にならない。
        off_site_label=r"^(?:\S{0,10}?(?:都|道|府|県|市|区|町|村)議会|\S{0,8}市会|議会)"
                       r"(?:\s*[（(][^）)]{0,10}[）)])?$",
    ),
)

KIND_BY_KEY = {kind.key: kind for kind in KINDS}

# 県政・市政のハブ。どの種類の入口もたいていこの下にある。
SECTION_WORDS = (
    "市政", "町政", "村政", "区政", "県政", "府政", "道政", "都政", "行政", "行財政",
    "組織", "各課", "委員会", "行政委員会", "公表", "総務", "情報公開",
)
# サイトの全体の案内。ここから各区画へ 1 段で行ける。
SITEMAP_WORDS = ("サイトマップ", "サイト マップ", "SiteMap", "sitemap")
SECTION_URL_RE = re.compile(
    r"/(shisei|sisei|kensei|kenseijoho|fusei|dosei|tosei|gyosei|soshiki|shiseijoho|gyousei|machi)(?:[-_/]|$)",
    re.I,
)
# 暮らし・観光など、どの種類とも関係のない区画。辿らない。
OFF_TOPIC = (
    "観光", "イベント", "子育て", "ごみ", "健康", "防災", "求人", "採用", "移住", "施設案内",
    "English", "中文", "한국어", "入札", "募集", "パブリックコメント",
)

RANK = {"high": 3, "medium": 2, "low": 1, "none": 0}


@dataclass
class KindResult:
    confidence: str = "none"
    url: str = ""
    title: str = ""
    evidence: str = ""
    attachments: int = 0
    strong_links: int = 0
    score: int = 0
    candidates: list[str] = field(default_factory=list)


@dataclass
class Finding:
    jis_code: str
    name: str
    pref: str
    homepage: str
    results: dict[str, KindResult] = field(default_factory=lambda: {kind.key: KindResult() for kind in KINDS})
    pages_fetched: int = 0
    note: str = ""


def load_master() -> dict[str, dict[str, str]]:
    rows: dict[str, dict[str, str]] = {}
    with io.open(DATA_ROOT / "municipality_master.tsv", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            code = str(row.get("jis_code", "")).strip()
            if code:
                rows[code] = row
    return rows


def load_homepages() -> dict[str, str]:
    pages: dict[str, str] = {}
    with io.open(DATA_ROOT / "municipality_homepages.csv", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            code = str(row.get("jis_code", "")).strip()
            url = str(row.get("url", "")).strip()
            if code and url and code not in pages:
                pages[code] = url
    return pages


def visible_text(html: str) -> str:
    body = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))


def has_strong(kind: Kind, text: str) -> str:
    """種類の言葉があればその言葉を返す。別のものと分かる言葉だけなら空。"""
    if not text:
        return ""
    hit = next((word for word in kind.strong if word in text), "")
    if not hit:
        return ""
    if kind.strong_re:
        found = re.search(kind.strong_re, text)
        if not found:
            return ""
        hit = found.group(0)[:30]
    elif kind.context and not any(word in text for word in kind.context):
        return ""
    # 別のものの言葉を除いた残りに、種類の言葉がまだあるか。
    rest = text
    for word in kind.negative:
        rest = rest.replace(word, "")
    if not any(word in rest for word in kind.strong):
        return ""
    return hit


def has_loose(kind: Kind, text: str) -> str:
    """緩い言葉で種類を名乗るか。別のものの言葉があれば数えない。"""
    if not text or not kind.loose or any(word in text for word in kind.negative):
        return ""
    return next((word for word in kind.loose if word in text), "")


def names_kind(kind: Kind, text: str) -> str:
    return has_strong(kind, text) or has_loose(kind, text)


def kind_priority(kind: Kind, label: str, url: str, context_text: str = "") -> int:
    """このリンクをこの種類のために辿る価値。大きいほど先に見る。"""
    path = urlsplit(url).path
    if names_kind(kind, label):
        return 100
    if kind.context and kind.strong[0] in label and has_strong(kind, context_text + " " + label):
        # 見出し「情報公開審査会」の下の「答申一覧」など。
        return 90
    if kind.url_strong and re.search(kind.url_strong, path, re.I):
        return 80
    hub = next((word for word in kind.hub if word in label), "")
    if hub:
        if any(word in label for word in kind.negative):
            return 0
        return 60
    if kind.url_hub and re.search(kind.url_hub, path, re.I):
        return 40
    if any(word in label for word in kind.hub_weak) and not any(word in label for word in kind.negative):
        return 30
    return 0


def link_priority(label: str, url: str, open_kinds: list[Kind], heading: str = "") -> int:
    if any(word in label for word in OFF_TOPIC):
        return 0
    best = max((kind_priority(kind, label, url, heading) for kind in open_kinds), default=0)
    if best:
        return best
    if any(word in label for word in SITEMAP_WORDS):
        return 50
    if any(word in label for word in SECTION_WORDS):
        return 10
    if SECTION_URL_RE.search(urlsplit(url).path):
        return 8
    return 0


def page_heads(html: str) -> str:
    """頁の名前の候補。<title> と h1・h2。h1 がサイトのロゴ（「豊後大野市」）だけの site がある。"""
    parts = []
    for pattern in (r"<title[^>]*>(.*?)</title>", r"<h1\b[^>]*>(.*?)</h1>", r"<h2\b[^>]*>(.*?)</h2>"):
        for found in re.findall(pattern, html, re.I | re.S)[:3]:
            text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", found)).replace("&nbsp;", " ").strip()
            if text and text not in parts:
                parts.append(text[:80])
    return " / ".join(parts)[:300]


def score_page(kind: Kind, url: str, html: str, label: str) -> KindResult:
    title = page_title(html)
    heads = page_heads(html)
    text = visible_text(html)
    head = text[:8000]
    links = page_links(url, html)
    attachments = {link.url for link in links if ATTACHMENT_RE.search(urlsplit(link.url).path)}
    strong_links = {link.url for link in links if names_kind(kind, link.label) or
                    (kind.context and kind.strong[0] in link.label and
                     has_strong(kind, title + " " + link.heading + " " + link.label))}
    found = KindResult(url=url, title=title, attachments=len(attachments), strong_links=len(strong_links))

    title_hit = names_kind(kind, title) or names_kind(kind, heads)
    label_hit = names_kind(kind, label)
    docs = found.attachments > 0 or found.strong_links >= 2
    # 答申の一覧は HTML の表だけで添付の無い site がある（芦屋市）。題名が名乗っていれば 1 本で足りる。
    if title_hit and kind.context and found.strong_links >= 1:
        docs = True
    counts = f"添付 {found.attachments}・{kind.name}のリンク {found.strong_links}"
    if title_hit and docs:
        found.confidence = "high"
        found.evidence = f"題名『{title_hit}』、{counts}"
    elif label_hit and found.strong_links >= 2:
        found.confidence = "high"
        found.evidence = f"リンク文字『{label_hit}』、{counts}"
    elif found.strong_links >= 2 and any(word in heads for word in kind.hub) \
            and not any(word in heads for word in kind.negative):
        # 題名は「予算」「財政」だけで、年度ごとの予算の頁が並ぶ一覧の頁。
        found.confidence = "high"
        found.evidence = f"入口の題名に{kind.name}のリンクが並ぶ、{counts}"
    elif title_hit or label_hit:
        # リンク文字だけで題名に無い頁は、別の頁（公報の目次など）へ飛んだことがある。
        found.confidence = "medium"
        found.evidence = f"{'題名' if title_hit else 'リンク文字'}『{title_hit or label_hit}』、{counts}"
    else:
        body_hit = has_strong(kind, head)
        hub = next((word for word in kind.hub if word in heads), "")
        if body_hit and docs and found.strong_links:
            # 本文だけの言葉はサイトの案内のことが多い。種類のリンクがあるときだけ入口と見る。
            found.confidence = "low"
            found.evidence = f"本文『{body_hit}』、{counts}"
        elif hub and not any(word in heads for word in kind.negative):
            found.confidence = "low"
            found.evidence = f"入口『{title[:24]}』"
    # 同じ確信度なら、年度の一覧の頁（種類のリンクが多い頁）を入口に選ぶ。
    found.score = RANK[found.confidence] * 10000 + found.strong_links * 20 + min(found.attachments, 200)
    if title_hit:
        # リンク文字だけの頁（公報の目次など）より、題名が名乗る頁を選ぶ。
        found.score += 3000
    return found


IMG_ALT_RE = re.compile(r"""<img\b[^>]*?\balt\s*=\s*["']([^"']*)["'][^>]*>""", re.I)


def fetch(session: requests.Session, url: str, timeout: float) -> tuple[str, str] | None:
    try:
        response = session.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
        response.raise_for_status()
    except Exception:
        return None
    content_type = str(response.headers.get("Content-Type", "")).lower()
    if content_type and "html" not in content_type:
        return None
    if not response.encoding or response.encoding.lower() in {"iso-8859-1", "ascii"}:
        response.encoding = response.apparent_encoding or "utf-8"
    # 画像だけのリンク（湯梨浜町の入口など）は alt をリンク文字として読む。
    return response.url, IMG_ALT_RE.sub(lambda found: found.group(1), response.text)


class Pages:
    """1 自治体の頁の取得。種類ごとに巡回し直しても、同じ頁は 1 回だけ取る。"""

    def __init__(self, session: requests.Session, timeout: float, page_delay: float, deadline: float):
        self.session = session
        self.timeout = timeout
        self.page_delay = page_delay
        self.deadline = deadline
        self.cache: dict[str, tuple[str, str] | None] = {}
        self.fetched = 0

    def get(self, url: str) -> tuple[str, str] | None:
        if url in self.cache:
            return self.cache[url]
        page = fetch(self.session, url, self.timeout)
        self.fetched += 1
        if self.page_delay:
            time.sleep(self.page_delay)
        self.cache[url] = page
        if page is not None:
            self.cache.setdefault(page[0], page)
        return page

    def expired(self) -> bool:
        return time.monotonic() > self.deadline


def homepage_variants(homepage: str) -> list[str]:
    parts = urlsplit(homepage)
    host = parts.netloc
    hosts = [host, host[4:] if host.startswith("www.") else "www." + host]
    found: list[str] = []
    for candidate_host in hosts:
        for scheme in ("https", "http"):
            url = f"{scheme}://{candidate_host}/"
            if url not in found and url != homepage:
                found.append(url)
    return found


def crawl_kind(pages: Pages, entry: str, kind: Kind, *, max_pages: int, max_depth: int,
               is_foreign: Callable[[str], bool] = lambda url: False) -> tuple[KindResult, str]:
    """1 つの種類を、ホームページから言葉でリンクを選んで探す。

    is_foreign は、別の自治体のサイトと分かっている URL かを答える。市議会の頁の
    「埼玉県議会」のリンクから、県の頁へ入らないために使う。
    """
    host = urlsplit(entry).netloc.lower()
    # 議会のサイトなど、off_site_label のリンクで入った別のドメインのホスト。
    allowed_hosts = {host}
    best = KindResult()
    queue: dict[str, tuple[int, int, str]] = {entry: (1000, 0, "")}
    visited: set[str] = set()
    fallback_done = False
    # high が見つかってからさらに見てよい頁の数（年度の一覧の頁を探す）。
    after_high = 6
    seen = 0
    note = ""
    while seen < max_pages:
        if pages.expired():
            note = "時間切れ"
            break
        if best.confidence == "high":
            if after_high <= 0:
                break
            after_high -= 1
        if not queue:
            if fallback_done or best.confidence in ("high", "medium"):
                break
            fallback_done = True
            origin = f"{urlsplit(entry).scheme}://{urlsplit(entry).netloc}"
            for path in kind.fallback_paths:
                if origin + path not in visited:
                    queue[origin + path] = (5, 1, "")
            continue
        url = max(queue, key=lambda key: queue[key][0])
        _priority, depth, label = queue.pop(url)
        if url in visited:
            continue
        visited.add(url)
        seen += 1
        page = pages.get(url)
        if page is None:
            continue
        final_url, html = page
        visited.add(final_url)
        if is_foreign(final_url):
            continue

        found = score_page(kind, final_url, html, label)
        if found.score > best.score:
            found.candidates = best.candidates
            if best.url and best.confidence in ("high", "medium"):
                found.candidates = (found.candidates + [f"{best.confidence}|{best.title[:30]}|{best.url}"])[-6:]
            best = found
        elif found.confidence in ("high", "medium") and final_url != best.url:
            entry_text = f"{found.confidence}|{found.title[:30]}|{final_url}"
            if entry_text not in best.candidates:
                best.candidates = (best.candidates + [entry_text])[-6:]

        if depth >= max_depth:
            continue
        links = page_links(final_url, html)
        same_host = [link for link in links if urlsplit(link.url).netloc.lower() == host]
        for link in links:
            target = link.url
            path = urlsplit(target).path
            if target in visited or ASSET_RE.search(path) or ATTACHMENT_RE.search(path):
                continue
            target_host = urlsplit(target).netloc.lower()
            priority = link_priority(link.label, target, [kind], link.heading)
            if priority <= 0 and depth == 0 and len(same_host) < 15 and target_host == host:
                # 入口の頁（スプラッシュ）にリンクがほとんど無い。本当のトップへ進む。
                priority = 5
            if priority <= 0:
                continue
            if target_host not in allowed_hosts:
                if is_foreign(target):
                    continue
                if kind.off_site_label and re.search(kind.off_site_label, link.label.strip()):
                    allowed_hosts.add(target_host)
                elif not same_organization(host, target_host) or priority < 40:
                    continue
            # 市政のハブは 3 段目まで。それより深くは種類か入口の言葉のあるリンクだけ。
            if priority <= 10 and depth >= 3:
                continue
            old = queue.get(target)
            if old is None or old[0] < priority:
                queue[target] = (priority, depth + 1, link.label)
    return best, note


def discover_one(
    session: requests.Session,
    code: str,
    name: str,
    pref: str,
    homepage: str,
    *,
    kinds: list[Kind],
    max_pages: int,
    max_depth: int,
    timeout: float,
    page_delay: float,
    budget_seconds: float,
    owners: SiteOwners | None = None,
) -> Finding:
    result = Finding(jis_code=code, name=name, pref=pref, homepage=homepage)
    result.results = {kind.key: KindResult() for kind in kinds}
    if not homepage:
        result.note = "公式ホームページ URL が無い"
        return result
    pages = Pages(session, timeout, page_delay, time.monotonic() + max(30.0, budget_seconds))

    probe = pages.get(homepage)
    if probe is None:
        for candidate in homepage_variants(homepage):
            if pages.expired():
                break
            probe = pages.get(candidate)
            if probe is not None:
                result.note = f"入口を {candidate} へ読み替え"
                break
        else:
            result.note = "ホームページを開けない"
            result.pages_fetched = pages.fetched
            return result
    entry = probe[0]
    notes = []
    for kind in kinds:
        found, note = crawl_kind(
            pages, entry, kind, max_pages=max_pages, max_depth=max_depth,
            is_foreign=lambda url: owners is not None and owners.belongs_to_other(url, code))
        result.results[kind.key] = found
        if note:
            notes.append(f"{kind.key}:{note}")
    result.pages_fetched = pages.fetched
    result.note = " ".join([result.note] + notes).strip()
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="予算書・決算書・住民監査請求・情報公開審査会の答申・政務活動費の頁を探す。")
    parser.add_argument("--codes", nargs="*", default=None, help="対象 jis_code")
    parser.add_argument("--all", action="store_true", help="全自治体を見る")
    parser.add_argument("--kinds", default=",".join(kind.key for kind in KINDS), help="探す種類のカンマ区切り")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--max-pages", type=int, default=80, help="1 自治体・1 種類あたりの最大ページ数")
    parser.add_argument("--max-depth", type=int, default=6, help="ホームページからの最大深さ")
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--page-delay", type=float, default=1.0, help="同じ自治体のページ取得の間隔秒")
    parser.add_argument("--budget-seconds", type=float, default=900.0, help="1 自治体に使う時間の上限")
    parser.add_argument("--workers", type=int, default=8, help="同時に見る自治体数（別ホストなので分散する）")
    parser.add_argument("--save-out", default="", help="結果 CSV の出力先")
    parser.add_argument("--verbose", action="store_true", help="候補の頁も表示する")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    master = load_master()
    homepages = load_homepages()
    owners = SiteOwners(homepages)
    kinds = [KIND_BY_KEY[key.strip()] for key in args.kinds.split(",") if key.strip()]
    if args.codes:
        codes = list(args.codes)
    elif args.all:
        codes = sorted(master)
    else:
        print("--codes か --all を指定してください", file=sys.stderr)
        return 2
    codes = codes[args.offset:]
    if args.limit > 0:
        codes = codes[: args.limit]

    out_path = Path(args.save_out) if args.save_out else (
        WORKSPACE_ROOT / "work" / "municipal_docs" / f"discovery_{time.strftime('%Y%m%d_%H%M%S')}.csv"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"対象 {len(codes)} 自治体・{'/'.join(kind.key for kind in kinds)} / 出力 {out_path}", flush=True)

    def probe(code: str) -> Finding:
        row = master.get(code, {})
        session = requests.Session()
        name = str(row.get("name", "")).strip()
        pref = str(row.get("pref_name", "")).strip()
        try:
            return discover_one(
                session, code, name, pref, homepages.get(code, ""),
                kinds=kinds, max_pages=args.max_pages, max_depth=args.max_depth,
                timeout=args.timeout, page_delay=args.page_delay, budget_seconds=args.budget_seconds,
                owners=owners,
            )
        except Exception as error:  # 1 団体の失敗で全体を止めない
            finding = Finding(jis_code=code, name=name, pref=pref, homepage=homepages.get(code, ""),
                              note=f"error: {error}")
            finding.results = {kind.key: KindResult() for kind in kinds}
            return finding
        finally:
            session.close()

    counts = {kind.key: {"high": 0, "medium": 0, "low": 0, "none": 0} for kind in kinds}
    marks = {"high": "◎", "medium": "○", "low": "△", "none": "×"}
    with io.open(out_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["jis_code", "pref_name", "name", "kind", "confidence", "url", "title", "attachments",
                         "strong_links", "evidence", "candidates", "homepage", "pages_fetched", "note"])
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futures = {pool.submit(probe, code): code for code in codes}
            for index, future in enumerate(as_completed(futures), 1):
                found = future.result()
                line = []
                for kind in kinds:
                    item = found.results[kind.key]
                    counts[kind.key][item.confidence] += 1
                    writer.writerow([found.jis_code, found.pref, found.name, kind.key, item.confidence, item.url,
                                     item.title, item.attachments, item.strong_links, item.evidence,
                                     " ; ".join(item.candidates), found.homepage, found.pages_fetched, found.note])
                    line.append(f"{kind.name}{marks[item.confidence]}")
                handle.flush()
                print(f"[{index}/{len(codes)}] {found.jis_code} {found.pref}{found.name} {' '.join(line)} "
                      f"頁{found.pages_fetched} {found.note}", flush=True)
                if args.verbose:
                    for kind in kinds:
                        item = found.results[kind.key]
                        if item.url:
                            print(f"    {kind.key:12s} {item.confidence:6s} {item.title[:30]} {item.url} ({item.evidence})",
                                  flush=True)
                        for candidate in item.candidates:
                            print(f"        候補 {candidate}", flush=True)

    print("\n完了")
    for kind in kinds:
        tally = counts[kind.key]
        print(f"  {kind.name}: 確実 {tally['high']} 有力 {tally['medium']} 弱 {tally['low']} 不明 {tally['none']}")
    print(f"結果: {out_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
