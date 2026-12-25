"""フォントの中の番号のまま保存された本文（identity_cid_text）。中間市・寒河江市などの PDF。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from identity_cid_text import decode_identity_cid  # noqa: E402

CID_SAMPLE = (
    "\u0e0f\u0a52\u0947\u0fe1\u0ce5\u0b48\u04b0\u0573\u0ba4\u0612\u08a2\u065e\u0571\u0c06\u0fab\u0571\u0571\u065e\u0fe5\n"
    "\u065e\u0bd5\u02a2\u0881\u0c3e\u0b20\u0fe0\u0705\u02a3\u0279\u0368\u0369\u034d\u0387\u0354\u0392\u0e8a\u0cd4\u0377\u0571\u065e\u039b\u0589\u0356\u0387\u0362\u027b\n"
    "\u095a\u0a6e\u065e\u04bb\u0378\u0947\u0792\u0eca\u0370\u034b\u0393\u0387\u0362\u027b\n"
)


class IdentityCidTest(unittest.TestCase):
    def test_numbers_are_turned_back_into_japanese(self) -> None:
        self.assertIn("平成十六年第一回中間市議会定例会会議録", decode_identity_cid(CID_SAMPLE))

    def test_readable_text_is_not_touched(self) -> None:
        for text in (
            "令和６年第２回定例会会議録\n○議長（山田太郎君）　おはようございます。\n",
            "Held-On: 2024-06-10\n出典: https://example.jp/a.pdf\nABC 123\n",
            "",
        ):
            self.assertEqual(decode_identity_cid(text), text)


if __name__ == "__main__":
    unittest.main()
