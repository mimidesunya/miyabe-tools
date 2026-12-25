from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import same_speech


SPEECH = "◯議長（山田太郎君）　これより本日の会議を開きます。" + "質問いたします。" * 80


def saved(heading: str, hits: int, speech: str = SPEECH) -> str:
    return f"01月15日－本文\n{heading}\n開催日: 2013年1月15日\n\n全 311 発言 /\nヒット {hits} 発言\n{speech}"


class SameSpeechFilterTest(unittest.TestCase):
    def _run(self, files: list[tuple[str, str | None, str]]) -> list[str]:
        root = Path("downloads")
        texts = {root / rel: (held_on, text) for rel, held_on, text in files}
        self.reads: list[str] = []

        def read(path: Path):
            self.reads.append(path.relative_to(root).as_posix())
            return texts[path]

        same = same_speech.SameSpeechFilter([(root / rel, rel) for rel, _day, _text in files], read)
        kept = []
        self.merged: dict[str, str] = {}
        for rel, held_on, text in files:
            twin = same.repeat_of(root / rel, rel, held_on, text)
            if twin:
                self.merged[rel] = twin
                continue
            same.keep(rel, held_on, text)
            kept.append(rel)
        return kept

    def test_copy_under_a_search_word_gives_way_to_the_year_folder(self) -> None:
        # 桑名市。写しの方が先に読まれても、年の置き場の方を残す。
        kept = self._run([
            ("子育て/子育て/01月15日－本文.txt.gz", "2013-01-15", saved("子育て", 13)),
            ("年金/年金/01月15日－本文.txt.gz", "2013-01-15", saved("年金", 2)),
            ("平成25年/定例会/01月15日－本文.txt.gz", "2013-01-15", saved("定例会", 0)),
        ])
        self.assertEqual(kept, ["平成25年/定例会/01月15日－本文.txt.gz"])
        self.assertEqual(self.merged, {
            "子育て/子育て/01月15日－本文.txt.gz": "平成25年/定例会/01月15日－本文.txt.gz",
            "年金/年金/01月15日－本文.txt.gz": "平成25年/定例会/01月15日－本文.txt.gz",
        })

    def test_one_copy_stays_when_the_year_folder_has_none(self) -> None:
        # 島原市。年度別の一覧に無い会議は、写しの 1 つが唯一の会議録。
        kept = self._run([
            ("湧水/湧水/03月06日－本文.txt.gz", "2020-03-06", saved("湧水", 13)),
            ("薬草/薬草/03月06日－本文.txt.gz", "2020-03-06", saved("薬草", 2)),
            ("令和4年/定例会/03月06日－本文.txt.gz", "2022-03-06", saved("定例会", 0)),
        ])
        self.assertEqual(kept, ["湧水/湧水/03月06日－本文.txt.gz", "令和4年/定例会/03月06日－本文.txt.gz"])

    def test_two_folders_of_the_same_year(self) -> None:
        kept = self._run([
            ("平成27年/定例会/12月03日－本文.txt.gz", "2015-12-03", saved("定例会", 0)),
            ("平成27年/第４回定例会/12月03日－本文.txt.gz", "2015-12-03", saved("第４回定例会", 0)),
        ])
        self.assertEqual(kept, ["平成27年/定例会/12月03日－本文.txt.gz"])
        self.assertEqual(self.reads, [])  # 写しの置き場が無ければ、読み直さない

    def test_different_speech_or_day_is_another_meeting(self) -> None:
        other = SPEECH.replace("質問", "答弁")
        kept = self._run([
            ("平成27年/総務委員会/12月03日－本文.txt.gz", "2015-12-03", saved("総務委員会", 0)),
            ("平成27年/文教委員会/12月03日－本文.txt.gz", "2015-12-03", saved("文教委員会", 0, other)),
            ("平成28年/総務委員会/12月03日－本文.txt.gz", "2016-12-03", saved("総務委員会", 0)),
            ("年金/年金/12月03日－本文.txt.gz", "2015-12-03", saved("年金", 1, other + "以上です。")),
        ])
        self.assertEqual(len(kept), 4)

    def test_short_or_undated_documents_are_never_compared(self) -> None:
        kept = self._run([
            ("平成27年/定例会/a.txt.gz", "2015-12-03", "◯議長　散会します。"),
            ("平成27年/臨時会/a.txt.gz", "2015-12-03", "◯議長　散会します。"),
            ("平成27年/定例会/b.txt.gz", None, saved("定例会", 0)),
            ("平成27年/臨時会/b.txt.gz", None, saved("臨時会", 0)),
        ])
        self.assertEqual(len(kept), 4)

    def test_year_folders(self) -> None:
        for name in ("平成27年/x", "2024年 ３月定例会/x", "令和元年度/x", "昭和６３年/x", "２０２４年/x"):
            self.assertTrue(same_speech.is_year_dir(name), name)
        for name in ("子育て/x", "決算特別委員会/x", "10月臨時会/x", "不明/x"):
            self.assertFalse(same_speech.is_year_dir(name), name)


if __name__ == "__main__":
    unittest.main()
