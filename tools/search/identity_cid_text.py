"""文字の番号のまま保存された PDF の本文を、日本語へ読み直す。

ToUnicode を持たない日本語 PDF（Identity-H）から文字を取り出すと、字ではなく
フォントの中の番号（CID）がそのまま 1 文字として出てくる。中間市の
「平成十六年 第一回」は `ฏ੒े࿡೥ ୈҰճ` になっていた（2026-12-25、開催日が空の
会議録 23,364 件のうち約 3,500 件）。日本語では検索に当たらず、開催日も読めない。

番号は Adobe-Japan1 の並びで、漢字と仮名は JIS X 0208 の区点の順に並ぶ。
表を持たなくても、番号から字を計算できる。

取り出すときに抜け落ちた字（1424〜2303 番。アラビア文字などと同じ番号なので、
右から左へ読む文字として扱われる）は、ここでは戻らない。取得側で PDF を
読み直すしかない。
"""

from __future__ import annotations

import re


# 日本語の文書には出てこない範囲（1125〜7554 番の漢字と罫線、7887〜7939 番の縦組みの字）。
# ギリシャ文字・キリル文字（633〜1124 番）は本物の文書にも出るので、見分けには使わない。
_CID_ONLY_RE = re.compile("[\u0465-\u1d82\u1ecf-\u1f03]")
_REAL_JAPANESE_RE = re.compile("[\u3040-\u30ff\u4e00-\u9fff]")
# これだけ出てこなければ、文書の一部の記号とみて触らない。
_MIN_CID_CHARS = 20
# 会議録と議会の書類によく出る字。別の並びのフォント（網走市の予算の明細書）を
# 同じ表で読むと、珍しい漢字ばかりになる。読み直しが当たっているかをこれで見る。
_COMMON_CHARS = frozenset(
    "のにはをたしてとがでいるなさこれまっかりもすあんよらくうどけきそおつめえちわせへ"
    "アイウエオカキクコサシスセソタチツテトナニネノハヒフマミムメモラリルレロンー"
    "議会員第年月日長定例回臨時市町村委常開閉君番号一二三四五六七八九十百千万円"
    "出席事務局課部副教育総務財政条案件議決算予般質問答弁説明提審査報告"
    "平成令和昭元本会地方公共施設計画事業人大小中高山田川上下木林藤佐"
    "、。，．（）「」・０１２３４５６７８９"
)
_MIN_COMMON_RATIO = 0.25


def _jis_rows(rows: range) -> list[str]:
    chars: list[str] = []
    for row in rows:
        for cell in range(1, 95):
            try:
                chars.append(bytes((0xA0 + row, 0xA0 + cell)).decode("euc_jp"))
            except UnicodeDecodeError:
                continue
    return chars


def _build_table() -> dict[int, str]:
    table: dict[int, str] = {}
    # 1〜: 欧文（字の幅が字ごとに違うもの）、231〜: 半角の英数字、327〜: 半角の仮名。
    for index in range(95):
        table[1 + index] = chr(0x20 + index)
        table[231 + index] = chr(0x20 + index)
    for index in range(63):
        table[327 + index] = chr(0xFF61 + index)
    # 633〜: 記号・全角英数字・仮名・ギリシャ文字・キリル文字（1〜7 区）、
    # 1125〜: 漢字（16〜84 区）。
    for offset, char in enumerate(_jis_rows(range(1, 8)) + _jis_rows(range(16, 85))):
        table[633 + offset] = char
    # 7479〜: 罫線、7555〜: 丸数字とローマ数字。
    for index in range(76):
        table[7479 + index] = chr(0x2500 + index)
    for index in range(20):
        table[7555 + index] = chr(0x2460 + index)
    for index in range(10):
        table[7575 + index] = chr(0x2160 + index)
    # 7585〜: 単位と省略の記号。
    for index, char in enumerate("㍉㌔㌢㍍㌘㌧㌃㌶㍑㍗㌍㌦㌣㌫㍊㌻㎜㎝㎞㎎㎏㏄㎡〝〟№㏍℡㊤㊥㊦㊧㊨㈱㈲㈹㍾㍽㍼"):
        table[7585 + index] = char
    # 7887〜: 縦組みの句読点・かっこ・小さい仮名。
    vertical = "、。￣＿ー―‐～∥｜…‥（）〔〕［］｛｝〈〉《》「」『』【】＝ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶ"
    for index, char in enumerate(vertical):
        table[7887 + index] = char
    return table


_TABLE = _build_table()
# どの行でも読み直す字。改行とタブは区切りとして残す。
_ALWAYS = {
    code: char
    for code, char in _TABLE.items()
    if code >= 633 or (code < 0x20 and chr(code) not in "\t\n\r")
}
# 半角の英数字はラテン文字と同じ番号なので、日本語が 1 字も無い行だけで読み直す。
_CID_LINE_ONLY = {**_ALWAYS, **{code: char for code, char in _TABLE.items() if 231 <= code < 633}}


def decode_identity_cid(text: str) -> str:
    """番号のままの本文なら日本語へ直して返す。違うなら元のまま返す。"""
    source = str(text or "")
    if _CID_ONLY_RE.search(source) is None:
        return source
    found = _CID_ONLY_RE.findall(source)
    if len(found) < _MIN_CID_CHARS:
        return source
    lines: list[str] = []
    decoded_chars = common_chars = 0
    for line in source.split("\n"):
        table = _ALWAYS if _REAL_JAPANESE_RE.search(line) else _CID_LINE_ONLY
        fixed = line.translate(table)
        if fixed != line:
            for char in line:
                # 当たっているかは、漢字と仮名だけで見る。罫線と記号は数えない。
                if 842 <= ord(char) < 1011 or 1125 <= ord(char) < 7479:
                    decoded_chars += 1
                    common_chars += table[ord(char)] in _COMMON_CHARS if ord(char) in table else 0
        lines.append(fixed)
    if decoded_chars == 0 or common_chars < decoded_chars * _MIN_COMMON_RATIO:
        return source
    return "\n".join(lines)
