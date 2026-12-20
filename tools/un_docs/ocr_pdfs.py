#!/usr/bin/env python3
"""集めた国連の文書のうち、画像だけの PDF の頁を Tesseract で読み取る（OCR）。

    .venv/Scripts/python.exe tools/un_docs/ocr_pdfs.py                 # work/un_docs の全部
    .venv/Scripts/python.exe tools/un_docs/ocr_pdfs.py --dry-run       # 読み取る頁を数えるだけ
    .venv/Scripts/python.exe tools/un_docs/ocr_pdfs.py --only CERD --workers 4

- 読み取るのは、PDF から取れる文字が 30 字に満たず、画像を含む頁（委員会から政府への書簡・代表団の名簿・
  古い政府報告の写しなど）。文字のある頁は読み取らない。
- 結果は原文の横の `ocr/<原文のファイル名>.json`（頁の番号ごとの文字・言語・確からしさ）に置く。原文の SHA-256 が
  同じで頁がそろっていれば、次からは飛ばす（止めても続きから）。`tools/un_docs/build_public.py` が、文字の無い頁に
  この文字を差し込む。
- 言語はまず英語で読み、単語の確からしさの平均が低ければ日本語でも読んで、確からしい方を取る（日本語の NGO の資料）。
  それでも確からしさが 60 に満たない頁は、頁を回しても読み、確からしい向きを取る（横向きに組んだ表の頁）。
- Tesseract は `TESSERACT_CMD`、無ければ PATH、無ければ `C:/Program Files/Tesseract-OCR/tesseract.exe`。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ROOT = WORKSPACE_ROOT / "work" / "un_docs"
MIN_TEXT_CHARS = 30  # これに満たない頁を読み取る（build_public.py と同じ）
DPI = 300
JAPANESE_RETRY_BELOW = 70.0  # 英語で読んだ確からしさの平均がこれより低ければ日本語でも読む
ROTATE_RETRY_BELOW = 60.0  # 確からしさがこれより低い頁は、90°・180°・270° 回しても読んで確からしい向きを取る（横向きの表）
CJK = r"\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef"
CJK_GAP = re.compile(rf"(?<=[{CJK}])[ \t]+(?=[{CJK}])")


def tesseract_command() -> str:
    for candidate in (os.environ.get("TESSERACT_CMD", ""), shutil.which("tesseract") or "",
                      "C:/Program Files/Tesseract-OCR/tesseract.exe"):
        if candidate and Path(candidate).is_file():
            return candidate
    raise RuntimeError("Tesseract が見つかりません（TESSERACT_CMD で場所を渡してください）")


def mean_confidence(tsv: str) -> float:
    """Tesseract の TSV から、単語（level 5）の確からしさの平均。単語が無ければ 0。"""
    scores: list[float] = []
    for line in tsv.splitlines()[1:]:
        cells = line.split("\t")
        if len(cells) < 12 or cells[0] != "5" or not cells[11].strip():
            continue
        try:
            score = float(cells[10])
        except ValueError:
            continue
        if score >= 0:
            scores.append(score)
    return sum(scores) / len(scores) if scores else 0.0


def tidy(text: str, lang: str) -> str:
    """読み取った文字を整える。日本語は字と字の間に入る空白を詰める。"""
    text = text.replace("\f", "").replace("\r\n", "\n")
    if lang == "jpn":
        text = CJK_GAP.sub("", text)
    lines = [line.rstrip() for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


Runner = Callable[[Path, str], tuple[str, float]]


def make_runner(command: str) -> Runner:
    def run(image: Path, lang: str) -> tuple[str, float]:
        base = image.with_name(f"{image.stem}-{lang}")
        subprocess.run([command, str(image), str(base), "-l", lang, "--psm", "3", "txt", "tsv"],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600)
        text = base.with_suffix(".txt").read_text(encoding="utf-8", errors="replace")
        tsv = base.with_suffix(".tsv").read_text(encoding="utf-8", errors="replace")
        return text, mean_confidence(tsv)
    return run


def read_image(image: Path, run: Runner, first: str = "eng") -> dict:
    """頁の画像 1 枚を読む。英語の確からしさが低ければ日本語でも読み、確からしい方を返す。
    日本語だと分かっている文書（政府の仮訳など）は first="jpn" で日本語だけで読む。"""
    if first == "jpn":
        text, score = run(image, "jpn")
        return {"text": tidy(text, "jpn"), "lang": "jpn", "confidence": round(score, 1)}
    text, score = run(image, "eng")
    best = {"text": tidy(text, "eng"), "lang": "eng", "confidence": round(score, 1)}
    if score < JAPANESE_RETRY_BELOW:
        jtext, jscore = run(image, "jpn")
        if jscore > score:
            best = {"text": tidy(jtext, "jpn"), "lang": "jpn", "confidence": round(jscore, 1)}
    return best


def pages_to_read(pdf) -> list[int]:
    """読み取る頁（1 から数える）。文字が少なく、画像を含む頁。"""
    return [number for number, page in enumerate(pdf, start=1)
            if len(page.get_text("text").strip()) < MIN_TEXT_CHARS and page.get_images()]


def needs_rotation(result: dict) -> bool:
    return float(result.get("confidence") or 0) < ROTATE_RETRY_BELOW and not result.get("rotations_tried")


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def ocr_path(source: Path) -> Path:
    return source.parent.parent / "ocr" / f"{source.name}.json"


def pdf_sources(root: Path, only: str = "") -> list[Path]:
    """集めた PDF（manifest に載っているもの）。"""
    found: list[Path] = []
    for manifest in sorted(root.glob("*/*/manifest.json")):
        documents = json.loads(manifest.read_text(encoding="utf-8")).get("documents") or {}
        for key, entry in sorted(documents.items()):
            if entry.get("error") or entry.get("file_type") != "pdf" or not entry.get("file"):
                continue
            if only and only.lower() not in f"{manifest.parent.name}/{key}".lower():
                continue
            path = manifest.parent / str(entry["file"])
            if path.is_file():
                found.append(path)
    return found


def ocr_document(source: Path, run: Runner, workers: int, version: str, first: str = "eng") -> tuple[int, int]:
    """PDF 1 つの読み取る頁を読み、控えに書く。（読んだ頁, 読む頁）を返す。"""
    import fitz  # PyMuPDF

    target = ocr_path(source)
    digest = sha256_of(source)
    saved = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {}
    done = saved.get("pages", {}) if saved.get("sha256") == digest else {}
    def render(page, number: int, rotation: int, folder: str) -> Path:
        image = Path(folder) / f"p{number}-r{rotation}.png"
        scale = DPI / 72
        page.get_pixmap(matrix=fitz.Matrix(scale, scale).prerotate(rotation), colorspace=fitz.csGRAY).save(image)
        return image

    with fitz.open(source) as pdf:
        wanted = pages_to_read(pdf)
        missing = [number for number in wanted if str(number) not in done]
        rotate = [number for number in wanted if str(number) in done and needs_rotation(done[str(number)])]
        if not missing and not rotate:
            return 0, len(wanted)
        with tempfile.TemporaryDirectory(prefix="un-ocr-") as temp, ThreadPoolExecutor(max_workers=workers) as pool:
            images = [(number, render(pdf[number - 1], number, 0, temp)) for number in missing]
            for number, result in pool.map(lambda item: (item[0], read_image(item[1], run, first)), images):
                done[str(number)] = result
                if needs_rotation(result):
                    rotate.append(number)
            turned = [(number, rotation, render(pdf[number - 1], number, rotation, temp))
                      for number in rotate for rotation in (90, 180, 270)]
            for number, rotation, result in pool.map(lambda item: (item[0], item[1], read_image(item[2], run, first)), turned):
                if result["confidence"] > done[str(number)]["confidence"]:
                    done[str(number)] = {**result, "rotation": rotation}
            for number in rotate:
                done[str(number)]["rotations_tried"] = True
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"source": source.name, "sha256": digest, "engine": version, "dpi": DPI,
                               "pages": dict(sorted(done.items(), key=lambda item: int(item[0])))},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(target)
    return len(missing) + len(set(rotate)), len(wanted)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="国連の文書の画像だけの頁を OCR する")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="集めた文書の場所（既定は work/un_docs）")
    parser.add_argument("--only", default="", help="manifest の場所と文書の鍵（例: JPN/INT/CERD）に含まれる言葉で絞る")
    parser.add_argument("--workers", type=int, default=4, help="同時に動かす Tesseract の数")
    parser.add_argument("--dry-run", action="store_true", help="読み取る頁を数えるだけ")
    args = parser.parse_args(argv)

    sources = pdf_sources(args.root, args.only)
    if args.dry_run:
        import fitz  # PyMuPDF

        total = documents = 0
        for source in sources:
            try:
                with fitz.open(source) as pdf:
                    count = len(pages_to_read(pdf))
            except Exception:
                continue
            if count:
                documents += 1
                total += count
        print(json.dumps({"documents": documents, "pages": total}, ensure_ascii=False))
        return 0

    command = tesseract_command()
    version = subprocess.run([command, "--version"], capture_output=True, text=True).stdout.splitlines()[0].strip()
    run = make_runner(command)
    started = time.time()
    read = documents = failed = 0
    for index, source in enumerate(sources, start=1):
        try:
            done, wanted = ocr_document(source, run, args.workers, version)
        except Exception as exc:  # 壊れた PDF などは飛ばして次へ
            failed += 1
            print(f"[{index}/{len(sources)}] 失敗 {source}: {exc}", flush=True)
            continue
        if done:
            read += done
            documents += 1
            print(f"[{index}/{len(sources)}] {source.parent.parent.name}/{source.name}: {done}/{wanted} 頁"
                  f"（計 {read} 頁、{time.time() - started:.0f} 秒）", flush=True)
    print(json.dumps({"documents": documents, "pages": read, "failed": failed,
                      "seconds": round(time.time() - started)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
