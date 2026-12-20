#!/usr/bin/env python3
"""国連の人権文書（日本）の公開用の束を作る。

`collect_treaty_bodies.py`・`collect_un_documents.py` が `work/un_docs/` に集めた文書と、UHRI の日本の段落
（`build_catalog.py` が作る `uhri_JPN.jsonl`）から、サイト（`/un/`）と全文検索（`un_search.py`）が読む束を作る。

    python tools/un_docs/build_public.py                 # work/un_docs/public に作る
    python deploy/sync_un_docs.py deploy.json --reindex  # 本番の data/un_docs へ送って索引を作り直す

束の中身:

    index.json            文書の一覧（記号・委員会・種類・日本語の見出し・日付・頁数・主題ごとの言及の数・元の URL）、主題の決まり
    docs/<id>.json        文書 1 つの頁ごとの文字（英語の原文。改頁で分けたもの）。政府の仮訳があれば ja_pages に
    recommendations.json  UHRI（国連の勧告の索引）の日本の段落。主題・対象の人々・UPR の勧告国と日本の回答つき

政府の仮訳（`collect_ja_translations.py` が内閣府・こども家庭庁のサイトから集めて文書に結び付けたもの）は、
文書の `ja`（出どころ・元の URL・頁数）と `docs/<id>.json` の `ja_pages` に入れる。

PDF は置かない（元は国連のサイトにある）。画面と API は元の頁と元のファイルの URL を出す。
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_catalog import TOPIC_RES, TOPICS  # noqa: E402

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ROOT = WORKSPACE_ROOT / "work" / "un_docs"
COUNTRY = "JPN"

BODY_LABELS = {
    "CERD": "人種差別撤廃委員会",
    "CCPR": "自由権規約委員会",
    "CESCR": "社会権規約委員会",
    "CEDAW": "女性差別撤廃委員会",
    "CRC": "子どもの権利委員会",
    "CAT": "拷問禁止委員会",
    "CRPD": "障害者権利委員会",
    "CED": "強制失踪委員会",
    "GA": "国連総会（委員会の年次報告）",
    "UPR": "普遍的定期的審査（UPR）",
    "SP": "特別報告者など",
}
# 画面の並びの順。
BODY_ORDER = ["CERD", "CCPR", "CESCR", "CEDAW", "CRC", "CAT", "CRPD", "CED", "GA", "UPR", "SP"]

SOURCE_LABELS = {
    "tb": "条約機関の日本の審査",
    "upr": "普遍的定期的審査（UPR）",
    "sp": "特別報告者などの訪日報告",
    "general": "一般的意見・一般的勧告",
}

TYPE_LABELS = {
    "Info from Civil Society Organizations": "NGO などの情報",
    "Info from Civil Society Organizations (for the session)": "NGO などの情報（審査の会期）",
    "Info from Civil Society Organizations (for LOIPR)": "NGO などの情報（報告前の事前質問票）",
    "Info from Civil Society Organizations (for LOIs)": "NGO などの情報（事前質問票）",
    "Info from NHRIs (for the session)": "国内人権機関の情報",
    "Info from UN Agencies": "国連機関の情報",
    "General Comment/recommendation": "一般的意見・一般的勧告",
    "Summary records": "審査の要約記録",
    "State party's report": "政府報告",
    "State party report under the Simplified Reporting Procedure": "政府報告（簡易報告手続）",
    "Annex to State party report": "政府報告の付属書",
    "Additional Info from State party": "政府の追加情報",
    "CED - State report: additional information": "政府の追加情報",
    "Concluding observations": "総括所見",
    "Comments to concluding observations": "総括所見への政府の意見",
    "List of issues": "事前質問票",
    "List of issues prior to reporting (LoIPR)": "報告前の事前質問票",
    "Reply to List of Issues": "事前質問票への政府の回答",
    "Annex to Reply to List of Issues": "事前質問票への回答の付属書",
    "List of themes": "審査の主題の一覧",
    "List of delegation/participants": "政府代表団の名簿",
    "Statement": "発言",
    "Open/Closing Remarks": "開会・閉会の発言",
    "State Party report on Follow-up to Concluding Observations": "フォローアップ（政府の報告）",
    "CED - State Follow-up report": "フォローアップ（政府の報告）",
    "Follow-up Information from other sources": "フォローアップ（政府以外の情報）",
    "Follow-up letter sent to the State party": "フォローアップの書簡（委員会から政府へ）",
    "Follow-up issues": "フォローアップの論点",
    "Second round: Follow-up additional State party's follow-up report": "フォローアップ 2 回目（政府の追加報告）",
    "Second round: Follow-up Information from other sources": "フォローアップ 2 回目（政府以外の情報）",
    "Second round: Follow-up letter sent to the State party": "フォローアップ 2 回目の書簡",
    "Corrigendum": "訂正",
    "Addendum": "追加文書",
    "sp_report": "訪日報告",
    "stakeholder_submission": "NGO などの提出物",
}

# UPR の回と、作業部会の会期・年。
UPR_CYCLES = {"First": ("1 回目", 2008), "Second": ("2 回目", 2012), "Third": ("3 回目", 2017), "Fourth": ("4 回目", 2023)}
UPR_SESSION_YEARS = {"UPR2": 2008, "UPR14": 2012, "UPR28": 2017, "UPR42": 2023}
UPR_SESSION_CYCLES = {"UPR2": "First", "UPR14": "Second", "UPR28": "Third", "UPR42": "Fourth"}

MONTHS = {name: number for number, name in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"], 1)}
DATE_DMY = re.compile(r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+((?:19|20)\d{2})\b", re.I)
DATE_ISO = re.compile(r"^((?:19|20)\d{2})-(\d{2})-(\d{2})")
GENERAL_NUMBER = re.compile(r"General\s+(?:Comment|Recommendation)\s+No\.?\s*(\d+)", re.I)
HEADER_LINE = re.compile(r"^[a-z_]+: ")


def slug(value: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", unquote(value).lower()).strip("-")
    return text or "doc"


def parse_date(value: str) -> str:
    """`26 Sep 2018`・`2024-10-30` を YYYY-MM-DD に。分からなければ空。"""
    value = (value or "").strip()
    found = DATE_ISO.match(value)
    if found:
        return f"{found.group(1)}-{found.group(2)}-{found.group(3)}"
    found = DATE_DMY.search(value)
    if found:
        month = next(number for name, number in MONTHS.items() if name.startswith(found.group(2).lower()))
        return f"{found.group(3)}-{month:02d}-{int(found.group(1)):02d}"
    return ""


def upr_type(entry: dict) -> str:
    """UPR の文書の種類（日本語）。記号やファイルの名前から決める。"""
    symbol = str(entry.get("symbol") or "")
    name = unquote(str(entry.get("key") or "")).lower()
    kind = str(entry.get("kind") or "")
    if kind == "stakeholder_submission":
        return TYPE_LABELS[kind]
    if re.search(r"/WG\.6/\d+/JPN/1$", symbol):
        return "日本政府の報告"
    if re.search(r"/WG\.6/\d+/JPN/2$", symbol):
        return "国連の情報の取りまとめ"
    if re.search(r"/WG\.6/\d+/JPN/3$", symbol):
        return "関係者の情報の要約"
    if re.search(r"^A/HRC/\d+/\d+/Add\.1$", symbol):
        return "勧告への日本政府の回答"
    if re.search(r"^A/HRC/DEC/", symbol):
        return "人権理事会の決定"
    if re.search(r"^A/HRC/(8/44|22/14|37/15|53/15)$", symbol):
        return "作業部会の報告（勧告）"
    if re.search(r"^A/HRC/(8/52|\d+/2)$", symbol):
        return "人権理事会の会期の報告"
    if "advance" in name and "question" in name:
        return "各国からの事前質問"
    if "matrice" in name or "thematic" in name:
        return "勧告の主題別の表"
    if "infographic" in name:
        return "図解"
    if "letter" in name:
        return "国連人権高等弁務官の書簡"
    if "annex" in name:
        return "付属書"
    if "a_hrc_8_44_add1" in name:
        return "勧告への日本政府の回答"
    return "UPR の文書"


def type_label(source: str, entry: dict) -> str:
    if source == "upr":
        return upr_type(entry)
    raw = str(entry.get("type") or entry.get("kind") or "")
    if source == "general" and raw == "General Comment/recommendation":
        # 人種差別撤廃委員会と女性差別撤廃委員会は「一般的勧告」、ほかは「一般的意見」と訳す。
        return "一般的勧告" if str(entry.get("body") or "") in ("CERD", "CEDAW") else "一般的意見"
    return TYPE_LABELS.get(raw, raw)


def japanese_title(source: str, body: str, type_ja: str, entry: dict) -> str:
    """一覧と頁の見出し（日本語）。英語の題名は別に出す。"""
    if source == "sp":
        return f"{entry.get('mandate') or '特別報告者'}：{entry.get('title') or '訪日報告'}"
    if source == "general":
        number = GENERAL_NUMBER.search(str(entry.get("title") or ""))
        word = "一般的勧告" if body in ("CERD", "CEDAW") else "一般的意見"
        return f"{BODY_LABELS.get(body, body)} {word}第 {number.group(1)} 号" if number else f"{BODY_LABELS.get(body, body)}の文書"
    if source == "upr":
        cycle = UPR_CYCLES.get(str(entry.get("cycle") or UPR_SESSION_CYCLES.get(str(entry.get("session") or ""), "")), ("", 0))[0]
        head = f"UPR {cycle}の{type_ja}" if cycle else f"UPR の{type_ja}"
        submitter = submitter_name(str(entry.get("submitter") or ""))
        return f"{head}（{submitter}）" if submitter else head
    return f"{BODY_LABELS.get(body, body)}の{type_ja}"


# 頁の無い形（Word・RTF）の文字を区切る長さ。
CHUNK_CHARS = 4000


# 国連の文書の頭のバーコード（専用の字体の私用領域の字）や、制御文字。
JUNK_CHARS = re.compile(r"[\ue000-\uf8ff\x00-\x08\x0b\x0e-\x1f\u00ad]")
# 書き出しに使わない行（文書の番号・配布の印・国連や委員会の名前・日付など、どの文書にもある行）。
LEAD_SKIP = re.compile(
    r"^(GE\.|\*\d|United Nations|Nations Unies|UNITED NATIONS|Distr|Original|Advance unedited|General Assembly|"
    r"Economic and Social|International Covenant|Convention (?:on|against)|Committee (?:on|against)|Human Rights (?:Committee|Council)|"
    r"(?:CEDAW|CERD|CRC|CAT|CRPD|CED) Committee|HAUT-COMMISSARIAT|OFFICE OF THE HIGH|Office of the United Nations|"
    r"CERD/|CCPR/|CEDAW/|CRC/|CAT/|CRPD/|CED/|E/C\.12|A/HRC|INT/|Page \d|"
    r"(?:\d{1,2}\s+)?(?:January|February|March|April|May|June|July|August|September|October|November|December)\b|"
    r"with Disabilities$|of Japan$|Japan$|\d+$|[\W\d_]+$)", re.I)


def lead_line(pages: list[str]) -> str:
    """題名の無い文書（NGO の文書など）の見分けに使う、本文の書き出し（意味のある行を 100 字ほどまでつなぐ）。"""
    picked: list[str] = []
    for line in "\n".join(pages[:3])[:5000].splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if len(line) < 6 or LEAD_SKIP.match(line) or line in picked:
            continue
        picked.append(line)
        if sum(len(part) for part in picked) >= 80 or len(picked) >= 3:
            break
    text = " / ".join(picked)
    return text if len(text) <= 140 else text[:138].rstrip() + "…"


def clean_page(text: str) -> str:
    text = JUNK_CHARS.sub("", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def submitter_name(value: str) -> str:
    """「Greenpeace Japan - Greenpeace Japan」のように略称と名前が同じなら 1 つに。"""
    head, sep, tail = value.partition(" - ")
    return head.strip() if sep and head.strip() == tail.strip() else value.strip()


def read_text(folder: Path, entry: dict) -> str:
    """集めたときに取り出した文字。頭の `symbol: …` の行は外す。"""
    name = str(entry.get("text_file") or "")
    if not name or not (folder / name).is_file():
        return ""
    text = gzip.decompress((folder / name).read_bytes()).decode("utf-8", "replace")
    lines = text.split("\n")
    index = 0
    while index < len(lines) and HEADER_LINE.match(lines[index]):
        index += 1
    if index and index < len(lines) and lines[index].strip() == "":
        return "\n".join(lines[index + 1:])
    return text


def pdf_pages(path: Path) -> list[str]:
    import fitz  # PyMuPDF

    with fitz.open(path) as pdf:
        return [clean_page(page.get_text("text")) for page in pdf]


def chunk_text(text: str, size: int = CHUNK_CHARS) -> list[str]:
    """段落の切れ目で、size 字ほどずつに区切る。"""
    chunks: list[str] = []
    current = ""
    for paragraph in re.split(r"\n\s*\n", text):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if current and len(current) + len(paragraph) > size:
            chunks.append(current)
            current = ""
        current = f"{current}\n\n{paragraph}" if current else paragraph
        while len(current) > size * 2:
            cut = current.rfind("\n", 0, size)
            cut = cut if cut > size // 2 else size
            chunks.append(current[:cut].strip())
            current = current[cut:].strip()
    if current:
        chunks.append(current)
    return [clean_page(chunk) for chunk in chunks]


OCR_MIN_CHARS = 30  # PDF から取れる文字がこれに満たない頁は、OCR の文字があれば差し替える（ocr_pdfs.py と同じ）
OCR_MIN_CONFIDENCE = 50.0  # OCR の確からしさがこれに満たない頁（図・写真・手書きなど）は差し込まない


def ocr_texts(source: Path) -> dict[int, str]:
    """`tools/un_docs/ocr_pdfs.py` が置いた OCR の文字（頁の番号 → 文字）。原文が変わっていれば使わない。"""
    path = source.parent.parent / "ocr" / f"{source.name}.json"
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("sha256") and data["sha256"] != hashlib.sha256(source.read_bytes()).hexdigest():
        return {}
    return {int(number): str(page.get("text") or "") for number, page in (data.get("pages") or {}).items()
            if float(page.get("confidence", 100) or 0) >= OCR_MIN_CONFIDENCE}


def read_pages(folder: Path, entry: dict) -> tuple[list[str], bool, list[int]]:
    """文書の文字を頁の並びにする。PDF は元のファイルの頁ごと（頁の番号が PDF と合う）、
    ほかの形は段落の切れ目で区切った並び。2 つ目は PDF の頁かどうか、3 つ目は OCR の文字にした頁の番号。"""
    text = read_text(folder, entry)
    source = folder / str(entry.get("file") or "")
    if str(entry.get("file_type") or "") == "pdf" and source.is_file():
        try:
            pages = pdf_pages(source)
        except Exception:
            pages = []
        ocr: list[int] = []
        for number, ocr_text in sorted(ocr_texts(source).items()):
            if 1 <= number <= len(pages) and len(pages[number - 1].strip()) < OCR_MIN_CHARS and ocr_text.strip():
                pages[number - 1] = clean_page(ocr_text)
                ocr.append(number)
        # 頁ごとに取った文字が、集めたときの文字より目立って少なければ（壊れた PDF など）、区切りにする。
        if pages and sum(len(page) for page in pages) >= 0.7 * len(text.strip()):
            while pages and pages[-1] == "":
                pages.pop()
            return pages, True, [number for number in ocr if number <= len(pages)]
    return (chunk_text(text) if text.strip() else []), False, []


# 仮訳の行の文字の「英語 [PDF…] ／ 仮訳 [PDF…]」から後ろ（見出しには要らない）。
TRANSLATION_TITLE_CUT = re.compile(r"\s*(?:英語|仮訳)\s*[\[［(（]")
TRANSLATION_KIND_TITLES = {"report": "政府報告", "replies": "質問への回答", "co": "最終見解", "followup": "政府のコメント",
                           "letter": "委員会の書簡", "statement": "政府代表の発言", "annex": "政府報告の別添",
                           "general": "一般勧告"}


def translation_title(entry: dict) -> str:
    """仮訳の見出し（載っていた頁の行の文字）。長すぎるもの（説明の段落の中のリンク）は種類の名前にする。"""
    if entry.get("kind") == "general":
        title = re.sub(r"\s*[\[［]\s*PDF[^\]］]*[\]］]\s*$", "", str(entry.get("link_text") or "")).strip()
    else:
        title = TRANSLATION_TITLE_CUT.split(str(entry.get("label") or ""))[0].strip(" ／/")
    return title if 0 < len(title) <= 80 else TRANSLATION_KIND_TITLES.get(str(entry.get("kind") or ""), "政府の仮訳")


def load_translations(root: Path) -> dict[str, tuple[dict, list[str]]]:
    """政府の仮訳（`collect_ja_translations.py`）。文書の鍵 → (見出し・出どころ, 頁ごとの文字)。1 つの文書に 1 つ。"""
    found: dict[str, tuple[dict, list[str]]] = {}
    for manifest in sorted((root / "ja").glob("*/manifest.json")):
        data = json.loads(manifest.read_text(encoding="utf-8"))
        for entry in data.get("entries", []):
            key = str(entry.get("matched_key") or "")
            path = manifest.parent / str(entry.get("text") or "")
            if not key or key in found or entry.get("error") or not entry.get("chars") or not path.is_file():
                continue
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                raw = handle.read().split("\f")
            paged = entry.get("file_type") == "pdf"
            pages = [clean_page(page) for page in raw] if paged else chunk_text("\n\n".join(raw))
            while paged and pages and pages[-1] == "":
                pages.pop()
            found[key] = ({
                "source": str(data.get("source") or ""),
                "source_name": str(entry.get("source_name") or ""),
                "site": str(entry.get("site") or ""),
                "terms": str(entry.get("terms") or ""),
                "title": translation_title(entry),
                "url": str(entry.get("url") or ""),
                "page_url": str(entry.get("page_url") or ""),
                "pages": len(pages),
                "paged": paged,
                "ocr_pages": [int(n) for n in entry.get("ocr_pages") or [] if int(n) <= len(pages)] if paged else [],
                "chars": sum(len(page) for page in pages),
            }, pages)
    return found


def topic_counts(pages: list[str]) -> dict[str, int]:
    text = "\n".join(pages)
    counts = {key: len(regex.findall(text)) for key, regex in TOPIC_RES.items()}
    return {key: count for key, count in counts.items() if count > 0}


def year_of(source: str, entry: dict, date: str) -> int | None:
    if date:
        return int(date[:4])
    if entry.get("year"):
        return int(entry["year"])
    session = str(entry.get("session") or "")
    if session in UPR_SESSION_YEARS:
        return UPR_SESSION_YEARS[session]
    cycle = str(entry.get("cycle") or "")
    if cycle in UPR_CYCLES:
        return UPR_CYCLES[cycle][1]
    return None


def source_urls(source: str, entry: dict) -> tuple[str, str]:
    """元の頁と元のファイルの URL。"""
    page = str(entry.get("page_url") or "")
    file_url = str(entry.get("file_url") or entry.get("url") or "")
    symbol = str(entry.get("symbol") or "")
    if source == "upr" and entry.get("kind") == "un_document" and symbol:
        page = f"https://docs.un.org/en/{symbol}"
    return page, file_url


def load_documents(root: Path) -> list[tuple[dict, list[str], list[str]]]:
    translations = load_translations(root)
    folders = [("tb", root / "tb" / COUNTRY), ("upr", root / "upr" / COUNTRY), ("sp", root / "sp" / COUNTRY)]
    folders += [("general", folder) for folder in sorted((root / "tb").glob("GENERAL-*"))]
    found: list[tuple[dict, list[str], list[str]]] = []
    used: set[str] = set()
    for source, folder in folders:
        path = folder / "manifest.json"
        if not path.is_file():
            continue
        for key, entry in json.loads(path.read_text(encoding="utf-8"))["documents"].items():
            if entry.get("error") or not entry.get("file"):
                continue  # 取れなかったもの
            body = str(entry.get("body") or ("UPR" if source == "upr" else "SP" if source == "sp" else ""))
            doc_id = slug(key)
            base, number = doc_id, 2
            while doc_id in used:
                doc_id, number = f"{base}-{number}", number + 1
            used.add(doc_id)
            pages, paged, ocr = read_pages(folder, entry)
            date = parse_date(str(entry.get("date") or "")) or (parse_date(str(entry.get("text_head") or "")) if source == "upr" else "")
            type_ja = type_label(source, entry)
            page_url, file_url = source_urls(source, entry)
            cycle = str(entry.get("cycle") or UPR_SESSION_CYCLES.get(str(entry.get("session") or ""), ""))
            title = str(entry.get("title") or "")
            if source == "upr" and entry.get("kind") == "stakeholder_submission":
                title = submitter_name(str(entry.get("submitter") or title))
            elif source == "upr" and entry.get("kind") == "ohchr_file":
                title = unquote(str(entry.get("title") or ""))
            elif source == "sp":
                title = ""  # 日本語の題名は japanese_title に入る。英語の題名は無い
            ja, ja_pages = translations.get(key, (None, []))
            found.append(({
                "id": doc_id,
                "key": key,
                "symbol": str(entry.get("symbol") or ""),
                "source": source,
                "body": body,
                "type": str(entry.get("type") or entry.get("kind") or ""),
                "type_ja": type_ja,
                "title": title,
                "title_ja": japanese_title(source, body, type_ja, entry),
                # 題名の無い NGO などの文書（記号が INT/ で始まるもの）だけ。国連の文書は記号と種類で見分けられる。
                "lead": lead_line(pages) if not title and str(entry.get("symbol") or "").startswith("INT/") else "",
                "mandate": str(entry.get("mandate") or ""),
                "date": date,
                "year": year_of(source, entry, date),
                "cycle": cycle,
                "pages": len(pages),
                "paged": paged,
                # 画像だけの頁を OCR で読んだ文字にした頁の番号（誤りを含む）。
                "ocr_pages": ocr,
                "chars": sum(len(page) for page in pages),
                "topics": topic_counts(pages),
                "file_type": str(entry.get("file_type") or ""),
                "page_url": page_url,
                "file_url": file_url,
                # 政府の仮訳（役所のサイトにあるもの）。無ければ null。
                "ja": ja,
            }, pages, ja_pages))
    return found


# UHRI の段落の出し手を、このサイトの委員会などの鍵にそろえる（鍵, 細かい名前）。選択議定書は子どもの権利委員会、
# 特別報告者・独立専門家は「特別報告者など」にまとめ、細かい名前は mandate に残す。
REC_BODIES = {
    "CRC-OP-SC": ("CRC", "子どもの権利委員会（児童売買等の選択議定書）"),
    "CRC-OP-AC": ("CRC", "子どもの権利委員会（武力紛争の選択議定書）"),
    "SR Sale of children": ("SP", "児童の売買・性的搾取に関する特別報告者"),
    "SR Trafficking": ("SP", "人身取引に関する特別報告者"),
    "SR Persons with disability": ("SP", "障害者の権利に関する特別報告者"),
    "SR Migrants": ("SP", "移住者の人権に関する特別報告者"),
    "SR IDPs": ("SP", "国内避難民の人権に関する特別報告者"),
    "SR Freedom of expression": ("SP", "表現の自由に関する特別報告者"),
    "SR Health": ("SP", "健康への権利に関する特別報告者"),
    "SR Water & sanitation": ("SP", "安全な飲料水と衛生に関する特別報告者"),
    "IE Foreign debt": ("SP", "対外債務と人権に関する独立専門家"),
}


def recommendation_body(value: str) -> tuple[str, str]:
    if value in REC_BODIES:
        return REC_BODIES[value]
    if value.startswith(("SR ", "IE ", "WG ")):
        return "SP", value
    return value, ""


def recommendation_id(row: dict) -> str:
    digest = hashlib.sha1(f"{row.get('symbol')}\n{row.get('text')}".encode("utf-8")).hexdigest()
    return "rec-" + digest[:12]


def load_recommendations(root: Path) -> list[dict]:
    path = root / f"uhri_{COUNTRY}.jsonl"
    if not path.is_file():
        return []
    items: list[dict] = []
    seen: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        rec_id = recommendation_id(row)
        if rec_id in seen:
            continue
        seen.add(rec_id)
        date = parse_date(str(row.get("date") or ""))
        body, mandate = recommendation_body(str(row.get("body") or ""))
        items.append({
            "id": rec_id,
            "symbol": str(row.get("symbol") or ""),
            "body": body,
            "mandate": mandate,
            "type": str(row.get("type") or ""),
            "date": date,
            "year": int(date[:4]) if date else None,
            "upr_cycle": str(row.get("upr_cycle") or "").lstrip("- ").strip(),  # UHRI は「- Cycle 4」と書く
            "recommending": [str(value) for value in row.get("upr_recommending") or []],
            "positions": [str(value) for value in row.get("upr_positions") or []],
            "themes": [str(value) for value in row.get("themes") or []],
            "persons": [str(value) for value in row.get("persons") or []],
            "topics": sorted(key for key, count in (row.get("topics") or {}).items() if count),
            "discrimination": bool(row.get("discrimination")),
            "text": str(row.get("text") or "").strip(),
        })
    items.sort(key=lambda item: (item["date"], item["symbol"]), reverse=True)
    return items


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def build(root: Path, out: Path) -> dict:
    documents = load_documents(root)
    recommendations = load_recommendations(root)
    if not documents:
        raise RuntimeError(f"{root} に文書がありません")
    staging = out.with_name(out.name + ".new")
    if staging.exists():
        shutil.rmtree(staging)
    for meta, pages, ja_pages in documents:
        doc = {"id": meta["id"], "pages": pages}
        if ja_pages:
            doc["ja_pages"] = ja_pages
        write_json(staging / "docs" / f"{meta['id']}.json", doc)
    items = [meta for meta, _, _ in documents]
    items.sort(key=lambda item: (BODY_ORDER.index(item["body"]) if item["body"] in BODY_ORDER else 99,
                                 -(item["year"] or 0), item["date"], item["symbol"] or item["key"]))
    write_json(staging / "index.json", {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "country": COUNTRY,
        "topics": [{"key": key, "label": label, "pattern": pattern} for key, (label, pattern) in TOPICS.items()],
        "bodies": [{"key": key, "label": BODY_LABELS[key]} for key in BODY_ORDER],
        "sources": [{"key": key, "label": label} for key, label in SOURCE_LABELS.items()],
        "documents": items,
        "recommendations": len(recommendations),
    })
    write_json(staging / "recommendations.json", {"items": recommendations})
    if out.exists():
        shutil.rmtree(out)
    staging.replace(out)
    return {
        "documents": len(items),
        "with_text": sum(1 for item in items if item["chars"]),
        "paged": sum(1 for item in items if item["paged"]),
        "pages": sum(item["pages"] for item in items),
        "translations": sum(1 for item in items if item["ja"]),
        "translation_pages": sum(item["ja"]["pages"] for item in items if item["ja"]),
        "recommendations": len(recommendations),
        "out": str(out),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="国連の人権文書（日本）の公開用の束を作る")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="集めた文書の置き場（既定 work/un_docs）")
    parser.add_argument("--out", type=Path, default=None, help="束の置き場（既定 <root>/public）")
    args = parser.parse_args(argv)
    result = build(args.root, args.out or args.root / "public")
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
