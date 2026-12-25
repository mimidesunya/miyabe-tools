#!/usr/bin/env python3
"""自治体サイト上の PDF 会議録を汎用的に収集するスクレイパ（system_type=独自 向け）。

会議録の長い裾野は「自治体 CMS 上に置かれた PDF 会議録」で占められる。site-gikai-pdf
（/uploaded/attachment/ 等の特定 CMS 前提）と違い、ここでは入口 URL から同一ドメインを
浅く BFS クロールし、会議録らしいページを辿って .pdf を拾う汎用版。

ダウンロード・本文抽出(pypdf)・出力命名・resume・state は kami_city_pdf と
gijiroku_planning/gijiroku_storage の実装を再利用する。ここでの新規部分は
「汎用クロール＋任意 .pdf 収集」だけ。

知見/落とし穴:
- index builder(choose_minutes_source_files)は downloads_dir の .txt/.html/.htm
  しか読まない。**PDF は必ずテキスト抽出して .txt(.gz) で保存する**こと
  （PDF をそのまま置いても検索インデックスに入らない）。composed_minutes_text +
  gijiroku_storage.write_text がこれを担う。
- Word から書き出した RTF で会議の文書を配る取得元がある（菊陽町）。.rtf も
  PDF と同じく候補として拾い、本文を取り出して .txt(.gz) で保存する（rtf_text）。
- 汎用クロールは議会サイト上の議案・資料・広報・表紙 PDF にも当たる。
  会議録らしいページを辿ったうえで、採用直前に題名と本文を見て会議録でない
  ものを落とす。既に索引された分は、同じ判定を classify_doc_type から呼ぶ。
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import time
from collections import deque
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

SCRAPER_DIR = Path(__file__).resolve().parent
MODULE_DIR = SCRAPER_DIR.parent
sys.path.append(str(MODULE_DIR))
sys.path.append(str(SCRAPER_DIR))
import gijiroku_planning  # noqa: E402
import gijiroku_storage  # noqa: E402
import gijiroku_targets  # noqa: E402
import second_sources  # noqa: E402

# 取得・本文抽出・出力命名・state は kami_city_pdf の実装をそのまま再利用する
# （site-gikai-pdf でも共有しているロジック。重複実装を避ける）。
from kami_city_pdf import (  # noqa: E402
    DEFAULT_USER_AGENT,
    PdfMeetingItem,
    attachment_id,
    clean_pdf_label,
    emit_progress,
    extract_year_info,
    fetch_failure_reason,
    fetch_status_code,
    looks_like_attachment_pdf,
    looks_like_generic_minutes_page,
    NonHtmlResponse,
    normalize_href,
    YEAR_ONLY_ANCHOR_RE,
    now_ts,
    page_base_url,
    page_title,
    process_pdf_meeting_plan,
    request_text,
)
import gikai_pdf_sites  # noqa: E402
import second_source_rules  # noqa: E402

try:
    import minutes_kind
except ModuleNotFoundError:  # pragma: no cover
    from tools.gijiroku import minutes_kind

ASSET_SUFFIXES = (
    ".pdf", ".rtf", ".jpg", ".jpeg", ".png", ".gif", ".zip", ".doc", ".docx",
    ".xls", ".xlsx", ".ppt", ".pptx", ".css", ".js", ".ico", ".mp4", ".mp3",
)
# 本文を取り出せる文書の拡張子。RTF は Word から書き出した会議の文書で使われる
# （菊陽町）。ページとして開くと HTML でないので「開けなかったページ」に数えられ、
# 自治体ごとエラー停止になっていた（57 件）。PDF と同じく候補として拾う。
DOCUMENT_SUFFIXES = (".pdf", ".rtf")


def is_document_url(url: str) -> bool:
    return urlsplit(url).path.lower().endswith(DOCUMENT_SUFFIXES)


def crawl_key(url: str) -> str:
    """辿ったページと候補の重複を見る鍵。http と https の違いだけなら同じ。"""
    return gijiroku_storage.scheme_neutral_url(url)


# リンク文字列末尾の「[PDF｜297.3KB]」「（PDF：1.2MB）」等のファイル種別/サイズ注記。
# 括弧の外に出した「PDF(26KB)」（湧別町）は残る。ここを変えると題名が変わり、
# 題名から作る保存名も変わって、取得済みの会議録を別名でもう一度保存してしまう。
PDF_ANNOTATION_RE = re.compile(
    r"\s*[\[\(（［]\s*PDF\s*[^\]\)）］]*[\]\)）］]\s*$",
    re.IGNORECASE,
)


def clean_label(text: str) -> str:
    label = clean_pdf_label(text)
    prev = None
    while label and label != prev:
        prev = label
        label = PDF_ANNOTATION_RE.sub("", label).strip()
    return label


# 1 自治体あたりに開くページ数の上限。
#
# 200 では足りていなかった。実測（2026-09-17）: 美唄市は 225 ページで歩き切り、
# 会議録 534 件 → 626 件。富良野市は 371 ページで 715 件 → 1,595 件。どちらも
# 上限を外すと最後まで歩けており、200 が途中で切っていただけだった。
# 本番では 40 自治体がこの上限で止まっている。
DEFAULT_MAX_PAGES = 600
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="汎用 自治体サイト PDF 会議録スクレイパ")
    parser.add_argument("--slug", required=True, help="対象自治体 slug")
    parser.add_argument("--max-meetings", type=int, default=0, help="処理するPDF件数上限（0 は無制限）")
    parser.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES, help="クロールするページ数上限")
    parser.add_argument("--max-depth", type=int, default=3, help="入口からのリンク追跡の深さ上限")
    parser.add_argument("--delay-seconds", type=float, default=1.5, help="PDFアクセス間の待機秒数")
    parser.add_argument("--timeout-ms", type=int, default=10_000, help="HTTPタイムアウト（ミリ秒）")
    parser.add_argument("--no-resume", action="store_true", help="既存の保存結果を無視して取り直す")
    return parser


# 会議録を「令和8年」のように年だけのリンクで年度別に分ける取得元がある
# （河内町など）。リンク文字列にも URL にも会議録を示す語が無いので通常の
# 判定では 1 段目で行き止まりになる。入口 URL は台帳にその自治体の会議録の
# 入口として登録されたものなので、そこに並ぶ年リンクだけは会議録の年度別
# ページとみなして辿る。2 段目より深くは通常どおり判定する。
#
# 年の書き方は取得元でばらつくので、判定は kami_city_pdf と共有する。
# 元号だけを見ていたころは、西暦（岐南町）と元号の略記（東峰村）で
# 1 件も見つけられなかった。
YEAR_ONLY_LINK = YEAR_ONLY_ANCHOR_RE
# 年の棚を「令和8年 会議結果」と名づけ、その中に会議録の PDF を置く取得元がある（月形町）。
# 結果の一覧の PDF は題名と本文で落とすので、入口からたどるだけなら混ざらない。
YEAR_RESULTS_LINK = re.compile(r"^\s*(?:令和|平成)\s*[0-9０-９元]+\s*年度?\s*会議結果\s*$")


def is_year_shelf_link(label: str) -> bool:
    """入口の頁にある、年の棚へのリンクか。"""
    return bool(YEAR_ONLY_LINK.match(label) or YEAR_RESULTS_LINK.match(label))


# 舟橋村は定例会ごとに「〔目次から見る〕」と「〔質問者から見る〕」の 2 通りで
# 同じ会議録を見せる。質問者の側の PDF は、第 N 号の一般質問を議員ごとに切り出した
# 抜き出しで、題名は議員名だけ、本文に開催日も無い。同じ本文が検索に 2 回出て
# いた（655 件のうち 387 件）。目次の側も並んでいるときだけ、質問者の側を落とす。
# 質問者別しか載せない取得元では、それが一般質問の唯一の会議録なので落とさない。
QUESTIONER_VIEW_LINK = re.compile(r"質問者から見る")
TOC_VIEW_LINK = re.compile(r"目次から見る")


def meta_refresh_target(soup: BeautifulSoup) -> str:
    """`<meta http-equiv="refresh">` の飛び先。すぐ飛ぶものだけを返す。

    熊本・佐賀の自治体に多い CMS は、棚（`/gikai/list01104.html`）の記事が 1 件だけの
    とき、棚の頁を開くと記事へ飛ばす。有田町の「会議録・定例会」の年の棚は全部この形で、
    飛び先を見ないと空の棚に見えていた（2026-12-25）。
    """
    for meta in soup.find_all("meta", attrs={"http-equiv": re.compile(r"^refresh$", re.I)}):
        match = REFRESH_CONTENT_RE.match(str(meta.get("content") or ""))
        if match and int(match.group(1)) <= 5:
            return normalize_href(match.group(2))
    return ""


REFRESH_CONTENT_RE = re.compile(r"\s*(\d+)\s*[;,]\s*url\s*=\s*(\S.*)$", re.I)


def _is_followable_html(start_netloc: str, url: str) -> bool:
    parts = urlsplit(url)
    if parts.netloc != start_netloc:
        return False
    return not parts.path.lower().endswith(ASSET_SUFFIXES)


def crawl_pdf_items(
    session: requests.Session,
    start_url: str,
    *,
    timeout_ms: int,
    max_pages: int,
    max_depth: int,
    walk: dict | None = None,
    rule: gikai_pdf_sites.SiteRule | None = None,
) -> list[PdfMeetingItem]:
    """入口から辿って PDF を集める。

    `walk` を渡すと、開けなかったページ数と、ページ数の上限に当たったかを
    控える。どちらもその先の会議録が見えなくなるのに、黙って捨てていた。

    `rule` を渡すと、辿るリンク・採る文書・題名の組み方をその自治体の決まりに任せる。
    """
    start_netloc = urlsplit(start_url).netloc
    # 辿ったページと候補は `crawl_key` で重複を見る。舟橋村は同じ目次と会議録を
    # http と https の両方のリンクで載せていて、同じ PDF を 2 回取りに行っていた。
    visited: set[str] = set()
    queue: deque[tuple[str, int]] = deque([(start_url, 0)])
    items: dict[str, PdfMeetingItem] = {}
    missed: list[str] = []
    # 開けなかった理由ごとの件数と例。URL だけでは、時間切れなのか、断られたのか、
    # 文字コードで読めなかったのかを後から切り分けられなかった。
    missed_reasons: dict[str, int] = {}
    missed_details: list[str] = []
    # 取得元でリンクが切れていたページ。取得元の書き損じ（`23478html`）や
    # 消えたページで、こちらが開き損ねたのではない。
    dead: list[str] = []
    dropped_by_key: dict[str, tuple[str, str]] = {}
    # 深さの上限で辿るのをやめたリンク。その先の会議録は見えていない。
    depth_capped = 0
    # ページとして辿ったリンクの文字列と、見つけたページ。開いたら PDF だったときに使う。
    link_context: dict[str, tuple[str, str, str, str, int | None]] = {}
    # 目次の見方と並んでいた「質問者から見る」のページ。ここの PDF は抜き出し。
    questioner_views: set[str] = set()
    # 自治体ごとの決まりで辿るとき、そこまでのリンクが名乗った年（「令和8年」の棚など）。
    shelves: dict[str, str] = {}
    if rule is not None:
        queue.extend((entry, 0) for entry in rule.entry_urls)

    def add_site_documents(soup: BeautifulSoup, url: str, base_url: str, title: str) -> None:
        documents, skipped = gikai_pdf_sites.page_documents(
            rule,
            soup,
            base_url,
            shelf=shelves.get(crawl_key(url), ""),
            is_document=lambda link, text: is_document_url(link) or looks_like_attachment_pdf(link, text),
        )
        for link in skipped:
            dropped_by_key.setdefault(crawl_key(link), (link, "site_rule"))
        for document in documents:
            key = crawl_key(document.url)
            skip_reason = minutes_kind.non_minutes_reason(document.title, "")
            if skip_reason:
                dropped_by_key.setdefault(key, (document.url, skip_reason))
                continue
            items.setdefault(
                key,
                PdfMeetingItem(
                    title=document.title,
                    url=document.url,
                    year_label=document.year_label,
                    source_year=document.source_year,
                    source_fino=attachment_id(document.url),
                    page_url=url,
                    page_title=title,
                    meeting_group=None,
                ),
            )

    def add_pdf_item(
        absolute: str, text: str, page_url: str, title: str, page_year_label: str, page_source_year: int | None
    ) -> None:
        key = crawl_key(absolute)
        if crawl_key(page_url) in questioner_views:
            dropped_by_key.setdefault(key, (absolute, "questioner_excerpt"))
            return
        label = clean_label(text) or title
        skip_reason = minutes_kind.non_minutes_reason(label, "")
        if skip_reason:
            dropped_by_key.setdefault(key, (absolute, skip_reason))
            return
        year_label, source_year = extract_year_info(label, title)
        if year_label == "不明":
            year_label, source_year = page_year_label, page_source_year
        items.setdefault(
            key,
            PdfMeetingItem(
                title=label,
                url=absolute,
                year_label=year_label,
                source_year=source_year,
                source_fino=attachment_id(absolute),
                page_url=page_url,
                page_title=title,
                meeting_group=None,
            ),
        )

    while queue and len(visited) < max_pages:
        url, depth = queue.popleft()
        if crawl_key(url) in visited:
            continue
        visited.add(crawl_key(url))
        if len(visited) % 50 == 0:
            # 子の出力が長く止まると、親が固まったとみて打ち切る。
            print(f"[INFO] 一覧を {len(visited)} ページ見ました（PDF候補 {len(items)} 件）", flush=True)
        try:
            html = request_text(session, url, timeout_ms, entry=depth == 0)
            # PDF などを掴んだ場合、パーサが AssertionError を投げて
            # プロセスごと落ちる。解析も同じ try で守る。
            soup = BeautifulSoup(html, "html.parser")
        except Exception as exc:
            # 拡張子の無い配信口の PDF（野辺地町の /download_file/view/…、榛東村の
            # /manage/contents/upload/…）は、ページとして開くと HTML でないので落ちる。
            # 開けなかったページではなく、会議録の候補として拾う。RTF も同じ。
            if isinstance(exc, NonHtmlResponse) and (exc.is_pdf or exc.is_rtf) and url in link_context:
                add_pdf_item(url, *link_context[url])
                continue
            # 入口より下で 404・410 なら、取得元のリンク切れとして分ける。
            # 入口が死んでいるのは登録が古くなった合図なので、取りこぼしに数える。
            if depth > 0 and fetch_status_code(exc) in (404, 410):
                dead.append(url)
                continue
            # 開けないページの先は、まるごと見えなくなる。数えておく。
            reason = fetch_failure_reason(exc)
            missed.append(url)
            missed_reasons[reason] = missed_reasons.get(reason, 0) + 1
            if len(missed_details) < 10:
                missed_details.append(f"{reason}: {url}")
            continue
        title = page_title(soup)
        page_year_label, page_source_year = extract_year_info(title)
        # `<base href>` を見ないと、ページの階層を前置して 404 になる
        # （kami_city_pdf では直していたが、こちらは見ていなかった）。
        base_url = page_base_url(soup, url)

        refresh = meta_refresh_target(soup)
        if refresh:
            absolute = urljoin(base_url, refresh).split("#", 1)[0]
            if crawl_key(absolute) not in visited and _is_followable_html(start_netloc, absolute):
                # 飛び先は同じ 1 ページの中身なので、深さを足さずに先に処理する。
                queue.appendleft((absolute, depth))
                shelves.setdefault(crawl_key(absolute), shelves.get(crawl_key(url), ""))

        if rule is not None:
            add_site_documents(soup, url, base_url, title)
            for absolute, text in gikai_pdf_sites.page_links(rule, soup, base_url):
                if crawl_key(absolute) in visited or not _is_followable_html(start_netloc, absolute):
                    continue
                if depth >= max_depth:
                    depth_capped += 1
                    continue
                queue.append((absolute, depth + 1))
                shelves.setdefault(
                    crawl_key(absolute),
                    gikai_pdf_sites.shelf_name(text, shelves.get(crawl_key(url), "")),
                )
            continue

        # フレームで組まれた会議録ページ（桜川市など）は、入口ページに
        # リンクが 1 本も無く中身が frame の中にある。frame は本文の一部
        # なので、リンク文字列の判定を通さずそのまま辿る。
        for frame in soup.find_all(["frame", "iframe"]):
            src = normalize_href(frame.get("src", ""))
            if not src:
                continue
            absolute = urljoin(base_url, src).split("#", 1)[0]
            if (
                depth < max_depth
                and crawl_key(absolute) not in visited
                and _is_followable_html(start_netloc, absolute)
            ):
                # frame の中身は同じ 1 ページの続きなので先に処理する。
                queue.appendleft((absolute, depth + 1))

        anchors = soup.find_all("a", href=True)
        offers_toc_view = any(TOC_VIEW_LINK.search(anchor.get_text(" ", strip=True)) for anchor in anchors)
        for anchor in anchors:
            href = normalize_href(anchor.get("href", ""))
            if not href:
                continue
            absolute = urljoin(base_url, href).split("#", 1)[0]
            text = anchor.get_text(" ", strip=True)
            if offers_toc_view and QUESTIONER_VIEW_LINK.search(text):
                questioner_views.add(crawl_key(absolute))
            if is_document_url(absolute) or looks_like_attachment_pdf(absolute, text):
                add_pdf_item(absolute, text, url, title, page_year_label, page_source_year)
            elif (
                depth >= max_depth
                and crawl_key(absolute) not in visited
                and _is_followable_html(start_netloc, absolute)
                and looks_like_generic_minutes_page(text, absolute)
            ):
                # 辿る価値のあるリンクだが、深さの上限で捨てている。
                depth_capped += 1
            elif (
                depth < max_depth
                and crawl_key(absolute) not in visited
                and _is_followable_html(start_netloc, absolute)
                and (
                    looks_like_generic_minutes_page(text, absolute)
                    or (depth == 0 and is_year_shelf_link(clean_label(text)))
                )
            ):
                queue.append((absolute, depth + 1))
                link_context.setdefault(absolute, (text, url, title, page_year_label, page_source_year))

    # 同じ PDF が別のページでは会議録の文言でリンクされていれば、拾った側を採る。
    # 落とした数に入れると、縮みの判定で見失った会議録から外れてしまう。
    for key in items:
        dropped_by_key.pop(key, None)
    dropped_reasons: dict[str, int] = {}
    for _url, reason in dropped_by_key.values():
        dropped_reasons[reason] = dropped_reasons.get(reason, 0) + 1
    if missed_details:
        print(f"[WARN] 開けなかったページ: {'; '.join(missed_details[:3])}", flush=True)
    if walk is not None:
        walk.update(
            {
                "missed_pages": len(missed),
                "missed_examples": missed[:10],
                "missed_reasons": missed_reasons,
                "missed_details": missed_details,
                "dead_pages": len(dead),
                "dead_examples": dead[:10],
                # 上限に当たって止まったなら、まだ辿る先が残っている。
                # 深さ上限は毎回同じ深さで止まるので、これを未完了にすると
                # 永久に再投入し続ける。数えて見せるだけにする。
                "limit_reached": bool(queue) and len(visited) >= max_pages,
                "depth_capped_links": depth_capped,
                "visited_pages": len(visited),
                "dropped_non_minutes": len(dropped_by_key),
                # 縮みの判定で、見失ったのではなく会議録でないと分かった分を外す。
                "dropped_urls": sorted(url for url, _reason in dropped_by_key.values()),
                "dropped_non_minutes_reasons": dropped_reasons,
            }
        )
    return list(items.values())


def main() -> int:
    args = build_parser().parse_args()
    target = gijiroku_targets.load_gijiroku_target(args.slug, expected_system="独自")
    slug = str(target["slug"])
    work_dir = Path(target["work_dir"])
    downloads_dir = Path(target["downloads_dir"])
    index_json = Path(target["index_json_path"])
    pdf_dir = work_dir / "pdfs"
    state_path = work_dir / "scrape_state.json"
    result_csv = work_dir / f"run_result_{now_ts()}.csv"
    for d in (work_dir, downloads_dir, pdf_dir):
        d.mkdir(parents=True, exist_ok=True)

    session = requests.Session()
    session.headers.update({"User-Agent": DEFAULT_USER_AGENT, "Accept-Language": "ja,en-US;q=0.9,en;q=0.8"})

    print(f"[INFO] Target: {target['name']} ({slug}, {target['system_type']})")
    print(f"[INFO] Source URL: {target['source_url']}")
    print("[INFO] 会議録PDFを収集中（汎用クロール）...")
    catalog_walk: dict = {}
    page_limit = gijiroku_storage.adaptive_page_limit(work_dir, args.max_pages)
    if page_limit != args.max_pages:
        print(f"[INFO] 前回はページ数の上限に当たったので、今回は {page_limit} ページまで辿ります", flush=True)
    meeting_items = crawl_pdf_items(
        session,
        str(target["source_url"]),
        timeout_ms=args.timeout_ms,
        max_pages=page_limit,
        max_depth=args.max_depth,
        walk=catalog_walk,
        rule=(second_source_rules if second_sources.is_enabled() else gikai_pdf_sites).site_rule(
            str(target.get("code") or "")
        ),
    )
    if args.max_meetings > 0:
        meeting_items = meeting_items[: args.max_meetings]
    print(f"[INFO] PDF候補 {len(meeting_items)} 件")
    # 開けなかったページと、ページ数の上限に当たったことを残す。
    # 残さないと「発見数＝保存数」で完了に見え、キューは 30 日巡ってこない。
    # 一覧の置き換えが拒まれるなら、今回の走査を取り切れたとは言えない。
    crawl_dropped = int(catalog_walk.get("dropped_non_minutes") or 0)
    explained_drops = gijiroku_storage.explained_non_minutes_drops(
        dropped_count=crawl_dropped,
        missed_pages=int(catalog_walk.get("missed_pages") or 0),
        limit_reached=bool(catalog_walk.get("limit_reached")) or args.max_meetings > 0,
    )
    state = gijiroku_storage.load_state(state_path)
    # 縮みは「本文を取れていた会議録を見失ったか」で判断する。件数で比べると、
    # 前の版が一覧に入れた会議録でない文書の分だけ毎回縮んで見える。
    # 今回の巡回が会議録でないと判定して落とした分は、見失ったのではない。
    accepted_urls = gijiroku_storage.previous_accepted_urls(
        work_dir, state, excluding=catalog_walk.get("dropped_urls") or []
    )
    # 取り切れた走査の縮みだけ、繰り返し再現したら取得元の変更として受け入れる。
    walk_complete = int(catalog_walk.get("missed_pages") or 0) == 0 and not (bool(catalog_walk.get("limit_reached")) or args.max_meetings > 0)
    plan_shrank = gijiroku_storage.meetings_index_would_shrink(
        index_json,
        [asdict(item) for item in meeting_items],
        explained_drop_count=explained_drops,
        accepted_urls=accepted_urls,
        walk_complete=walk_complete,
    )
    dead_pages = int(catalog_walk.get("dead_pages") or 0)
    if dead_pages > 0:
        print(
            f"[WARN] 一覧のページ {dead_pages} 件が取得元でリンク切れでした"
            f"（404・410）。例: {', '.join((catalog_walk.get('dead_examples') or [])[:3])}",
            flush=True,
        )
    gijiroku_storage.record_catalog_walk(
        work_dir,
        discovered=len(meeting_items),
        plan_shrank=plan_shrank,
        missed_pages=int(catalog_walk.get("missed_pages") or 0),
        missed_examples=catalog_walk.get("missed_examples") or [],
        limit_reached=bool(catalog_walk.get("limit_reached")) or args.max_meetings > 0,
        extra={
            "visited_pages": int(catalog_walk.get("visited_pages") or 0),
            "page_limit": page_limit,
            # 深さの上限で辿らなかった会議録らしいリンク。多い自治体は、
            # 深さを上げれば取れる会議録が残っている見込みがある。
            "depth_capped_links": int(catalog_walk.get("depth_capped_links") or 0),
            # 開けなかった理由（「HTTP 403（Imperva 経由）」「応答の時間切れ」など）。
            "missed_reasons": catalog_walk.get("missed_reasons") or {},
            "missed_details": (catalog_walk.get("missed_details") or [])[:10],
            "dead_pages": dead_pages,
            "dead_examples": (catalog_walk.get("dead_examples") or [])[:10],
            "dropped_non_minutes": crawl_dropped,
            "dropped_non_minutes_reasons": catalog_walk.get("dropped_non_minutes_reasons") or {},
        },
    )

    index_json.parent.mkdir(parents=True, exist_ok=True)
    gijiroku_storage.save_meetings_index(
        index_json,
        [asdict(item) for item in meeting_items],
        explained_drop_count=explained_drops,
        accepted_urls=accepted_urls,
        walk_complete=walk_complete,
    )

    emit_progress(0, len(meeting_items), state_path, state)

    saved_count = 0
    status_counts: dict[str, int] = {}
    with result_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["title", "year", "url", "status", "output", "pdf", "error"])
        writer.writeheader()

        planned_items = []
        for plan in gijiroku_planning.build_base_plans(meeting_items, downloads_dir, use_group_dir=False):
            item = plan["item"]
            gijiroku_planning.attach_text_output(plan, key="text_base")
            # 取った文書の写しの名前。RTF を .pdf の名前で置くと紛らわしい。
            suffix = ".rtf" if urlsplit(item.url).path.lower().endswith(".rtf") else ".pdf"
            pdf_name = f"{item.source_fino or plan['original_idx']}_{plan['stem']}{suffix}"
            plan["pdf_path"] = pdf_dir / plan["year_dir"] / pdf_name
            planned_items.append(plan)

        previous_missing = gijiroku_planning.previous_missing_count(state)
        planned_items, work_items, missing_count = gijiroku_planning.select_work_items(
            planned_items, no_resume=args.no_resume, previous_missing_count=previous_missing
        )
        gijiroku_planning.save_plan_summary(state_path, state, planned_items, missing_count, previous_missing)
        saved_count = 0
        accepted_items: list = []
        body_drop_reasons: dict[str, int] = {}
        emit_progress(saved_count, len(meeting_items), state_path, state)
        work_ids = {id(plan) for plan in work_items}
        ordered_plans = list(work_items) + [plan for plan in planned_items if id(plan) not in work_ids]

        for idx, plan in enumerate(ordered_plans, start=1):
            item = plan["item"]
            print(f"[{idx}/{len(ordered_plans)}] {item.year_label} {item.title}")
            pdf_path = plan["pdf_path"]
            result = process_pdf_meeting_plan(
                session, plan, no_resume=args.no_resume, timeout_ms=args.timeout_ms
            )
            status = str(result.get("status") or "")
            output_path = str(result.get("output_path") or "")
            item = result.get("item") or item
            error_msg = str(result.get("error") or "")
            if status == "skipped_not_minutes":
                reason = str(result.get("reason") or "non_minutes_body")
                body_drop_reasons[reason] = body_drop_reasons.get(reason, 0) + 1
            elif status in {"saved_text", "skipped_existing"}:
                accepted_items.append(item)
                saved_count += 1
            if status:
                status_counts[status] = status_counts.get(status, 0) + 1
            state["items"][plan["resume_key"]] = {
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
                    "pdf": str(pdf_path) if pdf_path.exists() else "",
                    "error": error_msg,
                }
            )
            handle.flush()
            emit_progress(saved_count, len(meeting_items), state_path, state)
            if result.get("downloaded") and args.delay_seconds > 0 and idx < len(ordered_plans):
                time.sleep(args.delay_seconds)

        if accepted_items:
            extra_explained = explained_drops + sum(body_drop_reasons.values()) if explained_drops else 0
            gijiroku_storage.save_meetings_index(
                index_json,
                [asdict(item) for item in accepted_items],
                explained_drop_count=extra_explained,
                accepted_urls=accepted_urls,
            )
        gijiroku_storage.merge_dropped_non_minutes(work_dir, body_drop_reasons)

    validation = gijiroku_storage.apply_classified_scrape_validation(
        state_path,
        state,
        discovered_count=len(meeting_items),
        downloaded_count=saved_count,
        status_counts=status_counts,
    )
    emit_progress(int(validation["progress_current"]), int(validation["progress_total"]), state_path, state)
    print(f"[DONE] Saved index: {index_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
