#!/usr/bin/env python3
"""国連の人権文書（日本）の全文検索の索引（OpenSearch の `miyabe-un-current`）。

公開用の束（本番は `data/un_docs`、手元は `work/un_docs/public`。`tools/un_docs/build_public.py` が作る）の
`index.json`・`docs/<id>.json`（頁ごとの文字）・`recommendations.json`（UHRI の段落）を読み、
**文書の頁 1 つ**と**勧告の段落 1 つ**をそれぞれ 1 文書にして入れる。検索では同じ文書の頁を 1 件にまとめる
（`lib/un_docs_search.php`）。

    python3 tools/un_docs/un_search.py --rebuild                               # 本番（data/un_docs）
    python3 tools/un_docs/un_search.py --rebuild --data-root work/un_docs/public   # 手元の束から

- 本文は英語の原文なので、本文は OpenSearch の `english` 分析器（語幹をそろえる）で引く。日本語の NGO の
  文書もあるので、同じ本文を `ja_cjk` でも入れる（`text.cjk`）。日本語の見出し（委員会・種類）は `ja_cjk`。
- 政府の仮訳（束の `ja_pages`）も、頁 1 つを 1 文書にして同じ文書の鍵（`doc_key`）で入れる（`lang` が `ja`）。
  検索では原文の頁と同じ 1 件にまとまり、当たった頁が仮訳の頁かどうかを `lang` で見分ける。
- 束は手で作り直して送るので、索引も送ったあとに一から作り直すだけ。別の世代を作り終えてから別名を切り替え、
  件数が前の半分に満たなければ切り替えない。古い世代は消さない。作りかけで失敗した世代は片付ける。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
for extra in (WORKSPACE_ROOT, WORKSPACE_ROOT / "tools" / "search", WORKSPACE_ROOT / "lib" / "python"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from opensearch_client import OpenSearchClient, OpenSearchRequestError  # noqa: E402
from opensearch_mappings import load_index_settings  # noqa: E402

DEFAULT_DATA_ROOT = Path(os.environ.get("MIYABE_UN_DIR", "") or WORKSPACE_ROOT / "data" / "un_docs")
ALIAS = "miyabe-un-current"
INDEX_PREFIX = "miyabe-un-v"
BULK_DOCS = 300
BULK_CHARS = 2_000_000
REFRESH_INTERVAL = "30s"
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")

KEYWORD = {"type": "keyword"}
JA = {"type": "text", "analyzer": "ja_cjk"}
EN = {"type": "text", "analyzer": "english"}

MAPPING: dict[str, Any] = {
    "dynamic": False,
    "properties": {
        "doc_key": KEYWORD,
        "doc_id": KEYWORD,
        "kind": KEYWORD,  # document（文書の頁）か recommendation（UHRI の段落）
        "source": KEYWORD,
        "committee": KEYWORD,
        "type": KEYWORD,
        "type_ja": {**JA, "fields": {"keyword": {"type": "keyword", "ignore_above": 256}}},
        "symbol": {**KEYWORD, "fields": {"text": {"type": "text", "analyzer": "standard"}}},
        "title": {**EN, "fields": {"keyword": {"type": "keyword", "ignore_above": 512}}},
        "title_ja": JA,
        "topics": KEYWORD,
        "themes": KEYWORD,
        "persons": KEYWORD,
        "recommending": KEYWORD,
        "positions": KEYWORD,
        "cycle": KEYWORD,
        "date": {"type": "date", "format": "yyyy-MM-dd", "ignore_malformed": True},
        "year": {"type": "integer"},
        "page": {"type": "integer"},
        "lang": KEYWORD,  # en（原文の頁）か ja（政府の仮訳の頁）
        "pages": {"type": "integer"},
        "paged": {"type": "boolean"},
        "text": {**EN, "fields": {"cjk": {"type": "text", "analyzer": "ja_cjk"}}},
        "text_length": {"type": "integer"},
    },
}


def read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def document_entries(data_root: Path) -> Iterator[tuple[str, dict]]:
    """文書の頁を、索引に入れる文書（_id と中身）にして返す。文字の無い頁は入れない。"""
    index = read_json(data_root / "index.json")
    if index is None:
        raise RuntimeError(f"{data_root}/index.json がありません（束の場所を確かめてください）")
    for item in index.get("documents", []):
        doc_id = str(item.get("id") or "")
        if not ID_PATTERN.match(doc_id):
            continue
        data = read_json(data_root / "docs" / f"{doc_id}.json")
        pages = [str(page or "") for page in (data or {}).get("pages", [])]
        ja_pages = [str(page or "") for page in (data or {}).get("ja_pages", [])]
        base = {
            "doc_key": f"un:{doc_id}",
            "doc_id": doc_id,
            "kind": "document",
            "source": str(item.get("source") or ""),
            "committee": str(item.get("body") or ""),
            "type": str(item.get("type") or ""),
            "type_ja": str(item.get("type_ja") or ""),
            "symbol": str(item.get("symbol") or ""),
            # 題名の無い NGO などの文書は、本文の書き出し（団体の名前などが多い）を題名の代わりにする。
            "title": str(item.get("title") or item.get("lead") or ""),
            "title_ja": str(item.get("title_ja") or ""),
            "topics": sorted((item.get("topics") or {}).keys()),
            "cycle": str(item.get("cycle") or ""),
            "pages": len(pages),
            "paged": bool(item.get("paged")),
        }
        if item.get("date"):
            base["date"] = str(item["date"])
        if item.get("year"):
            base["year"] = int(item["year"])
        for number, text in enumerate(pages, start=1):
            text = text.strip()
            if not text:
                continue
            yield f"un:{doc_id}:{number}", {**base, "page": number, "lang": "en", "text": text, "text_length": len(text)}
        for number, text in enumerate(ja_pages, start=1):
            text = text.strip()
            if not text:
                continue
            yield f"un:{doc_id}:ja:{number}", {**base, "page": number, "lang": "ja", "text": text, "text_length": len(text)}


def recommendation_entries(data_root: Path) -> Iterator[tuple[str, dict]]:
    data = read_json(data_root / "recommendations.json") or {}
    for item in data.get("items", []):
        rec_id = str(item.get("id") or "")
        text = str(item.get("text") or "").strip()
        if not ID_PATTERN.match(rec_id) or not text:
            continue
        doc = {
            "doc_key": f"un:{rec_id}",
            "doc_id": rec_id,
            "kind": "recommendation",
            "source": "uhri",
            "committee": str(item.get("body") or ""),
            "type": str(item.get("type") or ""),
            "type_ja": "勧告（UHRI）",
            "symbol": str(item.get("symbol") or ""),
            "title": str(item.get("symbol") or ""),
            "title_ja": "国連の勧告",
            "topics": [str(value) for value in item.get("topics") or []],
            "themes": [str(value) for value in item.get("themes") or []],
            "persons": [str(value) for value in item.get("persons") or []],
            "recommending": [str(value) for value in item.get("recommending") or []],
            "positions": [str(value) for value in item.get("positions") or []],
            "cycle": str(item.get("upr_cycle") or ""),
            "page": 1,
            "pages": 1,
            "paged": False,
            "text": text,
            "text_length": len(text),
        }
        if item.get("date"):
            doc["date"] = str(item["date"])
        if item.get("year"):
            doc["year"] = int(item["year"])
        yield f"un:{rec_id}", doc


def bulk_line(index: str, doc_id: str, doc: dict) -> bytes:
    action = json.dumps({"index": {"_index": index, "_id": doc_id}}, ensure_ascii=False, separators=(",", ":"))
    return (action + "\n" + json.dumps(doc, ensure_ascii=False, separators=(",", ":"))).encode("utf-8")


def batches(documents: Iterator[tuple[str, dict]]) -> Iterator[list[tuple[str, dict]]]:
    batch: list[tuple[str, dict]] = []
    chars = 0
    for item in documents:
        batch.append(item)
        chars += item[1]["text_length"]
        if len(batch) >= BULK_DOCS or chars >= BULK_CHARS:
            yield batch
            batch, chars = [], 0
    if batch:
        yield batch


def aliased_indices(client: OpenSearchClient, alias: str = ALIAS) -> list[str]:
    try:
        found = client.request("GET", f"/_alias/{alias}")
    except OpenSearchRequestError as exc:
        if exc.status == 404:
            return []
        raise
    return sorted(found) if isinstance(found, dict) else []


def document_count(client: OpenSearchClient, index: str) -> int:
    return int(client.request("GET", f"/{index}/_count").get("count") or 0)


def rebuild(data_root: Path, client: OpenSearchClient, *, alias: str = ALIAS, build_id: str = "", allow_shrink: bool = False,
            log: Callable[[str], None] = lambda message: print(message, file=sys.stderr, flush=True)) -> dict[str, Any]:
    """新しい世代を一から作り、全部入ったあとに別名を切り替える。"""
    started = time.monotonic()
    previous = aliased_indices(client, alias)
    index = INDEX_PREFIX + (build_id or datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"))
    if index in previous:
        raise RuntimeError(f"{index} は公開中です。build_id を変えてください")
    settings = load_index_settings(shards=1, replicas=0, refresh_interval="-1")
    client.request("PUT", f"/{index}", body={"settings": settings, "mappings": MAPPING})
    indexed = 0
    try:
        next_report = 5000

        def everything() -> Iterator[tuple[str, dict]]:
            yield from document_entries(data_root)
            yield from recommendation_entries(data_root)

        for batch in batches(everything()):
            lines = [bulk_line(index, doc_id, doc) for doc_id, doc in batch]
            indexed += client.bulk_lines(lines, len(lines))
            if indexed >= next_report:
                log(f"{index}: {indexed} 件 {round(time.monotonic() - started)} 秒")
                next_report += 5000
        if indexed == 0:
            raise RuntimeError(f"{data_root} に入れるものがありません")
        client.request("POST", f"/{index}/_refresh")
        client.request("PUT", f"/{index}/_settings", body={"index": {"refresh_interval": REFRESH_INTERVAL}})
        count = document_count(client, index)
        if previous and not allow_shrink:
            was = document_count(client, alias)
            if count * 2 < was:
                raise RuntimeError(f"件数が {was} から {count} に減るので、切り替えない（確かめたうえで --allow-shrink）")
        actions: list[dict[str, Any]] = [{"add": {"index": index, "alias": alias}}]
        actions += [{"remove": {"index": name, "alias": alias}} for name in previous]
        client.request("POST", "/_aliases", body={"actions": actions})
    except BaseException:
        try:
            if index not in aliased_indices(client, alias):
                client.request("DELETE", f"/{index}")
        except Exception as exc:
            log(f"作りかけの {index} を片付けられませんでした: {exc}")
        raise
    return {"index": index, "indexed": indexed, "count": count, "previous": previous,
            "seconds": round(time.monotonic() - started, 1)}


def client_from_env(url: str) -> OpenSearchClient:
    return OpenSearchClient(
        url,
        user=os.environ.get("OPENSEARCH_USER", ""),
        password=os.environ.get("OPENSEARCH_PASSWORD", ""),
        insecure_dev=os.environ.get("OPENSEARCH_INSECURE_DEV", "").lower() in {"1", "true", "yes", "on"},
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="国連の人権文書の全文検索の索引（OpenSearch）")
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA_ROOT, help="公開用の束（既定は data/un_docs）")
    parser.add_argument("--opensearch-url", default=os.environ.get("OPENSEARCH_URL", "http://localhost:9200"))
    parser.add_argument("--alias", default=os.environ.get("MIYABE_UN_ALIAS", "") or ALIAS)
    parser.add_argument("--rebuild", action="store_true", help="新しい世代を一から作って別名を切り替える")
    parser.add_argument("--build-id", default="", help="世代名の後ろ。既定は UTC の日時")
    parser.add_argument("--allow-shrink", action="store_true", help="件数が前の半分に満たなくても切り替える")
    args = parser.parse_args(argv)
    if not args.rebuild:
        parser.error("今は --rebuild（一から作り直す）だけです")
    result = rebuild(args.data_root, client_from_env(args.opensearch_url), alias=args.alias, build_id=args.build_id,
                     allow_shrink=args.allow_shrink)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
