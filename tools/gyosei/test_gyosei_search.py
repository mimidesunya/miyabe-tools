"""行政文書の全文検索の索引（OpenSearch）。OpenSearch は手元の偽の相手に差し替える。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.gyosei import gyosei_search  # noqa: E402


def plain_terms(pair: tuple[str, str]) -> tuple[str, str]:
    """試験では分かち書きの部品を使わず、字を空白で区切るだけにする。"""
    return tuple(" ".join(text.split()) for text in pair)  # type: ignore[return-value]


class FakeClient:
    def __init__(self, aliases: dict[str, list[str]] | None = None, fail_bulk: int = 0) -> None:
        self.aliases = aliases if aliases is not None else {}
        self.indices: dict[str, dict] = {}
        self.docs: dict[str, dict[str, dict]] = {}
        self.fail_bulk = fail_bulk
        self.bulks = 0

    def alias_targets(self, name: str) -> list[str]:
        return [index for index, names in self.aliases.items() if name in names]

    def resolve(self, name: str) -> list[str]:
        return self.alias_targets(name) or [name]

    def request(self, method: str, path: str, body=None, **kwargs):
        if method == "GET" and path.startswith("/_alias/"):
            targets = self.alias_targets(path.split("/")[2])
            if not targets:
                raise gyosei_search.OpenSearchRequestError(method, path, 404, "missing")
            return {index: {} for index in targets}
        if path == "/_aliases":
            for action in body["actions"]:
                for verb, spec in action.items():
                    names = self.aliases.setdefault(spec["index"], [])
                    names.append(spec["alias"]) if verb == "add" else names.remove(spec["alias"])
            return {}
        if path.endswith("/_count"):
            return {"count": sum(len(self.docs.get(index, {})) for index in self.resolve(path.strip("/").split("/")[0]))}
        if method == "DELETE":
            self.docs.pop(path.strip("/"), None)
            self.indices.pop(path.strip("/"), None)
            return {}
        if method == "PUT" and "/" not in path.strip("/"):
            self.indices[path.strip("/")] = body
            self.docs.setdefault(path.strip("/"), {})
        return {}

    def bulk_lines(self, lines: list[bytes], count: int) -> int:
        self.bulks += 1
        if self.fail_bulk and self.bulks >= self.fail_bulk:
            raise RuntimeError("bulk に失敗")
        payload = [json.loads(part) for line in lines for part in line.split(b"\n")]
        for action, document in zip(payload[::2], payload[1::2]):
            self.docs.setdefault(action["index"]["_index"], {})[action["index"]["_id"]] = document
        return count


class GyoseiSearchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write_case(self, case_id: str, case: dict, texts: dict[str, dict]) -> None:
        folder = self.root / case_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "case.json").write_text(json.dumps({"id": case_id, **case}, ensure_ascii=False), encoding="utf-8")
        for name, data in texts.items():
            (folder / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def sample(self) -> None:
        self.write_case("14130-2026-10-15-ikegami", {
            "agency": "川崎市", "agency_code": "14130", "group": "神奈川県", "subgroup": "川崎市",
            "title": "池上環境改善連絡会", "route": "公開請求", "requested_on": "2026-10-15", "tags": ["gikai"],
            "documents": [
                {"file": "01.pdf", "text": "01.json", "kind": "開示文書", "detail": "第1回_次第", "date": "2016-03-01",
                 "text_source": "transcript", "pages": 3},
                {"file": "02.pdf", "text": "02.json", "kind": "資料", "detail": "", "pages": 1},
                {"file": "../x.pdf", "text": "../x.json", "kind": "資料"},
            ],
        }, {
            "01.json": {"format": "markdown", "pages": [
                "### --右\n令和8年\n\n# 池上 **連絡会**\n\n| 名称 | 池上<br>町内会 |\n| :--- | :--- |\n| 日時 | 3月1日 |",
                "",
                "<!-- 注 -->二頁目の文字",
            ]},
            "02.json": {"format": "plain", "pages": ["| 表ではない\n# 見出しでもない"]},
        })
        self.write_case("kuni-2024-08-00-bb014f", {
            "agency": "国税庁", "group": "国", "subgroup": "財務省", "title": "確認事項の保有状況",
            "route": "議会", "requested_on": "2024-08-00",
            "documents": [{"file": "01.pdf", "text": "01.json", "kind": "資料", "detail": "保有状況の回答", "pages": 1}],
        }, {"01.json": {"format": "plain", "pages": ["保有していない"]}})
        (self.root / "index.json").write_text(json.dumps({"cases": [
            {"id": "14130-2026-10-15-ikegami"}, {"id": "kuni-2024-08-00-bb014f"}, {"id": "../bad"},
        ]}), encoding="utf-8")

    def test_plain_text_drops_markdown_marks(self) -> None:
        text = gyosei_search.plain_text(
            "### --右\n令和8年\n# 池上 **連絡会**\n| 名称 | 池上<br>町内会 |\n| :--- | :--- |\n<!-- x -->本文", "markdown")
        self.assertEqual(text, "令和8年\n池上 連絡会\n名称 池上 町内会\n本文")
        self.assertEqual(gyosei_search.plain_text("| 表ではない\n# そのまま", "plain"), "| 表ではない\n# そのまま")

    def test_labels_areas_and_dates(self) -> None:
        self.assertEqual(gyosei_search.document_label({"kind": "決定通知", "detail": "部分公開_田島支所"}), "部分公開（田島支所）")
        self.assertEqual(gyosei_search.document_label({"kind": "請求書", "detail": ""}), "請求書")
        self.assertEqual(gyosei_search.area_key({"group": "国"}), "kuni")
        self.assertEqual(gyosei_search.area_key({"group": "神奈川県", "agency_code": "14130"}), "14")
        self.assertEqual(gyosei_search.area_key({"group": "その他", "agency_code": "14000"}), "sonota")
        self.assertEqual(gyosei_search.requested_date("2024-08-00"), "2024-08")
        self.assertEqual(gyosei_search.requested_date("2025-00-00"), "2025")
        self.assertIsNone(gyosei_search.requested_date("0000-00-00"))

    def test_rebuild_indexes_one_document_per_page_and_switches_alias(self) -> None:
        self.sample()
        client = FakeClient({"miyabe-gyosei-vold": ["miyabe-gyosei-current"]})
        client.docs["miyabe-gyosei-vold"] = {"x": {}}
        result = gyosei_search.rebuild(self.root, client, build_id="t1", terms=plain_terms, log=lambda _: None)
        docs = client.docs["miyabe-gyosei-vt1"]
        # 空の頁と形の違う名前の文書は入れない。
        self.assertEqual(sorted(docs), [
            "gyosei:14130-2026-10-15-ikegami:01:1",
            "gyosei:14130-2026-10-15-ikegami:01:3",
            "gyosei:14130-2026-10-15-ikegami:02:1",
            "gyosei:kuni-2024-08-00-bb014f:01:1",
        ])
        first = docs["gyosei:14130-2026-10-15-ikegami:01:1"]
        self.assertEqual(first["doc_key"], "gyosei:14130-2026-10-15-ikegami:01")
        self.assertEqual((first["page"], first["pages"], first["area"], first["year"]), (1, 3, "14", "2026"))
        self.assertEqual(first["doc_label"], "第1回（次第）")
        self.assertEqual(first["tags"], ["gikai"])
        self.assertNotIn("###", first["body"])
        self.assertIn("池上 町内会", first["body"])
        self.assertIn("第1回（次第）", first["title_terms"])
        self.assertEqual(docs["gyosei:14130-2026-10-15-ikegami:01:3"]["body"], "二頁目の文字")
        kuni = docs["gyosei:kuni-2024-08-00-bb014f:01:1"]
        self.assertEqual((kuni["area"], kuni["requested_on"], kuni["year"]), ("kuni", "2024-08", "2024"))
        self.assertEqual(client.aliases["miyabe-gyosei-vt1"], ["miyabe-gyosei-current"])
        self.assertEqual(client.aliases["miyabe-gyosei-vold"], [])
        self.assertEqual((result["cases"], result["pages"], result["count"]), (2, 4, 4))

    def test_does_not_switch_when_pages_shrink_by_half(self) -> None:
        self.sample()
        client = FakeClient({"miyabe-gyosei-vold": ["miyabe-gyosei-current"]})
        client.docs["miyabe-gyosei-vold"] = {str(n): {} for n in range(20)}
        with self.assertRaises(RuntimeError):
            gyosei_search.rebuild(self.root, client, build_id="t2", terms=plain_terms, log=lambda _: None)
        self.assertNotIn("miyabe-gyosei-vt2", client.indices)  # 作りかけは片付ける
        self.assertEqual(client.aliases["miyabe-gyosei-vold"], ["miyabe-gyosei-current"])

    def test_cleans_up_a_failed_build(self) -> None:
        self.sample()
        client = FakeClient(fail_bulk=1)
        with self.assertRaises(RuntimeError):
            gyosei_search.rebuild(self.root, client, build_id="t3", terms=plain_terms, log=lambda _: None)
        self.assertNotIn("miyabe-gyosei-vt3", client.indices)

    def test_refuses_an_empty_bundle(self) -> None:
        with self.assertRaises(RuntimeError):
            gyosei_search.rebuild(self.root, FakeClient(), build_id="t4", terms=plain_terms, log=lambda _: None)


if __name__ == "__main__":
    unittest.main()
