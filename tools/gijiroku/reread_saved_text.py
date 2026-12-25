#!/usr/bin/env python3
"""字の化けた会議録を、残してある PDF から読み直す（取得し直しはしない）。

2026-12-25 までの取得は、文字の対応表が無い PDF をフォントの中の番号のまま保存していた。取得器は
読めるようにしたが、保存した本文があれば読み直さないので、前の分は化けたまま検索に出ていた。

- 読めた頁が増えたものだけ書き替える。前の本文は `_archive` へ移す。
- PDF からも読めないものは `_archive` へ移すだけにする。次の周回が「文字の無い PDF」として
  OCR の掃き取りに回す。
- 題名と開催日の見出しは触らない。次の周回が、読めた本文から付け直す。

    python3 tools/gijiroku/reread_saved_text.py --dry-run
    python3 tools/gijiroku/reread_saved_text.py --slug 19365-minobu-cho
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.append(str(Path(__file__).resolve().parent))

from tools.gijiroku import gijiroku_storage, saved_text  # noqa: E402
from tools.gijiroku.scrapers import kami_city_pdf  # noqa: E402
from tools.municipal_docs import pdf_text  # noqa: E402

DEFAULT_WORK_ROOT = REPO_ROOT / "work" / "gijiroku"
_SOURCE_RE = re.compile(r"(?m)^出典[:：]\s*(\S+)")


def recorded_pdfs(work_dir: Path) -> dict[str, Path]:
    """実行の記録（`run_result_*.csv`）にある、原典の URL と残した PDF の組。新しい記録を採る。"""
    found: dict[str, Path] = {}
    for path in sorted(work_dir.glob("run_result_*.csv")):
        try:
            with path.open(encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    name = str(row.get("pdf") or "")
                    if "/pdfs/" in name and row.get("url"):
                        found[row["url"]] = work_dir / "pdfs" / name.split("/pdfs/", 1)[1]
        except (OSError, csv.Error, UnicodeDecodeError):
            continue
    return found


def named_pdfs(work_dir: Path) -> dict[str, list[Path]]:
    """`平成17年/3107_平成17年第1回定例会.pdf` を、番号を外した名前で引く表。"""
    found: dict[str, list[Path]] = {}
    root = work_dir / "pdfs"
    for path in root.rglob("*.pdf"):
        key = path.relative_to(root).with_name(re.sub(r"^\d+_", "", path.stem)).as_posix()
        found.setdefault(key, []).append(path)
    return found


def saved_name(path: Path, downloads: Path) -> str:
    return re.sub(r"\.txt(?:\.gz)?$", "", path.relative_to(downloads).as_posix())


def read_again(raw: bytes) -> str:
    """頁の本文を空行でつなぐ。読めない頁は空になっている。"""
    pages = pdf_text.read_pdf(raw).pages
    return kami_city_pdf.normalize_pdf_text("\n\n".join(page for page in pages if page.strip()))


def reread_one(work_dir: Path, dry_run: bool = False) -> Counter:
    counts: Counter = Counter()
    downloads = work_dir / "downloads"
    recorded: dict[str, Path] | None = None
    named: dict[str, list[Path]] = {}
    for path in sorted(downloads.rglob("*.txt*")):
        if not path.name.endswith((".txt", ".txt.gz")):
            continue
        try:
            old = gijiroku_storage.read_text_auto(path)
        except Exception:
            counts["unreadable_file"] += 1
            continue
        counts["seen"] += 1
        before = saved_text.garbled_parts(old)
        if not before:
            continue
        counts["garbled"] += 1
        if recorded is None:
            recorded, named = recorded_pdfs(work_dir), named_pdfs(work_dir)
        header, old_body = saved_text.split_header(old)
        source = _SOURCE_RE.search(header)
        pdf = recorded.get(source.group(1)) if source else None
        if pdf is None or not pdf.is_file():
            same_name = named.get(saved_name(path, downloads), [])
            pdf = same_name[0] if len(same_name) == 1 else None
        if pdf is None or not header:
            counts["no_pdf"] += 1
            continue
        try:
            body = read_again(gijiroku_storage.read_bytes(pdf))
        except Exception:
            counts["pdf_error"] += 1
            continue
        if len(re.sub(r"\s", "", body)) < 200:
            # PDF からも読めない。本文を退けておけば、次の周回で OCR に回る。
            counts["to_ocr"] += 1
            if not dry_run:
                gijiroku_storage.quarantine_invalid_file(path, reason="garbled_text")
            continue
        after = saved_text.garbled_parts(header + body)
        if after >= before:
            counts["kept_old"] += 1
            continue
        counts["reread"] += 1
        if not dry_run:
            # 前の本文は、書き替えるときに `_archive` へ写される。
            gijiroku_storage.write_text(path, header + body + "\n", compress=path.name.endswith(".gz"))
    return counts


def reread_named(job: tuple[str, bool]) -> tuple[str, Counter]:
    path, dry_run = job
    logging.getLogger("pypdf").setLevel(logging.CRITICAL)
    try:
        return Path(path).name, reread_one(Path(path), dry_run)
    except Exception as exc:  # 1 自治体の失敗で全体を止めない
        return Path(path).name, Counter({f"error:{type(exc).__name__}": 1})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--work-root", type=Path, default=DEFAULT_WORK_ROOT)
    parser.add_argument("--slug", action="append", default=[], help="自治体（複数可）。省くと全国")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--dry-run", action="store_true", help="読むだけで書かない")
    args = parser.parse_args(argv)
    jobs = [
        (str(path.parent), args.dry_run)
        for path in sorted(args.work_root.glob("*/pdfs"))
        if not args.slug or path.parent.name in args.slug
    ]
    total: Counter = Counter()
    with ProcessPoolExecutor(max_workers=max(1, args.workers)) as pool:
        for name, counts in pool.map(reread_named, jobs):
            total.update(counts)
            if counts["garbled"] or any(key.startswith("error:") for key in counts):
                print(f"[REREAD] {name} {json.dumps(dict(counts), ensure_ascii=False)}", flush=True)
    print(f"[REREAD] 終わり {len(jobs)} 自治体 {json.dumps(dict(total), ensure_ascii=False)}", flush=True)
    return 1 if any(key.startswith("error:") for key in total) else 0


if __name__ == "__main__":
    raise SystemExit(main())
