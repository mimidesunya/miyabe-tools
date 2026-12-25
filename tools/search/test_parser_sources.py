from __future__ import annotations

import ast
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import parser_sources


class ParserSourcesTest(unittest.TestCase):
    def test_generation_was_decided_for_the_current_code(self) -> None:
        recorded = json.loads(parser_sources.RECORD_PATH.read_text(encoding="utf-8"))
        self.assertEqual(
            recorded,
            parser_sources.current(),
            "索引の中身を決めるコードが変わっています。積み直しが要るなら tools/search/parser_generation.py の"
            "番号を上げ、どちらの場合も python tools/search/parser_sources.py --accept を流してください。",
        )

    def test_every_local_module_the_parser_reads_is_watched(self) -> None:
        listed = set(parser_sources.PARSER_SOURCES)
        for relative in parser_sources.PARSER_SOURCES:
            tree = ast.parse((parser_sources.REPO_ROOT / relative).read_text(encoding="utf-8"))
            names = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
            names += [f"{node.module}.{alias.name}" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for alias in node.names]
            names += [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
            for name in {name.rsplit(".", 1)[-1] for name in names}:
                for folder in ("tools/search", "tools/gijiroku"):
                    path = f"{folder}/{name}.py"
                    if (parser_sources.REPO_ROOT / path).is_file():
                        self.assertIn(path, listed, f"{relative} が読む {path} を見張っていません")

    def test_comments_and_line_endings_do_not_count(self) -> None:
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "a.py").write_bytes(b"x = 1\n\n# note\ny = 2\n")
            before = parser_sources.fingerprint(("a.py",), root)
            (root / "a.py").write_bytes(b"x = 1\r\n    # other note\r\ny = 2\r\n")
            self.assertEqual(parser_sources.fingerprint(("a.py",), root), before)
            (root / "a.py").write_bytes(b"x = 1\ny = 3\n")
            self.assertNotEqual(parser_sources.fingerprint(("a.py",), root), before)


if __name__ == "__main__":
    unittest.main()
