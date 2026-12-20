#!/usr/bin/env python3
"""国連の条約機関（人権条約の委員会）の、ある国の審査の文書を集める。

OHCHR の条約機関データベース（Treaty Body Database）の国の頁に、委員会ごと・
審査ごとの文書が並ぶ（政府報告、事前の質問、回答、総括所見、審査の記録、
NGO などの市民社会の資料、フォローアップ）。日本なら 773 本（2026-12-20）。

    https://tbinternet.ohchr.org/_layouts/15/TreatyBodyExternal/Countries.aspx?CountryCode=JPN&Lang=EN

文書ごとの頁（Download.aspx?symbolno=…）に、言語ごと・形式ごとの docstore への
リンクがある。英語の PDF を優先し、無ければ英語の Word、それも無ければ最初の
PDF を取る。

    work/un_docs/tb/<国>/
        listing.html            国の頁の控え
        manifest.json           文書ごとの記号・委員会・種類・日付・原典・SHA・取得日時
        source/<記号>.<ext>      取得した文書
        text/<記号>.txt.gz       抜き出した本文（頭に記号・種類・日付・出典の行）

    python tools/un_docs/collect_treaty_bodies.py --country JPN --body CERD
    python tools/un_docs/collect_treaty_bodies.py --country JPN
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import html
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urljoin

import requests

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(WORKSPACE_ROOT / "tools"))

from document_crawl import sniff_document_type  # noqa: E402
from un_docs.un_text import extract_text, sniff_extra_type  # noqa: E402

JST = timezone(timedelta(hours=9))
BASE = "https://tbinternet.ohchr.org"
LISTING = BASE + "/_layouts/15/TreatyBodyExternal/Countries.aspx?CountryCode={country}&Lang=EN"
ODS = "https://documents.un.org/api/symbol/access?s={symbol}&l=en&t=pdf"
SEARCH = BASE + "/_layouts/15/treatybodyexternal/TBSearch.aspx?Lang=en&{query}"
DATE_RE = re.compile(r"\d{1,2} \w{3} \d{4}$")
DOWNLOAD = BASE + "/_layouts/15/treatybodyexternal/Download.aspx?symbolno={symbol}&Lang=en"
USER_AGENT = "Mozilla/5.0 (compatible; miyabe-tools/1.0; +https://tools.miya.be/)"
MAX_BYTES = 150 * 1024 * 1024
# 言語・形式ごとのリンク。確定版は docstore、速報版（未編集版）は DownloadDraft.aspx で配る。
FILE_LINK_RE = re.compile(
    r'<a[^>]*title="(?P<title>[^"]*)"[^>]*href="(?P<href>[^"]*(?:FilesHandler\.ashx\?enc=|DownloadDraft\.aspx\?key=)[^"]+)"',
    re.I,
)
ANY_FILE_RE = re.compile(r'href="(?P<href>[^"]+\.(?:pdf|docx?)(?:\?[^"]*)?)"', re.I)


def now_text() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def clean(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


def body_of(symbol: str) -> str:
    parts = symbol.split("/")
    if parts[0] == "INT" and len(parts) > 1:
        return parts[1]
    if parts[0] == "E":
        return "CESCR"
    if parts[0] == "A":
        return "GA"
    return parts[0]


def safe_name(symbol: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", symbol).strip("_")


def parse_listing(page: str) -> list[dict]:
    """国の頁の表から、文書ごとの記号・種類・日付を読む。同じ記号は最初の行だけ。"""
    docs: dict[str, dict] = {}
    for row in re.findall(r'<tr class="rg(?:Alt)?Row[^"]*"[^>]*>(.*?)</tr>', page, re.S):
        found = re.search(r"symbolno=([^&\"]+)", row)
        if not found:
            continue
        cells = [clean(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        if len(cells) < 5:
            continue
        symbol = unquote(html.unescape(found.group(1)))
        if symbol in docs:
            continue
        filename = next((c for c in cells if re.search(r"\.(pdf|docx?)$", c, re.I)), "")
        docs[symbol] = {
            "symbol": symbol,
            "body": body_of(symbol),
            "type": cells[0],
            "date": cells[4] if re.match(r"\d{1,2} \w{3} \d{4}$", cells[4]) else "",
            "filename_hint": filename,
        }
    return list(docs.values())


def parse_search_rows(page: str) -> list[dict]:
    """検索結果（TBSearch.aspx）の表から、記号・題・種類・日付を読む。"""
    docs = []
    for row in re.findall(r'<tr class="rg(?:Alt)?Row[^"]*"[^>]*>(.*?)</tr>', page, re.S):
        found = re.search(r"symbolno=([^&\"]+)", row)
        if not found:
            continue
        cells = [c for c in (clean(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)) if c]
        symbol = unquote(html.unescape(found.group(1)))
        docs.append({
            "symbol": symbol,
            "body": body_of(symbol),
            "title": cells[0] if cells else "",
            "type": cells[1] if len(cells) > 1 else "",
            "date": next((c for c in cells if DATE_RE.match(c)), ""),
        })
    return docs


def search_listing(client: "Client", query: str, out: Path) -> list[dict]:
    """検索結果を頁送り（ASP.NET のフォーム送信）しながら全部読む。各頁の控えも残す。"""
    url = SEARCH.format(query=query)
    page = client.get(url).text
    docs: dict[str, dict] = {}
    for number in range(1, 200):
        (out / f"search-{number:03d}.html").write_text(page, encoding="utf-8")
        before = len(docs)
        for doc in parse_search_rows(page):
            docs.setdefault(doc["symbol"], doc)
        total = re.search(r"(\d+) items in (\d+) pages", clean(page))
        next_button = re.search(r'<input[^>]*name="([^"]+)"[^>]*title="Next&#32;Page"', page)
        if not next_button or len(docs) == before or (total and number >= int(total.group(2))):
            break
        form = {html.unescape(m.group(1)): html.unescape(m.group(2))
                for m in re.finditer(r'<input[^>]*type="hidden"[^>]*name="([^"]+)"[^>]*value="([^"]*)"', page)}
        form[html.unescape(next_button.group(1))] = " "
        page = client.post(url, data=form).text
    return list(docs.values())


def choose_file(page: str, page_url: str) -> tuple[str, str]:
    """文書の頁から取るファイルの URL と、その言語・形式の名前を選ぶ。"""
    links = [(html.unescape(m.group("title")), urljoin(page_url, html.unescape(m.group("href"))))
             for m in FILE_LINK_RE.finditer(page)]
    for wanted in ("English pdf", "English docx", "English doc"):
        for title, href in links:
            if title.replace(" ", " ").strip().lower() == wanted.lower():
                return href, title
    for title, href in links:
        if title.lower().endswith("pdf"):
            return href, title
    if links:
        return links[0][1], links[0][0]
    other = ANY_FILE_RE.search(page)
    if other:
        return urljoin(page_url, html.unescape(other.group("href"))), "direct"
    return "", ""


class Client:
    def __init__(self, delay: float):
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.delay = delay
        self.last = 0.0

    def get(self, url: str, **kwargs) -> requests.Response:
        wait = self.delay - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.monotonic()
        response = self.session.get(url, timeout=90, **kwargs)
        response.raise_for_status()
        return response

    def post(self, url: str, **kwargs) -> requests.Response:
        wait = self.delay - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.monotonic()
        response = self.session.post(url, timeout=90, **kwargs)
        response.raise_for_status()
        return response


def reextract(out: Path, manifest: dict, manifest_path: Path) -> int:
    """取得済みで本文が空の文書（古い Word など）の本文を抜き直す。"""
    fixed = 0
    for entry in manifest["documents"].values():
        if not entry.get("file") or entry.get("text_chars"):
            continue
        raw = (out / entry["file"]).read_bytes()
        body = extract_text(raw, entry.get("file_type", ""))
        entry["text_chars"] = len(body)
        if body.strip():
            name = Path(entry["file"]).stem
            header = "\n".join(f"{k}: {entry.get(k, '')}" for k in ("symbol", "body", "type", "title", "date", "page_url"))
            (out / "text" / f"{name}.txt.gz").write_bytes(gzip.compress((header + "\n\n" + body).encode("utf-8")))
            entry["text_file"] = f"text/{name}.txt.gz"
            fixed += 1
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    print(f"[REEXTRACT] 本文を抜き直した {fixed}", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="条約機関データベースから、ある国の審査の文書を集める。")
    parser.add_argument("--country", default="JPN", help="国のコード（ISO 3 文字）")
    parser.add_argument("--body", action="append", default=[], help="委員会（CERD・CCPR・CESCR・CEDAW・CRC・CAT・CRPD・CED）。複数可、省略で全部")
    parser.add_argument("--out-dir", default="", help="保存先（既定 work/un_docs/tb/<国>）")
    parser.add_argument("--delay", type=float, default=2.0, help="1 件ごとの間隔（秒）")
    parser.add_argument("--limit", type=int, default=0, help="取る文書の数の上限（試験用）")
    parser.add_argument("--refresh-listing", action="store_true", help="控えがあっても国の頁を取り直す")
    parser.add_argument("--reextract", action="store_true", help="取得済みで本文が空の文書の本文を抜き直すだけ")
    parser.add_argument("--search", default="", help="国の頁の代わりに検索の条件（例 TreatyID=6&DocTypeID=11 は人種差別撤廃委員会の一般的勧告）")
    parser.add_argument("--name", default="", help="--search のときの保存先の名前（work/un_docs/tb/<名前>）")
    args = parser.parse_args()

    label = args.name or args.country
    out = Path(args.out_dir) if args.out_dir else WORKSPACE_ROOT / "work" / "un_docs" / "tb" / label
    (out / "source").mkdir(parents=True, exist_ok=True)
    (out / "text").mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {"documents": {}}
    if args.reextract:
        return reextract(out, manifest, manifest_path)
    client = Client(max(1.0, args.delay))
    if args.search:
        docs = search_listing(client, args.search, out)
    else:
        listing_path = out / "listing.html"
        if args.refresh_listing or not listing_path.is_file():
            listing_path.write_text(client.get(LISTING.format(country=args.country)).text, encoding="utf-8")
        docs = parse_listing(listing_path.read_text(encoding="utf-8"))
    bodies = {b.upper() for b in args.body}
    if bodies:
        docs = [d for d in docs if d["body"].upper() in bodies]
    documents: dict[str, dict] = manifest["documents"]
    todo = [d for d in docs if not (documents.get(d["symbol"]) or {}).get("file")]
    print(f"{label}: 一覧 {len(docs)} 本、取得済み {len(docs) - len(todo)}、これから {len(todo)}", flush=True)
    if args.limit:
        todo = todo[: args.limit]

    done = failed = 0
    for index, doc in enumerate(todo, 1):
        entry = dict(documents.get(doc["symbol"]) or {})
        entry.update(doc)
        page_url = DOWNLOAD.format(symbol=quote(doc["symbol"], safe=""))
        entry["page_url"] = page_url
        try:
            page = client.get(page_url).text
            file_url, variant = choose_file(page, page_url)
            if not file_url and not doc["symbol"].startswith("INT/"):
                # データベースにファイルが無い国連文書（新しい一般的勧告など）は ODS から取る
                file_url, variant = ODS.format(symbol=quote(doc["symbol"], safe="/")), "ODS English pdf"
            if not file_url:
                raise ValueError("ファイルのリンクが無い")
            response = client.get(file_url, stream=True)
            raw = b""
            for chunk in response.iter_content(1 << 16):
                raw += chunk
                if len(raw) > MAX_BYTES:
                    raise ValueError("大きすぎる")
            file_type = sniff_document_type(raw, file_url, response.headers.get("Content-Type", ""),
                                            response.headers.get("Content-Disposition", ""),
                                            hint="doc" if variant.lower().endswith(" doc") else "")
            file_type = sniff_extra_type(raw) or file_type
            if not file_type:
                raise ValueError(f"文書ではない応答 {response.headers.get('Content-Type', '')}")
            name = safe_name(doc["symbol"])
            (out / "source" / f"{name}.{file_type}").write_bytes(raw)
            entry.update({
                "file": f"source/{name}.{file_type}",
                "file_url": file_url,
                "variant": variant,
                "file_type": file_type,
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "fetched_at": now_text(),
            })
            entry.pop("error", None)
            try:
                body = extract_text(raw, file_type)
            except Exception as exc:  # 壊れた文書でも保存物は残す
                body = ""
                entry["text_error"] = f"{type(exc).__name__}: {exc}"[:200]
            entry["text_chars"] = len(body)
            if body.strip():
                header = "\n".join(f"{k}: {entry.get(k, '')}" for k in ("symbol", "body", "type", "title", "date", "page_url"))
                (out / "text" / f"{name}.txt.gz").write_bytes(gzip.compress((header + "\n\n" + body).encode("utf-8")))
                entry["text_file"] = f"text/{name}.txt.gz"
            done += 1
            print(f"[{index}/{len(todo)}] {doc['symbol']} {doc['type']} {file_type} {len(raw):,} {len(body):,}字", flush=True)
        except Exception as exc:
            failed += 1
            entry["error"] = f"{type(exc).__name__}: {exc}"[:300]
            entry["error_at"] = now_text()
            print(f"[{index}/{len(todo)}] {doc['symbol']} 失敗 {entry['error']}", flush=True)
        documents[doc["symbol"]] = entry
        if index % 10 == 0 or index == len(todo):
            manifest.update({"country": args.country, "search": args.search,
                             "listing_url": SEARCH.format(query=args.search) if args.search else LISTING.format(country=args.country),
                             "updated_at": now_text()})
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    manifest.update({"country": args.country, "search": args.search,
                             "listing_url": SEARCH.format(query=args.search) if args.search else LISTING.format(country=args.country), "updated_at": now_text()})
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    print(f"[DONE] 取得 {done}、失敗 {failed}", flush=True)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
