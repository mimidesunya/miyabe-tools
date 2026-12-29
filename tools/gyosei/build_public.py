#!/usr/bin/env python3
"""行政文書の公開用の束を作る。

`I:\\行政文書` の案件フォルダから、`tools/gyosei/publish.json` に書いた案件を
`work/gyosei/public/<id>/` へ書き出す。本番へは `deploy/sync_gyosei.py` で送る。決まりは doc/gyosei.md。

- 出すのは中身の文書（開示文書・資料・答申）だけ。請求書・決定通知・送付状など、請求者あての手続きの書面は出さない
  （2026-11-29 ユーザー「全般に開示請求書や決定通知は出さなくていいでしょう」）。
- PDF・写真は頁ごとに画像にして作り直す（墨消しの下の文字・文字の層・注釈・作成者などのメタデータ・写真の位置情報を残さない）。
  白黒の頁はグレーの JPEG、色のある頁はカラーの JPEG、200dpi。Word・Excel は LibreOffice で PDF にしてから同じようにする。
  zip は開いて中の文書を 1 つずつ出す（見出しは zip の名前）。DocuWorks（.xdw）・一太郎（.jtd）は扱えないので review.json に控える。
- 文字は、文字起こし（`_paged.md`）があればそれを、無ければ作り直した画像を NDLOCR-Lite で読む。元の PDF の文字の層は使わない
  （墨消しの下の文字が残っていることがある）。
- 請求者あての封筒・宛名の紙・納付書の頁は抜く（行政文書ではない）。
- 確かめが要る文書（他人の請求者の名前・請求者の住所らしい行）は出さずに取り分け、
  `work/gyosei/review.json` に書く。見て出してよければ publish.json の `allow` に足す。地区の一覧らしい頁と携帯の番号は控えるだけ。
- 文書の番号（`<nn>.pdf`）は一度振ったら変えない。文書が足されたら後ろの番号を振る。
- 案件の情報は `case.json` のうち公開してよい項目だけを写す（notes・requester・source_dirs・appeals は出さない）。
- case.json に publish_procedural があれば（請求者が自分で公開した請求を取った案件）、手続きの書面も出す。
- 分野のタグは publish.json の `tags`（決まり）と案件の `tags`（鍵の並び）から、case.json と index.json に写す。
  index.json のタグは毎回台帳に合わせるので、タグだけ直したときも `--only` に一つ案件を渡せば一覧には効く。

    python tools/gyosei/build_public.py --add-new        I:\\行政文書 の新しい案件を publish.json に足す
    python tools/gyosei/build_public.py                  全部作る
    python tools/gyosei/build_public.py --only 14130-2026-10-15-ikegami

元のファイルが変わっていなければ作り直さない（`work/gyosei/build_state.json` に元の SHA-256 を控える）。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import fitz  # PyMuPDF
import numpy
from PIL import Image, ImageOps

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
MANIFEST = Path(__file__).resolve().parent / "publish.json"
DEFAULT_SOURCE = Path("I:/行政文書")
# 共有しない物の置き場。受付（/gyosei/submit/）で送ってくれた人のことは 案件メモ\<案件>\受付_<受付番号>.json にある。
SENSITIVE_ROOT = Path("I:/行政文書_取扱注意")
WORK_DIR = WORKSPACE_ROOT / "work" / "gyosei"
DEFAULT_OUTPUT = WORK_DIR / "public"
BUILD_DIR = WORK_DIR / "build"  # 作り直した PDF の置き場（取り分けた物も含む）。公開するものだけ public へ写す
OCR_DIR = WORK_DIR / "ocr"
STATE_FILE = WORK_DIR / "build_state.json"
REVIEW_FILE = WORK_DIR / "review.json"
MASTER = WORKSPACE_ROOT / "data" / "municipalities" / "municipality_master.tsv"
DEFAULT_NDLOCR = Path("F:/dev/misc/ndlocr-lite")

DPI = 200
# 図面など大きな頁は、長い辺がこの画素を超えないよう解像度を下げる。
MAX_PAGE_PIXELS = 4000
# 写真は長い辺をここまで縮める（A4 を 200dpi で読んだくらい）。
MAX_PHOTO_PIXELS = 2800
JPEG_QUALITY = 75
# 画素ごとの (最大 - 最小) の平均がこれ未満ならグレーとみなす。スキャンの白黒の頁は 0〜1 くらい。
GRAY_SATURATION = 4.0
Image.MAX_IMAGE_PIXELS = 400_000_000

# 出す種類（I:\行政文書 の README の「種類」の語）。
PUBLISH_KINDS = ("開示文書", "資料", "答申")
KIND_ORDER = [
    "請求書", "受付通知", "補正", "意思確認", "延長通知", "決定通知", "送付状", "開示文書", "資料",
    "審査請求書", "諮問通知", "弁明書", "理由説明書", "反論書", "意見書", "審理通知", "答申", "裁決",
    "通知", "監査請求書", "監査結果",
]
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}
# Word・Excel は LibreOffice で PDF にしてから画像にする（印刷される物だけが残る。コメント・隠した行は出ない）。
# 文字は作り直した画像を OCR で読む（黒く塗っただけの文字の下が残らないように、元の文字は使わない）。
OFFICE_SUFFIXES = {".doc", ".docx", ".xls", ".xlsx"}
DEFAULT_SOFFICE = Path("C:/Program Files/LibreOffice/program/soffice.exe")
# zip は開いて中の文書を 1 つずつ出す。開いた物は元の zip の SHA-256 ごとにここへ置く。
EXPANDED_DIR = WORK_DIR / "expanded"
EXPANDED_MARK = ".expanded"
ZIP_MAX_BYTES = 4_000_000_000
SKIP_DIR_NAMES = {"_非公開"}
# 請求書・通知・決定などを開示文書と分けて置くフォルダ（2026-12-26）。文書の名前・まとまりは、案件の直下にある物と同じに扱う
# （番号は名前で振るので、公開した URL が変わらないように）。
PROCEDURE_DIR = "手続き"
# 文書のそばに置いた控え（文字起こし・誰かが OCR した文字）。文書ではないので集めない。
AUX_SUFFIXES = ("_paged.md", "_ocr.txt")
# case.json から公開する項目。
PUBLIC_CASE_FIELDS = (
    "agency", "agency_code", "body", "route", "request_kind", "legal_basis",
    "requested_on", "title", "request_text", "decisions", "status", "source", "publish_procedural",
)
NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_([^_]+)(?:_(.*))?$")
# mimi-ocr の文字起こしの頁の区切り。空白が 2 つの物や、「Begin Page 5 (Continuation) --」「End (Printed Page 1) --」のように
# 印の付く物があるので、始まりは行の頭だけで見分ける。終わりの行は「--- End ---」の形や、本文の行の末尾に続いた物もある。
PAGE_RE = re.compile(r"^### -- Begin Page (\d+)\b[^\n]*$", re.M)
END_RE = re.compile(r"(?:#+ )?-{2,3} End\b[^\n]*-[ \t]*(?:\([^)\n]*\))?[ \t]*$", re.M)

# 確かめが要る文書の目印。
OWNER_NAMES = ("宮部", "示現舎")  # 自分の名前は出てよい。そばに住所らしい行があれば止める
MOBILE_RE = re.compile(r"(?<![0-9０-９])0[789]0[-－ー‐−]?\d{4}[-－ー‐−]?\d{4}(?![0-9０-９])")
ADDRESS_RE = re.compile(r"〒\d{3}|[都道府県市区町村郡][^、。]{0,10}?\d{1,4}[-－ー‐−丁番の]\d{1,4}")
DISTRICT_WORDS = ("同和地区", "対象地区", "被差別部落", "未指定地区", "地区名", "部落名", "地区一覧", "地区別", "対象地域")
DISTRICT_PLACE_RE = re.compile(r"([一-龥々ヶケ]{1,6})(?:地区|部落)")
DISTRICT_GENERIC = {
    "同和", "対象", "当該", "各", "同", "本", "全", "未指定", "指定", "関係", "周辺", "該当", "他", "一部", "特定",
    "市内", "町内", "村内", "県内", "府内", "道内", "旧", "被差別", "全国", "一般", "対象外", "隣接", "近隣", "地元",
    "同一", "他の", "当", "他地", "上記", "下記", "前記", "各対象", "同和対策", "未", "地域", "別",
}
DISTRICT_MIN_PLACES = 4
# 地区の一覧らしい頁は、出すのを止めず review.json の noted に控えるだけ
# （2026-11-30 ユーザー「ひとまず 同和関係は全部出していいです」）。携帯の番号も、文書に載っているならそのまま出す
# （2026-11-30 ユーザー「携帯の番号は行政文書に載っているならそのままでよいのでは」）。
NOTE_ONLY_FLAGS = {"地区の一覧らしい頁", "携帯の番号"}

# 請求者あての封筒・宛名の紙・納付書の頁は抜く（行政文書ではない。2026-11-30 ユーザー「封筒はそもそも 行政文書ではない」）。
# 宛名（「宮部…様」「示現舎…御中」）とその近くの住所があり、郵便の語があるか、文字の少ない頁。
ADDRESSEE_RE = re.compile(r"(?:宮部[^\s]{0,4}|示現舎[^\s]{0,8})(?:様|御中|殿)")
OWNER_FULL_NAME = "宮部龍彦"
POSTAL_RE = re.compile(r"\d{3}[-－ー‐−]\d{4}")
MAILING_WORDS = (
    "封筒", "郵便", "書留", "特定記録", "切手", "後納", "別納", "納付書", "納入通知", "お心当たり", "在中", "親展",
    "バーコード", "宛名", "あて名", "差出", "消印",
)
MAILING_MAX_CHARS = 300
# 開示文書の PDF に綴じ込まれた、請求者あての送付状・決定・納付書の頁（手続きの書面なので抜く）。
PROCEDURE_WORDS = ("（送付）", "(送付)", "送付について", "送付します", "開示決定", "公開決定", "開示の実施", "写しの交付", "納付書", "納入通知")
# 封筒の宛名の無い側（裏・表）は、端からこの頁数の内で、抜く頁の隣にある物を抜く。
EDGE_PAGES = 3
ENVELOPE_SIDE_MAX_CHARS = 20  # 答申書の表紙（「答申書 (答申第19-1号) 日付 審議会」）は残す


def now_text() -> str:
    return dt.datetime.now().strftime("%H:%M:%S")


def log(message: str) -> None:
    print(f"[{now_text()}] {message}", flush=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def natural_key(text: str) -> list:
    return [(0, int(part)) if part.isdigit() else (1, part) for part in re.split(r"(\d+)", text)]


def parse_name(stem: str) -> dict | None:
    """`{日付}_{種類}[_{補足}]` を分ける。形が違えば None。"""
    match = NAME_RE.match(stem)
    if not match:
        return None
    return {"date": match.group(1), "kind": match.group(2), "detail": match.group(3) or ""}


def sort_key(item: dict) -> tuple:
    kind = item["kind"]
    order = KIND_ORDER.index(kind) if kind in KIND_ORDER else len(KIND_ORDER)
    # 別紙は本体の後ろ。審査請求のフォルダの物は元の請求の物の後ろ。
    return (item["group"] != "", item["group"], order, item["date"], item["detail"].startswith("別紙"), natural_key(item["detail"]))


# --- 案件の中の文書を集める ---------------------------------------------------


def zip_member_name(info: zipfile.ZipInfo) -> str:
    """zip の中の名前。UTF-8 の印が無ければ Windows で作った物（cp932）とみなす。"""
    name = info.filename
    if not info.flag_bits & 0x800:
        try:
            name = name.encode("cp437").decode("cp932")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return name.replace("\\", "/")


def safe_member_parts(name: str) -> list[str] | None:
    """zip の中の名前を、置き場の外へ出ない部分の並びにする。外へ出る名前（.. や絶対の道筋）なら None。"""
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return None
    parts = [part for part in name.split("/") if part not in ("", ".")]
    if not parts or ".." in parts:
        return None
    return [re.sub(r'[<>:"|?*\x00-\x1f]', "_", part).rstrip(" .") or "_" for part in parts]


def expand_zip(archive: Path, root: Path) -> Path:
    """zip を開いて root/<SHA-256 の頭> に出す（一度開いたら作り直さない）。"""
    target = root / sha256_file(archive)[:24]
    if (target / EXPANDED_MARK).is_file():
        return target
    staging = target.with_name(target.name + ".tmp")
    for stale in (target, staging):
        if stale.exists():
            shutil.rmtree(stale)
    with zipfile.ZipFile(archive) as handle:
        infos = [info for info in handle.infolist() if not info.is_dir()]
        if sum(info.file_size for info in infos) > ZIP_MAX_BYTES:
            raise RuntimeError("開くと大きすぎる")
        for info in infos:
            parts = safe_member_parts(zip_member_name(info))
            if parts is None:
                raise RuntimeError(f"中の名前が置き場の外を指す: {info.filename}")
            destination = staging.joinpath(*parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with handle.open(info) as source, destination.open("wb") as out:
                shutil.copyfileobj(source, out)
    staging.mkdir(parents=True, exist_ok=True)
    (staging / EXPANDED_MARK).write_text(archive.name + "\n", encoding="utf-8")
    staging.rename(target)
    return target


def zip_items(archive: Path, rel: Path, parsed: dict, expand_root: Path) -> tuple[list[dict], list[str]]:
    """zip の中の文書。見出しは zip の名前（「開示文書（R3-R4施行文書一式）」）、文書の名前は中のファイルの名前。"""
    try:
        folder = expand_zip(archive, expand_root)
    except (zipfile.BadZipFile, RuntimeError, OSError) as error:
        return [], [f"{rel.as_posix()}（開けない: {error}）"]
    group = f"{parsed['date']}_{parsed['kind']}" + (f"（{parsed['detail']}）" if parsed["detail"] else "")
    found: list[dict] = []
    unsupported: list[str] = []
    for member in sorted(folder.rglob("*")):
        if not member.is_file() or member.name == EXPANDED_MARK:
            continue
        member_rel = rel / member.relative_to(folder)
        suffix = member.suffix.lower()
        if suffix not in IMAGE_SUFFIXES and suffix not in OFFICE_SUFFIXES and suffix != ".pdf":
            unsupported.append(member_rel.as_posix())
            continue
        # 「R3_1」の _ は、表示で補足の区切り（「R3（1）」）に読まれるので - にする。
        detail = member.stem.replace("_", "-")
        found.append({"date": parsed["date"], "kind": parsed["kind"], "detail": detail, "group": group,
                      "path": member, "rel": member_rel, "image": suffix in IMAGE_SUFFIXES})
    return found, unsupported


def collect_items(case_dir: Path, expand_root: Path | None = None, kinds: tuple[str, ...] = PUBLISH_KINDS) -> tuple[list[dict], list[str]]:
    """出す種類の文書を集める。返すのは (文書, 扱えない形のファイル)。"""
    found: list[dict] = []
    unsupported: list[str] = []
    for path in sorted(case_dir.rglob("*")):
        if not path.is_file() or path.name == "case.json" or path.name.endswith(AUX_SUFFIXES):
            continue
        rel = path.relative_to(case_dir)
        if any(part in SKIP_DIR_NAMES for part in rel.parts[:-1]):
            continue
        if len(rel.parts) > 1 and rel.parts[0] == PROCEDURE_DIR:
            rel = Path(*rel.parts[1:])
        parsed = parse_name(path.stem)
        group = rel.parts[0] if len(rel.parts) > 1 else ""
        if parsed is None:
            # 「2026-11-02_開示文書（CD）\」のように、フォルダの名前が種類を持つもの。
            parent = parse_name(rel.parts[0]) if len(rel.parts) > 1 else None
            if parent is None:
                continue
            parsed = {"date": parent["date"], "kind": re.sub(r"（.*$", "", parent["kind"]), "detail": path.stem}
        if parsed["kind"] not in kinds:
            continue
        suffix = path.suffix.lower()
        if suffix == ".zip":
            members, skipped = zip_items(path, rel, parsed, expand_root or EXPANDED_DIR)
            found.extend(members)
            unsupported.extend(skipped)
            continue
        if suffix not in IMAGE_SUFFIXES and suffix not in OFFICE_SUFFIXES and suffix != ".pdf":
            unsupported.append(rel.as_posix())
            continue
        found.append({**parsed, "group": group, "path": path, "rel": rel, "image": suffix in IMAGE_SUFFIXES})

    # 同じ名前の PDF があれば（役所が Word と PDF を両方くれた物）、PDF だけを出す。番号は名前で振るので、
    # 両方を集めると 1 つの番号に 2 つの文書が重なる。
    pdf_names = {entry["rel"].with_suffix("").as_posix() for entry in found if entry["path"].suffix.lower() == ".pdf"}
    found = [entry for entry in found
             if entry["path"].suffix.lower() == ".pdf" or entry["rel"].with_suffix("").as_posix() not in pdf_names]

    # 写真は「説明資料の写真07」のように番号だけ違う物を 1 つの文書にまとめる。
    items: list[dict] = []
    photo_groups: dict[tuple, list[dict]] = {}
    for entry in found:
        if not entry["image"]:
            items.append({**entry, "sources": [entry["path"]], "name": entry["rel"].with_suffix("").as_posix()})
            continue
        base = re.sub(r"[\s_\-－（(]*\d+[)）]?$", "", entry["detail"])
        key = (entry["rel"].parent.as_posix(), entry["date"], entry["kind"], base)
        photo_groups.setdefault(key, []).append(entry)
    for (parent, date, kind, base), members in photo_groups.items():
        members.sort(key=lambda member: natural_key(member["path"].name))
        first = members[0]
        if len(members) == 1:
            name = first["rel"].with_suffix("").as_posix()
            detail = first["detail"]
        else:
            stem = f"{date}_{kind}" + (f"_{base}" if base else "")
            name = f"{parent}/{stem}" if parent != "." else stem
            detail = base
        items.append({**first, "detail": detail, "sources": [member["path"] for member in members], "name": name})
    items.sort(key=sort_key)
    return items, unsupported


def paged_markdown(item: dict) -> Path | None:
    if len(item["sources"]) != 1:
        return None
    source = item["sources"][0]
    for candidate in (source.with_name(source.stem + "_paged.md"), source.with_name(source.name + "_paged.md")):
        if candidate.is_file():
            return candidate
    return None


def sources_digest(sources: list[Path]) -> str:
    if len(sources) == 1:
        return sha256_file(sources[0])
    digest = hashlib.sha256()
    for source in sources:
        digest.update(source.name.encode("utf-8"))
        digest.update(sha256_file(source).encode("ascii"))
    return digest.hexdigest()


# --- 画像にして作り直す ------------------------------------------------------


def encode_jpeg(image: Image.Image) -> bytes:
    sample = numpy.asarray(image.resize((max(1, image.width // 8), max(1, image.height // 8))), dtype=numpy.int16)
    if float((sample.max(axis=2) - sample.min(axis=2)).mean()) < GRAY_SATURATION:
        image = image.convert("L")
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return buffer.getvalue()


def soffice_path() -> str:
    configured = os.environ.get("MIYABE_SOFFICE", "").strip()
    if configured:
        return configured
    if DEFAULT_SOFFICE.is_file():
        return str(DEFAULT_SOFFICE)
    found = shutil.which("soffice")
    if not found:
        raise RuntimeError("LibreOffice（soffice）が見つからない（MIYABE_SOFFICE で指す）")
    return found


def tracked_changes(source: Path) -> bool:
    """Word（docx）に変更履歴が残っているか。PDF にすると消した文字が見え消しで出るので止める。"""
    if source.suffix.lower() != ".docx":
        return False
    try:
        with zipfile.ZipFile(source) as handle:
            return any(re.search(rb"<w:(del|ins|moveFrom)\b", handle.read(name))
                       for name in handle.namelist() if name.startswith("word/") and name.endswith(".xml"))
    except zipfile.BadZipFile:
        return False


def office_to_pdf(source: Path, directory: Path) -> Path:
    """Word・Excel を LibreOffice で PDF にする。同時に動かせるよう、設定の置き場は呼ぶたびに別にする。"""
    if tracked_changes(source):
        raise RuntimeError("Word に変更履歴が残っている（消した文字が出るので、確かめて手で PDF にする）")
    # 出る PDF の名前が決まるよう、決まった名前に写してから渡す（元の置き場には何も書かせない）。
    copy = directory / f"source{source.suffix.lower()}"
    shutil.copyfile(source, copy)
    profile = directory / "profile"
    completed = subprocess.run(
        [soffice_path(), f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore", "--nolockcheck",
         "--convert-to", "pdf", "--outdir", str(directory), str(copy)],
        capture_output=True, timeout=900,
    )
    pdf = directory / "source.pdf"
    if not pdf.is_file():
        tail = (completed.stderr or completed.stdout or b"").decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(f"LibreOffice で PDF にできない（{completed.returncode}）: {tail[-1] if tail else ''}")
    return pdf


def add_pdf_pages(out: fitz.Document, source: Path) -> None:
    src = fitz.open(source)
    try:
        if src.needs_pass:
            raise RuntimeError("PDF に鍵が掛かっている")
        for page in src:
            rect = page.rect
            longest = max(rect.width, rect.height) or 1
            dpi = min(DPI, int(MAX_PAGE_PIXELS * 72 / longest))
            pix = page.get_pixmap(dpi=max(36, dpi), alpha=False)
            image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            new_page = out.new_page(width=rect.width, height=rect.height)
            new_page.insert_image(new_page.rect, stream=encode_jpeg(image))
    finally:
        src.close()


def raster_job(sources: list[str], destination: str, title: str) -> int:
    """PDF・写真・Word・Excel を画像の PDF にする（別のプロセスで動く）。返すのは頁数。"""
    out = fitz.open()
    for source in map(Path, sources):
        suffix = source.suffix.lower()
        if suffix in IMAGE_SUFFIXES:
            with Image.open(source) as opened:
                image = ImageOps.exif_transpose(opened).convert("RGB")
            scale = min(1.0, MAX_PHOTO_PIXELS / max(image.size))
            if scale < 1.0:
                image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.LANCZOS)
            page = out.new_page(width=image.width * 72 / DPI, height=image.height * 72 / DPI)
            page.insert_image(page.rect, stream=encode_jpeg(image))
            continue
        if suffix in OFFICE_SUFFIXES:
            (WORK_DIR / "tmp").mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=WORK_DIR / "tmp") as directory:
                add_pdf_pages(out, office_to_pdf(source, Path(directory)))
            continue
        add_pdf_pages(out, source)
    count = out.page_count
    if count == 0:
        raise RuntimeError("頁が無い")
    out.set_metadata({"title": title, "author": "", "subject": "", "keywords": "", "creator": "", "producer": ""})
    out.del_xml_metadata()
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    out.save(tmp, garbage=4, deflate=True, no_new_id=True)
    out.close()
    tmp.replace(target)
    return count


def check_published(pdf: Path) -> None:
    doc = fitz.open(pdf)
    try:
        for page in doc:
            if page.get_text().strip():
                raise RuntimeError(f"文字の層が残っています: {pdf}")
            if list(page.annots()):
                raise RuntimeError(f"注釈が残っています: {pdf}")
    finally:
        doc.close()


# --- 文字 ------------------------------------------------------------------


def split_pages(markdown: str, page_count: int) -> list[str]:
    pages = [""] * page_count
    matches = list(PAGE_RE.finditer(markdown))
    for index, match in enumerate(matches):
        number = int(match.group(1))
        start = match.end()
        stop = matches[index + 1].start() if index + 1 < len(matches) else len(markdown)
        body = END_RE.split(markdown[start:stop], 1)[0].strip()
        if 1 <= number <= page_count:
            pages[number - 1] = body
    return pages


def text_layer_pages(source: Path, pages: int) -> list[str] | None:
    """元の PDF の文字の層。ウェブで公開されていた PDF だけに使う（交付された文書は墨消しの下の文字が残りうるので使わない）。
    頁数が合わない、または文字がまばら（スキャンの PDF）なら None。"""
    try:
        doc = fitz.open(source)
        texts = [page.get_text("text").strip() for page in doc]
        doc.close()
    except Exception:  # noqa: BLE001
        return None
    if len(texts) != pages or sum(len(text) for text in texts) < 50 * max(1, pages):
        return None
    return texts


def ndlocr_dir() -> Path:
    configured = os.environ.get("MIYABE_NDLOCR_DIR", "").strip()
    path = Path(configured) if configured else DEFAULT_NDLOCR
    if not (path / "src" / "ocr.py").is_file():
        raise RuntimeError(f"NDLOCR-Lite が見つかりません: {path}（MIYABE_NDLOCR_DIR で指す）")
    return path


def ocr_documents(jobs: list[tuple[str, Path, int]]) -> dict[str, list[str]]:
    """作り直した PDF の頁の画像を NDLOCR-Lite で読む。jobs は (番号, PDF, 頁数)。"""
    tool = ndlocr_dir()
    (WORK_DIR / "tmp").mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK_DIR / "tmp") as directory:
        images = Path(directory) / "img"
        output = Path(directory) / "out"
        images.mkdir()
        output.mkdir()
        total = 0
        for key, pdf, _pages in jobs:
            doc = fitz.open(pdf)
            for index, page in enumerate(doc, start=1):
                xref = page.get_images(full=True)[0][0]
                (images / f"{key}_{index:05d}.jpg").write_bytes(doc.extract_image(xref)["image"])
                total += 1
            doc.close()
        completed = subprocess.run(
            [sys.executable, str(tool / "src" / "ocr.py"), "--sourcedir", str(images), "--output", str(output), "--device", "cpu"],
            cwd=str(tool / "src"),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120 + total * 6,
        )
        if completed.returncode != 0:
            tail = (completed.stderr or completed.stdout or "").strip().splitlines()
            raise RuntimeError(f"OCR が失敗（{completed.returncode}）: {tail[-1] if tail else ''}")
        result = {}
        for key, _pdf, pages in jobs:
            texts = []
            for index in range(1, pages + 1):
                text_path = output / f"{key}_{index:05d}.txt"
                texts.append(text_path.read_text(encoding="utf-8", errors="replace").strip() if text_path.is_file() else "")
            result[key] = texts
        return result


# --- 確かめが要る文書 ---------------------------------------------------------


def requester_names(value: str) -> list[str]:
    """他人の請求者の名前（自分と会社・団体は除く）。"""
    names = []
    cleaned = re.sub(r"（[^）]*）|\([^)]*\)", "", value or "")
    for part in re.split(r"[・、,，/／]", cleaned):
        part = re.sub(r"(参議院議員|衆議院議員|議員|事務所)$", "", part.strip())
        if len(part) < 2 or "不明" in part or any(owner in part for owner in OWNER_NAMES):
            continue
        if re.search(r"会社|合同|有志|協議会|委員会|団体|の会$", part):
            continue
        names.append(part)
    return names


def submitter_names(case_rel: str, sensitive_root: Path | None = None) -> list[str]:
    """受付で文書を送ってくれた人の名前（tools/gyosei/inbox.py が取扱注意の案件メモに置く）。文書の中にあれば取り分ける。"""
    names = []
    for path in sorted(((sensitive_root or SENSITIVE_ROOT) / "案件メモ" / case_rel).glob("受付_*.json")):
        try:
            memo = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        # 文書の文字は空白を落として比べるので、名前も空白を落とす。
        names.extend(requester_names(re.sub(r"\s", "", str(memo.get("name") or ""))))
    return names


def snippet(text: str, start: int, end: int, width: int = 40) -> str:
    return text[max(0, start - width):min(len(text), end + width)].replace("\n", " ")


def mailing_pages(pages: list[str]) -> list[int]:
    """請求者あての封筒・宛名の紙・送付状・納付書の頁の番号（1 から）。"""
    texts = [re.sub(r"\s", "", re.sub(r"<!--.*?-->|^###[ \t]*--[ \t]*End[^\n]*", "", raw, flags=re.S | re.M)) for raw in pages]
    count = len(texts)
    found: set[int] = set()
    for number, text in enumerate(texts, start=1):
        for match in ADDRESSEE_RE.finditer(text):
            if any(word in text for word in PROCEDURE_WORDS):
                found.add(number)
                break
            window = text[max(0, match.start() - 150):match.end() + 150]
            if not (ADDRESS_RE.search(window) or POSTAL_RE.search(window)):
                continue
            if len(text) <= MAILING_MAX_CHARS or any(word in text for word in MAILING_WORDS):
                found.add(number)
                break
        # OCR が「様」を読み違えた封筒（「宮部龍彦撮」）。端の頁で、名前のそばに住所があり、文字の少ない頁だけ。
        at_edge = number <= EDGE_PAGES or number > count - EDGE_PAGES
        if number not in found and at_edge and len(text) <= MAILING_MAX_CHARS:
            for match in re.finditer(OWNER_FULL_NAME, text):
                window = text[max(0, match.start() - 150):match.end() + 150]
                if ADDRESS_RE.search(window) or POSTAL_RE.search(window):
                    found.add(number)
                    break
    # 封筒の宛名の無い側。抜く頁が前寄りなら前が外側、後ろ寄りなら後ろが外側。外側の隣はそのまま抜き、
    # 内側の隣は郵便の語があるか文字がごく少ないときだけ抜く。端から EDGE_PAGES 頁の内だけ。
    changed = True
    while changed:
        changed = False
        for seed in sorted(found):
            near_end = seed > count - seed + 1
            outward = seed + 1 if near_end else seed - 1
            inward = seed - 1 if near_end else seed + 1
            for number, is_outward in ((outward, True), (inward, False)):
                if number in found or not 1 <= number <= count:
                    continue
                if not (number <= EDGE_PAGES or number > count - EDGE_PAGES):
                    continue
                text = texts[number - 1]
                if is_outward or len(text) <= ENVELOPE_SIDE_MAX_CHARS or any(word in text for word in MAILING_WORDS):
                    found.add(number)
                    changed = True
    return sorted(found)


def scan_flags(pages: list[str], others: list[str], numbers: list[int] | None = None) -> list[dict]:
    """目印を拾う。numbers は頁の元の番号（抜いた頁があるとき）。"""
    flags = []
    for index, raw in enumerate(pages):
        number = numbers[index] if numbers else index + 1
        text = re.sub(r"[ \t　]", "", raw)
        for match in MOBILE_RE.finditer(text):
            flags.append({"type": "携帯の番号", "page": number, "snippet": snippet(text, match.start(), match.end())})
        for name in others:
            position = text.find(name)
            if position >= 0:
                flags.append({"type": "他人の請求者の名前", "page": number, "snippet": snippet(text, position, position + len(name))})
        for owner in OWNER_NAMES:
            for match in re.finditer(owner, text):
                window = text[max(0, match.start() - 150):match.end() + 150]
                if ADDRESS_RE.search(window):
                    flags.append({"type": "請求者の名前のそばに住所らしい行", "page": number, "snippet": snippet(text, match.start(), match.end(), 80)})
                    break
        if any(word in text for word in DISTRICT_WORDS):
            places = {m.group(1) for m in DISTRICT_PLACE_RE.finditer(text) if m.group(1) not in DISTRICT_GENERIC and not m.group(1).endswith(("同和", "対象", "各"))}
            if len(places) >= DISTRICT_MIN_PLACES:
                flags.append({"type": "地区の一覧らしい頁", "page": number, "snippet": "・".join(sorted(places))[:160]})
    return flags


# --- 案件 ------------------------------------------------------------------


def load_prefectures() -> dict[str, str]:
    prefectures = {}
    with MASTER.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            prefectures[row["pref_code"]] = row["pref_name"]
    return prefectures


def case_group(case_rel: str, meta: dict, prefectures: dict[str, str]) -> tuple[str, str]:
    parts = case_rel.split("/")
    if parts[0] == "国":
        return "国", parts[1] if len(parts) > 2 else ""
    if parts[0] == "自治体":
        code = str(meta.get("agency_code", ""))
        return prefectures.get(code[:2], "自治体"), str(meta.get("agency", ""))
    return "その他", parts[1] if len(parts) > 2 else ""


def new_case_id(case_rel: str, meta: dict) -> str:
    parts = case_rel.split("/")
    prefix = {"国": "kuni", "その他": "sonota"}.get(parts[0]) or re.sub(r"[^0-9]", "", str(meta.get("agency_code", ""))) or "x"
    date = re.sub(r"[^0-9-]", "", str(meta.get("requested_on", ""))) or "0000-00-00"
    return f"{prefix}-{date}-{hashlib.sha1(case_rel.encode('utf-8')).hexdigest()[:6]}"


def migrate_state(case_state: dict) -> None:
    """以前の控え（番号 → 元のファイル名）を、名前 → 番号の形に直す。"""
    if "numbers" in case_state:
        return
    numbers = {}
    docs = {}
    for key, value in list(case_state.items()):
        if re.fullmatch(r"\d{2,3}", key) and isinstance(value, dict) and value.get("source"):
            name = Path(value["source"]).stem
            numbers[name] = key
            docs[key] = {"source_sha256": value.get("source_sha256", ""), "pages": value.get("pages", 0)}
            del case_state[key]
    case_state["numbers"] = numbers
    case_state["docs"] = docs


def assign_numbers(items: list[dict], case_state: dict) -> None:
    numbers = case_state.setdefault("numbers", {})
    used = {int(value) for value in numbers.values()}
    next_number = max(used, default=0) + 1
    for item in items:
        if item["name"] not in numbers:
            numbers[item["name"]] = f"{next_number:02d}"
            next_number += 1
        item["number"] = numbers[item["name"]]


class Builder:
    def __init__(self, source_root: Path, output_root: Path, state: dict, manifest: dict, *, use_ocr: bool, raster_workers: int) -> None:
        self.source_root = source_root
        self.output_root = output_root
        self.state = state
        self.manifest = manifest
        self.use_ocr = use_ocr
        self.lock = threading.Lock()
        self.raster_pool = concurrent.futures.ProcessPoolExecutor(max_workers=raster_workers)
        self.prefectures = load_prefectures()
        self.review: dict[str, dict] = {}
        self.index: dict[str, dict] = {}

    def save_state(self) -> None:
        with self.lock:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = STATE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            tmp.replace(STATE_FILE)

    def prepare(self, entry: dict) -> dict | None:
        """文書を集めて、変わった物を画像にする（画像にするのは別のプロセス）。"""
        case_id = entry["id"]
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", case_id):
            raise SystemExit(f"[ERROR] id は英小文字・数字・ハイフンだけ: {case_id}")
        if entry.get("exclude"):
            out_dir = self.output_root / case_id
            if out_dir.is_dir():
                log(f"  {case_id}: exclude なので公開用の束から消す")
                shutil.rmtree(out_dir)
            return None
        case_dir = self.source_root / entry["case_dir"]
        if not (case_dir / "case.json").is_file():
            log(f"{case_id}: case.json がありません（{entry['case_dir']}）")
            self.review[case_id] = {"case_dir": entry["case_dir"], "errors": ["case.json がない"]}
            return None
        meta = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
        # 請求者が自分で公開した請求の書面（第三者の請求を取った物）は、手続きの書面も出す（case.json の publish_procedural）。
        kinds = tuple(KIND_ORDER) if meta.get("publish_procedural") else PUBLISH_KINDS
        items, unsupported = collect_items(case_dir, kinds=kinds)
        omit = entry.get("omit", {})
        items = [item for item in items if item["rel"].as_posix() not in omit and item["name"] not in omit]
        with self.lock:
            case_state = self.state.setdefault(case_id, {})
            migrate_state(case_state)
            assign_numbers(items, case_state)
        build_dir = BUILD_DIR / case_id
        futures = {}
        for item in items:
            item["digest"] = sources_digest(item["sources"])
            item["pdf"] = build_dir / f"{item['number']}.pdf"
            previous = case_state.get("docs", {}).get(item["number"], {})
            if previous.get("source_sha256") == item["digest"] and item["pdf"].is_file():
                item["pages"] = previous.get("pages", 0)
                continue
            title = f"{meta.get('agency', '')} {meta.get('title', '')} {Path(item['name']).name}".strip()
            futures[item["number"]] = self.raster_pool.submit(raster_job, [str(path) for path in item["sources"]], str(item["pdf"]), title)
        return {"entry": entry, "meta": meta, "items": items, "unsupported": unsupported, "futures": futures, "case_dir": case_dir}

    def finish(self, job: dict) -> None:
        entry, meta, items = job["entry"], job["meta"], job["items"]
        case_id = entry["id"]
        review = {"case_dir": entry["case_dir"], "held": [], "errors": [], "unsupported": job["unsupported"]}
        case_state = self.state[case_id]
        ready = []
        for item in items:
            future = job["futures"].get(item["number"])
            if future is not None:
                try:
                    item["pages"] = future.result()
                except Exception as error:  # noqa: BLE001
                    review["errors"].append(f"{item['name']}: 画像にできない（{error}）")
                    continue
                with self.lock:
                    case_state.setdefault("docs", {})[item["number"]] = {"source_sha256": item["digest"], "pages": item["pages"]}
            doc_state = case_state.setdefault("docs", {}).setdefault(item["number"], {"source_sha256": item["digest"], "pages": item["pages"]})
            if not doc_state.get("pdf_sha256"):
                try:
                    check_published(item["pdf"])
                except RuntimeError as error:
                    review["errors"].append(str(error))
                    continue
                with self.lock:
                    doc_state["pdf_sha256"] = sha256_file(item["pdf"])
            item["pdf_sha256"] = doc_state["pdf_sha256"]
            ready.append(item)

        # 文字: 文字起こしか、OCR の控えか、OCR する。
        ocr_jobs = []
        for item in ready:
            paged = paged_markdown(item)
            if paged is not None:
                item["texts"] = split_pages(paged.read_text(encoding="utf-8"), item["pages"])
                item["text_source"] = "transcript"
                continue
            if meta.get("route") == "ウェブ" and len(item["sources"]) == 1 and item["sources"][0].suffix.lower() == ".pdf":
                texts = text_layer_pages(item["sources"][0], item["pages"])
                if texts is not None:
                    item["texts"] = texts
                    item["text_source"] = "textlayer"
                    continue
            cache = OCR_DIR / case_id / f"{item['number']}.json"
            cached = json.loads(cache.read_text(encoding="utf-8")) if cache.is_file() else {}
            if cached.get("source_sha256") == item["digest"] and len(cached.get("pages", [])) == item["pages"]:
                item["texts"] = cached["pages"]
                item["text_source"] = "ocr"
            elif self.use_ocr:
                ocr_jobs.append(item)
            else:
                item["texts"] = [""] * item["pages"]
                item["text_source"] = "none"
        for start in range(0, len(ocr_jobs), 40):
            chunk = ocr_jobs[start:start + 40]
            pages = sum(item["pages"] for item in chunk)
            began = time.monotonic()
            try:
                results = ocr_documents([(item["number"], item["pdf"], item["pages"]) for item in chunk])
            except Exception as error:  # noqa: BLE001
                review["errors"].append(f"OCR できない（{error}）")
                for item in chunk:
                    item["texts"] = [""] * item["pages"]
                    item["text_source"] = "none"
                continue
            log(f"  {case_id}: OCR {len(chunk)} 件・{pages} 頁（{time.monotonic() - began:.0f} 秒）")
            for item in chunk:
                item["texts"] = results[item["number"]]
                item["text_source"] = "ocr"
                cache = OCR_DIR / case_id / f"{item['number']}.json"
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps({"source_sha256": item["digest"], "pages": item["texts"]}, ensure_ascii=False) + "\n", encoding="utf-8")

        # 封筒・宛名の紙・納付書の頁を抜く。
        for item in list(ready):
            try:
                self.drop_mailing_pages(case_id, item, case_state)
            except Exception as error:  # noqa: BLE001
                review["errors"].append(f"{item['name']}: 封筒の頁を抜けない（{error}）")
                ready.remove(item)
                continue
            if not item["kept"]:
                log(f"  {case_id}: {item['name']} は封筒などの頁だけなので出さない")
                ready.remove(item)

        # 確かめが要る文書は出さない（publish.json の allow にあれば出す）。
        others = requester_names(str(meta.get("requester", ""))) + submitter_names(entry["case_dir"])
        allow = entry.get("allow", {})
        case_text = json.dumps({key: meta.get(key) for key in ("title", "request_text", "decisions")}, ensure_ascii=False)
        case_flags = [name for name in others if name in re.sub(r"\s", "", case_text)]
        published = []
        for item in ready:
            flags = scan_flags(item["texts"], others, item["kept"])
            noted = [flag for flag in flags if flag["type"] in NOTE_ONLY_FLAGS]
            flags = [flag for flag in flags if flag["type"] not in NOTE_ONLY_FLAGS]
            if noted:
                review.setdefault("noted", []).append({"number": item["number"], "name": item["name"], "flags": noted[:12], "flag_count": len(noted)})
            if flags and item["name"] not in allow:
                review["held"].append({"number": item["number"], "name": item["name"], "pages": item["pages"], "flags": flags[:12], "flag_count": len(flags)})
                continue
            published.append(item)
        if case_flags and "_case" not in allow:
            review["errors"].append(f"案件の情報（件名・請求の文言・決定）に他人の請求者の名前: {'・'.join(case_flags)}（allow に _case を足せば出す）")
            published = []
        self.write_public(entry, meta, published, case_state)
        if review["held"] or review["errors"] or review["unsupported"] or review.get("noted"):
            self.review[case_id] = review
        self.save_state()
        log(f"{case_id}: 出す {len(published)} 件・{sum(len(item['kept']) for item in published)} 頁"
            f"（取り分け {len(review['held'])}・できない {len(review['errors'])}・形が違う {len(review['unsupported'])}）")

    def drop_mailing_pages(self, case_id: str, item: dict, case_state: dict) -> None:
        """封筒などの頁を抜いた PDF を `<nn>_public.pdf` に作る（抜く頁が無ければ作り直した PDF のまま）。
        item に kept（残す頁の元の番号）・dropped・public_pdf・public_sha256 を足し、texts を残す頁だけにする。"""
        dropped = mailing_pages(item["texts"])
        kept = [number for number in range(1, item["pages"] + 1) if number not in dropped]
        trimmed = item["pdf"].with_name(f"{item['number']}_public.pdf")
        doc_state = case_state["docs"][item["number"]]
        item["dropped"] = dropped
        item["kept"] = kept
        if not dropped or not kept:
            if trimmed.exists():
                trimmed.unlink()
            with self.lock:
                doc_state.pop("dropped", None)
                doc_state.pop("public_sha256", None)
            item["public_pdf"] = item["pdf"]
            item["public_sha256"] = item["pdf_sha256"]
            return
        if not (trimmed.is_file() and doc_state.get("dropped") == dropped and doc_state.get("public_sha256")
                and doc_state.get("public_from") == item["pdf_sha256"]):
            doc = fitz.open(item["pdf"])
            doc.select([number - 1 for number in kept])
            tmp = trimmed.with_suffix(".tmp")
            doc.save(tmp, garbage=4, deflate=True, no_new_id=True)
            doc.close()
            tmp.replace(trimmed)
            check_published(trimmed)
            with self.lock:
                doc_state["dropped"] = dropped
                doc_state["public_from"] = item["pdf_sha256"]
                doc_state["public_sha256"] = sha256_file(trimmed)
        item["public_pdf"] = trimmed
        item["public_sha256"] = doc_state["public_sha256"]
        item["texts"] = [item["texts"][number - 1] for number in kept]

    def write_public(self, entry: dict, meta: dict, items: list[dict], case_state: dict) -> None:
        case_id = entry["id"]
        out_dir = self.output_root / case_id
        if not items:
            if out_dir.is_dir():
                log(f"  {case_id}: 出す文書が無くなったので公開用の束から消す")
                shutil.rmtree(out_dir)
            return
        out_dir.mkdir(parents=True, exist_ok=True)
        keep = {"case.json"}
        documents = []
        files_by_name = {Path(str(f.get("file", ""))).name: f for f in meta.get("files", []) if isinstance(f, dict)}
        for item in items:
            pdf_name = f"{item['number']}.pdf"
            text_name = f"{item['number']}.json"
            keep.update({pdf_name, text_name})
            target = out_dir / pdf_name
            if not (target.is_file() and os.path.samefile(target, item["public_pdf"])):
                if target.exists():
                    target.unlink()
                try:
                    os.link(item["public_pdf"], target)
                except OSError:
                    shutil.copyfile(item["public_pdf"], target)
            fmt = "markdown" if item["text_source"] == "transcript" else "plain"
            (out_dir / text_name).write_text(
                json.dumps({"pages": item["texts"], "source": item["text_source"], "format": fmt}, ensure_ascii=False, indent=1) + "\n",
                encoding="utf-8",
                newline="\n",
            )
            document = {
                "file": pdf_name,
                "text": text_name,
                "name": item["name"],
                "date": item["date"],
                "kind": item["kind"],
                "detail": item["detail"],
                "group": item["group"],
                "pages": len(item["kept"]),
                "bytes": target.stat().st_size,
                "sha256": item["public_sha256"],
                "text_source": item["text_source"],
            }
            if item["dropped"]:
                document["dropped_pages"] = len(item["dropped"])
            source_file = files_by_name.get(item["sources"][0].name, {})
            if str(source_file.get("url", "")).startswith(("http://", "https://")):
                document["source_url"] = source_file["url"]
            documents.append(document)
        for stale in out_dir.iterdir():
            if stale.name not in keep:
                stale.unlink()

        group, subgroup = case_group(entry["case_dir"], meta, self.prefectures)
        public = {"id": case_id, **{key: meta[key] for key in PUBLIC_CASE_FIELDS if key in meta}}
        public["group"] = group
        public["subgroup"] = subgroup
        public["summary"] = entry.get("summary", "")
        public["tags"] = list(entry.get("tags", []))
        public["documents"] = documents
        public["omitted"] = [{"name": name, "reason": reason} for name, reason in entry.get("omit", {}).items()]
        with self.lock:
            public["published_on"] = case_state.get("_published_on") or dt.date.today().isoformat()
            case_state["_published_on"] = public["published_on"]
        (out_dir / "case.json").write_text(json.dumps(public, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        with self.lock:
            self.index[case_id] = {
                "id": case_id,
                "group": group,
                "subgroup": subgroup,
                "agency": public.get("agency", ""),
                "agency_code": public.get("agency_code", ""),
                "title": public.get("title", ""),
                "route": public.get("route", ""),
                "requested_on": public.get("requested_on", ""),
                "summary": public["summary"],
                "tags": public["tags"],
                "documents": len(documents),
                "pages": sum(doc["pages"] for doc in documents),
            }


def add_new_cases(manifest: dict, source_root: Path) -> int:
    known = {entry["case_dir"] for entry in manifest["cases"]}
    ids = {entry["id"] for entry in manifest["cases"]}
    added = 0
    for case_json in sorted(source_root.rglob("case.json")):
        rel = case_json.parent.relative_to(source_root).as_posix()
        if rel in known or rel.startswith("_"):
            continue
        meta = json.loads(case_json.read_text(encoding="utf-8"))
        case_id = new_case_id(rel, meta)
        if case_id in ids:
            raise SystemExit(f"[ERROR] id が重なる: {case_id}")
        manifest["cases"].append({"id": case_id, "case_dir": rel})
        ids.add(case_id)
        added += 1
    return added


def write_manifest(manifest: dict) -> None:
    text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    MANIFEST.write_text(text, encoding="utf-8", newline="\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="行政文書の公開用の束を作る。")
    parser.add_argument("--source", default=str(DEFAULT_SOURCE), help="I:\\行政文書 の場所")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="書き出し先")
    parser.add_argument("--only", default="", help="この id の案件だけ作る（, で区切って複数）")
    parser.add_argument("--add-new", action="store_true", help="publish.json に無い案件を足す（作らない）")
    parser.add_argument("--no-ocr", action="store_true", help="OCR しない（文字の無い文書は文字なしで出す）")
    parser.add_argument("--workers", type=int, default=8, help="画像にするプロセスの数")
    parser.add_argument("--ocr-workers", type=int, default=3, help="同時に OCR する案件の数")
    args = parser.parse_args()

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    source_root = Path(args.source)
    if args.add_new:
        added = add_new_cases(manifest, source_root)
        write_manifest(manifest)
        print(f"publish.json に {added} 案件を足した（全部で {len(manifest['cases'])}）")
        return 0

    output_root = Path(args.output)
    state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.is_file() else {}
    tag_keys = set(manifest.get("tags", {}))
    bad_tags = {entry["id"]: sorted(set(entry.get("tags", [])) - tag_keys) for entry in manifest["cases"] if set(entry.get("tags", [])) - tag_keys}
    if bad_tags:
        print(f"[ERROR] publish.json の tags に無い分野: {bad_tags}")
        return 1
    builder = Builder(source_root, output_root, state, manifest, use_ocr=not args.no_ocr, raster_workers=args.workers)
    only = {value for value in args.only.split(",") if value}
    entries = [entry for entry in manifest["cases"] if not only or entry["id"] in only]
    if entries and only and len(entries) != len(only):
        print(f"[注意] publish.json に無い id: {sorted(only - {entry['id'] for entry in entries})}")
    log(f"{len(entries)} 案件を作る")
    finishers = concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.ocr_workers))
    pending = []
    for entry in entries:
        job = builder.prepare(entry)
        if job is not None:
            pending.append(finishers.submit(builder.finish, job))
        # 先に進みすぎないよう、仕上げ待ちが溜まったら待つ。
        while sum(1 for future in pending if not future.done()) > args.ocr_workers * 2:
            time.sleep(1)
    for future in pending:
        future.result()
    finishers.shutdown()
    builder.raster_pool.shutdown()

    # 一覧の控えと、確かめが要る物の控え。
    index_path = output_root / "index.json"
    existing = json.loads(index_path.read_text(encoding="utf-8")) if index_path.is_file() else {"cases": []}
    merged = {item["id"]: item for item in existing.get("cases", []) if (output_root / item["id"] / "case.json").is_file()}
    merged.update(builder.index)
    ids = {entry["id"] for entry in manifest["cases"]}
    merged = {key: value for key, value in merged.items() if key in ids and (output_root / key / "case.json").is_file()}
    output_root.mkdir(parents=True, exist_ok=True)
    # 分野のタグは --only で作らなかった案件にも効くよう、一覧の控えでは台帳の今のタグに合わせる。
    tags_by_id = {entry["id"]: list(entry.get("tags", [])) for entry in manifest["cases"]}
    for key, item in merged.items():
        item["tags"] = tags_by_id.get(key, [])
    tag_list = [{"key": key, "label": value["label"], "description": value["description"]} for key, value in manifest.get("tags", {}).items()]
    index_path.write_text(
        json.dumps({"tags": tag_list, "cases": sorted(merged.values(), key=lambda item: item["id"])}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    review = json.loads(REVIEW_FILE.read_text(encoding="utf-8")) if REVIEW_FILE.is_file() and only else {}
    for entry in entries:
        review.pop(entry["id"], None)
    review.update(builder.review)
    REVIEW_FILE.write_text(json.dumps(review, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    if not only and output_root.is_dir():
        for stale in output_root.iterdir():
            if stale.is_dir() and stale.name not in ids:
                print(f"[注意] publish.json に無い案件が書き出し先に残っています: {stale}（手で消す）")
    held = sum(len(item.get("held", [])) for item in review.values())
    errors = sum(len(item.get("errors", [])) for item in review.values())
    print(f"公開 {len(merged)} 案件・{sum(item['documents'] for item in merged.values())} 件・{sum(item['pages'] for item in merged.values())} 頁。"
          f"取り分け {held} 件・できない {errors} 件 → {REVIEW_FILE}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
