#!/usr/bin/env python3
"""集めた自治体の文書のうち、画像だけの PDF を NDLOCR-Lite で読んで本文にする（OCR）。

取得器（`scrape_docs.py`）は、文字を取れない PDF を `text_status: needs_ocr` として
本文を作らずに置く。政務活動費は約 8 割がこの形で、全国で 80 万頁ほどになる見込み
（9 団体の試しで 42,224 頁）。GPU で 1 頁 1.2 秒でも全部で 1 週間ほどかかるので、
全国の OCR 待ちを 1 つの列に並べ、役に立つ物から読む（`doc/municipal-docs.md` の
「OCR の順番」）:

1. **一覧・概要・収支報告書・手引など**（領収書の束でない物）。薄くて、誰がいくら何に
   使ったかが分かる。
2. **政務活動費の厚い物**（11 頁以上）。議員・会派ごとの収支報告書だが、1〜2 頁目のあとは
   綴じ込んだ領収書や請求書が続く（2026-12-24 に福井県・愛知県・さいたま市・島根県・松山市・
   奈良市の 6 本を開いて、6 本ともこの形）。
3. **領収書・証拠書類の束**。

どの段も新しい年度から、同じ年度の中は頁の少ない物から読む。多くの団体が早く
検索に載り、神戸市のような大きい束は後ろに回る。領収書を本格的に読む前に、
`--tier 3 --code 28100 --limit-docs 3` などで、店名・金額・日付が取れるかを確かめる。

- 原典のファイルは変えない。本文 `text/<doc_id>.txt.gz` と manifest の印だけを書く
  （`text_status: ok`・`text_source: ocr:ndlocr-lite`）。
- 取れなかった PDF は、試した回数と原典の指紋を自治体ごとに残し（`ocr_attempts.json`、
  `tools/gijiroku/pdf_ocr.py` の記録）、同じ中身は上限回数で打ち切る。取得元が差し替えたら
  また試す。
- manifest は 1 本読むたびに読み直して書き戻す（止めても続きから。読んでいる間に原典が
  差し替わっていたら書かない）。
- 取得器（`scrape_docs.py`）と同時に走らせてよい。manifest を書くときは両方が
  `document_crawl.file_lock` を取り、取得器は OCR の結果を拾い直してから書く。
- GPU は `MIYABE_NDLOCR_DEVICE=cuda` で使う。同時に GPU で読むのは会議録の索引 worker と
  合わせて `MIYABE_NDLOCR_GPU_SLOTS` 本（既定 2）までで、あふれた分は CPU で読む。
  なので `--workers` は 2 までがよい。

    python3 tools/municipal_docs/ocr_docs.py --kinds seimu --dry-run          # 並べて数えるだけ
    python3 tools/municipal_docs/ocr_docs.py --kinds seimu --tier 1 --workers 2
    python3 tools/municipal_docs/ocr_docs.py --kinds seimu --tier 2 --code 28100 --limit-docs 3
"""

from __future__ import annotations

import argparse
import gzip
import re
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WORK_ROOT = WORKSPACE_ROOT / "work" / "municipal_docs"
sys.path.append(str(WORKSPACE_ROOT / "tools"))
sys.path.append(str(WORKSPACE_ROOT / "tools" / "gijiroku"))

import pdf_ocr  # noqa: E402
from document_crawl import file_lock, load_manifest, now_text, text_document, write_json  # noqa: E402

OCR_SOURCE = "ocr:ndlocr-lite"
# 1 本に許す時間は頁数に比例させる（事務事業評価と同じ。CPU だと 1 頁 9〜16 秒かかる）。
SECONDS_PER_PAGE = 30
# 政務活動費の束は会派ごとに数百頁になる（神戸市・小金井市）。上の時間の決め方で読めるので上限を上げる。
MAX_PAGES = 2000

# 領収書・証拠書類の束。見出し・題・載っていた頁の題のどれかにこの言葉があれば 2 段目に回す。
# 小金井市の「各会派の収入・支出報告書、支出調書、整理簿、領収書」のように収支報告書と
# 一緒に綴じた束も、中身の大半は領収書なのでこちらに入れる。
RECEIPT_RE = re.compile(r"領収|証拠|証憑|支出伝票|添付書類")
TIER_SUMMARY = 1
TIER_THICK = 2
TIER_RECEIPTS = 3
TIER_NAMES = {TIER_SUMMARY: "一覧・報告書など", TIER_THICK: "領収書も綴じた厚い報告書", TIER_RECEIPTS: "領収書の束"}
# 政務活動費でこれより厚い物は、領収書も一緒に綴じてある見込みで後に回す。
SUMMARY_MAX_PAGES = 10


def tier_of(entry: dict) -> int:
    label = " ".join(str(entry.get(key) or "") for key in ("heading", "title", "page_title"))
    if RECEIPT_RE.search(label):
        return TIER_RECEIPTS
    if entry.get("kind") == "seimu" and int(entry.get("pages") or 0) > SUMMARY_MAX_PAGES:
        return TIER_THICK
    return TIER_SUMMARY


def needs_ocr(entry: dict) -> bool:
    return (
        str(entry.get("file_type") or "") == "pdf"
        and str(entry.get("text_status") or "") == "needs_ocr"
        and bool(entry.get("file"))
        and bool(entry.get("sha256"))
    )


def unpaged(work_dir: Path, entry: dict) -> bool:
    """OCR した本文に頁の区切りが無いか（2026-12-24 までの版は、頁を改行でつないで書いていた）。"""
    if not str(entry.get("text_source") or "").startswith("ocr:") or int(entry.get("pages") or 0) < 2:
        return False
    path = work_dir / str(entry.get("text_file") or "")
    if not entry.get("text_file") or not entry.get("file") or not entry.get("sha256") or not path.is_file():
        return False
    return b"\f" not in gzip.decompress(path.read_bytes())


def timeout_for(pages: int) -> int:
    return max(pdf_ocr.DEFAULT_TIMEOUT_SECONDS, int(pages) * SECONDS_PER_PAGE)


@dataclass(frozen=True)
class Candidate:
    tier: int
    fiscal_year: int  # 年度が分からない物は 0（いちばん後ろ）
    pages: int
    slug: str
    doc_id: str
    kind: str
    work_dir: Path

    @property
    def order(self) -> tuple:
        return (self.tier, -self.fiscal_year, self.pages, self.slug, self.doc_id)


def collect_candidates(work_root: Path, *, kinds: set[str] | None = None, codes: set[str] | None = None,
                       tiers: set[int] | None = None, reread_unpaged: bool = False) -> list[Candidate]:
    """全国の manifest から OCR 待ちを拾い、読む順に並べる。`reread_unpaged` なら、頁の区切りの無い OCR 済みを拾う。"""
    found: list[Candidate] = []
    for manifest_path in sorted(work_root.glob("*/manifest.json")):
        work_dir = manifest_path.parent
        if codes and work_dir.name.split("-")[0] not in codes:
            continue
        documents = (load_manifest(work_dir).get("documents") or {})
        for doc_id, entry in documents.items():
            if not isinstance(entry, dict) or not (unpaged(work_dir, entry) if reread_unpaged else needs_ocr(entry)):
                continue
            kind = str(entry.get("kind") or "")
            if kinds and kind not in kinds:
                continue
            tier = tier_of(entry)
            if tiers and tier not in tiers:
                continue
            try:
                year = int(entry.get("fiscal_year") or 0)
            except (TypeError, ValueError):
                year = 0
            found.append(Candidate(
                tier=tier, fiscal_year=year, pages=int(entry.get("pages") or 0),
                slug=work_dir.name, doc_id=str(doc_id), kind=kind, work_dir=work_dir,
            ))
    found.sort(key=lambda c: c.order)
    return found


@dataclass
class OcrResult:
    candidates: int = 0
    done: int = 0
    failed: int = 0
    skipped_attempts: int = 0
    skipped_changed: int = 0
    pages: int = 0
    reasons: dict[str, int] = field(default_factory=dict)


class Runner:
    """並べた順に読む。manifest と試行の記録は自治体ごとの鍵の中で読み書きする。"""

    def __init__(self, *, ocr=pdf_ocr.ocr_pdf_text, log=print, reread_unpaged: bool = False) -> None:
        self.ocr = ocr
        self.reread_unpaged = reread_unpaged
        self.log = log
        self.result = OcrResult()
        self._result_lock = threading.Lock()
        self._slug_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
        self._locks_lock = threading.Lock()

    def slug_lock(self, slug: str) -> threading.Lock:
        with self._locks_lock:
            return self._slug_locks[slug]

    def wanted(self, work_dir: Path, entry: dict) -> bool:
        return unpaged(work_dir, entry) if self.reread_unpaged else needs_ocr(entry)

    def count(self, key: str, n: int = 1) -> None:
        with self._result_lock:
            setattr(self.result, key, getattr(self.result, key) + n)

    def fail(self, reason: str) -> None:
        key = reason.split("（")[0].split(":")[0] or "不明"
        with self._result_lock:
            self.result.failed += 1
            self.result.reasons[key] = self.result.reasons.get(key, 0) + 1

    def run_one(self, candidate: Candidate) -> None:
        work_dir = candidate.work_dir
        with self.slug_lock(candidate.slug):
            entry = (load_manifest(work_dir).get("documents") or {}).get(candidate.doc_id)
            if not isinstance(entry, dict) or not self.wanted(work_dir, entry):
                self.count("skipped_changed")
                return
            sha256 = str(entry["sha256"])
            source = work_dir / str(entry["file"])
            digest = pdf_ocr.file_digest(source)
            pages = int(entry.get("pages") or 0)
            seconds = timeout_for(pages)
            if not self.reread_unpaged and not pdf_ocr.should_try(work_dir, candidate.doc_id, digest):
                self.count("skipped_attempts")
                return

        started = time.monotonic()
        body, reason = self.ocr(source, timeout_seconds=seconds, max_pages=MAX_PAGES, keep_pages=True)
        elapsed = time.monotonic() - started

        # 取得（scrape_docs.py）が同じ manifest を書くので、読んで書き戻す間はファイルの鍵も持つ。
        with self.slug_lock(candidate.slug), file_lock(work_dir, "manifest"):
            if not body:
                # 頁の区切りを付け直すだけの回では、前に読めた記録を残す。
                if not self.reread_unpaged:
                    pdf_ocr.record_attempt(work_dir, candidate.doc_id, digest, status="failed", reason=reason)
                self.fail(reason)
                self.log(f"[OCR] 失敗 {candidate.slug} {candidate.doc_id} {pages}頁 {reason}", flush=True)
                return
            # 読んでいる間に取得器が差し替えていたら、古い原典の本文を書かない。
            manifest = load_manifest(work_dir)
            current = (manifest.get("documents") or {}).get(candidate.doc_id)
            if not isinstance(current, dict) or str(current.get("sha256") or "") != sha256 or not self.wanted(work_dir, current):
                self.count("skipped_changed")
                return
            relative_text = f"text/{candidate.doc_id}.txt.gz"
            (work_dir / "text").mkdir(parents=True, exist_ok=True)
            (work_dir / relative_text).write_bytes(gzip.compress(text_document(current, body).encode("utf-8")))
            current.update({
                "text_status": "ok",
                "text_file": relative_text,
                "text_chars": len(body) - body.count("\f"),
                "text_source": OCR_SOURCE,
                "ocr_at": now_text(),
            })
            write_json(work_dir / "manifest.json", manifest)
            pdf_ocr.record_attempt(work_dir, candidate.doc_id, digest, status="ok")
        self.count("done")
        self.count("pages", pages)
        self.log(f"[OCR] {candidate.slug} {candidate.doc_id} {TIER_NAMES[candidate.tier]} "
                 f"{candidate.fiscal_year or '年度不明'} {pages}頁 {elapsed:.0f}秒 {len(body)}字", flush=True)

    def run(self, candidates: list[Candidate], *, workers: int = 1, limit_docs: int = 0) -> OcrResult:
        self.result.candidates = len(candidates)
        todo = candidates[:limit_docs] if limit_docs else candidates
        if workers <= 1:
            for candidate in todo:
                self.run_one(candidate)
        else:
            # 並べた順に渡す（先頭から順に空いた組が取る）。
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for future in [pool.submit(self.run_one, c) for c in todo]:
                    future.result()
        return self.result


def plan_summary(candidates: list[Candidate]) -> list[str]:
    """段・種類・年度ごとの本数と頁数。"""
    totals: dict[tuple, list[int]] = defaultdict(lambda: [0, 0])
    for c in candidates:
        for key in ((c.tier, c.kind, "計"), (c.tier, c.kind, c.fiscal_year)):
            totals[key][0] += 1
            totals[key][1] += c.pages
    lines = []
    for (tier, kind, year), (docs, pages) in sorted(
        totals.items(), key=lambda item: (item[0][0], item[0][1], item[0][2] != "計",
                                         -(item[0][2] if isinstance(item[0][2], int) else 0))):
        label = "計" if year == "計" else (f"{year}年度" if year else "年度不明")
        lines.append(f"  {TIER_NAMES[tier]} {kind} {label}: {docs}本 {pages}頁")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="自治体の文書の OCR 待ちの PDF を、役に立つ順に NDLOCR-Lite で本文にする")
    parser.add_argument("--work-root", type=Path, default=DEFAULT_WORK_ROOT)
    parser.add_argument("--kinds", nargs="+", default=[], help="種類（seimu・yosan など）。省くと全部")
    parser.add_argument("--code", action="append", default=[], help="団体コード（複数可）。省くと全国")
    parser.add_argument("--tier", type=int, action="append", choices=sorted(TIER_NAMES), default=[],
                        help="1: 一覧・報告書など、2: 政務活動費の 11 頁以上、3: 領収書の束。省くと全部（1 が先）")
    parser.add_argument("--limit-docs", type=int, default=0, help="読む本数の上限（並べた順の先頭から。0 は無制限）")
    parser.add_argument("--workers", type=int, default=1, help="同時に読む本数（GPU は 2 本まで）")
    parser.add_argument("--reread-unpaged", action="store_true",
                        help="OCR 待ちではなく、頁の区切りの無い OCR 済みの本文（2026-12-24 までの分）を読み直す")
    parser.add_argument("--dry-run", action="store_true", help="並べて数えるだけで OCR しない")
    parser.add_argument("--show", type=int, default=10, help="--dry-run で先頭から見せる本数")
    args = parser.parse_args(argv)

    candidates = collect_candidates(
        args.work_root,
        kinds=set(args.kinds) or None,
        codes=set(args.code) or None,
        tiers=set(args.tier) or None,
        reread_unpaged=args.reread_unpaged,
    )
    pages = sum(c.pages for c in candidates)
    print(f"[OCR] OCR 待ち {len(candidates)}本 {pages}頁", flush=True)
    if args.dry_run:
        for line in plan_summary(candidates):
            print(line)
        for c in candidates[: max(0, args.show)]:
            print(f"  → {c.slug} {c.doc_id} {TIER_NAMES[c.tier]} {c.kind} {c.fiscal_year or '年度不明'} {c.pages}頁")
        return 0
    if pdf_ocr.tool_directory() is None:
        print("[ERROR] NDLOCR-Lite が見つかりません（MIYABE_NDLOCR_DIR か /opt/ndlocr-lite）", file=sys.stderr)
        return 2
    result = Runner(reread_unpaged=args.reread_unpaged).run(candidates, workers=max(1, args.workers), limit_docs=args.limit_docs)
    print(f"[OCR] 合計 候補{result.candidates} 本文にした{result.done} 失敗{result.failed} "
          f"打ち切り{result.skipped_attempts} 差し替わり{result.skipped_changed} 頁{result.pages} "
          f"{result.reasons or ''}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
