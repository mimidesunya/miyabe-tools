#!/usr/bin/env python3
"""保存してある原本の PDF から、本文を頁の区切り入りで取り出し直す（取得し直しはしない）。

2026-12-24 までの取得は、頁を空行でつないで書いていたので「何頁に当たったか」が出せず、約 7% の文書は
文字が化けたまま入っていた（`pdf_text.py`）。OCR で読んだ本文は触らない（そちらは `ocr_docs.py --reread-unpaged`）。

- 化けた頁が多い文書は `needs_ocr` に戻す。次に OCR を流すと読まれる。
- 読み終わった文書には manifest の `text_reader` に版を書く。止めても続きから。
- 取得と同時に走らせてよい。取得の最中の自治体は飛ばして、最後に名前を出す（もう一度流せばよい）。

    python3 tools/municipal_docs/reread_pdf_text.py --workers 6
    python3 tools/municipal_docs/reread_pdf_text.py --code 14130 --dry-run
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import logging
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(Path(__file__).resolve().parent))
sys.path.append(str(WORKSPACE_ROOT / "tools"))

from document_crawl import (  # noqa: E402
    MIN_TEXT_CHARS,
    file_lock,
    load_manifest,
    text_document,
    write_bytes,
    write_json,
)
from pdf_text import READER, read_pdf  # noqa: E402

DEFAULT_WORK_ROOT = WORKSPACE_ROOT / "work" / "municipal_docs"
# これだけ読むごとに manifest へ書く。
CHECKPOINT_EVERY = 200


def wanted(entry: object) -> bool:
    return (isinstance(entry, dict) and entry.get("file_type") == "pdf" and entry.get("text_status") == "ok"
            and not str(entry.get("text_source") or "").startswith("ocr:")
            and entry.get("text_reader") != READER and bool(entry.get("file")) and bool(entry.get("sha256")))


def apply(work_dir: Path, changes: dict[str, dict], dry_run: bool) -> None:
    """読んだ結果を manifest に書く。読んでいる間に原本が差し替わっていたら、その文書は書かない。"""
    if dry_run or not changes:
        return
    with file_lock(work_dir, "manifest"):
        manifest = load_manifest(work_dir)
        documents = manifest.get("documents") or {}
        for doc_id, change in changes.items():
            entry = documents.get(doc_id)
            if not wanted(entry) or entry["sha256"] != change["sha256"]:
                continue
            body = change["body"]
            entry.update({"text_reader": READER, "pages": change["pages"], "text_chars": len(body) - body.count("\f")})
            entry.pop("garbled_pages", None)
            if change["garbled"]:
                entry["garbled_pages"] = change["garbled"]
            if change["ocr"]:
                entry.update({"text_status": "needs_ocr", "text_file": "", "text_chars": 0})
            else:
                write_bytes(work_dir / "text" / f"{doc_id}.txt.gz",
                            gzip.compress(text_document(entry, body).encode("utf-8")))
                entry["text_file"] = f"text/{doc_id}.txt.gz"
        write_json(work_dir / "manifest.json", manifest)


def reread_one(work_dir: Path, dry_run: bool = False) -> Counter:
    """1 自治体を読み直す。"""
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    counts: Counter = Counter()
    with file_lock(work_dir, "scrape", wait=False) as held:
        if not held:
            counts["busy"] += 1
            return counts
        changes: dict[str, dict] = {}
        for doc_id, entry in sorted((load_manifest(work_dir).get("documents") or {}).items()):
            if not wanted(entry):
                continue
            try:
                raw = (work_dir / str(entry["file"])).read_bytes()
            except OSError:
                counts["missing_file"] += 1
                continue
            if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
                counts["sha256_mismatch"] += 1
                continue
            result = read_pdf(raw)
            body = result.body
            if not result.pages or (not body and not result.garbled):
                # 前は読めたのに今回は読めない。前の本文を残す。
                counts["kept_old"] += 1
                continue
            ocr = result.mostly_garbled or len(body) - body.count("\f") < MIN_TEXT_CHARS and result.garbled > 0
            changes[doc_id] = {"sha256": entry["sha256"], "pages": len(result.pages), "body": body,
                               "garbled": result.garbled, "ocr": ocr}
            counts["to_ocr" if ocr else "reread"] += 1
            counts["pages"] += len(result.pages)
            if len(changes) >= CHECKPOINT_EVERY:
                apply(work_dir, changes, dry_run)
                changes = {}
        apply(work_dir, changes, dry_run)
    return counts


def reread_named(job: tuple[str, bool]) -> tuple[str, Counter]:
    path, dry_run = job
    try:
        return Path(path).name, reread_one(Path(path), dry_run)
    except Exception as exc:  # 1 自治体の失敗で全体を止めない
        return Path(path).name, Counter({f"error:{type(exc).__name__}": 1})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="保存してある PDF から、頁の区切り入りの本文を取り出し直す")
    parser.add_argument("--work-root", type=Path, default=DEFAULT_WORK_ROOT)
    parser.add_argument("--code", action="append", default=[], help="団体コード（複数可）。省くと全国")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--dry-run", action="store_true", help="読むだけで書かない")
    args = parser.parse_args(argv)
    jobs = [(str(path.parent), args.dry_run) for path in sorted(args.work_root.glob("[0-9]*/manifest.json"))
            if not args.code or path.parent.name.split("-")[0] in args.code]
    total: Counter = Counter()
    busy: list[str] = []
    with ProcessPoolExecutor(max_workers=max(1, args.workers)) as pool:
        for done, (name, counts) in enumerate(pool.map(reread_named, jobs), start=1):
            total.update(counts)
            if counts["busy"]:
                busy.append(name)
            if done % 50 == 0 or done == len(jobs):
                print(f"[REREAD] {done}/{len(jobs)} {name} {json.dumps(dict(total), ensure_ascii=False)}", flush=True)
    if busy:
        print(f"[REREAD] 取得の最中で飛ばした {len(busy)} 団体: {' '.join(busy)}", flush=True)
    return 1 if any(key.startswith("error:") for key in total) else 0


if __name__ == "__main__":
    raise SystemExit(main())
