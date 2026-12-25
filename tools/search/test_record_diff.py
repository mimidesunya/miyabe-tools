from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import record_diff


def document(name: str, **fields: str) -> dict[str, str]:
    return {"slug": "99999-test-shi", "source_file": name, "title": "本文", "body": "発言", **fields}


class RecordDiffTest(unittest.TestCase):
    def table(self, *documents: dict[str, str]) -> dict:
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "rows.jsonl"
            path.write_text("".join(json.dumps(record_diff.row_of(item)) + "\n" for item in documents), encoding="utf-8")
            return record_diff.load(path)

    def test_counts_filled_lost_and_changed_per_field(self) -> None:
        old = self.table(
            document("a", meeting_name="令和4年"), document("b", held_on="2020-01-01"), document("c"), document("d")
        )
        new = self.table(
            document("a", meeting_name="６月定例会"), document("b"), document("c", held_on="2021-02-02"), document("e")
        )
        result = record_diff.compare(old, new)
        self.assertEqual(result["changes"], {"meeting_name": {"changed": 1}, "held_on": {"lost": 1, "filled": 1}})
        self.assertEqual((result["gone"], result["added"]), (1, 1))
        self.assertEqual(result["by_slug"]["99999-test-shi"]["gone"], 1)

    def test_a_changed_body_is_seen_without_storing_it(self) -> None:
        old, new = self.table(document("a", body="前")), self.table(document("a", body="後"))
        self.assertEqual(record_diff.compare(old, new)["changes"], {"body": {"changed": 1}})
        self.assertEqual(len(old["99999-test-shi", "a"]["body"]), 12)


if __name__ == "__main__":
    unittest.main()
