#!/usr/bin/env python3
"""会議録の 2 つ目の置き場（`tools/gijiroku/second_sources.py`）を、少しずつ見て回る。

通常の巡回は 1 自治体に 1 つの入口だけを見る。2 つ目は古い会議録や委員会の記録で、
増えるのは月に数件なので、ここで 1 日 2 回、前に見てから 30 日たったものを 2 自治体ずつ取り直す。
取れたものが増えたら、その自治体を索引の順番に入れる。

最初にまとめて取るときは、いくつか並べて動かしてよい。同じ自治体は鍵で 1 つしか動かず、
ほかの列が動かしている・済ませた自治体は飛ばして次へ進む。

    python tools/tasks/second_sources_sweep.py --list
    python tools/tasks/second_sources_sweep.py --slug 31202
    python tools/tasks/second_sources_sweep.py --limit 4
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(WORKSPACE_ROOT))
sys.path.append(str(WORKSPACE_ROOT / "tools"))
sys.path.append(str(WORKSPACE_ROOT / "tools" / "gijiroku"))

import gijiroku_targets  # noqa: E402
from document_crawl import file_lock  # noqa: E402
from tools.tasks import index_outbox  # noqa: E402
import second_sources  # noqa: E402

DEFAULT_LIMIT = 2
FRESH_SECONDS = 30 * 24 * 60 * 60
RETRY_SECONDS = 24 * 60 * 60
RUN_NAME = "last_run.json"
# 索引の worker の 1 本を使うので、長居しない。取れた分は残り、次の番で続きを取る。
SCRAPER_TIMEOUT_SECONDS = 90 * 60


def targets() -> list[dict]:
    """2 つ目の置き場を登録した自治体の、2 つ目の方の対象。取得をやめた自治体は除く。"""
    rows = second_sources.load_rows()
    found = (second_sources.second_target(target, rows) for target in gijiroku_targets.iter_scrapeable_gijiroku_targets())
    return [target for target in found if target is not None]


def last_run(target: dict) -> dict:
    try:
        loaded = json.loads((Path(target["work_dir"]) / RUN_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def is_due(target: dict, now: float) -> bool:
    run = last_run(target)
    wait = FRESH_SECONDS if run.get("ok") else RETRY_SECONDS
    return now - float(run.get("finished_at") or 0) >= wait


def due_targets(now: float | None = None) -> list[dict]:
    """見る番の来た自治体。長く見ていないものから。"""
    moment = time.time() if now is None else now
    due = [target for target in targets() if is_due(target, moment)]
    return sorted(due, key=lambda target: float(last_run(target).get("finished_at") or 0))


def saved_files(target: dict) -> dict[str, tuple[int, int]]:
    root = Path(target["downloads_dir"])
    return {
        path.relative_to(root).as_posix(): (path.stat().st_size, path.stat().st_mtime_ns)
        for path in root.rglob("*.txt*")
        if path.is_file()
    }


def command_for(target: dict) -> list[str]:
    from tools.gijiroku import scrape_all_minutes

    relative = scrape_all_minutes.SUPPORTED_SYSTEMS.get(str(target["system_type"]))
    if not relative:
        raise ValueError(f"取得器が無い系統: {target['system_type']}")
    return [sys.executable, str(WORKSPACE_ROOT / "tools" / "gijiroku" / relative), "--slug", str(target["slug"])]


def run_one(target: dict, *, timeout_seconds: int = SCRAPER_TIMEOUT_SECONDS, ocr: bool = False) -> dict:
    slug = str(target["slug"])
    print(f"[INFO] 2 つ目の置き場を見ます: {slug} {target['source_url']}", flush=True)
    before = saved_files(target)
    environment = {**os.environ, second_sources.ENVIRONMENT: "1"}
    if ocr:  # 文字の無い PDF を読む。`ocr_backfill.py` から呼ぶ。
        environment["MIYABE_MINUTES_OCR"] = "1"
    try:
        returncode = subprocess.run(
            command_for(target), cwd=str(WORKSPACE_ROOT), env=environment, timeout=timeout_seconds
        ).returncode
    except subprocess.TimeoutExpired:
        returncode = -1
    after = saved_files(target)
    changed = sum(before.get(name) != stamp for name, stamp in after.items())
    result = {"slug": slug, "ok": returncode == 0, "saved": len(after), "changed": changed, "finished_at": time.time()}
    work_dir = Path(target["work_dir"])
    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / RUN_NAME).write_text(json.dumps(result, ensure_ascii=False) + "\n", encoding="utf-8")
    if changed:
        # 失敗して途中まででも、取れた分は検索に出す。
        index_outbox.record_pending("minutes", slug)
    print(f"[INFO] {slug}: 保存 {len(after)} 件、増えたか変わった {changed} 件", flush=True)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="1 回で見る自治体の数")
    parser.add_argument("--slug", default="", help="自治体を 1 つだけ、順番を待たずに見る")
    parser.add_argument("--timeout-minutes", type=int, default=SCRAPER_TIMEOUT_SECONDS // 60, help="1 自治体にかける時間の上限")
    parser.add_argument("--list", action="store_true", help="登録と前に見た時刻を並べるだけ")
    args = parser.parse_args(argv)
    if args.list:
        for target in targets():
            print(target["slug"], target["source_url"], json.dumps(last_run(target), ensure_ascii=False))
        return 0
    chosen = due_targets()
    if args.slug:
        chosen = [target for target in targets() if gijiroku_targets.gijiroku_target_matches_slug(target, args.slug)]
        if not chosen:
            print(f"[ERROR] 2 つ目の置き場の登録がありません: {args.slug}", file=sys.stderr)
            return 2
    failed = visited = 0
    for target in chosen:
        if visited >= max(1, args.limit):
            break
        with file_lock(Path(target["work_dir"]), "sweep", wait=False) as held:
            if not held or not (args.slug or is_due(target, time.time())):
                continue
            visited += 1
            failed += not run_one(target, timeout_seconds=max(1, args.timeout_minutes) * 60)["ok"]
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
