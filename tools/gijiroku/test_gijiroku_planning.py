import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.gijiroku import gijiroku_planning


class InferSortDateTest(unittest.TestCase):
    def test_prefers_later_complete_era_date_over_year_label(self) -> None:
        item = {
            "year_label": "令和 ７年",
            "title": "令和 ７年１２月定例会 11月28日-01号",
        }

        self.assertEqual(gijiroku_planning.infer_sort_date(item), "2025-11-28")


class RetitlePlanTest(unittest.TestCase):
    def test_weak_title_changes_the_output_stem(self) -> None:
        import tempfile
        from pathlib import Path

        downloads = Path(tempfile.mkdtemp()) / "downloads"
        downloads.mkdir()
        item = {
            "title": "開議",
            "year_label": "令和7年",
            "url": "https://example.test/a.pdf",
        }
        plan = gijiroku_planning.build_base_plans([item], downloads, use_group_dir=False)[0]
        gijiroku_planning.attach_text_output(plan, key="text_base")
        self.assertTrue(str(plan["stem"]).startswith("開議"))
        gijiroku_planning.retitle_plan(plan, "決算特別委員会記録（第２号）", output_key="text_base")
        self.assertIn("決算特別委員会記録", plan["stem"])
        self.assertEqual(plan["item"]["title"], "決算特別委員会記録（第２号）")


class SameTitleTest(unittest.TestCase):
    """リンク文字列が「会議録」や日付だけで、本文から読んだ会議名も同じになる取得元（大川市・日置市）。"""

    def persist(self, downloads, items: list[dict], body_of) -> dict[str, str]:
        """本文から読んだ題名がどれも同じになるときの、保存ファイル名 → 本文。"""
        adoption = mock.Mock(accepted=True, title="大川市議会会議録", held_on=None)

        def compose(item, text, held_on=None):
            return f"{item['title']}\n出典: {item['url']}\n\n{text}"

        for item in items:
            plan = gijiroku_planning.build_base_plans([item], downloads, use_group_dir=False)[0]
            gijiroku_planning.attach_text_output(plan, key="text_base")
            with mock.patch("minutes_kind.adopt_minutes_document", return_value=adoption):
                gijiroku_planning.persist_adopted_minutes(
                    plan, body_of(item), compose=compose, existing_output=plan["existing_output"]
                )
        return {
            path.name: gijiroku_planning.gijiroku_storage.read_text_auto(path).split("\n\n", 1)[1]
            for path in sorted(downloads.rglob("*.txt*"))
        }

    def items(self) -> list[dict]:
        return [
            {"title": day, "year_label": "令和8年", "url": f"https://example.test/{day}.pdf"} for day in ("8月31日", "9月3日")
        ]

    def test_another_meeting_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            saved = self.persist(Path(folder), self.items(), lambda item: f"{item['title']}の会議")
        self.assertEqual(sorted(saved.values()), ["8月31日の会議", "9月3日の会議"])

    def test_the_same_document_keeps_its_name_on_the_next_round(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            first = self.persist(Path(folder), self.items(), lambda item: f"{item['title']}の会議")
            second = self.persist(Path(folder), self.items(), lambda item: f"{item['title']}の会議")
        self.assertEqual(first, second)

    def test_the_same_body_at_two_addresses_is_one_document(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            saved = self.persist(Path(folder), self.items(), lambda _item: "同じ会議")
        self.assertEqual(list(saved.values()), ["同じ会議"])


if __name__ == "__main__":
    unittest.main()
