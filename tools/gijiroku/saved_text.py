"""保存した会議録の本文が、人にも検索にも読める形かを見分けて直す。

PDF から取り出した本文には、開けて件数もそろっているのに、言葉で探しても当たらないものがある。

- 字が化けている。身延町の「議員」236 か所が 1 か所も当たらず、まんのう町・上里町・
  大郷町なども同じだった。今の取得器は読めるのに、前に保存した分がそのまま残っていた。
- 縦書きの PDF で、1 文字ごとに改行されている。五條市・草津町・養老町。

どちらも件数の点検では見えない（2026-12-25）。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

_CHUNK_CHARS = 2_000


def split_header(text: str) -> tuple[str, str]:
    """保存したときに付けた見出し（題名・開催日・出典）と、本文。見出しが無ければ空。"""
    head, separator, body = str(text or "").partition("\n\n")
    return (head + separator, body) if separator and len(head) < 1500 else ("", str(text or ""))


def is_garbled(text: str) -> bool:
    """日本語として読めない頁か。見分け方は、予算書などの 8 万頁で確かめたもの（`municipal_docs/pdf_text.py`）と同じ。"""
    try:
        from tools.municipal_docs import pdf_text
    except ImportError:  # 取得器は tools/gijiroku を起点に動くので、上の階層を足す。
        sys.path.append(str(Path(__file__).resolve().parents[2]))
        from tools.municipal_docs import pdf_text

    return pdf_text.is_garbled(text)


def garbled_parts(text: str) -> int:
    """本文を 2,000 字ずつ見て、日本語として読めない所がいくつあるか。"""
    body = split_header(text)[1]
    return sum(is_garbled(body[start : start + _CHUNK_CHARS]) for start in range(0, len(body), _CHUNK_CHARS))


_MIN_LINES = 40
_SAMPLE_CHARS = 20_000


def is_one_char_per_line(text: str) -> bool:
    """本文の行の半分より多くが 1 文字か。"""
    lines = [line.strip() for line in split_header(text)[1][:_SAMPLE_CHARS].split("\n")]
    lines = [line for line in lines if line]
    return len(lines) >= _MIN_LINES and sum(len(line) == 1 for line in lines) * 2 > len(lines)


def join_one_char_lines(text: str) -> str:
    """1 文字ごとの改行を外す。空行は元の行（縦書きの 1 行）の切れ目なので、改行として残す。

    「１０」「(2)」のように横に並べて組んだ数字は 2〜3 文字の行になるので、一緒につなぐ。
    文の終わりの「。」では改行する。発言の行の頭の「○」が行頭に来ないと、発言者を読めない。
    """
    if not is_one_char_per_line(text):
        return str(text or "")
    header, body = split_header(text)
    blocks: list[str] = []
    for block in re.split(r"\n[ \t]*\n", body):
        out: list[str] = []
        joining = False
        for line in (part.strip() for part in block.split("\n")):
            if not line:
                continue
            short = len(line) <= 3
            starts = line[0] in "○◯〇◎" or (out and out[-1].endswith("。") and line[0] not in "」』）)。")
            if short and joining and not starts:
                out[-1] += line
            else:
                out.append(line)
            joining = short
        if out:
            blocks.append("\n".join(out))
    return header + "\n".join(blocks) + "\n"
