#!/usr/bin/env python3
"""取得元 URL が空の自治体を、少しずつ自動で探索して埋める。

登録した入口が死んだ自治体も探し直す。会議録は、前は取れていたのに会議候補 0 件が
続くもの。それと会議録・例規とも、失敗や取り切れない走査が 14 日続き、入口が開けなく
なっているもの（名前が引けない・つながらない・404・D1-Law の「システムエラー」の画面。
2026-12-24、joureikun.jp が legalcrud.com へ移った 14 自治体と、g-reiki.net へ移った
寝屋川市・大田市・みやき町が 10 月から止まっていた）。見つかった入口は、登録簿の URL がその死んだ入口のままの
間だけ重ねる（`discovered_sources.apply_to_row`）。

例規は、入口が生きていても探し直す。別のシステムへ移したあとも元の置き場を残す
自治体があり（茨城県・日光市・真鶴町など、2026-12-25 に 14 自治体）、失敗もせず
件数もそろうので、古い版を読み続けていることに気づけない。1 年のあいだ新しい例規が
無い自治体（取りこぼし台帳の `stale_rows`）を探し直し、見つけた入口の「内容現在」の
日付が、今の入口より新しいときだけ移る。

登録簿に URL が無い自治体は `crawl_status=unresolved` で、巡回のキューに
載らない。載らないので何度放置しても状態は変わらない。2026-09-06 の点検で
会議録 245 自治体、例規集 27 自治体がこの形だった。

探索の実装は既にある（`discover_minutes_urls.py` / `discover_reiki_urls.py`）。
人が走らせて結果を見てから TSV へ書く前提だったので、その人がいないと
埋まらない。ここから定期的に呼び、**確信度の高い結果だけ**を
`work/<task>/discovered_sources.json` へ記録する。登録簿は書き換えない。

1 回で全件を回すと相手に負荷がかかるので、既定では少数ずつ処理し、
前回から日数が経った自治体を古い順に選ぶ。放っておけばひと回りする。
見つからなかった場合も試した時刻を残すので、同じ自治体で足踏みしない。

    python tools/tasks/discover_sources.py --task gijiroku --limit 20
    python tools/tasks/discover_sources.py --task reiki --limit 10 --dry-run
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import socket
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(WORKSPACE_ROOT))
sys.path.append(str(WORKSPACE_ROOT / "tools"))
sys.path.append(str(WORKSPACE_ROOT / "tools" / "gijiroku"))
sys.path.append(str(WORKSPACE_ROOT / "tools" / "reiki"))

import discovered_sources  # noqa: E402
from tools.tasks import coverage_ledger  # noqa: E402
from tools.tasks import status as batch_status  # noqa: E402

DATA_ROOT = WORKSPACE_ROOT / "data"
REGISTRY = {
    "gijiroku": DATA_ROOT / "municipalities" / "assembly_minutes_system_urls.tsv",
    "reiki": DATA_ROOT / "municipalities" / "reiki_system_urls.tsv",
}
# 1 回の実行で探索する自治体数。相手のサイトを 1 自治体あたり十数ページ
# 開くので、まとめて回さない。
DEFAULT_LIMIT = 20
# 失敗や取り切れない走査がこれだけ続いたら、入口が生きているかを見る。
STALL_DAYS = 14
# 入口が生きているのに内容が古い自治体を、もう一度探すまでの間隔。ほとんどは
# 自治体が載せ替えていないだけなので、急がない。
STALE_RETRY_DAYS = 60
# 名前が引けないのがこちらの回線のせいでないかを見る相手。
CONTROL_HOST = "www.digital.go.jp"


def load_rows(task_name: str) -> list[dict]:
    path = REGISTRY[task_name]
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        return [row for row in csv.DictReader(handle, delimiter="\t") if isinstance(row, dict)]


def unresolved_codes(task_name: str) -> list[str]:
    """URL が空で、取得の対象になっていない自治体。

    `excluded` は「本文が無い」「認証が要る」と分かっている自治体なので
    探索しない。探しても同じ結論にしかならない。
    """
    codes: list[str] = []
    for row in load_rows(task_name):
        code = str(row.get("jis_code", "")).strip()
        if code == "" or str(row.get("url", "")).strip():
            continue
        if str(row.get("crawl_status", "")).strip() == "excluded":
            continue
        codes.append(code)
    return codes


def dead_entries(task_name: str) -> dict[str, str]:
    """登録した入口が死んだ自治体と、その入口（自治体コード → URL）。

    前は会議録を取れていたのに、会議候補 0 件の実行が回数・日数とも続いている
    （`gijiroku_storage.entry_looks_dead`）。取得元がサイトを作り直した形で、
    URL が空ではないので `unresolved_codes` には入らず、誰も探し直さなかった
    （美深町・興部町・えりも町など、2026-10-08 に 6 自治体）。
    0 件にもならず落ち続けるものは、失敗の記録と入口の応答で見る（`entry_is_gone`）。
    """
    if task_name == "reiki":
        return dead_reiki_entries()
    if task_name != "gijiroku":
        return {}
    failing = failing_days(task_name)
    import gijiroku_storage
    import gijiroku_targets

    entries: dict[str, str] = {}
    for target in gijiroku_targets.iter_scrapeable_gijiroku_targets():
        code = str(target.get("code") or "").strip()
        url = str(target.get("source_url") or "").strip()
        if not code or not url:
            continue
        if gijiroku_storage.entry_looks_dead(Path(target["work_dir"])) is not None or (
            failing.get(str(target.get("slug") or ""), 0) >= STALL_DAYS
            and (entry_is_gone(url) or search_system_behind(url) is not None)
        ):
            entries[code] = url
    return entries


def host_resolves(host: str) -> bool:
    try:
        socket.getaddrinfo(host, None)
    except OSError:
        return False
    return True


def host_connects(host: str, port: int = 443) -> bool:
    try:
        with socket.create_connection((host, port), timeout=15):
            return True
    except OSError:
        return False


def is_moved_page(host: str, text: str) -> bool:
    """200 で返る「もう無い」の画面か。D1-Law は、よそへ移った自治体にシステムエラーの画面を返す。"""
    if not host.endswith("d1-law.com"):
        return False
    import discover_reiki_urls

    return discover_reiki_urls.looks_like_error_page(text)


def entry_is_gone(url: str) -> bool:
    """入口が開けなくなっているか。

    名前が引けない・つながらない・404・410・「システムエラー」の画面を数える。混雑（503 など）・
    遮断（403・途中で切られる）・返事の時間切れは数えない。名前もつながらないも、こちらの回線の
    せいでないことを、確かめ用の相手で見る。
    """
    parts = urlsplit(url)
    host = parts.hostname or ""
    if not host:
        return False
    if not host_resolves(host):
        return host_resolves(CONTROL_HOST)
    if not host_connects(host, parts.port or (80 if parts.scheme == "http" else 443)):
        return host_connects(CONTROL_HOST)
    import requests

    try:
        with requests.get(url, headers={"User-Agent": "Mozilla/5.0 (compatible; miyabe-tools/1.0)"},
                          timeout=15, stream=True) as response:
            if response.status_code in (404, 410):
                return True
            return response.status_code == 200 and is_moved_page(host, response.text)
    except requests.RequestException:
        return False


def search_system_behind(entry_url: str) -> dict[str, str] | None:
    """登録した入口の頁が案内する会議録検索システム。無ければ None。

    入口の頁は生きたまま、新しい会議録だけをベンダの検索システムへ移す自治体がある
    （那珂市、2026-10。頁に残るのは古い年の PDF だけ）。入口が死んだとは言えないので探し直されず、
    市のトップから辿っても、この頁に着く前に頁数の上限で終わっていた。
    """
    import discover_minutes_urls as finder
    import requests

    if finder.classify_vendor(entry_url):
        return None
    session = requests.Session()
    pages = [entry_url]
    for depth in range(2):
        found: list[str] = []
        for page_url in pages[:2]:
            soup, final = finder.fetch_page(session, page_url, 15.0)
            if soup is None:
                continue
            links = finder.meta_refresh_links(soup, final) + finder.iter_links(soup, final)
            for url, text in links:
                named = finder.SEARCH_SYSTEM_RE.search(text) is not None
                system = finder.classify_vendor(url)
                # 2 頁目は「会議録検索システム」のリンクの先なので、リンクの文字は問わない。
                if system and (named or depth > 0) and not finder.is_video_only_vendor(url, system):
                    return {"url": url, "system_type": system, "confidence": "high",
                            "note": f"登録した入口の「会議録検索システム」 -> {system}"}
                if named and not system and url not in found:
                    found.append(url)
        pages = found
    return None


def stalled_days(coverage: dict) -> int:
    """最後に取り切ってから、まだ取り切れずに走査を始め続けている日数。取り切れていれば 0。"""
    try:
        finished = datetime.strptime(str(coverage.get("observed_at", "")), "%Y%m%d_%H%M%S")
        started = datetime.strptime(str(coverage.get("walk_started_at", "")), "%Y%m%d_%H%M%S")
    except ValueError:
        return 0
    return max(0, (started - finished).days)


def failing_days(task_name: str) -> dict[str, int]:
    """最後に取れてから、まだ失敗し続けている日数（slug → 日数）。

    走査の記録だけでは足りない。入口が開けないと走査を始めた印も書かれない系統があり
    （taikei・g-reiki、800 自治体余り）、寝屋川市と大田市は 10 月から失敗していたのに
    0 日と数えていた。
    """
    snapshot = batch_status.read_state(f"{task_name}_snapshot").get("items") or {}
    days: dict[str, int] = {}
    for slug, item in (batch_status.read_state(task_name).get("items") or {}).items():
        if not isinstance(item, dict) or str(item.get("status") or "") != "failed":
            continue
        failed = discovered_sources.parse_time(str(item.get("finished_at") or ""))
        succeeded = [
            parsed
            for source in (item, snapshot.get(slug) or {})
            if (parsed := discovered_sources.parse_time(str(source.get("last_checked_at") or ""))) is not None
        ]
        if failed is not None and succeeded:
            days[slug] = max(0, (failed - max(succeeded)).days)
    return days


def dead_reiki_entries() -> dict[str, str]:
    import reiki_targets

    failing = failing_days("reiki")
    entries: dict[str, str] = {}
    for target in reiki_targets.iter_reiki_targets():
        try:
            coverage = json.loads((Path(target["work_root"]) / "source_coverage.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            coverage = {}
        stalled = stalled_days(coverage) if isinstance(coverage, dict) else 0
        if max(stalled, failing.get(str(target.get("slug") or ""), 0)) < STALL_DAYS:
            continue
        code = str(target.get("code") or "").strip()
        url = str(target.get("source_url") or "").strip()
        if code and url and entry_is_gone(url):
            entries[code] = url
    return entries


CONTENT_DATE_RE = re.compile(r"(?:(令和|平成)\s*([0-9]{1,2}|元)|(20[0-9]{2}))\s*[年/.]\s*([0-9]{1,2})\s*[月/.]\s*([0-9]{1,2})")
FRAME_RE = re.compile(r"""<i?frame[^>]+src=["']([^"']+)""", re.I)


def content_date_in(html: str) -> date | None:
    """例規集の入口に書かれた「内容現在 令和8年10月1日」の日付。"""
    text = re.sub(r"(?s)<script.*?</script>|<[^>]+>", " ", html).translate(
        str.maketrans("０１２３４５６７８９", "0123456789"))
    best: date | None = None
    for match in CONTENT_DATE_RE.finditer(text):
        around = text[max(0, match.start() - 14):match.start()] + text[match.end():match.end() + 14]
        if "現在" not in around and "更新" not in around:
            continue
        era, era_year, year, month, day = match.groups()
        number = int(year) if year else {"令和": 2018, "平成": 1988}[era] + (1 if era_year == "元" else int(era_year))
        try:
            found = date(number, int(month), int(day))
        except ValueError:
            continue
        best = max(best, found) if best else found
    return best


def content_date(session, url: str) -> date | None:
    """入口（と、その枠の中の頁）を開いて、内容の日付を読む。読めなければ None。"""
    import discover_reiki_urls

    status, final, html = discover_reiki_urls.fetch(session, url)
    if status != 200:
        return None
    found = content_date_in(html)
    for frame in FRAME_RE.findall(html)[:4]:
        if found is not None:
            break
        status, _final, inner = discover_reiki_urls.fetch(session, urljoin(final, frame))
        found = content_date_in(inner) if status == 200 else None
    return found


def stale_reiki_entries() -> dict[str, str]:
    """入口は生きているのに、新しい例規が長く増えていない自治体と、その入口。

    公布日がほとんど読めない自治体（板柳町）は古さを測れないので、あわせて見る。
    """
    import reiki_targets

    slugs = {
        str(row.get("slug") or "")
        for section in coverage_ledger.read_ledger().get("sections", [])
        if section.get("doc_type") == "reiki"
        for row in (section.get("stale_rows") or []) + (section.get("empty_date_rows") or [])
    }
    return {
        str(target.get("code") or "").strip(): str(target.get("source_url") or "").strip()
        for target in reiki_targets.iter_reiki_targets()
        if str(target.get("slug") or "") in slugs and str(target.get("source_url") or "").strip()
    }


def newer_than_registered(session, found: dict[str, str], registered_url: str,
                          code: str = "", name: str = "") -> dict[str, str]:
    """生きている入口から移ってよいのは、見つけた入口の内容のほうが新しいときだけ。

    公式サイトのリンクが古い入口や総合案内のままの自治体（苫前町・長瀞町）は、
    g-reiki の置き場を名前から当てて確かめる。
    """
    import discover_reiki_urls

    current = content_date(session, registered_url)
    if current is None:
        return {**found, "confidence": "low", "note": f"今の入口の内容の日付が読めない: {found['note']}"}
    candidates = [found] if discovered_sources.is_usable(found) and found["url"].strip() != registered_url else []
    for url in discover_reiki_urls.guessed_g_reiki_urls(code) if name else []:
        if url != registered_url and not discover_reiki_urls.registered_elsewhere(url, code):
            candidates.append({"url": url, "system_type": "g-reiki", "confidence": "high", "note": "g-reiki の置き場を名前から当てた"})
    seen: date | None = None
    for candidate in candidates:
        newer = content_date(session, candidate["url"])
        if newer is not None and newer > current and (
            candidate is found or discover_reiki_urls.names_municipality(session, candidate["url"], name)
        ):
            return {**candidate, "note": f"内容が新しい入口へ移った（{current} → {newer}）: {candidate['note']}"}
        seen = seen or newer
    if not candidates or candidates[0] is not found:
        return found
    return {**found, "confidence": "low",
            "note": f"別の入口があるが、内容が新しいと確かめられない（今 {current}、見つけた入口 {seen}）: {found['note']}"}


def due_dead_entries(task_name: str, dead: dict[str, str], *, retry_days: int) -> list[str]:
    """入口が死んだ自治体のうち、この入口でまだ探し直していないもの。

    探し直して別の入口が見つかれば、その記録が重なって入口が変わり、ここには
    もう出てこない。見つからなかった・同じ入口しか見つからなかったときは、
    `retry_days` を空けてからまた探す。
    """
    entries = discovered_sources.load(task_name)
    current = discovered_sources.parse_time(discovered_sources.now_text())
    due: list[tuple[str, str]] = []
    for code, url in dead.items():
        entry = entries.get(code) or {}
        observed = discovered_sources.parse_time(str(entry.get("observed_at", "")))
        if (
            str(entry.get("replaces_url", "")).strip() == url
            and observed is not None
            and current is not None
            and (current - observed).days < retry_days
        ):
            continue
        due.append((str(entry.get("observed_at", "")), code))
    due.sort()
    return [code for _observed, code in due]


def load_names_and_homepages() -> tuple[dict[str, str], dict[str, str]]:
    names: dict[str, str] = {}
    with open(DATA_ROOT / "municipalities" / "municipality_master.tsv",
              "r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            code = str(row.get("jis_code", "")).strip()
            if code:
                names[code] = str(row.get("name", "")).strip()
    homepages: dict[str, str] = {}
    with open(DATA_ROOT / "municipalities" / "municipality_homepages.csv",
              "r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            code = str(row.get("jis_code", "")).strip()
            url = str(row.get("url", "")).strip()
            if code and url and code not in homepages:
                homepages[code] = url
    return names, homepages


def discover_minutes(session, code: str, name: str, homepage: str) -> dict[str, str]:
    import discover_minutes_urls

    found = discover_minutes_urls.discover_one(
        session, code, name, homepage,
        max_pages=18, max_depth=3, timeout=15.0, page_delay=0.7,
    )
    return {
        "url": str(found.candidate_url or ""),
        "system_type": str(found.system_type or ""),
        "confidence": str(found.confidence or "none"),
        "note": str(found.evidence or found.note or ""),
    }


def discover_reiki(session, code: str, name: str, homepage: str) -> dict[str, str]:
    import discover_reiki_urls

    finding = discover_reiki_urls.Finding(
        slug="", code=code, name=name, registered_url="", registered_system=""
    )
    finding = discover_reiki_urls.discover_one(session, finding, homepage, pause=0.5)
    # 入口を開いて中身まで確かめられたものだけを採用する。系統を推定できた
    # だけでは、例規集ではない別のページを掴んでいることがある。
    confidence = "high" if (finding.verified == "ok" and finding.detected_system) else "low"
    return {
        "url": str(finding.entry_url or ""),
        "system_type": str(finding.detected_system or ""),
        "confidence": confidence,
        "note": str(finding.evidence or finding.note or ""),
    }


DISCOVERERS = {"gijiroku": discover_minutes, "reiki": discover_reiki}


def run(task_name: str, *, limit: int = DEFAULT_LIMIT, retry_days: int = 14,
        dry_run: bool = False) -> dict:
    if task_name not in REGISTRY:
        raise ValueError(f"未対応の task: {task_name}")

    # 入口が死んだ自治体を先に。前は取れていたので、見つかればすぐ戻る。URL の無い自治体は
    # 何度探しても見つからないものが多く、そちらを先にすると枠が残らない。
    dead = dead_entries(task_name)
    codes = due_dead_entries(task_name, dead, retry_days=retry_days)
    # 次に、入口は生きているのに内容が古いもの（例規だけ）。
    stale = {code: url for code, url in stale_reiki_entries().items() if code not in dead} if task_name == "reiki" else {}
    codes += due_dead_entries(task_name, stale, retry_days=max(retry_days, STALE_RETRY_DAYS))
    if limit:
        codes = codes[:limit]
    if not limit or len(codes) < limit:
        codes += [
            code
            for code in discovered_sources.due_codes(
                task_name, unresolved_codes(task_name), retry_days=retry_days,
                limit=(limit - len(codes)) if limit else 0,
            )
            if code not in codes
        ]
    if not codes:
        print(f"[INFO] {task_name}: 探索する自治体はありません", flush=True)
        return {"task": task_name, "checked": 0, "registered": 0}

    import requests

    names, homepages = load_names_and_homepages()
    session = requests.Session()
    discover = DISCOVERERS[task_name]

    registered = 0
    for index, code in enumerate(codes, 1):
        name = names.get(code, "")
        homepage = homepages.get(code, "")
        replaces_url = dead.get(code, "") or stale.get(code, "")
        if not homepage:
            if not dry_run:
                discovered_sources.record(task_name, code, confidence="none",
                                          note="公式ホームページ URL が無い", replaces_url=replaces_url)
            print(f"[{index}/{len(codes)}] × {code} {name} 公式ホームページ URL が無い", flush=True)
            continue
        try:
            behind = search_system_behind(replaces_url) if task_name == "gijiroku" and replaces_url else None
            found = behind or discover(session, code, name, homepage)
            if code in stale:
                found = newer_than_registered(session, found, replaces_url, code, name)
        except Exception as error:
            found = {"url": "", "system_type": "", "confidence": "none", "note": f"error: {error}"}

        if replaces_url and found["url"].strip() == replaces_url:
            # 死んだ入口しか見つからなかった。差し替える先が無い。
            found = {**found, "note": f"登録と同じ入口しか見つからない: {found['note']}"}
        usable = discovered_sources.is_usable(found) and found["url"].strip() != replaces_url
        mark = "○" if usable else "×"
        print(
            f"[{index}/{len(codes)}] {mark} {code} {name} "
            f"{found['confidence']:6s} {found['system_type'] or '-':16s} "
            f"{found['url'] or found['note']}",
            flush=True,
        )
        if dry_run:
            continue
        discovered_sources.record(
            task_name, code,
            url=found["url"], system_type=found["system_type"],
            confidence=found["confidence"], note=found["note"],
            replaces_url=replaces_url,
        )
        if usable:
            registered += 1

    print(
        f"[INFO] {task_name}: {len(codes)}件を探索し、{registered}件を取得対象に加えました"
        + ("（--dry-run のため記録していません）" if dry_run else ""),
        flush=True,
    )
    return {"task": task_name, "checked": len(codes), "registered": registered}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="取得元 URL が空の自治体を探索して埋める。")
    parser.add_argument("--task", choices=sorted(REGISTRY), required=True)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT,
                        help="1 回で探索する自治体数（0 は無制限）")
    parser.add_argument("--retry-days", type=int, default=14,
                        help="同じ自治体を探索し直すまでの日数")
    parser.add_argument("--dry-run", action="store_true", help="記録せず結果だけ表示する")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    run(args.task, limit=args.limit, retry_days=args.retry_days, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
