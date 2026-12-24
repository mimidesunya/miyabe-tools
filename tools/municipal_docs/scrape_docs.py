#!/usr/bin/env python3
"""予算書・決算書・住民監査請求・情報公開審査会の答申・政務活動費の文書を取得して保存する。

探索（`discover_docs.py`）の結果の頁を起点に、同じ組織のホストの中で 1〜2 階層
降りて、PDF・Excel・Word を探して取る。1 つの自治体の種類をまとめて 1 回で
巡り、`work/municipal_docs/<slug>/` に置く。

    work/municipal_docs/<slug>/
        manifest.json          文書ごとの種類・原典 URL・見つけた頁・年度・SHA・取得日時
        source/<doc_id>.<ext>  取得した文書そのもの
        text/<doc_id>.txt.gz   抜き出した本文（頭に題名・年度・種別・出典の行）

**原典の URL と、それを見つけた頁を必ず残す。** 検索に載せたとき、利用者が元の
文書へ戻れるようにするため（会議録・例規・包括外部監査と同じ方針）。

種類は、リンク文字・直前の見出し・頁の題名で決める。どれも種類を名乗らないときは、
その頁へ来た起点の種類にする（予算の頁に並ぶ PDF は予算の資料）。様式・記入例・
申請書など、種類の文書でないものは取らない。政務活動費は、種類を名乗らないリンクの
先へは引き継がない（`Kind.pass_down`。引き継ぐと、議会の頁の横の欄にある年度入りの
新着の頁の PDF まで取ってしまう）。

取得元への配慮（包括外部監査の取得と同じ）:

- 1 件ごとに間隔を空ける（既定 1.5 秒）。
- 一度取った文書は既定で 30 日は問い合わせ直さず、問い合わせるときも条件付き GET。
- 同じホストで接続を続けて切られたら、そのホストを数時間休む。

取得元から消えた文書は「消えた」と記録し、保存物は消さない。改訂された文書は、
前の版を `_archive/` へ移して残す。

    python tools/municipal_docs/scrape_docs.py --discovery work/municipal_docs/discovery.csv --code 14130 --dry-run
    python tools/municipal_docs/scrape_docs.py --discovery work/municipal_docs/discovery.csv --all --limit 20
"""

from __future__ import annotations

import argparse
import csv
import gzip
import heapq
import io
import re
import sys
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import requests

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WORK_ROOT = WORKSPACE_ROOT / "work" / "municipal_docs"
sys.path.append(str(Path(__file__).resolve().parent))
sys.path.append(str(Path(__file__).resolve().parents[1]))

from council_expense import is_other_council_document  # noqa: E402
from discover_docs import KIND_BY_KEY, KINDS, Kind, has_strong, load_homepages, names_kind  # noqa: E402
from document_crawl import (  # noqa: E402
    DEFAULT_DELAY_SECONDS,
    DEFAULT_REFRESH_DAYS,
    JST,
    MIN_TEXT_CHARS,
    Fetcher,
    SiteOwners,
    HostBlocked,
    HostGuard,
    archive_previous_version,
    doc_id_for,
    extract_docx_text,
    extract_xlsx_text,
    fetch_document,
    file_lock,
    fiscal_year,
    load_manifest,
    load_master,
    mark_missing,
    note_failure,
    note_fetched,
    now_text,
    page_links,
    page_title,
    same_organization,
    slug_for,
    sniff_document_type,
    text_document,
    write_bytes,
    write_json,
)
from pdf_text import READER, read_pdf  # noqa: E402

MANIFEST_VERSION = 1
DEFAULT_MAX_PAGES = 60
DEFAULT_MAX_DEPTH = 2
# 予算書は款ごと・会計ごとに分けて置く団体があり、10 年分で数百本、県では数千本になる（香川県 3,689 本）。
DEFAULT_MAX_DOCUMENTS = 6000
MAX_DOCUMENT_BYTES = 200 * 1024 * 1024

DOCUMENT_URL_RE = re.compile(r"\.(pdf|xlsx?|xlsm|docx?)(?:$|[?#])", re.I)
ASSET_RE = re.compile(r"\.(jpg|jpeg|png|gif|svg|css|js|ico|mp4|mp3|zip|csv|txt|rss|xml)(?:$|\?)", re.I)
# 「令和6年度予算書（PDF）」と書いてあっても、先が HTML の記事なら文書ではなく頁（熊本市・長与町・練馬区）。
HTML_PAGE_RE = re.compile(r"\.html?$", re.I)
FILE_NOTE_RE = re.compile(
    r"[（(\[［【]\s*(?:PDF|ＰＤＦ|Excel|エクセル|Word|ワード|xlsx?|docx?)[^）)\]］】]*[）)\]］】]"
    r"|(?:PDF|ＰＤＦ)\s*(?:ファイル|形式)?\s*[：:／/]?\s*[\d.,]+\s*[KMG]?B"
    r"|[（(]\s*[\d.,]+\s*(?:キロバイト|メガバイト|KB|MB)\s*[）)]",
    re.I,
)
DOWNLOAD_SCRIPT_RE = re.compile(r"/(?:dl|download|file|files|fileoutput|attach(?:ment)?)\.(?:php|aspx?|cgi|do|jsp)$", re.I)
# 種類の文書ではないもの。種類の頁に並んでいても取らない。
NOT_DOCUMENT_WORDS = (
    "様式", "記入例", "申請書", "届出書", "委任状", "チラシ", "ポスター", "アンケート", "募集",
    "入札", "公募", "Adobe", "アドビ", "Acrobat", "リーダー",
)
# 住民監査請求の頁にある、請求の手続きの資料。監査の結果ではない。
JUMIN_NOT_RESULT_WORDS = ("請求書", "手引", "手続", "Ｑ＆Ａ", "Q&A", "要綱", "陳述")
# 公報・広報紙の頁。決算の公告や予算特集の号も並ぶが、頁の種類を引き継ぐと
# 号ごとの PDF（東京都公報の「（８２～１０８ページ）」など）を丸ごと取ってしまう。
# ここでは、文書の名前が種類を名乗るものだけ取る。
GAZETTE_TITLE_RE = re.compile(r"公報|広報")
# 情報公開・個人情報保護の審査会の頁。題名に「答申」が無くても、答申と名乗る文書はこの審査会のもの（青梅市）。
REVIEW_BOARD_RE = re.compile(r"(?:情報公開|個人情報|公文書)[^。\n]{0,20}審査会")
YEAR_LABEL_RE = re.compile(r"(令和|平成|R|H)\s*[0-9０-９元]+\s*年度?|20[0-9]{2}\s*年度?|[0-9]{4}年度")
# 年度のほかに「分」「版」くらいしか無いリンク文字（「令和5年度」「2024年度分」）。
YEAR_ONLY_REST_RE = re.compile(r"^[\s　・:：()（）［］\[\]【】]*(?:分|版|の分)?[\s　・:：()（）［］\[\]【】]*$")


@dataclass
class Seed:
    kind: str
    url: str
    confidence: str


@dataclass
class Candidate:
    url: str
    label: str
    page_url: str
    heading: str
    page_title: str
    kind: str


@dataclass
class RunResult:
    slug: str
    pages: int = 0
    found: int = 0
    downloaded: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped_recent: int = 0
    failed: int = 0
    # 載っている頁のリンクが切れている（404・410、または 200 で「見つかりません」の頁）。取得元の側の話で、やり直しても取れない。
    dead_links: int = 0
    needs_ocr: int = 0
    missing: int = 0
    skipped: int = 0
    seeds_opened: int = 0
    kinds: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    status: str = "ok"


def strip_file_note(label: str) -> str:
    return re.sub(r"\s+", " ", FILE_NOTE_RE.sub("", label or "")).strip()


def is_document_link(url: str, label: str) -> bool:
    path = urlsplit(url).path
    if DOCUMENT_URL_RE.search(path):
        return True
    if ASSET_RE.search(path) or HTML_PAGE_RE.search(path):
        return False
    if FILE_NOTE_RE.search(label or ""):
        return True
    return bool(DOWNLOAD_SCRIPT_RE.search(path)) and bool(re.search(r"PDF|ＰＤＦ", label or "", re.I))


def kind_named(text: str) -> str:
    """文字が名乗る種類。複数なら最初のもの、無ければ空。"""
    for kind in KINDS:
        if names_kind(kind, text):
            return kind.key
    return ""


def classify_document(label: str, url: str, heading: str, title: str, page_kind: str) -> str:
    """文書の種類。取らないものは空。"""
    clean = strip_file_note(label)
    if any(word in clean for word in NOT_DOCUMENT_WORDS):
        return ""
    kind = kind_named(clean)
    if not kind and "答申" in clean and REVIEW_BOARD_RE.search(f"{heading} {title}"):
        kind = "toshin"
    named = bool(kind)
    kind = kind or kind_named(heading) or kind_named(title) or page_kind
    if not kind:
        return ""
    if kind in ("yosan", "kessan") and not named and GAZETTE_TITLE_RE.search(clean):
        # 予算特集の号の「広報もがみ 全ページ」。見出しが予算でも、予算書ではない（政務活動費の「広聴広報費」は別）。
        return ""
    spec = KIND_BY_KEY[kind]
    text = f"{clean} {heading}"
    # 種類の頁にあっても、別のものと名乗る文書（決算の頁の健全化判断比率など）は取らない。
    if any(word in clean for word in spec.negative) and not has_strong(spec, clean):
        return ""
    if kind == "jumin_kansa" and any(word in clean for word in JUMIN_NOT_RESULT_WORDS):
        return ""
    if kind == "seimu" and is_other_council_document((clean, heading, title), (url,)):
        return ""
    if kind == "toshin":
        # 答申の頁には諮問の状況・委員名簿・運営状況なども並ぶ。答申と名乗るものだけ。
        if "答申" not in text and not re.search(r"第\s*[0-9０-９]+\s*号", clean):
            return ""
    return kind


def page_kind_for(title: str, via_kind: str) -> str:
    """頁の種類。題名が名乗る種類、無ければ来たリンクの種類（公報・広報の頁は引き継がない）。"""
    return kind_named(title) or ("" if GAZETTE_TITLE_RE.search(title) else via_kind)


def is_year_only(label: str) -> bool:
    clean = strip_file_note(label)
    return bool(YEAR_LABEL_RE.search(clean)) and bool(YEAR_ONLY_REST_RE.match(YEAR_LABEL_RE.sub("", clean)))


def under_kind_url(url: str, page_kind: str) -> bool:
    """引き継がない種類の頁から、URL が種類を名乗る頁（神戸市の会派ごとの頁 `seimukatudouhi/netr07/…`）へのリンクか。"""
    spec = KIND_BY_KEY.get(page_kind)
    if not spec or spec.pass_down or not spec.url_strong:
        return False
    return bool(re.search(spec.url_strong, urlsplit(url).path, re.I))


def next_page_kind(label: str, page_kind: str, url: str = "") -> str:
    """リンクの先の頁へ渡す種類。リンク文字が名乗る種類、無ければ今の頁の種類。"""
    named = kind_named(strip_file_note(label))
    if named or not page_kind:
        return named
    if KIND_BY_KEY[page_kind].pass_down or is_year_only(label) or under_kind_url(url, page_kind):
        return page_kind
    return ""


def descend_priority(label: str, url: str, page_kind: str) -> int:
    """起点の頁から降りる価値。0 以下は降りない。"""
    clean = strip_file_note(label)
    if not clean or any(word in clean for word in NOT_DOCUMENT_WORDS):
        return 0
    if kind_named(clean):
        return 100
    if under_kind_url(url, page_kind):
        # 会派・議員の名前だけのリンク。
        return 70
    if (page_kind and KIND_BY_KEY[page_kind].pass_down and FILE_NOTE_RE.search(label)
            and HTML_PAGE_RE.search(urlsplit(url).path)):
        # 種類の頁の「歳入（PDF：1MB）」のリンクの先が、PDF を 1 本置いた記事のことがある。
        return 65
    if page_kind and YEAR_LABEL_RE.search(clean):
        # 種類の頁の「令和5年度」「過去の年度」へのリンク。
        return 60
    if page_kind and any(word in clean for word in ("過去", "バックナンバー", "一覧", "以前", "アーカイブ")):
        return 50
    return 0


def load_seeds(path: Path, confidences: set[str], owners: SiteOwners | None = None) -> dict[str, list[Seed]]:
    """探索の CSV から、自治体ごとの起点を読む。候補の列の頁も起点に加える。

    owners を渡すと、別の自治体のサイトの頁を起点から外す。
    """
    seeds: dict[str, list[Seed]] = defaultdict(list)
    with io.open(path, encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            code = str(row.get("jis_code", "")).strip()
            kind = str(row.get("kind", "")).strip()
            confidence = str(row.get("confidence", "")).strip()
            if not code or kind not in KIND_BY_KEY:
                continue
            urls: list[tuple[str, str]] = []
            if confidence == "low" and any(word in str(row.get("title", "")) for word in KIND_BY_KEY[kind].negative):
                # 「決算特別委員会」の会議結果など、別のものと名乗る頁。
                continue
            if confidence in confidences and row.get("url"):
                urls.append((str(row["url"]).strip(), confidence))
            for item in str(row.get("candidates", "")).split(" ; "):
                parts = item.split("|")
                if len(parts) >= 3 and parts[0] in confidences:
                    urls.append((parts[-1].strip(), parts[0]))
            for url, level in urls:
                if url and owners is not None and owners.belongs_to_other(url, code):
                    continue
                if url and not any(seed.url == url and seed.kind == kind for seed in seeds[code]):
                    seeds[code].append(Seed(kind=kind, url=url, confidence=level))
    return seeds


SEED_PRIORITY = {"high": 1000, "medium": 900, "low": 800}


def collect_candidates(fetcher: Fetcher, seeds: list[Seed], *, max_pages: int, max_depth: int,
                       result: RunResult) -> list[Candidate]:
    """起点の頁から辿って、取る文書の候補を集める。開く頁は max_pages まで。"""
    page_limit = result.pages + max_pages
    order = 0
    # (-優先度, 順番, URL, 深さ, 来た頁の種類, 起点のホスト)
    queue: list[tuple[int, int, str, int, str, str]] = []
    for seed in seeds:
        order += 1
        host = (urlsplit(seed.url).hostname or "").lower()
        # low は「財政状況」「監査」など、入口までは来たが種類の頁とは言い切れない頁。種類を引き継がず、
        # リンク文字・見出し・頁の題名が種類を名乗る文書と頁だけを拾う。
        heapq.heappush(queue, (-SEED_PRIORITY.get(seed.confidence, 800), order, seed.url, 0,
                               "" if seed.confidence == "low" else seed.kind, host))
    queued = {seed.url for seed in seeds}
    visited: set[str] = set()
    candidates: dict[str, Candidate] = {}
    while queue and result.pages < page_limit:
        _priority, _order, url, depth, via_kind, base_host = heapq.heappop(queue)
        if url in visited:
            continue
        visited.add(url)
        try:
            fetched = fetcher.html(url)
        except HostBlocked as exc:
            # 休んでいるホストの頁だけを飛ばす。別のホストの起点と頁は続ける。
            result.status = "host_blocked"
            message = f"ホストを休止中: {exc}"
            if message not in result.errors:
                result.errors.append(message)
            continue
        except requests.RequestException as exc:
            result.pages += 1
            result.errors.append(f"page {url}: {type(exc).__name__}")
            continue
        result.pages += 1
        if fetched is None:
            continue
        if depth == 0:
            result.seeds_opened += 1
        final_url, html = fetched
        visited.add(final_url)
        title = page_title(html)
        page_kind = page_kind_for(title, via_kind)
        for link in page_links(final_url, html):
            link_host = (urlsplit(link.url).hostname or "").lower()
            if not same_organization(base_host, link_host):
                continue
            if is_document_link(link.url, link.label):
                kind = classify_document(link.label, link.url, link.heading, title, page_kind)
                if not kind:
                    result.skipped += 1
                    continue
                candidates.setdefault(link.url, Candidate(
                    url=link.url, label=link.label, page_url=final_url,
                    heading=link.heading, page_title=title, kind=kind,
                ))
                continue
            if depth >= max_depth or link.url in visited or link.url in queued:
                continue
            priority = descend_priority(link.label, link.url, page_kind)
            if priority <= 0:
                continue
            next_kind = next_page_kind(link.label, page_kind, link.url)
            if page_kind and not next_kind:
                # 引き継がない種類の頁から、種類を名乗らないリンクの先へは行かない。
                continue
            order += 1
            queued.add(link.url)
            heapq.heappush(queue, (-priority, order, link.url, depth + 1, next_kind, base_host))
    return list(candidates.values())


class NotADocument(ValueError):
    """文書のアドレスで、200 のまま「見つかりません」の頁や空の中身が返った。"""


def check_document_response(response, raw: bytes) -> None:
    file_type = sniff_document_type(raw, response.url, response.headers.get("Content-Type", ""),
                                    response.headers.get("Content-Disposition", ""))
    if file_type not in ("pdf", "xlsx", "xlsm", "xls", "docx", "doc"):
        raise NotADocument(f"文書ではない応答: {response.headers.get('Content-Type', '')!r}")


def text_length(body: str) -> int:
    """本文の字数。改頁文字は数えない（画像だけの 300 頁の PDF が「文字あり」にならないように）。"""
    return len(body) - body.count("\f")


def extract_text(raw: bytes, file_type: str) -> tuple[str, int]:
    if file_type == "pdf":
        # 頁は改頁文字でつなぐ。検索で「何頁に当たったか」を出すため（空行でつなぐと番号が分からなくなる）。
        result = read_pdf(raw)
        # 文字の化けた頁が多ければ、文字なしとして OCR に回す。
        return "" if result.mostly_garbled else result.body, len(result.pages)
    if file_type in ("xlsx", "xlsm"):
        return extract_xlsx_text(raw)
    if file_type == "docx":
        body = extract_docx_text(raw)
        return body, 1 if body else 0
    return "", 0


# 向こうの混雑や回線で起きる失敗。その自治体の最後にもう一度だけ試す。
TRANSIENT_ERRORS = (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError)
# 途中で止められても取った分が台帳に残るように、この本数を取るごとに manifest を書く。
CHECKPOINT_EVERY = 100
OCR_KEYS = ("text_status", "text_file", "text_chars", "text_source", "ocr_at")


def is_transient(error: Exception | None) -> bool:
    return isinstance(error, TRANSIENT_ERRORS) and not isinstance(error, requests.exceptions.SSLError)


def is_dead_link(error: Exception | None) -> bool:
    if isinstance(error, NotADocument):
        # 羽幌町・富良野市・大仙市など。404 と同じで、やり直しても取れない（2026-12-25 に 31 件）。
        return True
    return isinstance(error, requests.HTTPError) and str(error) in ("HTTP 404", "HTTP 410")


def carry_ocr_results(documents: dict[str, dict], saved: dict[str, dict]) -> int:
    """取得の間に OCR（`ocr_docs.py`）が書いた本文の印を、これから書く台帳に引き継ぐ。"""
    carried = 0
    for doc_id, current in saved.items():
        entry = documents.get(doc_id)
        if not isinstance(entry, dict) or not isinstance(current, dict):
            continue
        if (entry.get("text_status") == "needs_ocr" and current.get("text_status") == "ok"
                and current.get("text_source") and entry.get("sha256") == current.get("sha256")):
            entry.update({key: current[key] for key in OCR_KEYS if key in current})
            carried += 1
    return carried


def scrape_one(code: str, slug: str, name: str, seeds: list[Seed], fetcher: Fetcher, work_root: Path, *,
               dry_run: bool = False, **options) -> RunResult:
    """1 自治体を取る。同じ自治体を別の取得が扱っている間は手を出さない。"""
    if dry_run:
        return scrape_locked(code, slug, name, seeds, fetcher, work_root, dry_run=True, **options)
    with file_lock(work_root / slug, "scrape", wait=False) as held:
        if not held:
            return RunResult(slug=slug, status="busy", errors=["別の取得が同じ自治体を扱っている"])
        return scrape_locked(code, slug, name, seeds, fetcher, work_root, **options)


def scrape_locked(code: str, slug: str, name: str, seeds: list[Seed], fetcher: Fetcher, work_root: Path, *,
               max_pages: int = DEFAULT_MAX_PAGES, max_depth: int = DEFAULT_MAX_DEPTH,
               max_documents: int = DEFAULT_MAX_DOCUMENTS, refresh_days: int = DEFAULT_REFRESH_DAYS,
               dry_run: bool = False, max_fetch: int = 0, kinds: set[str] | None = None) -> RunResult:
    work_dir = work_root / slug
    result = RunResult(slug=slug)
    started_at = now_text()
    manifest = load_manifest(work_dir)
    documents: dict[str, dict] = dict(manifest.get("documents") or {})
    if kinds:
        seeds = [seed for seed in seeds if seed.kind in kinds]
    # 頁の上限は種類ごと。4 種類で取り合うと、予算の頁で使い切って決算に番が来ない
    # （川崎市の決算書が 0 件だった）。
    merged: dict[str, Candidate] = {}
    for kind in KIND_BY_KEY:
        kind_seeds = [seed for seed in seeds if seed.kind == kind]
        if not kind_seeds:
            continue
        for candidate in collect_candidates(fetcher, kind_seeds, max_pages=max_pages,
                                            max_depth=max_depth, result=result):
            merged.setdefault(candidate.url, candidate)
    candidates = list(merged.values())
    if kinds:
        candidates = [candidate for candidate in candidates if candidate.kind in kinds]
    result.found = len(candidates)
    if len(candidates) > max_documents:
        result.status = "too_many_documents"
        result.errors.append(f"候補が {len(candidates)} 件あり上限 {max_documents} を超えたため取得しません")
        candidates = []

    for candidate in candidates:
        result.kinds[candidate.kind] = result.kinds.get(candidate.kind, 0) + 1
    # 新しい年度から扱う。取得件数を絞ったときに最新の文書が残るように。
    candidates.sort(key=lambda c: fiscal_year(c.label, c.heading, c.page_title, c.url)[0] or 0, reverse=True)
    listed_ids = {doc_id_for(c.url) for c in candidates}
    if max_fetch > 0:
        candidates = candidates[:max_fetch]

    if dry_run:
        for candidate in candidates:
            year, _ = fiscal_year(candidate.label, candidate.heading, candidate.page_title, candidate.url)
            print(f"  {candidate.kind:12s} [{year or '----'}] {strip_file_note(candidate.label)[:50]} "
                  f"<{candidate.url}>", flush=True)
        return result

    def save(status: str) -> None:
        with file_lock(work_dir, "manifest"):
            carry_ocr_results(documents, load_manifest(work_dir).get("documents") or {})
            write_json(work_dir / "manifest.json", {
                "version": MANIFEST_VERSION,
                "slug": slug,
                "jis_code": code,
                "name": name,
                # 種類を絞った回（政務活動費だけ、など）でも、ほかの種類の起点は残す。
                "seeds": [seed.__dict__ for seed in seeds] + [
                    item for item in manifest.get("seeds") or []
                    if kinds and isinstance(item, dict) and item.get("kind") not in kinds
                ],
                "updated_at": now_text(),
                "last_run": {
                    "started_at": started_at,
                    "finished_at": now_text(),
                    "status": status,
                    "pages": result.pages,
                    "found": result.found,
                    "kinds": result.kinds,
                    "downloaded": result.downloaded,
                    "updated": result.updated,
                    "unchanged": result.unchanged,
                    "skipped_recent": result.skipped_recent,
                    "failed": result.failed,
                    "dead_links": result.dead_links,
                    "needs_ocr": result.needs_ocr,
                    "missing": result.missing,
                    "skipped_links": result.skipped,
                    "errors": result.errors[:50],
                },
                "documents": dict(sorted(documents.items())),
            })

    now = datetime.now(JST)
    seen_ids: set[str] = set()
    not_documents: list[str] = []
    pending = deque((candidate, False) for candidate in candidates)
    saved_at = 0
    while pending:
        candidate, retried = pending.popleft()
        doc_id = doc_id_for(candidate.url)
        seen_ids.add(doc_id)
        entry = dict(documents.get(doc_id) or {})
        year, year_label = fiscal_year(candidate.label, candidate.heading, candidate.page_title, candidate.url)
        title = strip_file_note(candidate.label) or strip_file_note(candidate.heading) or candidate.page_title
        entry.update({
            "source_url": candidate.url,
            "page_url": candidate.page_url,
            "page_title": candidate.page_title,
            "heading": candidate.heading,
            "title": title,
            "fiscal_year": year,
            "year_label": year_label,
            "kind": candidate.kind,
        })
        entry.setdefault("first_seen_at", now_text())
        entry.pop("missing_since", None)
        try:
            fetched = fetch_document(
                fetcher, candidate.url, entry, work_dir, now=now, refresh_days=refresh_days,
                max_bytes=MAX_DOCUMENT_BYTES, check=check_document_response,
            )
        except HostBlocked as exc:
            # 休ませるのはそのホストの文書だけ。北斗市は、つながらない古い ftp. のホストが
            # 先に来て、本体のサイトの文書まで 1 本も取りに行かずに終わっていた。
            result.status = "host_blocked"
            message = f"ホストを休止中: {exc}"
            if message not in result.errors:
                result.errors.append(message)
            documents[doc_id] = entry
            continue
        if fetched.state == "recent":
            result.skipped_recent += 1
            documents[doc_id] = entry
            continue
        if fetched.state == "not_modified":
            entry["checked_at"] = now_text()
            result.unchanged += 1
            documents[doc_id] = entry
            continue
        if fetched.state == "failed":
            if not retried and is_transient(fetched.error):
                pending.append((candidate, True))
                continue
            note_failure(entry, fetched.error)
            if is_dead_link(fetched.error):
                result.dead_links += 1
                if isinstance(fetched.error, NotADocument):
                    not_documents.append(candidate.url)
                documents[doc_id] = entry
                continue
            result.failed += 1
            result.errors.append(f"{candidate.url}: {type(fetched.error).__name__}")
            documents[doc_id] = entry
            continue

        raw = fetched.raw
        sha256, same = note_fetched(entry, fetched)
        if same:
            result.unchanged += 1
            documents[doc_id] = entry
            continue
        headers = fetched.headers or {}
        file_type = sniff_document_type(raw, candidate.url, headers.get("Content-Type", ""),
                                        headers.get("Content-Disposition", "")) or "bin"
        had_previous = bool(fetched.file_ok and entry.get("sha256"))
        if had_previous:
            archive_previous_version(work_dir, entry)
        relative_file = f"source/{doc_id}.{file_type}"
        relative_text = f"text/{doc_id}.txt.gz"
        write_bytes(work_dir / relative_file, raw)
        try:
            body, pages = extract_text(raw, file_type)
        except Exception as exc:  # 壊れた文書でも保存物は残す
            body, pages = "", 0
            entry["text_error"] = f"{type(exc).__name__}: {exc}"[:200]
        entry.update({
            "file": relative_file,
            "file_type": file_type,
            "sha256": sha256,
            "bytes": len(raw),
            "content_type": headers.get("Content-Type", ""),
            "fetched_at": now_text(),
            "pages": pages,
            "text_chars": text_length(body),
        })
        # 前の版を OCR した印。中身が変わったので消す。
        entry.pop("text_source", None)
        entry.pop("ocr_at", None)
        entry.pop("garbled_pages", None)
        if file_type == "pdf":
            entry["text_reader"] = READER
        if text_length(body) >= MIN_TEXT_CHARS:
            write_bytes(work_dir / relative_text, gzip.compress(text_document(entry, body).encode("utf-8")))
            entry["text_file"] = relative_text
            entry["text_status"] = "ok"
        else:
            entry["text_file"] = ""
            entry["text_status"] = "needs_ocr" if file_type == "pdf" and pages else "unreadable"
            result.needs_ocr += 1 if file_type == "pdf" and pages else 0
        if had_previous:
            result.updated += 1
        else:
            result.downloaded += 1
        documents[doc_id] = entry
        if result.downloaded + result.updated - saved_at >= CHECKPOINT_EVERY:
            saved_at = result.downloaded + result.updated
            save("running")

    answered = result.downloaded + result.updated + result.unchanged
    if len(not_documents) >= 5 and len(not_documents) > answered:
        # どのファイルにも頁が返るのは、切れたリンクではなく、締め出しか工事中。
        result.dead_links -= len(not_documents)
        result.failed += len(not_documents)
        result.errors += [f"{url}: {NotADocument.__name__}" for url in not_documents]

    # 見つからなくなった文書。起点が 1 つも開けなかった回は判断しない。起点に無い種類
    # （予算・決算の CSV だけで流した回の政務活動費など）は見に行っていないので、消えたと言わない。
    if result.status == "ok" and result.seeds_opened and not kinds:
        walked = {seed.kind for seed in seeds}
        result.missing += len(mark_missing(
            {doc_id: entry for doc_id, entry in documents.items() if entry.get("kind") in walked},
            seen_ids | listed_ids))
    if not result.seeds_opened and result.status == "ok":
        result.status = "seeds_unreachable"
    elif result.failed and result.status == "ok":
        result.status = "partial"

    save(result.status)
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="予算書・決算書・住民監査請求・情報公開審査会の答申・政務活動費を取得して保存する。")
    parser.add_argument("--discovery", required=True, nargs="+",
                        help="discover_docs.py の結果 CSV（複数可。種類ごとに探した CSV をまとめて使う）")
    parser.add_argument("--confidence", default="high,medium,low",
                        help="起点にする確信度のカンマ区切り。low の頁からは、種類を名乗る文書と頁だけを拾う")
    parser.add_argument("--code", action="append", default=[], help="自治体コード（複数可）")
    parser.add_argument("--all", action="store_true", help="起点のある全自治体")
    parser.add_argument("--kinds", default="", help="取る種類のカンマ区切り（既定は全部）")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--workers", type=int, default=4, help="同時に扱う自治体数（別ホストなので分散する）")
    parser.add_argument("--out-dir", default="", help=f"保存先（既定 {DEFAULT_WORK_ROOT}）")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY_SECONDS, help="1 件ごとの間隔（秒、1 以上）")
    parser.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES, help="1 自治体・1 種類で開く頁の上限")
    parser.add_argument("--max-depth", type=int, default=DEFAULT_MAX_DEPTH, help="起点から降りる階層")
    parser.add_argument("--max-documents", type=int, default=DEFAULT_MAX_DOCUMENTS)
    parser.add_argument("--refresh-days", type=int, default=DEFAULT_REFRESH_DAYS)
    parser.add_argument("--dry-run", action="store_true", help="候補を表示するだけで取らない")
    parser.add_argument("--max-fetch", type=int, default=0, help="1 自治体で扱う文書の数（試験用、0 は無制限）")
    parser.add_argument("--summary-json", default="", help="実行結果の要約を書き出す先")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    confidences = {v.strip() for v in args.confidence.split(",") if v.strip()}
    seeds: dict[str, list[Seed]] = defaultdict(list)
    owners = SiteOwners(load_homepages())
    for path in args.discovery:
        for code, items in load_seeds(Path(path), confidences, owners).items():
            for seed in items:
                if not any(seed.url == old.url and seed.kind == old.kind for old in seeds[code]):
                    seeds[code].append(seed)
    if args.code:
        codes = [code for code in args.code if code in seeds]
    elif args.all:
        codes = sorted(seeds)
    else:
        print("--code か --all を指定してください。", file=sys.stderr)
        return 2
    codes = codes[args.offset:]
    if args.limit > 0:
        codes = codes[: args.limit]
    if not codes:
        print("起点のある自治体がありません。", file=sys.stderr)
        return 2
    kinds = {k.strip() for k in args.kinds.split(",") if k.strip()} or None
    master = load_master()
    work_root = Path(args.out_dir) if args.out_dir else DEFAULT_WORK_ROOT
    work_root.mkdir(parents=True, exist_ok=True)
    guard = HostGuard(work_root)

    def run(code: str) -> tuple[str, str, RunResult]:
        row = master.get(code, {})
        slug = slug_for(code, row)
        name = str(row.get("full_name") or row.get("name") or code)
        fetcher = Fetcher(session=requests.Session(), guard=guard, delay=max(1.0, float(args.delay)))
        try:
            result = scrape_one(code, slug, name, seeds[code], fetcher, work_root,
                                max_pages=args.max_pages, max_depth=args.max_depth,
                                max_documents=args.max_documents, refresh_days=args.refresh_days,
                                dry_run=args.dry_run, max_fetch=args.max_fetch, kinds=kinds)
        except Exception as exc:  # 1 団体の失敗で全体を止めない
            result = RunResult(slug=slug, status="error", errors=[f"{type(exc).__name__}: {exc}"])
        finally:
            fetcher.session.close()
        return slug, name, result

    summary: list[dict] = []
    worst = 0
    with ThreadPoolExecutor(max_workers=max(1, args.workers if not args.dry_run else 1)) as pool:
        futures = [pool.submit(run, code) for code in codes]
        for index, future in enumerate(as_completed(futures), 1):
            slug, name, result = future.result()
            kinds_text = " ".join(f"{key}{value}" for key, value in sorted(result.kinds.items()))
            print(f"[{index}/{len(codes)}] {slug} {name} -> {result.status} 頁{result.pages} 候補{result.found} "
                  f"({kinds_text}) 取得{result.downloaded} 更新{result.updated} 変化なし{result.unchanged} "
                  f"失敗{result.failed} リンク切れ{result.dead_links} OCR待ち{result.needs_ocr} 消えた{result.missing}", flush=True)
            for error in result.errors[:3]:
                print(f"     {error}", flush=True)
            summary.append({**result.__dict__, "name": name})
            if result.status != "ok":
                worst = 1
    if args.summary_json:
        write_json(Path(args.summary_json), {"generated_at": now_text(), "results": summary})
    print(f"[DONE] 自治体 {len(codes)}", flush=True)
    return worst


if __name__ == "__main__":
    raise SystemExit(main())
