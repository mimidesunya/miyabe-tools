#!/usr/bin/env python3
"""国連の人権文書の日本語訳（政府の仮訳）を、外務省以外の役所のサイトから集める。

    .venv/Scripts/python.exe tools/un_docs/collect_ja_translations.py            # 全部
    .venv/Scripts/python.exe tools/un_docs/collect_ja_translations.py --only cfa # 1 つの出どころ
    .venv/Scripts/python.exe tools/un_docs/collect_ja_translations.py --refresh  # 取ったものも取り直す

外務省（www.mofa.go.jp）は CDN がプログラムからの接続を断っているので取らない。国立国会図書館の WARP も
robots.txt で保存した頁への機械の接続を断っているので取らない。ここでは、同じ仮訳を自分のサイトに載せている役所から取る。

- 内閣府男女共同参画局（www.gender.go.jp）: 女子差別撤廃条約の政府報告・質問への回答・最終見解・フォローアップ・
  委員会からの書簡・政府代表の発言・一般勧告
- こども家庭庁（www.cfa.go.jp）: 子どもの権利条約の政府報告・質問への回答・総括所見（公共データ利用規約 PDL1.0）

結び付け方: 頁の中の「仮訳」のリンクごとに、同じ行（表の行・箇条）の文字から文書の種類（報告・回答・最終見解・
政府のコメント・委員会の書簡・発言）を決め、集めた国連の文書（`work/un_docs/tb/*/manifest.json`）のうち、
日本についての、その委員会の、その種類の文書だけを候補にする。そのうえで (1) 同じ行の英語の版の頭の記号か、
本文の語の重なりで選ぶ。(2) 英語の版が無ければ、訳の頭の記号で選ぶ（最終見解の訳の頭に報告の記号しか無いときは、
その報告の最終見解に寄せる）。一般勧告は番号で選ぶ。どれでも選べなければ結び付けない（違う文書に付けるより良い）。

結果は `work/un_docs/ja/<出どころ>/manifest.json`（訳ごとの URL・載っていた頁・行の文字・英語の版・
結び付けた文書の鍵とその方法）と `text/`（頁ごとの文字。\\f で区切る）。取ったファイルは `cache/` に置き、
次からは取り直さない（--refresh で取り直す）。1 件ごとに 2 秒おく。
`tools/un_docs/build_public.py` が、結び付いた訳を文書の日本語訳として束に入れる。
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ocr_pdfs  # noqa: E402

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ROOT = WORKSPACE_ROOT / "work" / "un_docs"
USER_AGENT = "Mozilla/5.0 (compatible; miyabe-tools/1.0; +https://tools.miya.be/)"
DELAY = 2.0
MAX_PARTS = 60  # 章ごとの頁に分かれた訳の、取る頁の上限

SOURCES = {
    "gender": {
        "name": "内閣府男女共同参画局",
        "site": "内閣府男女共同参画局ホームページ",
        "terms": "公共データ利用規約（第1.0版）（内閣府ホームページ利用規約）",
        "body": "CEDAW",
        "pages": [
            "https://www.gender.go.jp/international/int_kaigi/int_teppai/index.html",
            "https://www.gender.go.jp/international/int_kaigi/int_teppai/houkoku_dai7-8.html",
            "https://www.gender.go.jp/international/int_kaigi/int_teppai/houkoku_dai9.html",
            "https://www.gender.go.jp/international/int_kaigi/int_teppai/pr.html",
            "https://www.gender.go.jp/international/int_kaigi/int_teppai/gr.html",
        ],
    },
    "cfa": {
        "name": "こども家庭庁",
        "site": "こども家庭庁ホームページ",
        "terms": "公共データ利用規約（第1.0版）",
        "body": "CRC",
        "pages": ["https://www.cfa.go.jp/policies/international/convention"],
    },
}

# 行の文字 → 文書の種類。上から順に見る（「最終見解に対する日本政府コメント」は政府のコメント）。
KINDS = [
    ("statement", re.compile(r"ステートメント")),
    ("letter", re.compile(r"委員会見解")),
    ("followup", re.compile(r"日本政府コメント|日本の意見|追加的情報|フォローアップ")),
    ("co", re.compile(r"最終見解|総括所見|最終コメント")),
    ("replies", re.compile(r"回答")),
    ("annex", re.compile(r"別添")),
    ("report", re.compile(r"報告")),
]
# 種類 → 集めた文書の type。
KIND_TYPES = {
    "report": {"State party's report", "State party report under the Simplified Reporting Procedure"},
    "replies": {"Reply to List of Issues"},
    "co": {"Concluding observations"},
    "followup": {"State Party report on Follow-up to Concluding Observations", "Additional Info from State party"},
    "letter": {"Follow-up letter sent to the State party"},
    "statement": {"Statement"},
    "annex": {"Annex to State party report"},
}
KIND_LABELS = {"report": "政府報告", "replies": "質問への回答", "co": "最終見解", "followup": "政府のコメント",
               "letter": "委員会の書簡", "statement": "政府代表の発言", "annex": "政府報告の別添",
               "general": "一般勧告"}

SYMBOL_RE = re.compile(
    r"\b((?:CEDAW|CRC|CERD|CCPR|CAT|CRPD|CED)\s?/\s?C\s?/\s?(?:[A-Z0-9.\-]+\s?/\s?)*[A-Z0-9.\-]*[0-9][A-Z0-9.\-]*"
    r"|E/C\.12/[A-Z0-9/.\-]*[0-9]|A/\d{2}/\d{1,3})")
GENERAL_RE = re.compile(r"一般勧告第\s*(\d+)\s*号")
WORD_RE = re.compile(r"[a-z]{3,}")
ROUND_RE = re.compile(r"第\s*([0-9０-９]+)\s*回(?:\s*(?:及び|・|、)\s*第?\s*([0-9０-９]+)\s*回)?")
COUNTRY = "JPN"
HEAD_CHARS = 600  # 訳の記号は頭（自分の記号が書かれる所）だけから拾う。本文の記号は前の報告などへの言及が多い
MIN_JACCARD = 0.4
MIN_CONTAINMENT = 0.8
OCR_MIN_CONFIDENCE = 50.0  # build_public.py と同じ。これに満たない頁（図・写真など）は差し込まない


def normalize_symbol(value: str) -> str:
    return re.sub(r"\(SUPP\)$", "", re.sub(r"\s+", "", value).rstrip(".").upper())


def now_text() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def row_title(label: str) -> str:
    """行の文字の、題名の部分（「英語 [PDF…]」「仮訳 [PDF…]」のリンクより前）。"""
    return re.split(r"\s*(?:英語|仮訳)\s*[\[［(（]?", label, maxsplit=1)[0].strip()


def classify(label: str) -> str:
    """行の題名の部分から文書の種類。同じ行の後ろにある別添資料などのリンクの文字には引きずられない。"""
    title = row_title(label) or label
    for kind, pattern in KINDS:
        if pattern.search(title):
            return kind
    return ""


class Fetcher:
    """2 秒おきに取り、取ったものは cache/ に置いて次から使う。"""

    def __init__(self, cache: Path, refresh: bool = False) -> None:
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.cache = cache
        self.refresh = refresh
        self.last = 0.0
        cache.mkdir(parents=True, exist_ok=True)

    def path(self, url: str) -> Path:
        return self.cache / hashlib.sha1(url.encode("utf-8")).hexdigest()

    def get(self, url: str) -> bytes:
        path = self.path(url)
        if path.is_file() and not self.refresh:
            return path.read_bytes()
        wait = DELAY - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        try:
            response = self.session.get(url, timeout=60)
        finally:
            self.last = time.time()
        response.raise_for_status()
        path.write_bytes(response.content)
        return response.content


def decode_html(data: bytes) -> str:
    head = data[:2000].decode("ascii", errors="ignore").lower()
    match = re.search(r"charset=[\"']?([a-z0-9_\-]+)", head)
    for encoding in ([match.group(1)] if match else []) + ["utf-8", "cp932"]:
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


def has_english(scope) -> bool:
    return any("英語" in a.get_text() or re.search(r"(_e|_en|_eng)\.pdf$", a["href"]) for a in scope.find_all("a", href=True))


def row_scope(link):
    """リンクの行。表なら tr、箇条なら li。英語の版が同じ行に無ければ、外側の箇条（題名の付いた行）まで上がる。"""
    scope = link.find_parent(["tr", "li", "dd", "p", "td"]) or link.parent
    if scope.name == "td" and scope.find_parent("tr") is not None:
        scope = scope.find_parent("tr")
    for _ in range(2):
        if has_english(scope):
            break
        outer = scope.find_parent(["li", "tr", "dd"])
        if outer is None or len(outer.find_all("a", href=True)) > 6:
            break
        scope = outer
    return scope


def page_rows(html: str, base_url: str) -> list[dict]:
    """頁の中の「仮訳」と一般勧告のリンクを、同じ行の英語の版と行の文字と一緒に返す。"""
    soup = BeautifulSoup(html, "html.parser")
    rows: list[dict] = []
    for link in soup.find_all("a", href=True):
        text = re.sub(r"\s+", " ", link.get_text(" ", strip=True))
        if "仮訳" not in text and not GENERAL_RE.search(text):
            continue
        scope = row_scope(link)
        english = ""
        for other in scope.find_all("a", href=True):
            if "英語" in other.get_text() or re.search(r"(_e|_en|_eng)\.pdf$", other["href"]):
                english = urljoin(base_url, other["href"])
        label = re.sub(r"\s+", " ", scope.get_text(" ", strip=True))
        heading = link.find_previous(["h2", "h3", "h4"])
        rows.append({
            "url": urljoin(base_url, link["href"]).split("#")[0],
            "link_text": text,
            "label": label[:300],
            "heading": re.sub(r"\s+", " ", heading.get_text(" ", strip=True))[:200] if heading else "",
            "en_url": english,
            "page_url": base_url,
        })
    return rows


def pdf_text(data: bytes) -> list[str]:
    import fitz  # PyMuPDF

    with fitz.open(stream=data, filetype="pdf") as pdf:
        return [page.get_text("text") for page in pdf]


def html_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer"]):
        tag.decompose()
    main = soup.find("main") or soup.find(id=re.compile("^(main|contents?)$", re.I)) or soup.body or soup
    return re.sub(r"\n{3,}", "\n\n", main.get_text("\n", strip=True))


def part_links(html: str, url: str) -> list[str]:
    """章ごとの頁に分かれた訳の目次から、同じ所（とその下）の章の頁・PDF を順に返す。"""
    folder = url.rsplit("/", 1)[0] + "/"
    soup = BeautifulSoup(html, "html.parser")
    found: list[str] = []
    for link in soup.find_all("a", href=True):
        target = urljoin(url, link["href"]).split("#")[0]
        if target.startswith(folder) and target != url and re.search(r"\.(html?|pdf)$", target) and target not in found:
            found.append(target)
    return found[:MAX_PARTS]


class Ocr:
    """画像だけの頁を Tesseract（日本語）で読む。控えは cache/ の横の ocr/（ocr_pdfs.py と同じ形）。"""

    def __init__(self, workers: int = 4) -> None:
        self.workers = workers
        self.run = None

    def pages(self, source: Path, pages: list[str]) -> tuple[list[str], list[int]]:
        import fitz  # PyMuPDF

        with fitz.open(source) as pdf:
            if not ocr_pdfs.pages_to_read(pdf):
                return pages, []
        if self.run is None:
            command = ocr_pdfs.tesseract_command()
            self.version = subprocess.run([command, "--version"], capture_output=True, text=True).stdout.splitlines()[0].strip()
            self.run = ocr_pdfs.make_runner(command)
        read, wanted = ocr_pdfs.ocr_document(source, self.run, self.workers, self.version, first="jpn")
        if read:
            print(f"    OCR {read}/{wanted} 頁", flush=True)
        saved = json.loads(ocr_pdfs.ocr_path(source).read_text(encoding="utf-8"))
        replaced: list[int] = []
        for number, page in (saved.get("pages") or {}).items():
            index = int(number) - 1
            if 0 <= index < len(pages) and float(page.get("confidence") or 0) >= OCR_MIN_CONFIDENCE and page.get("text", "").strip():
                pages[index] = str(page["text"])
                replaced.append(int(number))
        return pages, sorted(replaced)


def read_translation(url: str, fetcher: Fetcher, ocr: Ocr | None) -> tuple[list[str], str, list[str], str, list[int]]:
    """訳の頁ごとの文字・形・章の頁・中身の sha256・OCR で読んだ頁。目次だけの HTML は章の頁を順に読んでつなぐ。"""
    data = fetcher.get(url)
    if data[:5] == b"%PDF-":
        pages, replaced = pdf_text(data), []
        if ocr is not None:
            pages, replaced = ocr.pages(fetcher.path(url), pages)
        return pages, "pdf", [], hashlib.sha256(data).hexdigest(), replaced
    html = decode_html(data)
    parts = part_links(html, url)
    if len(parts) < 3:
        return [html_text(html)], "html", [], hashlib.sha256(data).hexdigest(), []
    pages = [html_text(html)]
    digest = hashlib.sha256(data)
    for part in parts:
        try:
            content = fetcher.get(part)
        except requests.RequestException:
            continue
        digest.update(content)
        pages.extend(pdf_text(content) if content[:5] == b"%PDF-" else [html_text(decode_html(content))])
    return pages, "html", parts, digest.hexdigest(), []


def corpus(root: Path) -> list[dict]:
    """集めた国連の文書（記号・委員会・種類・英語の本文の頭の語）。"""
    found: list[dict] = []
    for manifest in sorted(root.glob("tb/*/manifest.json")):
        for key, entry in json.loads(manifest.read_text(encoding="utf-8")).get("documents", {}).items():
            if entry.get("error") or not entry.get("file"):
                continue
            text_path = manifest.parent / "text" / (Path(str(entry["file"])).stem + ".txt.gz")
            head = ""
            if text_path.is_file():
                with gzip.open(text_path, "rt", encoding="utf-8", errors="replace") as handle:
                    head = handle.read(12000)
            found.append({
                "key": key,
                "folder": manifest.parent.name,
                "symbol": normalize_symbol(str(entry.get("symbol") or "")),
                "body": str(entry.get("body") or ""),
                "type": str(entry.get("type") or ""),
                "title": str(entry.get("title") or ""),
                "year": int(year.group(0)) if (year := re.search(r"(?:19|20)\d\d", str(entry.get("date") or ""))) else 0,
                "words": set(WORD_RE.findall(head.lower())),
            })
    return found


def candidates(documents: list[dict], body: str, kind: str) -> list[dict]:
    """日本についての、その委員会の、その種類の文書。古い最終見解は総会の年次報告（A/…、委員会は GA）にある。"""
    pool = [d for d in documents if d["folder"] == "JPN" and (d["body"] == body or (kind == "co" and d["symbol"].startswith("A/")))]
    types = KIND_TYPES.get(kind)
    return [d for d in pool if d["type"] in types] if types else pool


def symbols_in(text: str) -> list[str]:
    return [normalize_symbol(value) for value in SYMBOL_RE.findall(text)]


def by_symbol(pool: list[dict], symbol: str) -> dict | None:
    return next((d for d in pool if d["symbol"] == symbol), None)


def match_english(text: str, pool: list[dict]) -> tuple[str, str, float]:
    """英語の版を候補に結び付ける。（鍵, 方法, 点）。頭の記号が先、無ければ本文の語の重なり。"""
    for symbol in symbols_in(text[:HEAD_CHARS * 3]):
        hit = by_symbol(pool, symbol)
        if hit:
            return hit["key"], "english_symbol", 1.0
    words = set(WORD_RE.findall(text[:12000].lower()))
    best: tuple[str, float, float] = ("", 0.0, 0.0)
    for document in pool:
        if not document["words"] or not words:
            continue
        common = len(words & document["words"])
        jaccard = common / len(words | document["words"])
        containment = common / min(len(words), len(document["words"]))
        if jaccard > best[1]:
            best = (document["key"], jaccard, containment)
    key, jaccard, containment = best
    if key and (jaccard >= MIN_JACCARD or (containment >= MIN_CONTAINMENT and jaccard >= MIN_JACCARD / 2)):
        return key, "english_words", round(jaccard, 3)
    return "", "", round(jaccard, 3)


def match_translation(text: str, pool: list[dict], kind: str) -> tuple[str, str, float]:
    """訳の頭の記号で候補に結び付ける。最終見解の訳の頭に報告の記号しか無ければ、その報告の最終見解に寄せる。"""
    for symbol in symbols_in(text[:HEAD_CHARS]):
        hit = by_symbol(pool, symbol)
        if hit is None and kind == "co" and "/CO/" not in symbol:
            parts = re.match(r"^(.+/C/[A-Z]{3})/(.+)$", symbol)
            hit = by_symbol(pool, f"{parts.group(1)}/CO/{parts.group(2)}") if parts else None
        if hit:
            return hit["key"], "translation_symbol", 1.0
    return "", "", 0.0


def round_of(label: str) -> str:
    """行の文字の「第7回及び第8回」→ "7-8"、「第9回」→ "9"。"""
    found = ROUND_RE.search(label)
    if not found:
        return ""
    numbers = [str(int(value.translate(str.maketrans("０１２３４５６７８９", "0123456789")))) for value in found.groups() if value]
    return "-".join(numbers)


def match_round(label: str, pool: list[dict], body: str, kind: str) -> tuple[str, str, float]:
    """行の「第N回」で選ぶ（英語の版も訳も画像だけの古い報告など）。第 1 回の報告は記号の形が違うので、いちばん古い報告。"""
    number = round_of(label)
    wanted = {"report": f"{body}/C/{COUNTRY}/{number}", "co": f"{body}/C/{COUNTRY}/CO/{number}",
              "replies": f"{body}/C/{COUNTRY}/Q/{number}/ADD.1"}.get(kind)
    if not number or not wanted:
        return "", "", 0.0
    hit = by_symbol(pool, wanted)
    if hit is None and kind == "report" and number == "1":
        dated = sorted((d for d in pool if d["year"]), key=lambda d: d["year"])
        hit = dated[0] if dated and not by_symbol(pool, f"{body}/C/{COUNTRY}/2") is dated[0] else None
    return (hit["key"], "round_number", 1.0) if hit else ("", "", 0.0)


def match_general(number: int, body: str, documents: list[dict]) -> str:
    """一般勧告の番号から、集めた一般勧告の文書の鍵（題名の番号か、記号 <委員会>/C/GC/<番号>）。"""
    pattern = re.compile(rf"recommendation\b[^.]{{0,40}}?No\.?\s*{number}\b", re.I)
    general = [d for d in documents if d["body"] == body and d["folder"].startswith("GENERAL-")]
    for document in general:
        if pattern.search(document["title"]):
            return document["key"]
    for document in general:
        if re.match(rf"^{body}/C/GC/{number}(/|$)", document["symbol"]):
            return document["key"]
    return ""


def collect(source_key: str, root: Path, fetcher: Fetcher, documents: list[dict], ocr: Ocr | None) -> dict:
    source = SOURCES[source_key]
    out = root / "ja" / source_key
    (out / "text").mkdir(parents=True, exist_ok=True)
    entries: list[dict] = []
    seen: set[str] = set()
    for page in source["pages"]:
        try:
            html = decode_html(fetcher.get(page))
        except requests.RequestException as exc:
            print(f"  頁を開けない {page}: {exc}", flush=True)
            continue
        for row in page_rows(html, page):
            if row["url"] in seen or "1-25" in row["url"]:
                continue  # 同じ訳・第 1〜25 号をまとめた PDF（1 つの文書に結び付けられない）は外す
            seen.add(row["url"])
            general = GENERAL_RE.search(row["link_text"])
            kind = "general" if general else classify(row["label"])
            entry = {**row, "source": source_key, "source_name": source["name"], "site": source["site"],
                     "terms": source["terms"], "body": source["body"], "kind": kind, "fetched_at": now_text()}
            try:
                pages, file_type, parts, digest, ocr_pages = read_translation(row["url"], fetcher, ocr)
            except (requests.RequestException, RuntimeError, ValueError) as exc:
                entries.append({**entry, "error": str(exc)})
                continue
            name = hashlib.sha1(row["url"].encode("utf-8")).hexdigest()[:16]
            with gzip.open(out / "text" / f"{name}.txt.gz", "wt", encoding="utf-8") as handle:
                handle.write("\f".join(pages))
            text = "\n".join(pages)
            entry.update({"text": f"text/{name}.txt.gz", "file_type": file_type, "parts": parts, "sha256": digest,
                          "pages": len(pages), "chars": len(text.strip()), "ocr_pages": ocr_pages})
            key, method, score = "", "", 0.0
            if general:
                entry["general_number"] = int(general.group(1))
                key = match_general(int(general.group(1)), source["body"], documents)
                method, score = ("general_number", 1.0) if key else ("", 0.0)
            else:
                pool = candidates(documents, source["body"], kind)
                if row["en_url"]:
                    try:
                        english = fetcher.get(row["en_url"])
                        english_text = "\n".join(pdf_text(english)) if english[:5] == b"%PDF-" else html_text(decode_html(english))
                        key, method, score = match_english(english_text, pool)
                    except (requests.RequestException, RuntimeError, ValueError) as exc:
                        entry["en_error"] = str(exc)
                if not key:
                    key, method, score = match_translation(text, pool, kind)
                if not key:
                    key, method, score = match_round(row["label"], pool, source["body"], kind)
                entry["candidates"] = len(pool)
            entry.update({"matched_key": key, "match": method, "match_score": score})
            print(f"  {key or '（結び付かない）':28} {method:18} {score:<5} {kind:9} {row['url'].rsplit('/', 1)[-1][:40]}", flush=True)
            entries.append(entry)
    manifest = {"source": source_key, "source_name": source["name"], "generated_at": now_text(), "entries": entries}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"source": source_key, "translations": len(entries), "matched": sum(1 for e in entries if e.get("matched_key"))}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="国連の人権文書の政府の仮訳を、外務省以外の役所のサイトから集める")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--only", choices=sorted(SOURCES), help="1 つの出どころだけ")
    parser.add_argument("--refresh", action="store_true", help="cache/ にあるものも取り直す")
    parser.add_argument("--no-ocr", action="store_true", help="画像だけの頁を OCR で読まない")
    parser.add_argument("--workers", type=int, default=4, help="同時に動かす Tesseract の数")
    args = parser.parse_args(argv)
    ocr = None if args.no_ocr else Ocr(args.workers)
    documents = corpus(args.root)
    results = []
    for key in ([args.only] if args.only else list(SOURCES)):
        print(f"== {SOURCES[key]['name']}", flush=True)
        fetcher = Fetcher(args.root / "ja" / key / "cache", refresh=args.refresh)
        results.append(collect(key, args.root, fetcher, documents, ocr))
    print(json.dumps(results, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
