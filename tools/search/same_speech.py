"""同じ日の、発言が同じ会議録を 1 つにする。

取った一覧の違いで、同じ会議録が別の置き場所に 2 つ以上ある自治体がある。

- 桑名市・島原市: 「子育て」「火葬場」のような検索のことば別の一覧から取った写しが、
  年度別の一覧から取り直したあとも残り、同じ会議が何度も検索に出ていた
  （桑名市 5,766 件のうち 4,010 件が写しの置き場。2026-12-25）
- 光市: 「平成27年/第４回定例会」と「平成27年/定例会」

見出しの行と「ヒット 13 発言」の数だけが違うので、全文では比べられない。
最初の発言から終わりまでと、開催日の両方が同じときだけ同じ会議録とみなす。
保存したファイルには触らない。
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from pathlib import Path
from typing import Callable, Iterable


# 短い文書は、別の会議でも同じ文面になりうるので比べない。
SPEECH_MIN_CHARS = 500
_SPEECH_START_RE = re.compile(r"[◯○◎〇]")
_NAME_SUFFIX_RE = re.compile(r"-[0-9a-f]{8}(?=\.(?:txt|html?)(?:\.gz)?$)")
_YEAR_DIR_RE = re.compile(r"(?:明治|大正|昭和|平成|令和)\s*[元0-9０-９]+|(?:18|19|20)[0-9]{2}|[１２][０-９]{3}")


def speech_key(held_on: str | None, text: str) -> str:
    """開催日と、最初の発言から終わりまで。どちらかが無い・短いなら空。"""
    if not held_on:
        return ""
    start = _SPEECH_START_RE.search(str(text or ""))
    if start is None:
        return ""
    speech = re.sub(r"\s+", "", text[start.start():])
    if len(speech) < SPEECH_MIN_CHARS:
        return ""
    return f"{held_on}:{hashlib.sha1(speech.encode('utf-8')).hexdigest()}"


def is_year_dir(rel_path: str) -> bool:
    """置き場所の一番上が年か。年でなければ、検索のことばや会議名で分けた置き場所。"""
    return _YEAR_DIR_RE.search(str(rel_path or "").split("/")[0]) is not None


_COMMITTEE_RE = re.compile(r"[一-龥々ァ-ヶーぁ-ん・]+?委員会")
# 「第3回総務常任委員会」の「回」と、置き場によって書いたり略したりする字。
_COMMITTEE_NOISE_RE = re.compile(r"^(?:年度?|回|月|日|会議録|記録)+|常任|特別|審査")


def committee_names(names: str) -> frozenset[str]:
    """題名に出てくる委員会の名前。「総務常任委員会」と「総務委員会」は同じ名前にする。"""
    found = (_COMMITTEE_NOISE_RE.sub("", name) for name in _COMMITTEE_RE.findall(str(names or "")))
    return frozenset(name for name in found if name != "委員会")


class SameDayFilter:
    """2 つ目の置き場（`tools/gijiroku/second_sources.py`）の会議録で、1 つ目にもあるものを教える。

    会議録検索と自治体のサイトの PDF では、同じ会議でも改行や頁番号が違い、本文では比べられない。
    同じ日の本会議どうしと、同じ日の同じ名前の委員会どうしは、同じ会議とみなす。大木町は
    2025 年からの分が両方にある。委員会は同じ日にいくつも開かれるので、名前の違うものは残す。
    """

    def __init__(self) -> None:
        self._first: dict[tuple[str, bool], list[tuple[frozenset[str], str]]] = defaultdict(list)

    @staticmethod
    def _key(held_on: str | None, names: str) -> tuple[str, bool]:
        return str(held_on or ""), "委員会" in names

    def repeat_of(self, held_on: str | None, names: str) -> str:
        if not held_on:
            return ""
        mine = committee_names(names)
        for theirs, rel_path in self._first.get(self._key(held_on, names), []):
            if not mine or not theirs or mine & theirs:
                return rel_path
        return ""

    def keep(self, rel_path: str, held_on: str | None, names: str) -> None:
        if held_on:
            self._first[self._key(held_on, names)].append((committee_names(names), rel_path))


class SameSpeechFilter:
    """自治体 1 つ分の会議録を読む順に見せ、もう載せたもの・年の置き場にあるものを教える。

    残すのは年の置き場の方。どちらも年の置き場なら、先に読んだ方を残す。
    """

    def __init__(
        self,
        files: Iterable[tuple[Path, str]],
        read: Callable[[Path], tuple[str | None, str]],
    ) -> None:
        self._read = read
        self._in_year_dirs: dict[str, list[tuple[Path, str]]] = defaultdict(list)
        has_other = False
        for path, rel_path in files:
            if is_year_dir(rel_path):
                self._in_year_dirs[self._plain_name(path)].append((path, rel_path))
            else:
                has_other = True
        if not has_other:
            # 写しの置き場が無い自治体では、名前の控えも読み直しも要らない。
            self._in_year_dirs.clear()
        self._keys: dict[Path, str] = {}
        self._seen_year: dict[str, str] = {}
        self._seen_other: dict[str, str] = {}

    @staticmethod
    def _plain_name(path: Path) -> str:
        return _NAME_SUFFIX_RE.sub("", path.name)

    def _key_of(self, path: Path) -> str:
        if path not in self._keys:
            held_on, text = self._read(path)
            self._keys[path] = speech_key(held_on, text)
        return self._keys[path]

    def repeat_of(self, path: Path, rel_path: str, held_on: str | None, text: str) -> str:
        """同じ会議録があれば、残す方の置き場所。無ければ空。"""
        key = speech_key(held_on, text)
        if not key:
            return ""
        if is_year_dir(rel_path):
            self._keys[path] = key
            return self._seen_year.get(key, "")
        kept = self._seen_year.get(key) or self._seen_other.get(key)
        if kept:
            return kept
        twins = self._in_year_dirs.get(self._plain_name(path), [])
        return next((twin_rel for twin, twin_rel in twins if self._key_of(twin) == key), "")

    def keep(self, rel_path: str, held_on: str | None, text: str) -> None:
        """索引に載せた会議録を控える。"""
        key = speech_key(held_on, text)
        if key:
            (self._seen_year if is_year_dir(rel_path) else self._seen_other).setdefault(key, rel_path)
