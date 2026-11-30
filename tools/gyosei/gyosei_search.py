#!/usr/bin/env python3
"""行政文書の全文検索の索引（OpenSearch の `miyabe-gyosei-current`）。

公開用の束（本番は `data/gyosei`、手元は `work/gyosei/public`。`tools/gyosei/build_public.py` が作る）の
`index.json`・各案件の `case.json`・文書ごとの `<nn>.json`（頁ごとの文字）を読み、**頁 1 つを 1 文書**にして入れる。
検索では同じ文書（案件と番号）の頁を 1 件にまとめ、当たった頁の番号と抜粋を返す（`lib/gyosei_search.php`）。

    python3 tools/gyosei/gyosei_search.py --rebuild --workers 4   # 新しい世代を一から作って別名を切り替える
    python3 tools/gyosei/gyosei_search.py --rebuild --data-root work/gyosei/public   # 手元の束から

- 束は手で作り直して本番へ送る（`deploy/sync_gyosei.py`）ので、索引も送ったあとに一から作り直すだけにする
  （差分の更新は無い）。5 万頁ほどで、分かち書きを並列にして数分。
- 別の世代を作り終えてから別名を切り替えるので、そのあいだ検索は前のままである。件数が前の半分に満たなければ
  切り替えない。古い世代は消さない。作りかけで失敗した世代は片付ける（公開していないものだけ）。
- 文字起こし（Markdown）の寄せの印・表の区切り・太字の印などは外してから入れる（画面の `gyosei_render_ocr` と同じ読み方）。
- 分かち書きの部品（Sudachi）が無ければ止まる。黙って空白区切りにすると、検索の当たりが静かに悪くなるため。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
for extra in (WORKSPACE_ROOT, WORKSPACE_ROOT / "tools" / "search", WORKSPACE_ROOT / "lib" / "python"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from opensearch_client import OpenSearchClient, OpenSearchRequestError  # noqa: E402
from opensearch_mappings import load_index_settings  # noqa: E402

DEFAULT_DATA_ROOT = Path(os.environ.get("MIYABE_GYOSEI_DIR", "") or WORKSPACE_ROOT / "data" / "gyosei")
ALIAS = "miyabe-gyosei-current"
INDEX_PREFIX = "miyabe-gyosei-v"
BULK_DOCS = 200
BULK_CHARS = 1_500_000
REFRESH_INTERVAL = "30s"
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")
TEXT_FILE = re.compile(r"^[0-9]{2,3}\.json$")

DATE_FORMAT = "strict_date_optional_time||yyyy-MM-dd||yyyy-MM||yyyy"
KEYWORD = {"type": "keyword"}
TEXT = {"type": "text", "analyzer": "ja_cjk"}
TERMS = {"type": "text", "analyzer": "sudachi_terms"}

MAPPING: dict[str, Any] = {
    "dynamic": False,
    "_source": {"excludes": ["title_terms", "body_terms"]},
    "properties": {
        "doc_key": KEYWORD,
        "case_id": KEYWORD,
        "doc": KEYWORD,
        "page": {"type": "integer"},
        "pages": {"type": "integer"},
        "area": KEYWORD,
        "group": KEYWORD,
        "subgroup": KEYWORD,
        "agency": KEYWORD,
        "agency_code": KEYWORD,
        "agency_text": TEXT,
        "tags": KEYWORD,
        "route": KEYWORD,
        "kind": KEYWORD,
        "detail": KEYWORD,
        "doc_label": TEXT,
        "doc_date": KEYWORD,
        "title": {
            **TEXT,
            "fields": {
                "keyword": {"type": "keyword", "ignore_above": 512},
                "ngram": {"type": "text", "analyzer": "ja_ngram", "search_analyzer": "ja_cjk"},
            },
        },
        "title_terms": TERMS,
        "body": TEXT,
        "body_terms": TERMS,
        "body_length": {"type": "integer"},
        "text_source": KEYWORD,
        "requested_on": {"type": "date", "format": DATE_FORMAT, "ignore_malformed": True},
        "year": KEYWORD,
    },
}


class MissingTokenizer(RuntimeError):
    pass


def terms_text(value: str) -> str:
    """Sudachi の語を空白でつなぐ。部品が無ければ止まる（会議録・例規・お知らせと同じ分かち書きにするため）。"""
    if value.strip() == "":
        return ""
    try:
        import japanese_search_tokenizer  # type: ignore
    except Exception as exc:
        raise MissingTokenizer("分かち書きの部品（sudachipy・sudachidict_core）がありません") from exc
    return str(japanese_search_tokenizer.document_terms_text(value)).strip()


def terms_pair(pair: tuple[str, str]) -> tuple[str, str]:
    title, body = pair
    return terms_text(title), terms_text(body)


def area_key(case: dict) -> str:
    """地域の鍵。国は kuni、都道府県は団体コードの上 2 桁、ほかは sonota（`lib/gyosei.php` の gyosei_area_key と同じ）。"""
    group = str(case.get("group") or "")
    if group == "国":
        return "kuni"
    code = str(case.get("agency_code") or "")
    if group not in ("", "その他") and re.fullmatch(r"\d{5}", code):
        return code[:2]
    return "sonota"


def document_label(document: dict) -> str:
    """文書の名前。「部分公開_田島支所」→「部分公開（田島支所）」（`gyosei_document_label` と同じ）。"""
    detail = str(document.get("detail") or "")
    if detail == "":
        return str(document.get("kind") or "")
    head, *rest = detail.split("_")
    return head if not rest else f"{head}（{'・'.join(rest)}）"


def requested_date(value: str) -> str | None:
    """`2025-00-00` のような日の分からない日付は、分かる所まで（2025・2025-03）にする。"""
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value or "")
    if match is None or match.group(1) == "0000":
        return None
    year, month, day = match.groups()
    if month == "00":
        return year
    if day == "00":
        return f"{year}-{month}"
    return value


def plain_text(text: str, fmt: str) -> str:
    """頁の文字から、文字起こしの Markdown の印を外す。OCR のそのままの文字は空白をそろえるだけ。"""
    if fmt == "markdown":
        text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
        lines = []
        for line in text.splitlines():
            if re.match(r"^###\s*--", line):
                continue  # 寄せ（右・左）の印
            stripped = line.strip()
            if stripped.startswith("|"):
                cells = [cell.strip() for cell in stripped.strip("|").split("|")]
                if cells and re.fullmatch(r":?-{2,}:?", cells[0] or ""):
                    continue  # 表の見出しの下の区切り
                line = " ".join(cell for cell in cells if cell)
            line = re.sub(r"^#{1,6}\s+", "", line)
            line = re.sub(r"<br\s*/?>", " ", line, flags=re.I)
            line = line.replace("**", "")
            lines.append(line)
        text = "\n".join(lines)
    text = re.sub(r"[ \t　]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def case_ids(data_root: Path) -> list[str]:
    """束の案件の id。index.json があればそれ、無ければ case.json のあるフォルダ。"""
    index = read_json(data_root / "index.json")
    if index is not None:
        ids = [str(item.get("id") or "") for item in index.get("cases", []) if isinstance(item, dict)]
    else:
        ids = sorted(path.parent.name for path in data_root.glob("*/case.json"))
    return [case_id for case_id in ids if ID_PATTERN.match(case_id)]


def case_documents(data_root: Path, case_id: str) -> Iterator[tuple[str, dict]]:
    """案件 1 つの頁を、索引に入れる文書（_id と中身）にして返す。文字の無い頁は入れない。"""
    case = read_json(data_root / case_id / "case.json")
    if case is None or str(case.get("id") or "") != case_id:
        return
    base = {
        "case_id": case_id,
        "area": area_key(case),
        "group": str(case.get("group") or "その他"),
        "subgroup": str(case.get("subgroup") or case.get("agency") or ""),
        "agency": str(case.get("agency") or ""),
        "agency_code": str(case.get("agency_code") or ""),
        "agency_text": " ".join(dict.fromkeys(filter(None, [str(case.get("agency") or ""), str(case.get("subgroup") or "")]))),
        "tags": [str(tag) for tag in case.get("tags", []) if isinstance(tag, str)],
        "route": str(case.get("route") or ""),
        "title": str(case.get("title") or ""),
    }
    when = requested_date(str(case.get("requested_on") or ""))
    if when is not None:
        base["requested_on"] = when
        base["year"] = when[:4]
    for document in case.get("documents", []):
        if not isinstance(document, dict):
            continue
        text_name = str(document.get("text") or "")
        file_name = str(document.get("file") or "")
        if not TEXT_FILE.match(text_name) or not re.fullmatch(r"[0-9]{2,3}\.pdf", file_name):
            continue
        data = read_json(data_root / case_id / text_name)
        if data is None:
            continue
        fmt = "plain" if data.get("format") == "plain" else "markdown"
        pages = [str(page or "") for page in data.get("pages", [])]
        doc = file_name[:-4]
        label = document_label(document)
        for number, raw in enumerate(pages, start=1):
            body = plain_text(raw, fmt)
            if body == "":
                continue
            yield f"gyosei:{case_id}:{doc}:{number}", {
                **base,
                "doc_key": f"gyosei:{case_id}:{doc}",
                "doc": doc,
                "page": number,
                "pages": len(pages),
                "kind": str(document.get("kind") or ""),
                "detail": str(document.get("detail") or ""),
                "doc_label": label,
                "doc_date": str(document.get("date") or ""),
                "text_source": str(document.get("text_source") or data.get("source") or ""),
                "body": body,
                "body_length": len(body),
            }


def term_sources(doc: dict) -> tuple[str, str]:
    """分かち書きする文字。題名のほうには文書の名前と機関も入れる（「答申」「川崎市」で引けるように）。"""
    title = "\n".join(part for part in (doc.get("title"), doc.get("doc_label"), doc.get("agency_text")) if part)
    return title, str(doc.get("body") or "")


def bulk_line(index: str, doc_id: str, doc: dict) -> bytes:
    action = json.dumps({"index": {"_index": index, "_id": doc_id}}, ensure_ascii=False, separators=(",", ":"))
    return (action + "\n" + json.dumps(doc, ensure_ascii=False, separators=(",", ":"))).encode("utf-8")


def batches(documents: Iterator[tuple[str, dict]]) -> Iterator[list[tuple[str, dict]]]:
    batch: list[tuple[str, dict]] = []
    chars = 0
    for item in documents:
        batch.append(item)
        chars += item[1]["body_length"]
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


def rebuild(data_root: Path, client: OpenSearchClient, *, alias: str = ALIAS, build_id: str = "", workers: int = 1,
            allow_shrink: bool = False, terms: Callable[[tuple[str, str]], tuple[str, str]] = terms_pair,
            log: Callable[[str], None] = lambda message: print(message, file=sys.stderr, flush=True)) -> dict[str, Any]:
    """新しい世代を一から作り、全部入ったあとに別名を切り替える。"""
    started = time.monotonic()
    ids = case_ids(data_root)
    if not ids:
        raise RuntimeError(f"{data_root} に案件がありません（束の場所を確かめてください）")
    previous = aliased_indices(client, alias)
    index = INDEX_PREFIX + (build_id or datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"))
    if index in previous:
        raise RuntimeError(f"{index} は公開中です。build_id を変えてください")
    settings = load_index_settings(shards=1, replicas=0, refresh_interval="-1")
    client.request("PUT", f"/{index}", body={"settings": settings, "mappings": MAPPING})
    indexed = 0
    pool = ProcessPoolExecutor(max_workers=workers) if workers > 1 else None
    try:
        next_report = 10000
        documents = (item for case_id in ids for item in case_documents(data_root, case_id))
        for batch in batches(documents):
            sources = [term_sources(doc) for _, doc in batch]
            pairs = list(pool.map(terms, sources, chunksize=8)) if pool is not None else [terms(pair) for pair in sources]
            lines = [bulk_line(index, doc_id, {**doc, "title_terms": pair[0], "body_terms": pair[1]})
                     for (doc_id, doc), pair in zip(batch, pairs)]
            indexed += client.bulk_lines(lines, len(lines))
            if indexed >= next_report:
                log(f"{index}: {indexed} 頁 {round(time.monotonic() - started)} 秒")
                next_report += 10000
        client.request("POST", f"/{index}/_refresh")
        client.request("PUT", f"/{index}/_settings", body={"index": {"refresh_interval": REFRESH_INTERVAL}})
        count = document_count(client, index)
        if previous and not allow_shrink:
            was = document_count(client, alias)
            if count * 2 < was:
                raise RuntimeError(f"頁の数が {was} から {count} に減るので、切り替えない（確かめたうえで --allow-shrink）")
        actions: list[dict[str, Any]] = [{"add": {"index": index, "alias": alias}}]
        actions += [{"remove": {"index": name, "alias": alias}} for name in previous]
        client.request("POST", "/_aliases", body={"actions": actions})
    except BaseException:
        # 公開していない作りかけの世代だけを片付ける。切り替えに失敗したときも、別名には載っていない。
        try:
            if index not in aliased_indices(client, alias):
                client.request("DELETE", f"/{index}")
        except Exception as exc:
            log(f"作りかけの {index} を片付けられませんでした: {exc}")
        raise
    finally:
        if pool is not None:
            pool.shutdown(cancel_futures=True)
    return {
        "index": index,
        "cases": len(ids),
        "pages": indexed,
        "count": count,
        "previous": previous,
        "seconds": round(time.monotonic() - started, 1),
    }


def client_from_env(url: str) -> OpenSearchClient:
    return OpenSearchClient(
        url,
        user=os.environ.get("OPENSEARCH_USER", ""),
        password=os.environ.get("OPENSEARCH_PASSWORD", ""),
        insecure_dev=os.environ.get("OPENSEARCH_INSECURE_DEV", "").lower() in {"1", "true", "yes", "on"},
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="行政文書の全文検索の索引（OpenSearch）")
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA_ROOT, help="公開用の束（既定は data/gyosei）")
    parser.add_argument("--opensearch-url", default=os.environ.get("OPENSEARCH_URL", "http://localhost:9200"))
    parser.add_argument("--alias", default=os.environ.get("MIYABE_GYOSEI_ALIAS", "") or ALIAS)
    parser.add_argument("--rebuild", action="store_true", help="新しい世代を一から作って別名を切り替える")
    parser.add_argument("--workers", type=int, default=1, help="分かち書きの並列の数")
    parser.add_argument("--build-id", default="", help="世代名の後ろ。既定は UTC の日時")
    parser.add_argument("--allow-shrink", action="store_true", help="頁の数が前の半分に満たなくても切り替える")
    args = parser.parse_args(argv)
    if not args.rebuild:
        parser.error("今は --rebuild（一から作り直す）だけです")
    result = rebuild(args.data_root, client_from_env(args.opensearch_url), alias=args.alias, build_id=args.build_id,
                     workers=max(1, args.workers), allow_shrink=args.allow_shrink)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
