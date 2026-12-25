#!/usr/bin/env python3
"""索引の中身を決めるコードが変わったのに、世代の番号を上げ忘れていないかを見る。

`PARSER_GENERATIONS` を上げないと、直す前に積んだ文書は積み直されず、直した所が
いつまでも検索に出ない。上げるかどうかは人が決めるので、忘れても何も起きなかった。
コードの指紋を世代の番号と一緒に控え、指紋だけが変わったら試験で止める。

直したあとは、どちらかをする。

    # 積み直しが要る直し: parser_generation.py の番号を上げてから
    python tools/search/parser_sources.py --accept
    # 結果が変わらない直し（書き方だけ・道具の引数など）: 番号はそのままで
    python tools/search/parser_sources.py --accept
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RECORD_PATH = Path(__file__).resolve().parent / "parser_sources.json"
# 1 件の文書の題名・会議名・開催日・種別・本文を決めるコード。索引の作り方や送り方は入れない。
PARSER_SOURCES = (
    "tools/gijiroku/document_stamp.py",
    "tools/gijiroku/minutes_kind.py",
    "tools/gijiroku/saved_text.py",
    "tools/gijiroku/second_sources.py",
    "tools/search/identity_cid_text.py",
    "tools/search/minutes_meeting_day.py",
    "tools/search/minutes_meeting_name.py",
    "tools/search/minutes_side_documents.py",
    "tools/search/same_speech.py",
    "tools/search/scraped_source_records.py",
    "tools/kanji_forms.py",
)


def fingerprint(paths: tuple[str, ...] = PARSER_SOURCES, root: Path = REPO_ROOT) -> str:
    """注釈だけの行と空行を除いた中身の指紋。改行の形にも左右されない。"""
    digest = hashlib.sha256()
    for relative in paths:
        digest.update(relative.encode("utf-8") + b"\0")
        for line in (root / relative).read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                digest.update(line.rstrip().encode("utf-8") + b"\n")
    return digest.hexdigest()


def current() -> dict[str, object]:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from parser_generation import PARSER_GENERATIONS

    return {"generation": PARSER_GENERATIONS, "fingerprint": fingerprint()}


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--accept", action="store_true", help="いまのコードと世代の番号を控える")
    args = parser.parse_args()
    now = current()
    if args.accept:
        RECORD_PATH.write_bytes((json.dumps(now, indent=2) + "\n").encode("utf-8"))
        print(f"控えました: 世代 {now['generation']}")
        return 0
    same = json.loads(RECORD_PATH.read_text(encoding="utf-8")) == now
    print("変わっていません" if same else "変わっています。世代の番号を上げるか決めて --accept を付けて流してください")
    return 0 if same else 1


if __name__ == "__main__":
    raise SystemExit(main())
