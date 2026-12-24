"""自治体の文書の OCR（ocr_docs.py）を確かめる。OCR の道具は呼ばず、差し替えた関数で試す。"""

from __future__ import annotations

import gzip
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ocr_docs as o  # noqa: E402


def doc(file: str, *, sha: str, pages: int, year: int | None, heading: str, title: str = "",
        kind: str = "seimu", status: str = "needs_ocr") -> dict:
    return {
        "file": f"source/{file}", "file_type": "pdf", "sha256": sha * 64, "pages": pages,
        "fiscal_year": year, "heading": heading, "title": title, "kind": kind,
        "text_status": status, "text_file": "", "source_url": f"https://example.jp/{file}",
    }


def make_municipality(root: Path, name: str, documents: dict[str, dict]) -> Path:
    work_dir = root / name
    (work_dir / "source").mkdir(parents=True)
    for entry in documents.values():
        (work_dir / entry["file"]).write_bytes(b"%PDF-1.4 " + entry["sha256"][:1].encode())
    (work_dir / "manifest.json").write_text(json.dumps({"documents": documents}, ensure_ascii=False), encoding="utf-8")
    return work_dir


def fake_ocr(path: Path, **_options):
    if path.name.startswith("bad"):
        return "", "OCR の結果が空だった"
    return f"{path.name} の本文 交通費 1,200円", ""


def quiet(*_args, **_kwargs) -> None:
    pass


class OcrDocsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.kobe = make_municipality(self.root, "28100-kobe-shi", {
            "k_receipt_big": doc("k1.pdf", sha="a", pages=300, year=2025, heading="会派別の領収書", title="自由民主党"),
            "k_receipt_small": doc("k2.pdf", sha="b", pages=20, year=2025, heading="政務活動費", title="領収書等の写し"),
            "k_report": doc("k3.pdf", sha="c", pages=4, year=2025, heading="収支報告書", title="令和7年度"),
            "k_old_report": doc("k4.pdf", sha="d", pages=2, year=2019, heading="収支報告書", title="令和元年度"),
            "k_budget": doc("k5.pdf", sha="e", pages=50, year=2025, heading="予算書", kind="yosan"),
            "k_done": doc("k6.pdf", sha="f", pages=3, year=2025, heading="収支報告書", status="ok"),
        })
        self.koganei = make_municipality(self.root, "13210-koganei-shi", {
            "g_bundle": doc("g1.pdf", sha="g", pages=60, year=2024,
                            heading="各会派の収入・支出報告書、支出調書、整理簿、領収書", title="生活者ネットワーク"),
            "g_list": doc("g2.pdf", sha="h", pages=1, year=2024, heading="政務活動費の一覧"),
            "g_unknown_year": doc("bad.pdf", sha="i", pages=1, year=None, heading="政務活動費の手引"),
        })

    def manifest(self, work_dir: Path) -> dict:
        return json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))

    def test_receipt_bundles_and_thick_reports_go_later(self) -> None:
        self.assertEqual(o.tier_of({"heading": "会派別の領収書"}), o.TIER_RECEIPTS)
        self.assertEqual(o.tier_of({"heading": "各会派の収入・支出報告書、支出調書、整理簿、領収書"}), o.TIER_RECEIPTS)
        self.assertEqual(o.tier_of({"heading": "政務活動費", "title": "証拠書類"}), o.TIER_RECEIPTS)
        self.assertEqual(o.tier_of({"heading": "収支報告書", "title": "令和7年度"}), o.TIER_SUMMARY)
        self.assertEqual(o.tier_of({"heading": "政務活動費の手引"}), o.TIER_SUMMARY)
        # 政務活動費の厚い報告書は、2 頁目あたりから領収書が綴じてある。予算書・決算書は厚くても本文。
        self.assertEqual(o.tier_of({"heading": "収支報告書", "kind": "seimu", "pages": 10}), o.TIER_SUMMARY)
        self.assertEqual(o.tier_of({"heading": "収支報告書", "kind": "seimu", "pages": 11}), o.TIER_THICK)
        self.assertEqual(o.tier_of({"heading": "決算書", "kind": "kessan", "pages": 300}), o.TIER_SUMMARY)

    def test_order_is_summaries_first_then_newest_year_then_fewest_pages(self) -> None:
        candidates = o.collect_candidates(self.root, kinds={"seimu"})
        self.assertEqual([c.doc_id for c in candidates], [
            # 1 段目: 新しい年度から、同じ年度は頁の少ない物から。年度不明は後ろ。
            "k_report", "g_list", "k_old_report", "g_unknown_year",
            # 領収書の束も同じ並べ方。大きい束は後ろ。
            "k_receipt_small", "k_receipt_big", "g_bundle",
        ])

    def test_filters_by_kind_code_and_tier(self) -> None:
        self.assertEqual({c.doc_id for c in o.collect_candidates(self.root, kinds={"yosan"})}, {"k_budget"})
        self.assertEqual({c.slug for c in o.collect_candidates(self.root, codes={"13210"})}, {"13210-koganei-shi"})
        receipts = o.collect_candidates(self.root, kinds={"seimu"}, tiers={o.TIER_RECEIPTS}, codes={"28100"})
        self.assertEqual([c.doc_id for c in receipts], ["k_receipt_small", "k_receipt_big"])
        # 本文のある物は拾わない。
        self.assertNotIn("k_done", {c.doc_id for c in o.collect_candidates(self.root)})

    def test_reads_in_order_and_marks_manifest(self) -> None:
        read: list[str] = []

        def recording_ocr(path: Path, **options):
            read.append(path.name)
            self.assertGreaterEqual(options["timeout_seconds"], o.pdf_ocr.DEFAULT_TIMEOUT_SECONDS)
            self.assertEqual(options["max_pages"], o.MAX_PAGES)
            self.assertTrue(options["keep_pages"])
            return fake_ocr(path)

        candidates = o.collect_candidates(self.root, kinds={"seimu"}, tiers={o.TIER_SUMMARY})
        result = o.Runner(ocr=recording_ocr, log=quiet).run(candidates)
        self.assertEqual(read, ["k3.pdf", "g2.pdf", "k4.pdf", "bad.pdf"])
        self.assertEqual((result.candidates, result.done, result.failed, result.pages), (4, 3, 1, 7))

        entry = self.manifest(self.kobe)["documents"]["k_report"]
        self.assertEqual((entry["text_status"], entry["text_source"], entry["text_file"]),
                         ("ok", o.OCR_SOURCE, "text/k_report.txt.gz"))
        body = gzip.decompress((self.kobe / "text" / "k_report.txt.gz").read_bytes()).decode("utf-8")
        self.assertIn("交通費 1,200円", body)
        self.assertIn("出典: https://example.jp/k3.pdf", body)
        # 原典は変えない。読めなかった物は OCR 待ちのまま、試した記録が残る。
        self.assertEqual((self.kobe / "source" / "k3.pdf").read_bytes(), b"%PDF-1.4 c")
        self.assertEqual(self.manifest(self.koganei)["documents"]["g_unknown_year"]["text_status"], "needs_ocr")
        attempts = o.pdf_ocr.load_attempts(self.koganei)
        self.assertEqual(attempts["g_unknown_year"]["status"], "failed")
        # 2 段目は手を付けていない。
        self.assertEqual(self.manifest(self.kobe)["documents"]["k_receipt_small"]["text_status"], "needs_ocr")

    def test_gives_up_after_the_attempt_limit(self) -> None:
        candidates = o.collect_candidates(self.root, codes={"13210"}, tiers={o.TIER_SUMMARY})
        for _ in range(o.pdf_ocr.MAX_ATTEMPTS):
            o.Runner(ocr=fake_ocr, log=quiet).run(candidates)
        again = o.collect_candidates(self.root, codes={"13210"}, tiers={o.TIER_SUMMARY})
        result = o.Runner(ocr=fake_ocr, log=quiet).run(again)
        self.assertEqual((result.done, result.failed, result.skipped_attempts), (0, 0, 1))

    def test_does_not_write_when_the_source_was_replaced_meanwhile(self) -> None:
        def replacing_ocr(path: Path, **_options):
            # 読んでいる間に取得器が新しい原典に差し替えた。
            manifest = self.manifest(self.kobe)
            manifest["documents"]["k_report"]["sha256"] = "z" * 64
            (self.kobe / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            return fake_ocr(path)

        candidates = [c for c in o.collect_candidates(self.root) if c.doc_id == "k_report"]
        result = o.Runner(ocr=replacing_ocr, log=quiet).run(candidates)
        self.assertEqual((result.done, result.skipped_changed), (0, 1))
        self.assertEqual(self.manifest(self.kobe)["documents"]["k_report"]["text_status"], "needs_ocr")
        self.assertFalse((self.kobe / "text" / "k_report.txt.gz").exists())

    def test_unpaged_results_are_read_again_only_when_asked(self) -> None:
        def paged_ocr(_path: Path, **_options):
            return "一頁目\f\f三頁目", ""

        candidates = o.collect_candidates(self.root, kinds={"seimu"}, tiers={o.TIER_SUMMARY})
        o.Runner(ocr=fake_ocr, log=quiet).run(candidates)  # 前の版は頁の区切りを書かなかった
        unpaged = o.collect_candidates(self.root, reread_unpaged=True)
        # 1 頁の文書（g_list）と、OCR でない本文（k_done）は拾わない。
        self.assertEqual([c.doc_id for c in unpaged], ["k_report", "k_old_report"])
        failed = o.Runner(ocr=lambda *_a, **_k: ("", "時間切れ"), log=quiet, reread_unpaged=True).run(unpaged)
        self.assertEqual(failed.failed, 2)
        self.assertEqual(self.manifest(self.kobe)["documents"]["k_report"]["text_status"], "ok")
        result = o.Runner(ocr=paged_ocr, log=quiet, reread_unpaged=True).run(unpaged)
        self.assertEqual((result.done, result.skipped_attempts), (2, 0))
        self.assertEqual(self.manifest(self.kobe)["documents"]["k_report"]["text_chars"], 6)
        self.assertEqual(o.collect_candidates(self.root, reread_unpaged=True), [])

    def test_parallel_workers_and_limit(self) -> None:
        candidates = o.collect_candidates(self.root, kinds={"seimu"})
        result = o.Runner(ocr=fake_ocr, log=quiet).run(candidates, workers=2, limit_docs=5)
        self.assertEqual((result.candidates, result.done + result.failed), (7, 5))
        documents = self.manifest(self.kobe)["documents"]
        # 先頭の 5 本（1 段目の 4 本と、2 段目の頭の 1 本）だけ読む。同じ自治体を 2 組で書いても消えない。
        self.assertEqual(documents["k_receipt_small"]["text_status"], "ok")
        self.assertEqual(documents["k_report"]["text_status"], "ok")
        self.assertEqual(documents["k_receipt_big"]["text_status"], "needs_ocr")

    def test_dry_run_counts_without_reading(self) -> None:
        lines: list[str] = []
        code = o.main(["--work-root", str(self.root), "--kinds", "seimu", "--dry-run", "--show", "2"])
        self.assertEqual(code, 0)
        summary = o.plan_summary(o.collect_candidates(self.root, kinds={"seimu"}))
        lines.extend(summary)
        self.assertIn("  一覧・報告書など seimu 計: 4本 8頁", lines)
        self.assertIn("  領収書の束 seimu 計: 3本 380頁", lines)
        self.assertEqual(self.manifest(self.kobe)["documents"]["k_report"]["text_status"], "needs_ocr")


if __name__ == "__main__":
    unittest.main()
