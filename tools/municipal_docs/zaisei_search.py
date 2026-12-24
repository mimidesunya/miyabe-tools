#!/usr/bin/env python3
"""予算書・決算書・住民監査請求・審査会の答申・政務活動費の全文検索の索引（OpenSearch の `miyabe-zaisei-current`）。

取得の置き場（`work/municipal_docs/<slug>/manifest.json` と `text/<文書ID>.txt.gz`）を読み、**頁 1 つを 1 文書**にして入れる。
検索では同じ文書の頁を 1 件にまとめ、当たった頁の番号と抜粋を返す（`lib/zaisei_search.php`）。

    python3 tools/municipal_docs/zaisei_search.py --rebuild --workers 6               # 新しい世代を一から作って別名を切り替える
    python3 tools/municipal_docs/zaisei_search.py --rebuild --build-id 20261230 …     # 止まったら同じ build-id で続きから
    python3 tools/municipal_docs/zaisei_search.py --update --workers 4                # 変わった文書だけ入れ直す

- 文書ごとの版（`doc_rev`。題名・年度・原本の SHA-256・本文のファイルの時刻と大きさから作る）を索引の中に持つ。
  更新は、自治体ごとに版を見比べて、違う文書だけを入れ直す。途中で止まっても、入り切っていない文書は次に入れ直す。
- 本文の無い文書（OCR 待ち・読めない形式）も、題名と出どころだけの 1 件にして入れる。題名で見つかり、原本へ行ける。
- **政務活動費の領収書の束は、本文を入れない**（題名と出どころだけ）。店や個人の名前・住所が並び、OCR でもほとんど読めないため。
- 頁の区切り（改頁文字）の無い本文と、PDF でない文書は、長さで区切って入れる（`unit` が `section`。頁の番号は出さない）。
- 分かち書きの部品（Sudachi）が無ければ止まる。黙って空白区切りにすると、検索の当たりが静かに悪くなるため。
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import html
import json
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
for extra in (WORKSPACE_ROOT, WORKSPACE_ROOT / "tools", WORKSPACE_ROOT / "tools" / "search",
              WORKSPACE_ROOT / "tools" / "municipal_docs", WORKSPACE_ROOT / "lib" / "python"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from document_crawl import file_lock, load_master  # noqa: E402
from ocr_docs import TIER_RECEIPTS, tier_of  # noqa: E402
from opensearch_client import OpenSearchClient, OpenSearchRequestError  # noqa: E402
from opensearch_mappings import load_index_settings  # noqa: E402

DEFAULT_WORK_ROOT = WORKSPACE_ROOT / "work" / "municipal_docs"
ALIAS = "miyabe-zaisei-current"
INDEX_PREFIX = "miyabe-zaisei-v"
# 索引に入れる形を変えたら上げる。次の更新で全部の文書が入れ直しになる。
SCHEMA = 1
BULK_DOCS = 400
BULK_CHARS = 1_500_000
REFRESH_INTERVAL = "30s"
SECTION_CHARS = 4000
# 1 頁が長すぎる文書（表計算を 1 枚に印刷した PDF など）で、抜粋の処理が重くならないように切る。
MAX_PAGE_CHARS = 60_000
HEADER_LINES = 5  # 題名・年度・種別・出典・掲載ページ（document_crawl.TEXT_HEADER_FIELDS）

KIND_LABELS = {
    "yosan": "予算書",
    "kessan": "決算書",
    "jumin_kansa": "住民監査請求",
    "toshin": "審査会の答申",
    "seimu": "政務活動費",
}

KEYWORD = {"type": "keyword"}
STORED = {"type": "keyword", "index": False, "doc_values": False}
TEXT = {"type": "text", "analyzer": "ja_cjk"}
TERMS = {"type": "text", "analyzer": "sudachi_terms"}

MAPPING: dict[str, Any] = {
    "dynamic": False,
    "_source": {"excludes": ["title_terms", "body_terms"]},
    "properties": {
        "doc_key": KEYWORD,
        "doc_rev": KEYWORD,
        "parts": {"type": "integer"},
        "page": {"type": "integer"},
        "pages": {"type": "integer"},
        "unit": KEYWORD,
        "slug": KEYWORD,
        "code": KEYWORD,
        "pref_code": KEYWORD,
        "pref_name": STORED,
        "municipality_name": STORED,
        "kind": KEYWORD,
        "fiscal_year": {"type": "integer"},
        "year_label": STORED,
        "title": TEXT,
        "label": TEXT,
        "title_terms": TERMS,
        "heading": STORED,
        "page_title": STORED,
        "source_url": STORED,
        "page_url": STORED,
        "file_type": KEYWORD,
        "text_status": KEYWORD,
        "text_source": KEYWORD,
        "fetched_on": KEYWORD,
        "missing_since": KEYWORD,
        "body": TEXT,
        "body_terms": TERMS,
        "body_length": {"type": "integer"},
    },
}


class MissingTokenizer(RuntimeError):
    pass


def terms_text(value: str) -> str:
    """Sudachi の語を空白でつなぐ。部品が無ければ止まる（会議録・例規・行政文書と同じ分かち書きにするため）。"""
    if value.strip() == "":
        return ""
    try:
        import japanese_search_tokenizer  # type: ignore
    except Exception as exc:
        raise MissingTokenizer("分かち書きの部品（sudachipy・sudachidict_core）がありません") from exc
    return str(japanese_search_tokenizer.document_terms_text(value)).strip()


def clean_label(value: object) -> str:
    """題名・見出しから、HTML の実体参照と「別ウィンドウで開きます」の類を外す。"""
    text = html.unescape(str(value or "")).replace("\xa0", " ")
    text = re.sub(r"[（(\[［][^（()）\[\]［］]*(?:別ウ[ィイ]ンドウ|新しいウ[ィイ]ンドウ|新規ウ[ィイ]ンドウ)[^（()）\[\]［］]*[）)\]］]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def is_receipts(entry: dict) -> bool:
    return entry.get("kind") == "seimu" and tier_of(entry) == TIER_RECEIPTS


def split_body(text: str) -> str:
    """保存した本文から、頭の行（題名・年度・種別・出典・掲載ページと空行）を外す。"""
    lines = text.split("\n", HEADER_LINES + 1)
    if len(lines) == HEADER_LINES + 2 and lines[HEADER_LINES] == "" and all(": " in line for line in lines[:HEADER_LINES]):
        return lines[-1]
    return text


CJK = "[々〆ぁ-ヶー一-鿿]"
DIGIT = "[0-9０-９]"
# 「歳 入 歳 出 予 算」「令 和 ７ 年 度」のように、1 字ずつ空けて書いた見出し。数字は漢字に挟まれたものだけ。
SPACED_OUT = re.compile(rf"(?<!\S){CJK}(?: {DIGIT}(?= {CJK}(?!\S)))?(?: {CJK}(?: {DIGIT}(?= {CJK}(?!\S)))?)+(?!\S)")


def tidy(text: str) -> str:
    text = re.sub(r"[ \t　]+", " ", text)
    text = SPACED_OUT.sub(lambda match: match.group().replace(" ", ""), text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def sections(text: str, size: int = SECTION_CHARS) -> list[str]:
    """頁の分からない本文を、行の切れ目で size 字ほどずつに区切る。"""
    out: list[str] = []
    current: list[str] = []
    length = 0
    for line in text.split("\n"):
        while len(line) > size:
            if current:
                out.append("\n".join(current))
                current, length = [], 0
            out.append(line[:size])
            line = line[size:]
        if length + len(line) > size and current:
            out.append("\n".join(current))
            current, length = [], 0
        current.append(line)
        length += len(line) + 1
    if current:
        out.append("\n".join(current))
    return [part for part in out if part.strip()]


def body_parts(entry: dict, text: str) -> tuple[str, list[tuple[int, str]]]:
    """本文を（単位、[(番号、文字)]）にする。頁で分けられれば `page`、分けられなければ `section`。"""
    body = split_body(text)
    pages = int(entry.get("pages") or 0)
    if entry.get("file_type") == "pdf":
        raw = body.rstrip("\n").split("\f")
        if len(raw) == pages or pages <= 1 and len(raw) == 1:
            return "page", [(number, tidy(part)[:MAX_PAGE_CHARS]) for number, part in enumerate(raw, start=1) if part.strip()]
    return "section", list(enumerate(sections(tidy(body.replace("\f", "\n"))), start=1))


def revision(entry: dict, stat: tuple[int, int] | None) -> str:
    """文書の版。索引に入る中身が変わりうるものを全部混ぜる。"""
    keys = ("title", "heading", "page_title", "kind", "fiscal_year", "year_label", "source_url", "page_url",
            "file_type", "sha256", "pages", "text_status", "text_source", "missing_since")
    raw = json.dumps([SCHEMA, *[entry.get(key) for key in keys], stat], ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def text_path(work_dir: Path, entry: dict) -> Path | None:
    name = str(entry.get("text_file") or "")
    if entry.get("text_status") != "ok" or not re.fullmatch(r"text/[0-9A-Za-z_-]+\.txt\.gz", name) or is_receipts(entry):
        return None
    return work_dir / name


def document_revision(work_dir: Path, entry: dict) -> str:
    path = text_path(work_dir, entry)
    stat = None
    if path is not None:
        try:
            found = path.stat()
            stat = (int(found.st_mtime), found.st_size)
        except OSError:
            pass
    return revision(entry, stat)


def place_of(slug: str, manifest: dict, master: dict[str, dict[str, str]]) -> dict[str, str]:
    code = str(manifest.get("jis_code") or slug.split("-")[0])
    row = master.get(code, {})
    return {"slug": slug, "code": code, "pref_code": code[:2], "pref_name": str(row.get("pref_name") or ""),
            "municipality_name": str(manifest.get("name") or row.get("name") or slug)}


def build_documents(work_dir: Path, doc_id: str, entry: dict, place: dict[str, str], rev: str) -> list[tuple[str, dict]]:
    """文書 1 つを、索引の文書（_id と中身。分かち書きの前）の並びにする。"""
    title = clean_label(entry.get("title")) or KIND_LABELS.get(str(entry.get("kind")), "文書")
    heading = clean_label(entry.get("heading"))
    page_title = clean_label(entry.get("page_title"))
    year_label = clean_label(entry.get("year_label"))
    kind = str(entry.get("kind") or "")
    year = entry.get("fiscal_year")
    names = [place["pref_name"], place["municipality_name"], year_label, KIND_LABELS.get(kind, ""), heading, page_title]
    base: dict[str, Any] = {
        "doc_key": f"zaisei:{place['slug']}:{doc_id}",
        "doc_rev": f"{doc_id}:{rev}",
        **place,
        "kind": kind,
        "year_label": year_label,
        "title": title,
        "label": " ".join(dict.fromkeys(name for name in names if name)),
        "heading": heading,
        "page_title": page_title,
        "source_url": str(entry.get("source_url") or ""),
        "page_url": str(entry.get("page_url") or ""),
        "file_type": str(entry.get("file_type") or ""),
        "pages": int(entry.get("pages") or 0),
        "text_source": str(entry.get("text_source") or ""),
        "fetched_on": str(entry.get("fetched_at") or "")[:10],
    }
    if isinstance(year, int) and 1900 < year < 2100:
        base["fiscal_year"] = year
    if entry.get("missing_since"):
        base["missing_since"] = str(entry["missing_since"])[:10]
    parts: list[tuple[int, str]] = []
    unit = "page"
    status = "receipts" if is_receipts(entry) else str(entry.get("text_status") or "unreadable")
    path = text_path(work_dir, entry)
    if path is not None:
        try:
            unit, parts = body_parts(entry, gzip.decompress(path.read_bytes()).decode("utf-8", errors="replace"))
        except (OSError, EOFError):
            parts = []
        if not parts:
            status = "unreadable"
    if not parts:
        return [(f"{base['doc_key']}:0", {**base, "text_status": status, "unit": "none", "page": 0, "parts": 1,
                                          "body": "", "body_length": 0})]
    return [(f"{base['doc_key']}:{number}", {**base, "text_status": status, "unit": unit, "page": number,
                                             "parts": len(parts), "body": body, "body_length": len(body)})
            for number, body in parts]


def document_lines(job: tuple[str, str, dict, dict, str, str]) -> list[tuple[bytes, int]]:
    """（別のプロセスで）文書 1 つを読み、分かち書きして _bulk の行にする。"""
    index, work_dir, entry, place, doc_id, rev = job
    built = build_documents(Path(work_dir), doc_id, entry, place, rev)
    title_terms = terms_text(f"{built[0][1]['title']}\n{built[0][1]['label']}")
    lines = []
    for key, doc in built:
        doc = {**doc, "title_terms": title_terms, "body_terms": terms_text(doc["body"])}
        action = json.dumps({"index": {"_index": index, "_id": key}}, ensure_ascii=False, separators=(",", ":"))
        line = action + "\n" + json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
        lines.append((line.encode("utf-8"), doc["body_length"]))
    return lines


def indexed_revisions(client: OpenSearchClient, index: str, slug: str) -> dict[str, dict[str, bool]]:
    """索引に入っている版。{文書ID: {版: 全部入っているか}}。"""
    found: dict[str, dict[str, bool]] = {}
    after: dict | None = None
    while True:
        composite: dict[str, Any] = {"size": 2000, "sources": [{"rev": {"terms": {"field": "doc_rev"}}}]}
        if after:
            composite["after"] = after
        answer = client.request("POST", f"/{index}/_search", body={
            "size": 0, "query": {"term": {"slug": slug}},
            "aggs": {"revs": {"composite": composite, "aggs": {"parts": {"max": {"field": "parts"}}}}},
        })
        revs = ((answer.get("aggregations") or {}).get("revs") or {})
        for bucket in revs.get("buckets") or []:
            doc_id, rev = str(bucket["key"]["rev"]).rsplit(":", 1)
            found.setdefault(doc_id, {})[rev] = int(bucket["doc_count"]) == int(bucket["parts"]["value"] or 0)
        after = revs.get("after_key")
        if not after:
            return found


def windows(items: list, size: int) -> Iterator[list]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


def send(client: OpenSearchClient, lines: Iterable[tuple[bytes, int]]) -> int:
    batch: list[bytes] = []
    chars = sent = 0
    for line, length in lines:
        batch.append(line)
        chars += length
        if len(batch) >= BULK_DOCS or chars >= BULK_CHARS:
            sent += client.bulk_lines(batch, len(batch))
            batch, chars = [], 0
    if batch:
        sent += client.bulk_lines(batch, len(batch))
    return sent


def sync_municipality(client: OpenSearchClient, index: str, work_dir: Path, master: dict,
                      run: Callable[[Callable, list], Iterable]) -> Counter:
    """1 自治体の文書を索引に合わせる。違う版の文書だけ入れ直し、台帳に無い文書を消す。"""
    counts: Counter = Counter()
    # 壊れた manifest を脇へどける load_manifest は使わない（索引づくりが取得の台帳を動かさないように）。
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
    documents = {doc_id: entry for doc_id, entry in (manifest.get("documents") or {}).items() if isinstance(entry, dict)}
    slug = work_dir.name
    place = place_of(slug, manifest, master)
    existing = indexed_revisions(client, index, slug)
    jobs = []
    replaced: list[str] = []
    for doc_id, entry in documents.items():
        rev = document_revision(work_dir, entry)
        if existing.get(doc_id) == {rev: True}:
            counts["same"] += 1
            continue
        jobs.append((index, str(work_dir), entry, place, doc_id, rev))
        if doc_id in existing:
            replaced.append(f"{doc_id}:{rev}")
    for window in windows(jobs, 64):
        counts["pages"] += send(client, (line for lines in run(document_lines, window) for line in lines))
        counts["documents"] += len(window)
    gone = [f"zaisei:{slug}:{doc_id}" for doc_id in existing if doc_id not in documents]
    if replaced or gone:
        # 入れ直した文書の前の版（頁が減って残ったもの）と、台帳から消えた文書を消す。
        client.request("POST", f"/{index}/_refresh")
        for window in windows(replaced, 500):
            keys = [f"zaisei:{slug}:{item.rsplit(':', 1)[0]}" for item in window]
            client.request("POST", f"/{index}/_delete_by_query?conflicts=proceed", body={"query": {"bool": {
                "filter": [{"terms": {"doc_key": keys}}], "must_not": [{"terms": {"doc_rev": window}}]}}})
        for window in windows(gone, 500):
            client.request("POST", f"/{index}/_delete_by_query?conflicts=proceed", body={"query": {"terms": {"doc_key": window}}})
            counts["removed"] += len(window)
    return counts


def aliased_indices(client: OpenSearchClient, alias: str = ALIAS) -> list[str]:
    try:
        found = client.request("GET", f"/_alias/{alias}")
    except OpenSearchRequestError as exc:
        if exc.status == 404:
            return []
        raise
    return sorted(found) if isinstance(found, dict) else []


def index_exists(client: OpenSearchClient, index: str) -> bool:
    try:
        client.request("GET", f"/{index}")
    except OpenSearchRequestError as exc:
        if exc.status == 404:
            return False
        raise
    return True


def document_count(client: OpenSearchClient, index: str) -> int:
    return int(client.request("GET", f"/{index}/_count").get("count") or 0)


def municipality_dirs(work_root: Path, codes: list[str] | None = None) -> list[Path]:
    return [path.parent for path in sorted(work_root.glob("[0-9]*/manifest.json"))
            if not codes or path.parent.name.split("-")[0] in codes]


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def sync_all(client: OpenSearchClient, index: str, dirs: list[Path], *, workers: int, report_every: int = 50) -> Counter:
    master = load_master()
    total: Counter = Counter()
    started = time.monotonic()
    pool = ProcessPoolExecutor(max_workers=workers) if workers > 1 else None

    def run(function: Callable, jobs: list) -> Iterable:
        return pool.map(function, jobs) if pool is not None else map(function, jobs)

    try:
        for done, work_dir in enumerate(dirs, start=1):
            total.update(sync_municipality(client, index, work_dir, master, run))
            if done % report_every == 0 or done == len(dirs):
                log(f"[ZAISEI] {done}/{len(dirs)} {work_dir.name} {json.dumps(dict(total))} {round(time.monotonic() - started)}秒")
    finally:
        if pool is not None:
            pool.shutdown(cancel_futures=True)
    return total


def rebuild(client: OpenSearchClient, work_root: Path, *, alias: str = ALIAS, build_id: str = "", workers: int = 1,
            allow_shrink: bool = False) -> dict[str, Any]:
    """新しい世代を作り、全部入ったあとに別名を切り替える。同じ build_id の作りかけがあれば続きから。"""
    dirs = municipality_dirs(work_root)
    if not dirs:
        raise RuntimeError(f"{work_root} に文書がありません（置き場を確かめてください）")
    previous = aliased_indices(client, alias)
    index = INDEX_PREFIX + (build_id or datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"))
    if index in previous:
        raise RuntimeError(f"{index} は公開中です。変わった分だけなら --update です")
    if index_exists(client, index):
        log(f"[ZAISEI] {index} の続きから")
        client.request("POST", f"/{index}/_refresh")
    else:
        settings = load_index_settings(shards=1, replicas=0, refresh_interval="-1")
        client.request("PUT", f"/{index}", body={"settings": settings, "mappings": MAPPING})
    # 作りかけは消さない。1 度の作り直しに数時間かかるので、止まっても続きから入れられるようにする。
    total = sync_all(client, index, dirs, workers=workers)
    client.request("POST", f"/{index}/_refresh")
    client.request("PUT", f"/{index}/_settings", body={"index": {"refresh_interval": REFRESH_INTERVAL}})
    count = document_count(client, index)
    if previous and not allow_shrink and count * 2 < document_count(client, alias):
        raise RuntimeError(f"{index} の頁の数（{count}）が前の半分に満たないので、切り替えない（確かめたうえで --allow-shrink）")
    actions: list[dict[str, Any]] = [{"add": {"index": index, "alias": alias}}]
    actions += [{"remove": {"index": name, "alias": alias}} for name in previous]
    client.request("POST", "/_aliases", body={"actions": actions})
    return {"index": index, "count": count, "previous": previous, **total}


def update(client: OpenSearchClient, work_root: Path, *, alias: str = ALIAS, codes: list[str] | None = None,
           workers: int = 1) -> dict[str, Any]:
    """公開中の索引に、変わった文書だけを入れ直す。"""
    found = aliased_indices(client, alias)
    if len(found) != 1:
        raise RuntimeError(f"{alias} の指す索引が 1 つに決まりません: {found}（先に --rebuild）")
    total = sync_all(client, found[0], municipality_dirs(work_root, codes), workers=workers)
    return {"index": found[0], **total}


def client_from_env(url: str) -> OpenSearchClient:
    return OpenSearchClient(
        url,
        user=os.environ.get("OPENSEARCH_USER", ""),
        password=os.environ.get("OPENSEARCH_PASSWORD", ""),
        insecure_dev=os.environ.get("OPENSEARCH_INSECURE_DEV", "").lower() in {"1", "true", "yes", "on"},
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="予算書・決算書・監査請求・答申・政務活動費の全文検索の索引（OpenSearch）")
    parser.add_argument("--work-root", type=Path, default=DEFAULT_WORK_ROOT)
    parser.add_argument("--opensearch-url", default=os.environ.get("OPENSEARCH_URL", "http://localhost:9200"))
    parser.add_argument("--alias", default=os.environ.get("MIYABE_ZAISEI_ALIAS", "") or ALIAS)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--rebuild", action="store_true", help="新しい世代を作って別名を切り替える")
    mode.add_argument("--update", action="store_true", help="公開中の索引に、変わった文書だけを入れ直す")
    parser.add_argument("--code", action="append", default=[], help="--update を団体コードで絞る（複数可）")
    parser.add_argument("--workers", type=int, default=1, help="読み込みと分かち書きの並列の数")
    parser.add_argument("--build-id", default="", help="世代名の後ろ。既定は UTC の日時。作りかけの続きを入れるときに使う")
    parser.add_argument("--allow-shrink", action="store_true", help="頁の数が前の半分に満たなくても切り替える")
    args = parser.parse_args(argv)
    client = client_from_env(args.opensearch_url)
    with file_lock(args.work_root, "zaisei-index", wait=False) as held:
        if not held:
            print("[ERROR] 別の索引づくりが動いています", file=sys.stderr)
            return 2
        if args.rebuild:
            result = rebuild(client, args.work_root, alias=args.alias, build_id=args.build_id,
                             workers=max(1, args.workers), allow_shrink=args.allow_shrink)
        else:
            result = update(client, args.work_root, alias=args.alias, codes=args.code, workers=max(1, args.workers))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
