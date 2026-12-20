#!/usr/bin/env python3
"""国連の人権の仕組みのうち、条約機関のほかの文書を集める（いまは日本だけ）。

  upr   普遍的定期的審査（UPR）。OHCHR の国の頁にある国連文書（政府報告・国連の資料の
        まとめ・関係者の情報のまとめ・作業部会の報告・追加）と OHCHR に置いたファイル
        （事前質問・勧告の一覧など）、それに関係者（NGO・国内人権機関）の提出物
        （uprdoc.ohchr.org、第 3・4 回）。
  sp    特別手続（特別報告者・作業部会）の訪日報告など。記号の一覧
        tools/un_docs/sources_jpn.json の "sp" を国連の文書システム（ODS）から取る。

    work/un_docs/<source>/<国>/
        manifest.json   文書ごとの記号・題・種類・原典・SHA・取得日時
        source/         取得した文書
        text/           抜き出した本文（.txt.gz、頭に記号などの行）

    python tools/un_docs/collect_un_documents.py upr --country JPN
    python tools/un_docs/collect_un_documents.py sp --country JPN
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
from urllib.parse import quote, urljoin

import requests

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(WORKSPACE_ROOT / "tools"))

from document_crawl import sniff_document_type  # noqa: E402
from un_docs.un_text import extract_text, sniff_extra_type  # noqa: E402

JST = timezone(timedelta(hours=9))
USER_AGENT = "Mozilla/5.0 (compatible; miyabe-tools/1.0; +https://tools.miya.be/)"
ODS = "https://documents.un.org/api/symbol/access?s={symbol}&l=en&t=pdf"
UPR_INDEX = "https://www.ohchr.org/en/hr-bodies/upr/{code}-index"
UPR_STAKEHOLDERS = "https://uprdoc.ohchr.org/uprweb/docsview.aspx?ctycode={country}&Session={session}"
SOURCES_FILE = Path(__file__).with_name("sources_jpn.json")
MAX_BYTES = 150 * 1024 * 1024
UPR_SESSIONS = {"JPN": ["UPR28", "UPR42"]}
COUNTRY_CODE2 = {"JPN": "jp"}


def now_text() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def clean(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("_")[:150]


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
        response = self.session.get(url, timeout=120, **kwargs)
        response.raise_for_status()
        return response


def upr_items(client: Client, country: str, index_file: str = "") -> list[dict]:
    """UPR の国の頁と関係者の提出物の頁から、取る文書の一覧を作る。

    www.ohchr.org は Python の requests からだと Cloudflare が 403 を返すことがある。そのときは
    ブラウザなどで保存した国の頁を --index-file で渡す。
    """
    code2 = COUNTRY_CODE2[country]
    index_url = UPR_INDEX.format(code=code2)
    page = Path(index_file).read_text(encoding="utf-8") if index_file else client.get(index_url).text
    items: dict[str, dict] = {}
    cycle = ""
    for token in re.finditer(r"<h[234][^>]*>(.*?)</h[234]>|<a[^>]+href=\"([^\"]+)\"[^>]*>(.*?)</a>", page, re.S):
        if token.group(1) is not None:
            heading = clean(token.group(1))
            found = re.search(r"(First|Second|Third|Fourth|Fifth) Cycle", heading, re.I)
            if found:
                cycle = found.group(1).title()
            continue
        href = html.unescape(token.group(2))
        if "docs.un.org/en/" in href:
            symbol = href.split("docs.un.org/en/", 1)[1].strip("/")
            items.setdefault(symbol, {"key": symbol, "symbol": symbol, "kind": "un_document", "cycle": cycle,
                                      "url": ODS.format(symbol=quote(symbol, safe="/")), "page_url": index_url})
        elif re.search(r"/sites/default/files/.+\.(pdf|docx?)$", href, re.I):
            url = urljoin(index_url, href)
            name = href.rsplit("/", 1)[1]
            if re.search(r"_(A|C|F|R|S)\.pdf$", name):  # 英語以外の訳
                continue
            items.setdefault(url, {"key": "OHCHR/" + name, "symbol": "", "kind": "ohchr_file", "cycle": cycle,
                                   "title": name, "url": url, "page_url": index_url})
    if country == "JPN" and SOURCES_FILE.is_file():
        for entry in json.loads(SOURCES_FILE.read_text(encoding="utf-8")).get("upr_extra", []):
            symbol = entry["symbol"]
            items.setdefault(symbol, {"key": symbol, "symbol": symbol, "kind": "un_document", "cycle": entry.get("cycle", ""),
                                      "title": entry.get("title", ""), "url": ODS.format(symbol=quote(symbol, safe="/")),
                                      "page_url": "https://docs.un.org/en/" + symbol})
    for session in UPR_SESSIONS.get(country, []):
        listing_url = UPR_STAKEHOLDERS.format(country=country, session=session)
        listing = client.get(listing_url).text
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", listing, re.S):
            cells = [clean(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
            links = [html.unescape(h) for h in re.findall(r'href="(downloadfile\.aspx\?[^"]+)"', row)]
            if not cells or not links:
                continue
            submitter = cells[0]
            for link in links:
                part = re.search(r"file=([^&]+)", link)
                part_name = part.group(1) if part else "file"
                file_id = re.search(r"filename=(\d+)", link)
                key = f"UPR-SUB/{session}/{file_id.group(1) if file_id else safe_name(submitter)}/{part_name}"
                items.setdefault(key, {"key": key, "symbol": "", "kind": "stakeholder_submission", "session": session,
                                       "submitter": submitter, "part": part_name,
                                       "title": f"{submitter}（{part_name}）",
                                       "url": urljoin(listing_url, link), "page_url": listing_url})
    return list(items.values())


def sp_items(country: str) -> list[dict]:
    sources = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    items = []
    for entry in sources.get("sp", []):
        items.append({"key": entry["symbol"], "symbol": entry["symbol"], "kind": "sp_report",
                      "mandate": entry.get("mandate", ""), "year": entry.get("year", ""),
                      "title": entry.get("title", ""), "url": ODS.format(symbol=quote(entry["symbol"], safe="/")),
                      "page_url": "https://docs.un.org/en/" + entry["symbol"]})
    return items


def main() -> int:
    parser = argparse.ArgumentParser(description="UPR・特別手続の文書を集める。")
    parser.add_argument("source", choices=["upr", "sp"])
    parser.add_argument("--country", default="JPN")
    parser.add_argument("--out-dir", default="")
    parser.add_argument("--delay", type=float, default=2.0)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--list-only", action="store_true", help="一覧だけ作って取らない")
    parser.add_argument("--index-file", default="", help="UPR の国の頁を保存したファイル（www.ohchr.org が 403 のとき）")
    args = parser.parse_args()

    out = Path(args.out_dir) if args.out_dir else WORKSPACE_ROOT / "work" / "un_docs" / args.source / args.country
    (out / "source").mkdir(parents=True, exist_ok=True)
    (out / "text").mkdir(parents=True, exist_ok=True)
    client = Client(max(1.0, args.delay))
    items = upr_items(client, args.country, args.index_file) if args.source == "upr" else sp_items(args.country)
    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {"documents": {}}
    documents: dict[str, dict] = manifest["documents"]
    todo = [item for item in items if not (documents.get(item["key"]) or {}).get("file")]
    print(f"{args.source} {args.country}: 一覧 {len(items)} 本、取得済み {len(items) - len(todo)}、これから {len(todo)}", flush=True)
    if args.list_only:
        for item in items:
            print(f"  {item['kind']:24} {item['key']} {item.get('title', '')}")
        return 0
    if args.limit:
        todo = todo[: args.limit]

    def save() -> None:
        manifest.update({"source": args.source, "country": args.country, "updated_at": now_text()})
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")

    done = failed = 0
    for index, item in enumerate(todo, 1):
        entry = dict(documents.get(item["key"]) or {})
        entry.update(item)
        try:
            response = client.get(item["url"], stream=True)
            raw = b""
            for chunk in response.iter_content(1 << 16):
                raw += chunk
                if len(raw) > MAX_BYTES:
                    raise ValueError("大きすぎる")
            file_type = sniff_document_type(raw, response.url, response.headers.get("Content-Type", ""),
                                            response.headers.get("Content-Disposition", ""))
            file_type = sniff_extra_type(raw) or file_type
            if not file_type:
                raise ValueError(f"文書ではない応答 {response.headers.get('Content-Type', '')} {response.url}")
            name = safe_name(item["key"])
            (out / "source" / f"{name}.{file_type}").write_bytes(raw)
            entry.update({"file": f"source/{name}.{file_type}", "file_url": response.url, "file_type": file_type,
                          "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(), "fetched_at": now_text()})
            entry.pop("error", None)
            try:
                body = extract_text(raw, file_type)
            except Exception as exc:
                body = ""
                entry["text_error"] = f"{type(exc).__name__}: {exc}"[:200]
            entry["text_chars"] = len(body)
            head = re.sub(r"\s+", " ", body[:1500]).strip()
            entry["text_head"] = head[:400]
            if args.source == "sp" and "japan" not in body[:6000].lower():
                entry["warning"] = "冒頭に Japan が無い（記号の誤りかもしれない）"
            if body.strip():
                header = "\n".join(f"{k}: {entry.get(k, '')}" for k in ("key", "symbol", "kind", "title", "page_url", "file_url"))
                (out / "text" / f"{name}.txt.gz").write_bytes(gzip.compress((header + "\n\n" + body).encode("utf-8")))
                entry["text_file"] = f"text/{name}.txt.gz"
            done += 1
            print(f"[{index}/{len(todo)}] {item['key']} {file_type} {len(raw):,} {len(body):,}字 {entry.get('warning', '')}", flush=True)
        except Exception as exc:
            failed += 1
            entry["error"] = f"{type(exc).__name__}: {exc}"[:300]
            entry["error_at"] = now_text()
            print(f"[{index}/{len(todo)}] {item['key']} 失敗 {entry['error']}", flush=True)
        documents[item["key"]] = entry
        if index % 10 == 0:
            save()
    save()
    print(f"[DONE] 取得 {done}、失敗 {failed}", flush=True)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
