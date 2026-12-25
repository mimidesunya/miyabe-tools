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


def test_update_skips_a_broken_municipality(tmp_path, monkeypatch):
    sample(tmp_path)
    client = FakeClient()
    zs.rebuild(client, tmp_path, build_id="t1")
    broken = tmp_path / "01100-sapporo-shi"
    broken.mkdir()
    write_bytes(broken / "manifest.json", b'{"documents": {')
    # 毎晩の更新は、台帳の傷んだ自治体を飛ばしてほかを入れる。作り直しは、欠けたまま切り替えないように止まる。
    result = zs.update(client, tmp_path)
    assert (result["failed"], result["same"]) == (1, 5)
    with pytest.raises(ValueError):
        zs.rebuild(client, tmp_path, build_id="t2")
    assert client.targets(zs.ALIAS) == ["miyabe-zaisei-vt1"]
    # 続けて失敗するときは、置き場か相手の故障なので止める。置き場が空のときも、黙って終わらない。
    monkeypatch.setattr(zs, "MAX_FAILED_IN_A_ROW", 1)
    with pytest.raises(ValueError):
        zs.update(client, tmp_path)
    with pytest.raises(RuntimeError, match="文書がありません"):
        zs.update(client, tmp_path / "none")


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


def test_radicals_are_indexed_as_ordinary_kanji(tmp_path):
    # 画面では「市民」「戸籍」に見えるのに、部首の字や旧字のままで検索に当たらなかった。
    folder = tmp_path / "text"
    folder.mkdir()
    body = "題名: 予算書\n年度: 令和7年度\n種別: yosan\n出典: https://example.jp/a.pdf\n掲載ページ: https://example.jp/\n\n"
    body += "市" + chr(0x2EA0) + "の" + chr(0x6236) + "籍と" + chr(0x2F47) + "本"
    (folder / "a.txt.gz").write_bytes(gzip.compress(body.encode("utf-8")))
    entry = {"kind": "yosan", "title": "予算書", "text_status": "ok", "text_file": "text/a.txt.gz", "file_type": "pdf", "pages": 1}
    place = zs.place_of("14130-kawasaki-shi", {}, {})
    documents = zs.build_documents(tmp_path, "a", entry, place, "r")
    assert [document["body"] for _key, document in documents] == ["市民の戸籍と日本"]


def test_year_is_not_taken_from_a_range_of_years():
    since = "財務定期監査・行政監査結果報告（2021年度以降実施分）"
    entry = {"title": "監査結果報告：2024年3月21日", "heading": "福祉局", "page_title": since,
             "fiscal_year": 2021, "year_label": "2021年度"}
    assert zs.year_of(entry) == (2023, "2023年度")
    assert zs.year_of({**entry, "title": "監査結果報告"}) == (None, "")
    until = {**entry, "title": "結果通知：却下、2010年8月20日", "page_title": "財務定期監査結果報告（2001~2010年度実施分）",
             "fiscal_year": 2010, "year_label": "2010年度"}
    assert zs.year_of(until) == (2010, "2010年度")
    assert zs.year_of({**until, "title": "2006年4月4日"}) == (2006, "2006年度")
    assert zs.year_of({**until, "title": "本文"}) == (None, "")
    assert zs.year_of({**entry, "title": "2021年度 監査結果報告"}) == (2021, "2021年度")
    # 見出しに年度があれば、題名の日付より見出しを採る。
    dated = {"title": "公表第1号（令和8年2月2日）", "heading": "令和7年度", "page_title": "", "fiscal_year": 2025, "year_label": "令和7年度"}
    assert zs.year_of(dated) == (2025, "令和7年度")
    # どこにも「年度」が無ければ、日付の入る年度にする。
    assert zs.year_of({**dated, "heading": "", "fiscal_year": 2026, "year_label": "令和8年度"}) == (2025, "令和7年度")
    assert zs.year_of({**dated, "title": "令和2年3月30日", "heading": ""}) == (2019, "令和元年度")
    assert zs.year_of({**dated, "title": "令和元年5月10日", "heading": ""}) == (2019, "令和元年度")


def test_prefecture_is_not_repeated_in_the_municipality_name():
    master = {"40421": {"pref_name": "福岡県", "name": "桂川町"}, "38000": {"pref_name": "愛媛県", "name": "愛媛県"}}
    name = lambda slug, value: zs.place_of(slug, {"name": value}, master)["municipality_name"]
    assert name("40421-keisen-cho", "福岡県 桂川町") == "桂川町"
    assert name("40421-keisen-cho", "桂川町") == "桂川町"
    assert name("38000-ehime-ken", "愛媛県") == "愛媛県"


def test_council_documents_are_not_council_expenses():
    page = {"kind": "seimu", "title": "", "heading": "", "page_title": "",
            "source_url": "https://example.jp/uploaded/1.pdf", "page_url": "https://example.jp/site/gikai/8210.html"}
    kind = lambda **over: zs.kind_of({**page, **over}, "")
    # 美濃加茂市・長崎県・釧路町・当別町
    assert kind(title="提出議案・議決結果", heading="令和4年 第1回定例会") == ""
    assert kind(title="令和9年2月定例会の会期日程（案）について", heading="新着情報") == ""
    assert kind(title="第3回", page_url="https://example.jp/gikai/gijiroku/2015.html") == ""
    assert kind(title="P1-7", heading="令和５年とうべつ議会だより") == ""
    # 鹿児島市の調査時報（政務調査課のフォルダ）・別府市の名簿
    jiho = "https://example.jp/gikai/seimuchousa/shigikai/koho/chosajiho/documents/01hyoshi.pdf"
    assert kind(title="表紙", heading="内容", source_url=jiho) == ""
    assert kind(title="会派別名簿", heading="市議会の日程") == ""
    assert kind(title="令和6年度", source_url="https://example.jp/gikai/koho/seimuchousahi/r6.pdf") == "seimu"
    assert kind(title="日本共産党", source_url="https://example.jp/gikai/seimuchousa/r6.pdf") == "seimu"
    # 政務活動費と名乗るもの、視察の報告、会派ごとの支出（安城市）、議員の名前だけのもの（浜田市）は残す。
    assert kind(title="第1回定例会の分", page_title="政務活動費の収支報告書") == "seimu"
    assert kind(title="領収書", heading="令和4年 第1回定例会") == "seimu"
    assert kind(title="議案の調査 視察報告書") == "seimu"
    assert kind(title="令和4年度", heading="会派別支出状況", page_url="https://example.jp/kousaihi/") == "seimu"
    assert kind(title="芦谷 英夫", heading="≪個人≫") == "seimu"


def test_a_new_kind_rule_reindexes_only_that_kind(monkeypatch):
    entries = [{"kind": kind, "title": "a"} for kind in ("seimu", "yosan")]
    before = [zs.revision(entry, None) for entry in entries]
    monkeypatch.setitem(zs.KIND_RULES, "seimu", 99)
    after = [zs.revision(entry, None) for entry in entries]
    assert before[0] != after[0] and before[1] == after[1]


def test_audits_are_told_apart():
    audit = {"kind": "jumin_kansa", "title": "監査結果報告", "heading": "", "page_title": "", "source_url": "https://example.jp/a.pdf"}
    assert zs.kind_of({**audit, "title": "結果通知：却下", "heading": "職員措置請求"}, "") == "jumin_kansa"
    assert zs.kind_of({**audit, "page_title": "定期監査結果"}, "") == "kansa"
    # 題で決まらなければ本文を見る。
    assert zs.kind_of(audit, "第1 請求の受付\n住民 監査 請求書") == "jumin_kansa"
    assert zs.kind_of(audit, "監査の概要") == "kansa"
    unrelated = {**audit, "title": "職員採用試験の案内"}
    assert zs.kind_of(unrelated, "受験の申し込み") == ""
    assert zs.kind_of({**unrelated, "kind": "yosan"}, "") == "yosan"


def test_new_window_notes_are_removed():
    assert zs.clean_label("令和7年度 予算案について別ウィンドウで開く") == "令和7年度 予算案について"
    assert zs.clean_label("予算書（PDF：1MB）（別ウインドウで開きます）") == "予算書（PDF：1MB）"


def test_sections_and_header():
    body = "\n".join(f"{number}行目" for number in range(2000))
    parts = zs.sections(body, 1000)
    assert "\n".join(parts) == body and max(map(len, parts)) <= 1000
    assert "".join(zs.sections("あ" * 2500, 1000)) == "あ" * 2500
    assert zs.split_body(text_document(entry("a1"), "本文: 1\n二行目")) == "本文: 1\n二行目\n"
    assert zs.split_body("頭の無い本文") == "頭の無い本文"
