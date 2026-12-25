#!/usr/bin/env python3
"""会議録の索引に出る最終形を、直す前と後のコードで書き出して比べる。

`parser_diff.py` は日付や題名を読む関数どうしを比べる。会議名の補い方・重複のまとめ方・
原典 URL の選び方のように、索引を作る処理の中で決まるものは見えない。こちらは
`iter_minutes_documents` が出すものを、そのまま 1 文書 1 行で書き出して比べる。
保存ファイルを読むだけで、索引にも作業領域にも書かない。

    # 直す前のコードの木で
    python3 tools/search/record_diff.py dump --slugs 28100-kobe-shi --out /tmp/old.jsonl
    # 直したあとのコードの木で
    python3 tools/search/record_diff.py dump --slugs 28100-kobe-shi --out /tmp/new.jsonl
    python3 tools/search/record_diff.py compare /tmp/old.jsonl /tmp/new.jsonl

直す前の木にこの道具が無いときは、`--tree` でコードの木を指す。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

FIELDS = ("held_on", "title", "meeting_name", "year_label", "source_url", "body")


def row_of(document: dict[str, Any]) -> dict[str, Any]:
    row = {name: str(document.get(name) or "") for name in FIELDS if name != "body"}
    # 本文は長いので、同じかどうかだけが分かればよい。
    row["body"] = hashlib.sha1(str(document.get("body") or "").encode("utf-8")).hexdigest()[:12]
    return {"slug": document["slug"], "source_file": document["source_file"], **row}


def dump(tree: Path, slugs: list[str], out: Path) -> int:
    for relative in ("tools", "tools/gijiroku", "tools/search", ""):
        sys.path.insert(0, str(tree / relative))
    import build_opensearch_index as builder  # type: ignore

    # 種別ごとの内訳は作業領域に書かれる。比べるだけなので書かない。
    builder.write_document_kind_counts = lambda *args, **kwargs: None
    # 検索用の語の切り出しは比べない。時間のほとんどがこれなので省く。
    for module in (builder, sys.modules[builder.build_minutes_record.__module__]):
        module.terms_text = lambda _value: ""
    count = 0
    with out.open("w", encoding="utf-8") as stream:
        for _document_id, document in builder.iter_minutes_documents(slugs=set(slugs)):
            stream.write(json.dumps(row_of(document), ensure_ascii=False) + "\n")
            count += 1
    return count


def load(path: Path) -> dict[tuple[str, str], dict[str, str]]:
    with path.open(encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    return {(row["slug"], row["source_file"]): row for row in rows}


def compare(old: dict, new: dict, examples: int = 5) -> dict[str, Any]:
    """項目ごとに、入った・消えた・変わったの数と例。`gone` と `added` は文書の増減。"""
    changes: dict[str, Counter] = defaultdict(Counter)
    shown: dict[str, list] = defaultdict(list)
    by_slug: dict[str, Counter] = defaultdict(Counter)
    for key in old.keys() & new.keys():
        for name in FIELDS:
            before, after = old[key][name], new[key][name]
            if before == after:
                continue
            kind = "filled" if not before else "lost" if not after else "changed"
            changes[name][kind] += 1
            by_slug[key[0]][f"{name}:{kind}"] += 1
            if len(shown[f"{name}:{kind}"]) < examples:
                shown[f"{name}:{kind}"].append([*key, before[:120], after[:120]])
    gone, added = sorted(old.keys() - new.keys()), sorted(new.keys() - old.keys())
    for slug, _file in gone:
        by_slug[slug]["gone"] += 1
    for slug, _file in added:
        by_slug[slug]["added"] += 1
    return {
        "old": len(old),
        "new": len(new),
        "gone": len(gone),
        "added": len(added),
        "changes": {name: dict(counts) for name, counts in changes.items()},
        "by_slug": {slug: dict(counts) for slug, counts in sorted(by_slug.items())},
        "examples": {**shown, "gone": gone[:examples], "added": added[:examples]},
    }


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    dumper = commands.add_parser("dump", help="いまのコードで索引に出るものを書き出す")
    dumper.add_argument("--slugs", required=True, help="カンマ区切り")
    dumper.add_argument("--out", type=Path, required=True)
    dumper.add_argument("--tree", type=Path, help="コードの木（省くとこの道具のある木）")
    comparer = commands.add_parser("compare", help="書き出した 2 つを比べる")
    comparer.add_argument("old", type=Path)
    comparer.add_argument("new", type=Path)
    comparer.add_argument("--examples", type=int, default=5)
    args = parser.parse_args(argv)
    if args.command == "dump":
        print(dump(args.tree or Path(__file__).resolve().parents[2], [slug for slug in args.slugs.split(",") if slug], args.out))
    else:
        print(json.dumps(compare(load(args.old), load(args.new), args.examples), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
