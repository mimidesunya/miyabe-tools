#!/usr/bin/env python3
"""文字情報のない PDF を OCR で本文にする、後追いの掃き取り。

紙をスキャンしただけの PDF は `extract_pdf_text` が空文字を返し、その会議は
`empty_pdf_text` として除外される。2026-09-06 の点検では 144 自治体・3,860 件
がこの形だった。OCR が無い限り、何周回しても同じように除外される。

**通常の巡回に OCR を混ぜない。** 1 件に数十秒かかるので、取得の周期へ入れる
と一巡が数日延びる。ここでは対象の自治体だけを選び、OCR を有効にして
既存のスクレイパをもう一度走らせる。保存も題名の補正も会議録判定も、
通常の経路がそのまま効く。

OCR で本文になった会議は次から `skipped_existing` になるので、**毎周回
再取得していた無駄も同時に消える**。取れなかった分は試行回数で打ち切る
（`tools/gijiroku/pdf_ocr.py`）。

**掃き取りは 1 本ずつ。** 3 時間おきに始まるのに 1 自治体に 6 時間まで許すので、
前の回が続いていることがある。二重に走ると、どちらも件数の多い順の先頭から選んで
同じ自治体を読み、索引の worker を 2 つふさぐ（2026-12-26、美深町）。

    python tools/tasks/ocr_backfill.py --limit 3
    python tools/tasks/ocr_backfill.py --list
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(WORKSPACE_ROOT))
sys.path.append(str(WORKSPACE_ROOT / "tools"))
sys.path.append(str(WORKSPACE_ROOT / "tools" / "gijiroku"))

import document_crawl  # noqa: E402
import gijiroku_targets  # noqa: E402
import pdf_ocr  # noqa: E402
import rtf_text  # noqa: E402
import second_sources  # noqa: E402
from tools.tasks.runner import process_group_popen_kwargs, terminate_process_group  # noqa: E402

WORK_ROOT = WORKSPACE_ROOT / "work" / "gijiroku"
# 1 回の掃き取りで扱う自治体数。1 自治体に数十分かかることがある。
DEFAULT_LIMIT = 2
# 会議録スクレイパの入口。scrape_all_minutes と同じ対応表を使う。
SCRAPER_TIMEOUT_SECONDS = 6 * 60 * 60
# 掃き取りが続いている間の鍵（`work/gijiroku/.ocr-backfill.lock`）。
LOCK_NAME = "ocr-backfill"
# PDF の中身の印の控え。3 時間おきに 2,000 本ほどを読み直さないよう、大きさと更新時刻が同じなら使い回す。
DIGESTS_NAME = "ocr_digests.json"
# 途中で止まった実行の結果は件数が合わない。合うものを新しい方からこれだけ探す。
RESULTS_TO_LOOK = 6


def empty_pdf_count(work_dir: Path) -> int:
    """その自治体で「文字情報が無い」として除外された件数。

    項目ごとの結果は実行のたびに消えるので、実行の要約に残る件数を見る
    （`scrape_state.json` の `validation.status_counts.empty_pdf_text`）。
    """
    try:
        state = json.loads((work_dir / "scrape_state.json").read_text(encoding="utf-8"))
    except Exception:
        return 0
    validation = state.get("validation") if isinstance(state, dict) else None
    if not isinstance(validation, dict):
        return 0
    counts = validation.get("status_counts")
    if not isinstance(counts, dict):
        return 0
    try:
        return max(0, int(counts.get("empty_pdf_text") or 0))
    except (TypeError, ValueError):
        return 0


def settled_count(work_dir: Path) -> int:
    """もう OCR を試さなくてよい件数。読めたものと、試し尽くしたもの。

    **読めたものも引く。** 通常の巡回は OCR 無しで走るので、OCR で本文に
    できた PDF も毎回「文字情報が無い」と数え直される。読めた分を引かないと
    件数が永久に減らず、同じ自治体が待ち行列の先頭に居座る（三宅町 235・
    士幌町 87 は 9 月初めに OCR 済みなのに、2 時間おきに 50 分ずつ
    取り直していた）。
    """
    return sum(
        1
        for entry in pdf_ocr.load_attempts(work_dir).values()
        if isinstance(entry, dict) and pdf_ocr.is_settled(entry)
    )


def empty_pdf_paths(work_dir: Path, empty: int) -> list[Path] | None:
    """「文字情報が無い」とされた PDF の置き場所。最後まで走った実行の結果から読む。分からなければ None。"""
    for result in sorted(work_dir.glob("run_result_*.csv"), reverse=True)[:RESULTS_TO_LOOK]:
        try:
            with result.open(encoding="utf-8-sig", newline="") as handle:
                rows = [row for row in csv.DictReader(handle) if row.get("status") == "empty_pdf_text"]
        except (OSError, UnicodeError, csv.Error):
            continue
        if len(rows) != empty:
            continue
        if any(row.get("pdf") is None for row in rows):
            return None  # PDF の置き場所を書いていなかった頃の結果。
        return [Path(path) for row in rows for path in str(row["pdf"]).split("|") if path]
    return None


def pdf_digests(work_dir: Path, paths: list[Path]) -> dict[Path, str]:
    """PDF ごとの中身の印。OCR に掛けられないもの（RTF・手元に無い）は空。"""
    try:
        known = json.loads((work_dir / DIGESTS_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        known = {}
    known = known if isinstance(known, dict) else {}
    digests: dict[Path, str] = {}
    kept: dict[str, list] = {}
    for path in paths:
        try:
            stat = path.stat()
            saved = known.get(str(path))
            if not isinstance(saved, list) or saved[:2] != [stat.st_size, stat.st_mtime_ns]:
                with path.open("rb") as handle:
                    readable = not rtf_text.looks_like_rtf(handle.read(64))
                saved = [stat.st_size, stat.st_mtime_ns, pdf_ocr.file_digest(path) if readable else ""]
        except OSError:
            digests[path] = ""
            continue
        kept[str(path)] = saved
        digests[path] = str(saved[2])
    if kept != known:
        document_crawl.write_json(work_dir / DIGESTS_NAME, kept)
    return digests


def unread_count(work_dir: Path) -> int:
    """OCR でまだ読んでいない件数。

    **引き算で数えない。** 「文字の無い PDF の数 − 読めた数」で数えていたが、読めて保存した
    会議は次の巡回で「文字の無い PDF」に入らないので、読めた分を二重に引いていた。0 以下に
    なった自治体は待ち行列から消え、一度も試していない PDF も、時間切れで試し直すはずの PDF も
    残ったままになる（2026-12-26、八雲町は 83 件のうち 63 件、長野原町は 7 件すべて）。
    PDF を 1 本ずつ、読んだ記録と突き合わせる。
    """
    empty = empty_pdf_count(work_dir)
    if empty <= 0:
        return 0
    attempts = pdf_ocr.load_attempts(work_dir)
    paths = empty_pdf_paths(work_dir, empty)
    if paths is None:
        # 途中で止まった実行しか無い。引き算と、失敗して試し直せる記録の、多い方で見る。
        retry = sum(1 for entry in attempts.values() if isinstance(entry, dict) and not pdf_ocr.is_settled(entry))
        return max(empty - settled_count(work_dir), min(empty, retry))
    digests = pdf_digests(work_dir, paths)
    return sum(1 for path in paths if digests[path] and pdf_ocr.is_unread(attempts, path.name, digests[path], renamed=True))


def scrapeable_slugs() -> set[str]:
    """台帳で取得してよい（enabled）自治体の slug。"""
    return {str(target.get("slug") or "") for target in gijiroku_targets.iter_scrapeable_gijiroku_targets()}


def pending_targets() -> list[tuple[str, int]]:
    """OCR 待ちの自治体を、件数の多い順に返す。

    読めた分と試し尽くした分は数えない。全部片付いた自治体は載せない。
    そうしないと、OCR 済みの自治体や OCR でも読めない自治体を毎回選び直す。

    **取得対象でない自治体も載せない。** 作業ディレクトリは取得対象から外したあとも
    残る。外した自治体は取得器を起動した時点で落ちるので、件数の多い順の先頭に
    居座ると、掃き取りは毎回そこで終わる（2026-10-12 まで、取得元が台帳から消えた
    猿払村と取得対象外にした留寿都村が先頭に居座り、3 時間ごとの掃き取りが毎回
    1 秒で終わっていた）。

    2 つ目の置き場（`tools/gijiroku/second_sources.py`）は状態を別に持つので、
    `31202-yonago-shi/second_source` という名前で別に数える。
    """
    pending: list[tuple[str, int]] = []
    if not WORK_ROOT.is_dir():
        return pending
    enabled = scrapeable_slugs()
    for work_dir in sorted(WORK_ROOT.iterdir()):
        if not work_dir.is_dir() or work_dir.name not in enabled:
            continue
        for place in (work_dir, work_dir / second_sources.WORK_NAME):
            remaining = unread_count(place)
            if remaining > 0:
                pending.append((place.relative_to(WORK_ROOT).as_posix(), remaining))
    pending.sort(key=lambda row: -row[1])
    return pending


def child_command(target: dict) -> list[str]:
    system_type = str(target.get("system_type") or "")
    script = gijiroku_targets.canonical_minutes_system_type(system_type)
    from tools.gijiroku import scrape_all_minutes

    relative = scrape_all_minutes.SUPPORTED_SYSTEMS.get(script)
    if not relative:
        raise ValueError(f"OCR に対応していない系統: {system_type}")
    return [
        sys.executable,
        str(WORKSPACE_ROOT / "tools" / "gijiroku" / relative),
        "--slug", str(target.get("slug") or ""),
    ]


def run_second_source(slug: str, *, timeout_seconds: int) -> dict:
    from tools.tasks import second_sources_sweep

    target = second_sources.second_target(gijiroku_targets.load_gijiroku_target(slug))
    if target is None:
        raise ValueError(f"2 つ目の置き場の登録が無い: {slug}")
    result = second_sources_sweep.run_one(target, timeout_seconds=timeout_seconds, ocr=True)
    return {"slug": slug, "returncode": 0 if result["ok"] else 1, "ocr_lines": result["changed"]}


def run_one(slug: str, *, timeout_seconds: int = SCRAPER_TIMEOUT_SECONDS) -> dict:
    slug, _separator, place = slug.partition("/")
    if place == second_sources.WORK_NAME:
        return run_second_source(slug, timeout_seconds=timeout_seconds)
    target = gijiroku_targets.load_gijiroku_target(slug)
    command = child_command(target)
    environment = dict(os.environ, MIYABE_MINUTES_OCR="1")
    print(f"[INFO] OCR 付きで取り直します: {slug} [{target.get('system_type')}]", flush=True)
    with subprocess.Popen(
        command,
        cwd=str(WORKSPACE_ROOT),
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        **process_group_popen_kwargs(),
    ) as process:
        try:
            output, _ = process.communicate(timeout=timeout_seconds)
        finally:
            # 時間切れや停止のとき、取得器が動かしている OCR も一緒に止める。残すと、誰も見ていない OCR が
            # 枠を取らないまま GPU を使い続ける。
            if process.poll() is None:
                terminate_process_group(process)
    tail = [line for line in (output or "").splitlines() if "OCR" in line]
    for line in tail[-5:]:
        print(f"    {line}", flush=True)
    return {
        "slug": slug,
        "returncode": process.returncode,
        "ocr_lines": len(tail),
    }


def run(limit: int = DEFAULT_LIMIT) -> dict:
    if pdf_ocr.tool_directory() is None:
        print("[WARN] NDLOCR-Lite が見つかりません。OCR の掃き取りは何もしません。", flush=True)
        return {"checked": 0, "reason": "NDLOCR-Lite が無い"}
    with document_crawl.file_lock(WORK_ROOT, LOCK_NAME, wait=False) as held:
        if not held:
            print("[INFO] 前の OCR の掃き取りが続いています。今回は何もしません。", flush=True)
            return {"checked": 0, "reason": "前の掃き取りが続いている"}
        return sweep(limit)


def sweep(limit: int) -> dict:
    targets = pending_targets()
    if not targets:
        print("[INFO] OCR 待ちの自治体はありません", flush=True)
        return {"checked": 0}

    # 対象を読めずに落ちた自治体（台帳がこの間に変わったなど）は数に入れず、次へ進む。
    # 数に入れると、落ちる自治体が先頭にある限り OCR が 1 件も進まない。
    handled = []
    ran = 0
    for slug, remaining in targets:
        if ran >= max(1, int(limit)):
            break
        try:
            result = run_one(slug)
            ran += 1
        except ValueError as error:
            # 対象の読み込み・系統の判定で落ちた。取得器は走っていない。
            result = {"slug": slug, "error": str(error)}
        except Exception as error:
            ran += 1
            result = {"slug": slug, "error": str(error)}
        result["pending_before"] = remaining
        handled.append(result)
    print(f"[INFO] {len(handled)}自治体を OCR 付きで取り直しました", flush=True)
    return {"checked": len(handled), "targets": handled}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="文字情報のない PDF を OCR で本文にする。")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="1 回で扱う自治体数")
    parser.add_argument("--list", action="store_true", help="対象の自治体と件数だけを表示する")
    parser.add_argument("--slug", default="", help="自治体を 1 つだけ指定する")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    # 止められたら、動かしている取得器と OCR も止めてから終わる（`run_one` の後始末を通す）。
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    if args.list:
        rows = pending_targets()
        total = sum(count for _slug, count in rows)
        print(f"OCR 待ち: {len(rows)}自治体 / {total}件")
        for slug, count in rows[:40]:
            print(f"  {count:5d}  {slug}")
        return 0
    if args.slug:
        print(run_one(args.slug))
        return 0
    run(limit=args.limit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
