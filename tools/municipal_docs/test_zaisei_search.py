"""予算書・決算書・監査請求・答申・政務活動費の全文検索の索引のテスト。OpenSearch は手元の偽の相手に差し替える。"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import zaisei_search as zs  # noqa: E402
from document_crawl import text_document, write_bytes, write_json  # noqa: E402

SLUG = "14130-kawasaki-shi"


class FakeClient:
    """索引・別名・更新に使う呼び出しだけを真似る。"""

    def __init__(self) -> None:
        self.aliases: dict[str, set[str]] = {}
        self.docs: dict[str, dict[str, dict]] = {}
        self.fail_after = 0
        self.sent = 0

    def targets(self, name: str) -> list[str]:
        return [index for index, names in self.aliases.items() if name in names]

    def request(self, method: str, path: str, body=None, **_):
        parts = path.split("?")[0].strip("/").split("/")
        if parts[0] == "_alias":
            if not self.targets(parts[1]):
                raise zs.OpenSearchRequestError(method, path, 404, "missing")
            return {index: {} for index in self.targets(parts[1])}
        if parts[0] == "_aliases":
            for action in body["actions"]:
                for verb, spec in action.items():
                    names = self.aliases.setdefault(spec["index"], set())
                    names.add(spec["alias"]) if verb == "add" else names.discard(spec["alias"])
            return {}
        if len(parts) == 1:
            if method == "GET" and parts[0] not in self.docs:
                raise zs.OpenSearchRequestError(method, path, 404, "missing")
            if method == "PUT":
                self.docs[parts[0]] = {}
            return {}
        found = [self.docs[index] for index in self.targets(parts[0]) or [parts[0]]]
        if parts[1] == "_count":
            return {"count": sum(len(docs) for docs in found)}
        if parts[1] == "_search":
            slug = body["query"]["term"]["slug"]
            revs: dict[str, list[int]] = {}
            for doc in found[0].values():
                if doc["slug"] == slug:
                    revs.setdefault(doc["doc_rev"], []).append(doc["parts"])
            return {"aggregations": {"revs": {"buckets": [
                {"key": {"rev": rev}, "doc_count": len(values), "parts": {"value": max(values)}} for rev, values in revs.items()]}}}
        if parts[1] == "_delete_by_query":
            query = body["query"]
            keys = (query["terms"] if "terms" in query else query["bool"]["filter"][0]["terms"])["doc_key"]
            keep = query["bool"]["must_not"][0]["terms"]["doc_rev"] if "bool" in query else []
            for name in [n for n, doc in found[0].items() if doc["doc_key"] in keys and doc["doc_rev"] not in keep]:
                del found[0][name]
        return {}

    def bulk_lines(self, lines: list[bytes], count: int) -> int:
        self.sent += 1
        if self.fail_after and self.sent > self.fail_after:
            raise RuntimeError("bulk に失敗")
        for line in lines:
            action, document = (json.loads(part) for part in line.split(b"\n"))
            self.docs[action["index"]["_index"]][action["index"]["_id"]] = document
        return count


@pytest.fixture(autouse=True)
def plain_terms(monkeypatch):
    """試験では分かち書きの部品を使わない。"""
    monkeypatch.setattr(zs, "terms_text", lambda value: " ".join(value.split()))
    monkeypatch.setattr(zs, "load_master", lambda: {"14130": {"pref_name": "神奈川県", "name": "川崎市"}})


def entry(doc_id: str, **values) -> dict:
    return {"title": f"文書{doc_id}", "kind": "yosan", "file_type": "pdf", "pages": 3, "sha256": doc_id * 8, "text_status": "ok",
            "text_file": f"text/{doc_id}.txt.gz", "source_url": f"https://example.jp/{doc_id}.pdf",
            "page_url": "https://example.jp/yosan.html", "fiscal_year": 2025, "year_label": "令和7年度",
            "fetched_at": "2026-12-20 10:00:00", **values}


def save(root: Path, documents: dict[str, dict], bodies: dict[str, str]) -> Path:
    work = root / SLUG
    write_json(work / "manifest.json", {"slug": SLUG, "jis_code": "14130", "name": "川崎市", "documents": documents})
    for doc_id, body in bodies.items():
        write_bytes(work / "text" / f"{doc_id}.txt.gz", gzip.compress(text_document(documents[doc_id], body).encode()))
    return work


def sample(root: Path) -> dict[str, dict]:
    documents = {
        "a1": entry("a1", title="予算書&nbsp;（PDF：1MB）（別ウィンドウで開きます）", heading="一般会計"),
        "b2": entry("b2", pages=9),  # 頁の区切りが無い昔の本文
        "c3": entry("c3", text_status="needs_ocr", text_file=""),
        "d4": entry("d4", kind="seimu", title="領収書等（4月分）"),
        "e5": entry("e5", kind="kessan", file_type="xlsx", pages=1, missing_since="2026-12-01 00:00:00"),
    }
    save(root, documents, {"a1": "歳入　合計\f\f歳出", "b2": "区切りの無い\n本文", "d4": "山田太郎 様 5,000円", "e5": "決算の表"})
    return documents


def test_rebuild_indexes_pages_and_keeps_receipts_out(tmp_path):
    sample(tmp_path)
    client = FakeClient()
    result = zs.rebuild(client, tmp_path, build_id="t1")
    docs = client.docs["miyabe-zaisei-vt1"]
    key = f"zaisei:{SLUG}:"
    assert sorted(docs) == [f"{key}a1:1", f"{key}a1:3", f"{key}b2:1", f"{key}c3:0", f"{key}d4:0", f"{key}e5:1"]
    first = docs[f"{key}a1:1"]
    assert (first["title"], first["body"], first["page"], first["pages"], first["parts"], first["unit"]) == (
        "予算書 （PDF：1MB）", "歳入 合計", 1, 3, 2, "page")
    assert (first["pref_code"], first["pref_name"], first["municipality_name"], first["fiscal_year"]) == ("14", "神奈川県", "川崎市", 2025)
    assert first["label"] == "神奈川県 川崎市 令和7年度 予算書 一般会計"
    assert "川崎市" in first["title_terms"]
    assert docs[f"{key}b2:1"]["unit"] == "section"
    assert (docs[f"{key}c3:0"]["text_status"], docs[f"{key}c3:0"]["body"]) == ("needs_ocr", "")
    # 領収書の束は、本文があっても入れない。
    assert docs[f"{key}d4:0"]["text_status"] == "receipts"
    assert not any("山田太郎" in json.dumps(doc, ensure_ascii=False) for doc in docs.values())
    assert docs[f"{key}e5:1"]["missing_since"] == "2026-12-01"
    assert client.targets(zs.ALIAS) == ["miyabe-zaisei-vt1"]
    assert (result["count"], result["documents"], result["previous"]) == (6, 5, [])


def test_update_touches_only_what_changed(tmp_path):
    documents = sample(tmp_path)
    client = FakeClient()
    zs.rebuild(client, tmp_path, build_id="t1")
    docs = client.docs["miyabe-zaisei-vt1"]
    assert zs.update(client, tmp_path)["same"] == 5
    sent = client.sent

    # OCR で本文が付いた・頁が減った・台帳から消えた。
    documents["c3"].update(text_status="ok", text_file="text/c3.txt.gz", text_source="ocr:ndlocr-lite")
    documents["a1"].update(pages=1, sha256="changed")
    del documents["b2"]
    save(tmp_path, documents, {"c3": "一\f二\f三", "a1": "一枚だけ"})
    result = zs.update(client, tmp_path)
    assert (result["same"], result["documents"], result["removed"]) == (2, 2, 1)
    key = f"zaisei:{SLUG}:"
    assert sorted(docs) == [f"{key}a1:1", f"{key}c3:1", f"{key}c3:2", f"{key}c3:3", f"{key}d4:0", f"{key}e5:1"]
    assert docs[f"{key}a1:1"]["body"] == "一枚だけ"
    assert client.sent == sent + 1
    # 入り切っていない文書は、次に入れ直す。
    del docs[f"{key}c3:2"]
    assert zs.update(client, tmp_path)["documents"] == 1
    assert f"{key}c3:2" in docs


def test_rebuild_resumes_and_guards_the_alias(tmp_path):
    sample(tmp_path)
    client = FakeClient()
    client.docs["miyabe-zaisei-vold"] = {str(number): {"slug": "x"} for number in range(30)}
    client.aliases["miyabe-zaisei-vold"] = {zs.ALIAS}
    with pytest.raises(RuntimeError, match="半分"):
        zs.rebuild(client, tmp_path, build_id="t2")
    assert client.targets(zs.ALIAS) == ["miyabe-zaisei-vold"]
    # 同じ世代の続きからなので、入れ直しは無い。
    result = zs.rebuild(client, tmp_path, build_id="t2", allow_shrink=True)
    assert result["same"] == 5 and "documents" not in result
    assert client.targets(zs.ALIAS) == ["miyabe-zaisei-vt2"]
    with pytest.raises(RuntimeError, match="公開中"):
        zs.rebuild(client, tmp_path, build_id="t2")
    with pytest.raises(RuntimeError, match="文書がありません"):
        zs.rebuild(client, tmp_path / "none", build_id="t3")


def test_spaced_out_headings_are_joined():
    assert zs.tidy("令　和 ７ 年 度\n 歳 入 歳 出 予 算 書\n款 1 市税 1 2 3\n目 本年度 前年度") == (
        "令和７年度\n歳入歳出予算書\n款 1 市税 1 2 3\n目 本年度 前年度")


def test_sections_and_header():
    body = "\n".join(f"{number}行目" for number in range(2000))
    parts = zs.sections(body, 1000)
    assert "\n".join(parts) == body and max(map(len, parts)) <= 1000
    assert "".join(zs.sections("あ" * 2500, 1000)) == "あ" * 2500
    assert zs.split_body(text_document(entry("a1"), "本文: 1\n二行目")) == "本文: 1\n二行目\n"
    assert zs.split_body("頭の無い本文") == "頭の無い本文"
