#!/usr/bin/env python3
"""会議録検索（dbsr）が本文の頭に付ける日付と、開くたびにずれる文書番号の扱い。

dbsr の一部の自治体は、会議録を足すたびに文書番号（`DocumentID`）を全部付け替える。
前に控えた番号で開くと、別の会議の本文が返る。福岡市では、題名が「令和7年 生活環境委員会
06月16日」で中身が 2024年3月27日、という会議録が 11,553 件検索に出ていた。43 自治体で
28,023 件（2026-12-24）。番号も題名も正しい形をしているので、件数では気づけない。

本文の頭には、取得元がその文書の開催日を書いている。一覧から分かっている開催日と
突き合わせれば、別の会議を掴んだことが分かる。
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# 会議録を足すと番号が付け替わりうる URL。`VoiceExpand1=r07-0304_001` のような日付の
# 番号は付け替わらないので入れない。
_NUMBERED_URL_RE = re.compile(r"[?&](DocumentID|Id)=(\d+)", re.IGNORECASE)
_SESSION_INDEX_RE = re.compile(r"/index\.php(?:/\d+)?/?$")

# 取得元が付ける日付の形。どれも行の全部か、行の頭にだけある。
_STAMP_PATTERNS = (
    re.compile(r"^\s*(\d{4})年(\d{1,2})月(\d{1,2})日[：:]"),
    re.compile(r"^\s*(\d{4})-(\d{2})-(\d{2})\s*[：:]?\s*$"),
    re.compile(r"^\s*開催日\s*[：:]\s*(\d{4})-(\d{2})-(\d{2})\s*$"),
)
_STAMP_HEAD_CHARS = 3000
_STAMP_HEAD_LINES = 14
_SPEAKER_MARKS = ("◯", "○", "〇", "◎", "●")


def document_number(url: str) -> str:
    """付け替わりうる文書番号。無ければ空。"""
    match = _NUMBERED_URL_RE.search(str(url or ""))
    return match.group(2) if match else ""


def is_session_numbered(url: str) -> bool:
    """会議録を足すたびに番号がずれる方式（`DocumentID`）の URL か。"""
    match = _NUMBERED_URL_RE.search(str(url or ""))
    return bool(match) and match.group(1).lower() == "documentid"


def stamped_date(section: str) -> str:
    """本文の頭に取得元が書いた開催日（`2024-03-27`）。読めなければ空。

    発言が始まったら読むのをやめる。発言の中の日付は開催日ではない。
    """
    seen = 0
    for line in str(section or "")[:_STAMP_HEAD_CHARS].split("\n"):
        if not line.strip():
            continue
        seen += 1
        if seen > _STAMP_HEAD_LINES or line.lstrip().startswith(_SPEAKER_MARKS):
            break
        for pattern in _STAMP_PATTERNS:
            match = pattern.match(line)
            if match:
                year, month, day = (int(part) for part in match.groups())
                if 1 <= month <= 12 and 1 <= day <= 31:
                    return f"{year:04d}-{month:02d}-{day:02d}"
    return ""


def is_other_day(stamp: str, held_on: str, url: str) -> bool:
    """本文の頭の日付が、一覧の開催日と違う会議のものか。どちらかが無ければ False。

    年が 1 つだけ違うのは別の会議ではない。年度の見出し（「平成30年」の下の 1月24日）から
    開催日を組み立てると、年が 1 つずれる（古賀市・大河原町）。番号がずれる取得元では、
    たまたま同じ月日の別の年の会議を掴むことがある（仙台市の「平成6年 11月21日」に
    2025-11-21 の本文）。番号がずれない取得元の年の違いは、一覧の見出しの方の誤り。
    """
    if len(str(stamp or "")) < 10 or len(str(held_on or "")) < 10:
        return False
    if str(stamp)[5:10] != str(held_on)[5:10]:
        return True
    return is_session_numbered(url) and abs(int(stamp[:4]) - int(held_on[:4])) >= 2


def day_list_url(list_url: str, held_on: str) -> str:
    """その日の会議録だけが並ぶ一覧の URL。番号が付け替わっても同じ日の会議録が出る。

    取得に使った一覧の URL から、検索対象（Cabinet）だけを引き継ぐ。一覧の条件が URL に
    無い取得元（国分寺市は `index.php/100000` だけ）では、日付だけで絞る。
    """
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(held_on or "")):
        return ""
    parts = urlsplit(str(list_url or ""))
    if parts.scheme not in {"http", "https"} or not _SESSION_INDEX_RE.search(parts.path):
        return ""
    kept = [
        (key, value)
        for key, value in parse_qsl(parts.query)
        if key in {"Template", "Cabinet", "CabinetName", "QueryType"}
    ]
    if not any(key == "Template" and value.lower() == "list" for key, value in kept):
        kept = [("Template", "list"), ("QueryType", "new")]
    path = _SESSION_INDEX_RE.sub("/index.php/100000", parts.path)
    query = urlencode([*kept, ("TermStart", held_on), ("TermEnd", held_on)])
    return urlunsplit((parts.scheme, parts.netloc, path, query, ""))
