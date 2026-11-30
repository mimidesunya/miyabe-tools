#!/usr/bin/env python3
"""取り分けた行政文書を見るための頁を作る（手元だけ。公開しない）。

`build_public.py` が書いた `work/gyosei/review.json` の `held` を読み、目印の付いた頁の画像（縮小）と、
目印のまわりの文字を並べた `work/gyosei/review/index.html` を作る。出してよい物は publish.json の案件の
`allow` に文書の名前を足して、`build_public.py --only <id>` で作り直す。

    python tools/gyosei/review_sheet.py
"""

from __future__ import annotations

import html
import io
import json
import sys
from pathlib import Path

import fitz
from PIL import Image

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
WORK_DIR = WORKSPACE_ROOT / "work" / "gyosei"
REVIEW_FILE = WORK_DIR / "review.json"
BUILD_DIR = WORK_DIR / "build"
OUT_DIR = WORK_DIR / "review"
THUMB_WIDTH = 700


def thumbnail(pdf: Path, page_number: int, target: Path) -> bool:
    if target.is_file():
        return True
    try:
        doc = fitz.open(pdf)
        page = doc[page_number - 1]
        data = doc.extract_image(page.get_images(full=True)[0][0])["image"]
        doc.close()
    except Exception:  # noqa: BLE001
        return False
    with Image.open(io.BytesIO(data)) as image:
        scale = min(1.0, THUMB_WIDTH / image.width)
        small = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))))
        target.parent.mkdir(parents=True, exist_ok=True)
        small.convert("L" if small.mode == "L" else "RGB").save(target, "JPEG", quality=70)
    return True


def main() -> int:
    review = json.loads(REVIEW_FILE.read_text(encoding="utf-8"))
    manifest = json.loads((Path(__file__).resolve().parent / "publish.json").read_text(encoding="utf-8"))
    titles = {entry["id"]: entry["case_dir"] for entry in manifest["cases"]}
    parts = []
    held_total = 0
    for case_id, item in sorted(review.items()):
        held = item.get("held", [])
        errors = item.get("errors", [])
        unsupported = item.get("unsupported", [])
        if not (held or errors or unsupported):
            continue
        parts.append(f"<section><h2>{html.escape(titles.get(case_id, case_id))}</h2><p class=id>{html.escape(case_id)}</p>")
        for error in errors:
            parts.append(f"<p class=error>できない: {html.escape(error)}</p>")
        if unsupported:
            parts.append("<p class=muted>形が違う（出していない）: " + "、".join(html.escape(name) for name in unsupported) + "</p>")
        for doc in held:
            held_total += 1
            parts.append(f"<article><h3>{html.escape(doc['name'])}（{doc['pages']}頁・目印 {doc['flag_count']}）</h3>")
            parts.append(f"<p class=allow>出すなら allow に: <code>{html.escape(json.dumps({doc['name']: ''}, ensure_ascii=False))}</code></p>")
            shown = set()
            for flag in doc["flags"]:
                parts.append(f"<p><b>{html.escape(flag['type'])}</b>（{flag['page']}頁）: {html.escape(flag['snippet'])}</p>")
                if flag["page"] in shown or len(shown) >= 3:
                    continue
                shown.add(flag["page"])
                thumb = OUT_DIR / "img" / case_id / f"{doc['number']}_{flag['page']}.jpg"
                if thumbnail(BUILD_DIR / case_id / f"{doc['number']}.pdf", flag["page"], thumb):
                    parts.append(f"<img src=\"img/{case_id}/{thumb.name}\" alt=\"{flag['page']}頁\" loading=lazy>")
            parts.append("</article>")
        parts.append("</section>")
    page = (
        "<!doctype html><meta charset=utf-8><title>行政文書の取り分け</title>"
        "<style>body{font-family:sans-serif;max-width:900px;margin:0 auto;padding:16px;line-height:1.6}"
        "section{border-top:2px solid #333;margin-top:24px}article{border-top:1px solid #ccc;padding:8px 0}"
        "img{max-width:100%;border:1px solid #999;display:block;margin:6px 0}.id,.muted{color:#666}.error{color:#a00}"
        "code{background:#eee;padding:1px 4px}</style>"
        f"<h1>行政文書の取り分け（{held_total} 件）</h1>"
        "<p>目印の付いた頁の画像と、目印のまわりの文字。出してよい物は tools/gyosei/publish.json の案件に allow を足す。</p>"
        + "".join(parts)
    )
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "index.html").write_text(page, encoding="utf-8")
    print(f"{OUT_DIR / 'index.html'}（取り分け {held_total} 件）")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
