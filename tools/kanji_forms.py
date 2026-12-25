"""PDF から取り出した本文に混じる「部首の字」を、普通の漢字にする。

PDF の字の対応表には、「日」の代わりに部首の一覧の `⽇`（U+2F47）、「民」の代わりに `⺠`（U+2EA0）を
書いているものがある。画面では同じ字に見えるのに、「市民」や「日本」で探しても当たらない。2026-12-25 の
索引では、「市⺠」が予算書など 3,148 件・会議録 38 件、「⽇本」が会議録 126 件にあった。
"""

from __future__ import annotations

import re
import unicodedata

# 康熙部首（U+2F00〜2FD5）は NFKC で普通の漢字になるが、次の 4 つだけは旧字になる。
# 取り出し元の文書では「戸籍」「黒字」なので、今の字にする。
_OLD_FORMS = {"戶": "戸", "靑": "青", "黃": "黄", "黑": "黒"}
_KANGXI = {
    code: _OLD_FORMS.get(plain, plain)
    for code, plain in ((code, unicodedata.normalize("NFKC", chr(code))) for code in range(0x2F00, 0x2FD6))
}
# 部首補助（U+2E80〜2EF3）には決まった変換が無い。そのまま 1 字の漢字として読めるものだけを書く。
_SUPPLEMENT = {
    0x2E9F: "母", 0x2EA0: "民", 0x2EC1: "虎", 0x2EC4: "西", 0x2EC5: "見", 0x2EC6: "角", 0x2EC9: "貝",
    0x2ECB: "車", 0x2ED1: "長", 0x2ED2: "長", 0x2ED3: "長", 0x2ED4: "門", 0x2ED8: "青", 0x2ED9: "韋",
    0x2EDA: "頁", 0x2EDB: "風", 0x2EDC: "飛", 0x2EDD: "食", 0x2EE2: "馬", 0x2EE3: "骨", 0x2EE4: "鬼",
    0x2EE5: "魚", 0x2EE6: "鳥", 0x2EE8: "麦", 0x2EE9: "黄", 0x2EEB: "斉", 0x2EEC: "斉", 0x2EED: "歯",
    0x2EEE: "歯", 0x2EEF: "竜", 0x2EF0: "龍", 0x2EF1: "亀", 0x2EF2: "亀", 0x2EF3: "亀",
}
_TABLE = {**_KANGXI, **_SUPPLEMENT}
_RADICAL_RE = re.compile("[\u2e80-\u2fd5]")
_OLD_FORM_TABLE = str.maketrans(_OLD_FORMS)


def plain_kanji(text: str) -> str:
    """部首の字だけを直す。人の名前に使う旧字（黑田・靑木）は、もとの文書のとおりに残す。"""
    text = str(text or "")
    return text.translate(_TABLE) if _RADICAL_RE.search(text) else text


def without_old_radicals(text: str) -> str:
    """`plain_kanji` に加えて、前の読み方が部首の字から作った旧字（戶・靑・黃・黑）も今の字にする。"""
    return plain_kanji(text).translate(_OLD_FORM_TABLE)
