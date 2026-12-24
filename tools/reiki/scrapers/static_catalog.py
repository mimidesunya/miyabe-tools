#!/usr/bin/env python3
"""カタログ型例規集スクレイパの共通処理。

「目次（カタログ）ページから個別例規 HTML を辿って取得する」系統
（reiki.html / joureikun / legalcrud / reiki_menu / jourei-v5 など）で
共有する、ダウンロード・正規化 HTML 生成・manifest・進捗・レジューム
処理をまとめる。サイト固有の差分（目次の辿り方・本文の取り出し方）は
呼び出し側が discover / parse_article で渡す。

index builder（tools/search）が読む契約に合わせ、成果物は
- data/reiki/{slug}/html/{stem}.html  … 正規化 HTML（law-title/law-number/law-date/law-content）
- work/reiki/{slug}/markdown/{stem}.md … Markdown（補強用）
- work/reiki/{slug}/source/{stem}.html.gz … 取得時の生 HTML
- work/reiki/{slug}/source_manifest.json.gz … source_file/detail_url/日付などの台帳
を生成する。
"""

from __future__ import annotations

import hashlib
import html as html_lib
import os
import re
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import requests

SCRAPER_DIR = Path(__file__).resolve().parent
MODULE_DIR = SCRAPER_DIR.parent
# batch runner はこのファイルを直接実行する兄弟スクリプトから import する。
sys.path.append(str(MODULE_DIR))
sys.path.append(str(SCRAPER_DIR))
import reiki_io  # noqa: E402
import reiki_targets  # noqa: E402


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
DEFAULT_DELAY = 0.3
TIMEOUT = 20
# 一時的な失敗をやり直す回数と間隔。続けてこの数だけ落ちたら、やり直しをやめる。
FETCH_ATTEMPTS = 3
FETCH_RETRY_BASE_SECONDS = 3.0
FETCH_GIVE_UP_RETRY_AFTER = 5
# 取得元が送ってこない中間証明書。中身と足し方はファイルの先頭に書いてある。
EXTRA_INTERMEDIATES = SCRAPER_DIR / "certs" / "extra_intermediates.pem"

_ERA_BASE = {"明治": 1867, "大正": 1911, "昭和": 1925, "平成": 1988, "令和": 2018}
_WAREKI_RE = re.compile(r"(明治|大正|昭和|平成|令和)([0-9０-９元]+)年([0-9０-９]+)月([0-9０-９]+)日")
_STEM_RE = re.compile(r"[^0-9A-Za-z._-]+")


def to_seireki(text: str) -> str:
    """和暦表記を YYYY-MM-DD へ。判定できなければ空文字。"""
    if not text:
        return ""
    normalized = text.replace("元年", "1年")
    normalized = normalized.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    match = _WAREKI_RE.search(normalized)
    if not match:
        return ""
    era, year, month, day = match.groups()
    return f"{_ERA_BASE[era] + int(year):04d}-{int(month):02d}-{int(day):02d}"


def extract_wareki(text: str) -> str:
    match = _WAREKI_RE.search(text or "")
    return match.group(0) if match else ""


def sanitize_stem(value: str) -> str:
    stem = _STEM_RE.sub("_", str(value).strip()).strip("._-")
    return stem or "item"


@dataclass
class Article:
    """カタログから拾った個別例規 1 件への参照。"""

    code: str  # 安定識別子（保存ファイル名の stem に使う）
    url: str  # 詳細ページ URL
    title: str = ""  # カタログ側で分かるならタイトル（任意）


@dataclass
class ParsedArticle:
    """詳細ページ 1 件を解析した結果。"""

    title: str
    content_html: str
    date_text: str = ""  # 公布日などの和暦原文（任意）
    number: str = ""  # ○○条例第 X 号（任意）
    taxonomy_path: str = ""  # 体系・分野（任意）
    extra: dict = field(default_factory=dict)


def _esc(value: str) -> str:
    return html_lib.escape(str(value or ""), quote=False)


def build_clean_html(parsed: ParsedArticle, iso_date: str) -> str:
    parts = [f'<div class="law-title">{_esc(parsed.title)}</div>']
    if parsed.number:
        parts.append(f'<div class="law-number">{_esc(parsed.number)}</div>')
    # index builder は law-date の "(YYYY-MM-DD)" を公布日として読む。
    if parsed.date_text and re.fullmatch(r"\d{4}-\d{2}-\d{2}", iso_date or ""):
        parts.append(f'<div class="law-date">{_esc(parsed.date_text)} ({iso_date})</div>')
    parts.append('<div class="law-content">')
    parts.append(parsed.content_html.strip())
    parts.append("</div>")
    return "\n".join(parts)


def build_markdown(parsed: ParsedArticle, iso_date: str, content_text: str) -> str:
    lines = [f"# {parsed.title}".rstrip()]
    lines.append("")
    if parsed.number:
        lines.append(f"**番号:** {parsed.number}")
    if parsed.date_text:
        suffix = f" ({iso_date})" if iso_date else ""
        lines.append(f"**日付:** {parsed.date_text}{suffix}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(content_text.strip())
    return "\n".join(lines).strip() + "\n"


def html_to_plain(value: str) -> str:
    text = re.sub(r"<(script|style)[\s\S]*?</\1>", "", value, flags=re.IGNORECASE)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(div|p|li|tr|table|section|article|h[1-6])>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html_lib.unescape(text)
    text = re.sub(r"[ \t　]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def is_transient_fetch_error(exc: BaseException) -> bool:
    """やり直せば取れる見込みのある失敗か。接続の切断・時間切れ・5xx だけ。"""
    if isinstance(exc, requests.HTTPError):
        return exc.response is not None and exc.response.status_code >= 500
    return isinstance(exc, (requests.ConnectionError, requests.Timeout)) and not isinstance(
        exc, requests.exceptions.SSLError
    )


def fetch_text(session: requests.Session, url: str, *, referer: str = "", sleep=time.sleep) -> str | None:
    """1 ページ取る。一時的な失敗はやり直す。

    700〜1,100 件を続けて取るので、接続は途中で 1 回くらい切られる。やり直さずに
    1 件落とすと自治体ごと失敗になり、次に試すのは 7 日後になる（2026-12-24 に
    legalcrud の 14 自治体のうち 6 つが、この 1 件で失敗した）。
    取得元が止まっているときに全件を何度も叩かないよう、続けて落ちている間は
    やり直さない。
    """
    headers = {"User-Agent": USER_AGENT}
    if referer:
        headers["Referer"] = referer
    failed_in_a_row = int(getattr(session, "miyabe_failed_in_a_row", 0))
    attempts = FETCH_ATTEMPTS if failed_in_a_row < FETCH_GIVE_UP_RETRY_AFTER else 1
    for attempt in range(1, attempts + 1):
        try:
            response = session.get(url, headers=headers, timeout=TIMEOUT)
            response.raise_for_status()
            break
        except Exception as exc:
            transient = is_transient_fetch_error(exc)
            if transient and attempt < attempts:
                sleep(FETCH_RETRY_BASE_SECONDS * attempt)
                continue
            print(f"[WARN] fetch failed {url}: {exc}", flush=True)
            if transient:
                session.miyabe_failed_in_a_row = failed_in_a_row + 1
            return None
    session.miyabe_failed_in_a_row = 0
    if not response.encoding or response.encoding.lower() in {"iso-8859-1", "ascii"}:
        response.encoding = response.apparent_encoding or "utf-8"
    return response.text


def ca_bundle_path() -> str | bool:
    """certifi の束に、取得元が送ってこない中間証明書を足した束のパスを返す。

    ブラウザや Windows は発行元の中間証明書を自分で取りに行くので、取得元が
    違う中間証明書を送っても通る。requests（OpenSSL）は取りに行かないので
    検証に落ちる（西宮市、2026-10-09 の証明書の更新から）。足す物が無ければ
    True（requests の既定）を返す。
    """
    try:
        import certifi
    except ImportError:
        return True
    extra = EXTRA_INTERMEDIATES.read_text(encoding="utf-8") if EXTRA_INTERMEDIATES.exists() else ""
    if "BEGIN CERTIFICATE" not in extra:
        return True
    bundle = Path(certifi.where()).read_text(encoding="utf-8").rstrip("\n") + "\n" + extra
    digest = hashlib.sha256(bundle.encode("utf-8")).hexdigest()[:16]
    path = Path(tempfile.gettempdir()) / f"miyabe-reiki-ca-{digest}.pem"
    if not path.exists():
        # 同時に走る別の取得が読みかけの束を掴まないよう、書き切ってから置き換える。
        partial = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        partial.write_text(bundle, encoding="utf-8")
        os.replace(partial, path)
    else:
        # 一時の置き場（本番は /mnt/scratch）は 14 日より古い物を毎日消す。使い続けている
        # 束が消えないよう、使うたびに日付を新しくする。
        try:
            os.utime(path)
        except OSError:
            pass
    return str(path)


def emit_progress(current: int, total: int, state_path: Path) -> None:
    reiki_io.update_progress_state(state_path, current=current, total=total, unit="ordinance")
    print(f"[PROGRESS] unit=ordinance current={max(0, current)} total={max(0, total)}", flush=True)


DiscoverFn = Callable[[requests.Session, str], list[Article]]
ParseFn = Callable[[str, str], ParsedArticle | None]
# 個票を URL の GET 以外で取る取得元（1 本の PDF から切り出すなど）が渡す。
FetchFn = Callable[[requests.Session, Article], str | None]


def run(
    *,
    slug: str,
    expected_system: str,
    discover: DiscoverFn,
    parse_article: ParseFn,
    force: bool = False,
    check_updates: bool = False,
    delay: float = DEFAULT_DELAY,
    limit: int = 0,
    fetch: FetchFn | None = None,
) -> int:
    target = reiki_targets.load_reiki_target(slug, expected_system=expected_system)
    source_dir = Path(target["source_dir"])
    html_dir = Path(target["html_dir"])
    markdown_dir = Path(target["markdown_dir"])
    work_root = Path(target["work_root"])
    manifest_path = work_root / "source_manifest.json.gz"
    # 走っている最中の一覧は正本と分ける。1 件ごとに正本を上書きすると、
    # 走り始めた瞬間に縮み、途中で死ねばそのまま残る。
    partial_manifest_path = work_root / "source_manifest.partial.json.gz"
    state_path = work_root / "scrape_state.json"
    source_url = str(target["source_url"])

    source_dir.mkdir(parents=True, exist_ok=True)
    html_dir.mkdir(parents=True, exist_ok=True)
    markdown_dir.mkdir(parents=True, exist_ok=True)

    print(f"Target: {target['name']} ({target['slug']}, {target['system_type']})", flush=True)
    print(f"Source URL: {source_url}", flush=True)

    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    session.verify = ca_bundle_path()

    # 歩き直しの途中で殺されたら、前回の complete を当てにしない。
    reiki_io.mark_walk_started(work_root, time.strftime("%Y%m%d_%H%M%S"))
    articles = discover(session, source_url)
    # 目録に並んだ件数が、この取得元の申告そのもの。母数を別に探しに行く
    # 必要は無い（目録型に「総数」の表示は無い）。--limit で切ったときは
    # 切る前の件数を母数として覚えておく。
    declared_total = len(articles)
    if limit > 0:
        articles = articles[:limit]
    total = len(articles)
    print(f"Discovered {total} ordinances.", flush=True)
    if total == 0:
        raise RuntimeError("No ordinances discovered; refusing to mark target as scraped.")

    emit_progress(0, total, state_path)

    manifest: list[dict] = []
    downloaded = 0
    skipped = 0
    failed = 0
    seen_stems: set[str] = set()
    for index, article in enumerate(articles):
        stem = sanitize_stem(article.code)
        if stem in seen_stems:
            stem = f"{stem}_{index}"
        seen_stems.add(stem)
        filename = f"{stem}.html"
        source_path = source_dir / filename
        clean_path = html_dir / filename
        markdown_path = markdown_dir / f"{stem}.md"

        existing_source = reiki_io.existing_path(source_path)
        existing_clean = reiki_io.existing_path(clean_path)
        existing_markdown = reiki_io.existing_path(markdown_path)
        complete = (
            existing_source is not None
            and existing_clean is not None
            and existing_markdown is not None
        )

        parsed: ParsedArticle | None = None
        iso_date = ""
        if force or check_updates or not complete:
            if fetch is not None:
                raw = fetch(session, article)
            else:
                raw = fetch_text(session, article.url, referer=source_url)
            if raw is None:
                failed += 1
                continue
            try:
                parsed = parse_article(raw, article.url)
            except Exception as exc:
                print(f"[WARN] parse failed {article.url}: {exc}", flush=True)
                parsed = None
            if parsed is None or not parsed.content_html.strip():
                failed += 1
                continue
            reiki_io.write_text(source_path, raw, compress=True)
            iso_date = to_seireki(parsed.date_text)
            clean_html = build_clean_html(parsed, iso_date)
            content_text = html_to_plain(parsed.content_html)
            reiki_io.write_text(clean_path, clean_html)
            reiki_io.write_text(markdown_path, build_markdown(parsed, iso_date, content_text), compress=True)
            downloaded += 1
            time.sleep(delay)
        else:
            skipped += 1

        title = article.title or (parsed.title if parsed else "")
        number = parsed.number if parsed else ""
        date_text = parsed.date_text if parsed else ""
        if not iso_date and date_text:
            iso_date = to_seireki(date_text)
        manifest.append(
            {
                "code": article.code,
                "source_file": filename,
                "stored_source_file": reiki_io.gzip_path(source_path).name,
                "detail_url": article.url,
                "source_url": article.url,
                "title": title,
                "number": number,
                "enactment_date": iso_date,
                "taxonomy_path": parsed.taxonomy_path if parsed else "",
            }
        )

        if ((index + 1) % 25) == 0 or (index + 1) == total:
            reiki_io.write_json(partial_manifest_path, manifest, compress=True)
            # 試行数ではなく取れた数を出す。途中で殺されたときに、
            # 落とした分まで取れたことにしない。
            emit_progress(index + 1 - failed, total, state_path)

    # 正本を書けたら途中経過は要らない。
    try:
        existing_partial = reiki_io.existing_path(partial_manifest_path)
        if existing_partial is not None:
            existing_partial.unlink()
    except Exception:
        pass
    manifest_result = reiki_io.write_manifest_guarded(
        manifest_path,
        manifest,
        label=f"{target['name']}の例規一覧",
        # 目録を最後まで歩けて、個票も全部取れたなら、減ったのは
        # 取得元から消えたということ。
        walk_complete=(failed == 0 and limit <= 0 and total == declared_total),
    )
    # 失敗した分は取れていない。ここで total/total にすると、10 件中 1 件
    # 落としても 9/9 に見え、キューは完了と読んでしまう。
    emit_progress(max(0, total - failed), total, state_path)
    reiki_io.save_source_coverage(
        work_root,
        {
            "version": 2,
            "kind": "catalog",
            # 目録に並んだ件数が申告。上限のある検索型とは別の形。
            "declares": True,
            "observed_at": time.strftime("%Y%m%d_%H%M%S"),
            "declared_total": declared_total,
            "limited": bool(limit > 0),
            "collected": max(0, total - failed),
            "failed": failed,
            "complete": (
                failed == 0
                and limit <= 0
                and total == declared_total
                # 前回より減ったなら取り切れたとは言えない。
                and manifest_result["written"]
            ),
            "manifest_shrunk": not manifest_result["written"],
            "manifest_previous": manifest_result["previous"],
        },
    )
    print(
        f"Finished. downloaded={downloaded} skipped={skipped} failed={failed} "
        f"manifest={len(manifest)} -> {manifest_path}",
        flush=True,
    )
    return 0
