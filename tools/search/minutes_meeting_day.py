"""会議録の開催日と年を、書き方の変わった取得元からも読む。

`scraped_source_records.extract_held_on` が年月日のそろった日付を読めなかったときに、
続きとして使う。会議録の見出しは「第２日（６月１７日）」「〔９月５日〕」のように
年を書かないことが多く、年は「令和７年第４回定例会」の見出しや URL の側にある。
この 2 つを組み合わせる。

**間違った日付は、空より悪い。** 次のときは日付を付けない。

- 会期の全部を 1 つの PDF にまとめた会議録（第1号・第2号…と日が並ぶ）
- 告示・招集・提出・議決・散会の日しか無いとき
- 曜日が合わず、題名の月日や開議の時刻という裏付けも無いとき
- 年の手がかりが食い違うとき
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import Iterable
from urllib.parse import unquote, urlsplit


ERA_BASE_YEAR = {"昭和": 1925, "平成": 1988, "令和": 2018}
ERA_LETTER = {"S": "昭和", "H": "平成", "R": "令和"}
WEEKDAYS = "月火水木金土日"

# 見出しは本文の頭にある。長い目次を持つ会議録でも、最初の会議の日はこの中に出る。
_HEAD_CHARS = 2500
_HEAD_LINES = 60
# 日付の手がかりを読む本文の頭。全国 133 万件を読むので、長い会議録の残りは、会期の全部を
# まとめたものかどうか（別の日の見出しが出てくるか）だけを見る。
_SCAN_CHARS = 9000

_META_LINE_RE = re.compile(r"^(?:出典|原典(?:URL)?|Source URL|List URL|開催日|Held-On)\s*[:：]", re.I)
_KANJI_DIGIT = {char: value for value, char in enumerate("〇一二三四五六七八九")}
_KANJI_NUMBER_RE = re.compile(r"[〇○一二三四五六七八九十]+(?=[年月日回号時分])")

_ERA_YEAR = r"(?P<era>昭和|平成|令和)(?P<year>元|\d{1,2})年"
_WEEKDAY = r"[)〕]?(?:[(〔]?(?P<weekday>[月火水木金土日])曜日?[)〕]?|[(〔](?P<short>[月火水木金土日])[)〕]?|(?P<bare>[月火水木金土日])(?=午[前後]|\d{1,2}[時:]|本会議|休会|$))"
# 西暦の年は「2011年3月11日」「2014年(平成26年)3月11日」（多度津町）。
_DAY_RE = re.compile(
    rf"(?:{_ERA_YEAR}(?:\((?:19|20)\d{{2}}年?\))?|(?P<western>(?:19|20)\d{{2}})年(?:\((?:昭和|平成|令和)(?:元|\d{{1,2}})年\))?)?(?<![\d.])(?P<month>\d{{1,2}})月(?P<day>\d{{1,2}})(?:日|(?=[(〔][月火水木金土日][)〕])){_WEEKDAY}?"
)

# 会議を開いた時刻が、日付と同じ行に続く書き方。「令和６年３月22日午後１時28分」「３月４日（金）午前10時開会」。
_OPEN_TRAIL_RE = re.compile(
    r"^[)〕\]】:・,]*(?:第\d{1,3}日目?|\(第\d{1,3}日目?\)|[(〔]?第\d{1,3}号[)〕]?)?[(〔]?(?:午[前後]\d{1,2}[時:]|\d{1,2}時|\d{1,2}:\d{2}|開議|開会(?!中|日?の|された|した|予定|第|昭和|平成|令和)|再開(?!の|され))"
)
_OPEN_LEAD_RE = re.compile(
    r"(?:質問日|開議|開会|再開|開催日時?|開催年月日|会議年月日|会議日時|会議の日時|開議(?:年月日|日時)|開会(?:年月日|日時))[(〔\[【:・.]*$"
)
# その日の会議を始めた日の欄。「3.開議年月日平成27年９月15日（火）」（府中町）「３月16日午前10時00分開議」（阿蘇市）。
_SITTING_LEAD_RE = re.compile(r"開議(?:年月日|日時?)?[(〔\[【:・.]*$")
_SITTING_TRAIL_RE = re.compile(r"^[)〕\]】:・,]*(?:午[前後])?(?:\d{1,2}時(?:\d{1,2}分)?|\d{1,2}:\d{2})?開議(?!の)")
# 会期の何日目・何号の日か。「第２日（６月１７日）」「６月９日（第１号）」。
_NUMBERED_LEAD_RE = re.compile(r"(?:第\d{1,3}(?:日目?|号)|(?<!\d)\d{1,2}日目[)〕]?)[(〔\[【:・.]*$")
_NUMBERED_TRAIL_RE = re.compile(r"^[)〕\]】:・,]*[(〔]?第\d{1,3}(?:日目?|号)")
# 会議の名前に続く日付。「平成27年第３回定例会９月４日」「令和７年第４回定例会（12月19日）第371号」。
_NAMED_LEAD_RE = re.compile(
    r"(?:定例会|臨時会|定例議会|臨時議会|定例会議|臨時会議|会議録|議事録|委員会(?:記録|会議録|議事録)?|協議会|一般質問|議事日程|日時|(?:^|[^\w]|\d|開催|会議|招集の?)年月日)[(〔\[【:・.]*$"
)
_NAMED_TRAIL_RE = re.compile(
    r"^[)〕\]】:・,]*(?:本会議|定例会|臨時会|一般質問|会議録|議事録|議事日程|[^\d、。]{0,24}(?:委員会|協議会|会議録)$)"
)
# 会議の日ではない日付。前に付く言葉と、後に付く言葉。
_NOT_DAY_LEAD_RE = re.compile(
    r"(?:自|至|から|より|[~〜～\-–―ー]|告示|招集(?:の)?(?:年月日|日時?|告示)?|提出(?:年月日|日)?|議決(?:年月日|日)?|可決|現在|会期"
    r"|閉会(?:日時?|年月日)?|散会(?:日時?|年月日)?|閉議|延会|公布|施行|更新日?|発行日?|掲載日?|作成日?|締切|受理(?:年月日|日)?|付託"
    r"|通告(?:年月日|日)?|前回|次回|去る|さる|昨日|先の?|昨年|本年|毎年|同年|期日|[のはが、。])[(:]*$"
)
_NOT_DAY_TRAIL_RE = re.compile(
    r"^[)〕]?(?:から|より|[~〜～\-–―ー・,、]+\d|至|付|現在|まで|迄|告示|招集|提出|議決|可決|原案|承認|閉会|散会|閉議|延会|公布|施行"
    r"|更新|発行|掲載|作成|締|頃|ごろ|以降|以前|に|の(?!会議)|は|を|が|で|と|、|専決|休会|受理|付託|生)"
)
# 目次や見出しに並ぶ、会議のそれぞれの日。会期が何日もあるかを見る。
_NUMBERED_DAY_RE = re.compile(rf"第\d{{1,3}}(?P<unit>号|日目?)[(〔:・]*(?:{_ERA_YEAR})?(?P<month>\d{{1,2}})月(?P<day>\d{{1,2}})日")
_DAY_NUMBERED_RE = re.compile(
    r"(?<!\d)(?P<month>\d{1,2})月(?P<day>\d{1,2})日(?:[(〔]?[月火水木金土日](?:曜日?)?[)〕]?)?[(〔]?"
    r"(?:第\d{1,3}(?P<unit>号|日目?)|(?P<opened>(?:午[前後])?\d{1,2}時(?:\d{1,2}分)?(?:開議|開会|再開)|開議|開会)(?!の|した|され|中))"
)
_SESSION_LINE_MAX = 48

# 会議の名前に付く年。`年度` は会計年度なので印を付けて分ける。
_HEADING_YEAR_RE = re.compile(
    rf"{_ERA_YEAR}(?P<fiscal>度)?(?=[^、。]{{0,24}}?(?:定例会|臨時会|定例議会|臨時議会|定例会議|臨時会議|月会議|委員会|議会報|会議録|議事録|議会))"
)
_BILL_WORD_RE = re.compile(r"補正|予算(?!(?:審査|特別)*委員会)|決算(?!(?:審査|特別)*委員会)|条例|議案|報告書|計画")


@dataclass(frozen=True)
class MeetingDay:
    held_on: str
    # どの手がかりで決めたか。測るときに使う。
    rule: str
    # 開いた時刻・号・曜日まで裏付けのある日付か。
    certain: bool = False
    # 本文の何行目の日付で決めたか。題名や URL で決めたときは -1。
    line: int = -1


# 会議の日と分かる強さ。`OPENED` は開いた時刻や「開議」が付くもの、`NUMBERED` は何日目・何号、
# `NAMED` は会議の名前に続くもの、`ALONE` は日付だけの行。
OPENED, NUMBERED, NAMED, ALONE = 4, 3, 2, 1


@dataclass(frozen=True)
class _Mention:
    """本文の頭に書かれた、会議の日らしい月日。"""

    month: int
    day: int
    weekday: str
    year: int | None
    strength: int
    # 本文の何行目にあるか。後ろに出てくる日付ほど、別の会議の予定や経過のことが多い。
    line: int
    # 「開議」の日か。「開会」「招集」は会期の初日のこともあるが、開議はその日の会議を始めること。
    sitting: bool = False


def kanji_number(text: str) -> int:
    """「二十三」「二三」「十」を数にする。"""
    raw = text.replace("○", "〇")
    if "十" not in raw:
        value = 0
        for char in raw:
            value = value * 10 + _KANJI_DIGIT[char]
        return value
    tens, _, ones = raw.partition("十")
    ones = ones.replace("十", "")
    return (kanji_number(tens) if tens else 1) * 10 + (kanji_number(ones) if ones else 0)


def squeeze(text: str) -> str:
    """見出しを照らし合わせやすい形にする。空白を詰め、数字を半角にそろえる。"""
    value = unicodedata.normalize("NFKC", str(text or "")).replace("\x00", "")
    # 「1 2月3日」を 12月3日 と読まないよう、数字の間の空白は印にして残す。
    value = re.sub(r"(?<=\d)[ \t]+(?=\d)", "|", value)
    value = re.sub(r"[ \t]+", "", value)
    return _KANJI_NUMBER_RE.sub(lambda match: str(kanji_number(match.group(0))), value)


def body_lines(text: str) -> list[str]:
    """保存時の見出しを除いた本文の行。縦書きで 1 字ずつ分かれた行はつなぐ。"""
    raw = str(text or "").split("\n")
    # 「開催日:」「Held-On:」「出典:」と続くことがあるので、最後の見出しの次から読む。
    raw = raw[max((index + 1 for index, line in enumerate(raw[:12]) if _META_LINE_RE.match(line.strip())), default=0) :]
    lines: list[str] = []
    run: list[str] = []
    for line in [*(line.strip() for line in raw), "\n"]:
        if line == "":
            continue
        if len(line) <= 2 and line != "\n":
            run.append(line)
            continue
        if len(run) >= 4:
            # 五條市・草津町の縦書きは「令/和/四/年/二/月/三/日」と 1 字ずつ行になる。
            lines.append("".join(run))
        else:
            lines.extend(run)
        run = []
        if line != "\n":
            lines.append(line)
    found = [value for value in (squeeze(line) for line in lines) if value]
    return [*(_spell_dotted_day(line) for line in found[:5]), *found[5:]]


# 「第3回定例会(一般質問・1日目)R5.9.13」（飛騨市）。頁の頭の、会議の名前の行に限る。
_DOTTED_DAY_RE = re.compile(r"(?<![A-Za-z0-9])([RHS])(\d{1,2})[./](\d{1,2})[./](\d{1,2})(?!\d)")
_MEETING_LINE_RE = re.compile(r"定例会|臨時会|一般質問|\d日目|会議録")


def _spell_dotted_day(line: str) -> str:
    if not _MEETING_LINE_RE.search(line):
        return line
    return _DOTTED_DAY_RE.sub(lambda m: f"{ERA_LETTER[m.group(1)]}{int(m.group(2))}年{int(m.group(3))}月{int(m.group(4))}日", line)


def _iso(year: int, month: int, day: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _weekday_is(year: int, month: int, day: int, weekday: str) -> bool:
    try:
        return WEEKDAYS[date(year, month, day).weekday()] == weekday
    except ValueError:
        return False


def _era_year(era: str, raw: str) -> int:
    return ERA_BASE_YEAR[era] + (1 if raw == "元" else int(raw))


def _written_year(match: re.Match[str]) -> int | None:
    if match.group("era"):
        return _era_year(match.group("era"), match.group("year"))
    return int(match.group("western")) if match.group("western") else None


def _strength(lead: str, trail: str) -> int:
    if _OPEN_TRAIL_RE.match(trail) or _OPEN_LEAD_RE.search(lead):
        return OPENED
    if _NUMBERED_LEAD_RE.search(lead) or _NUMBERED_TRAIL_RE.match(trail):
        return NUMBERED
    if _NAMED_LEAD_RE.search(lead) or _NAMED_TRAIL_RE.match(trail):
        return NAMED
    return 0


# 町長あての通知や、委員会から議長への報告書。頭の日付は文書を出した日である
# （基山町の「所管事務調査報告」、多良木町の「一般質問について」）。
_LETTER_RE = re.compile(
    r"(?:様|殿|御中)$|^[^\d]{0,12}[議発総文監収教建産][^\d]{0,3}(?<!議事日程)(?<!会議録)第\d+号$|^[^\d]{0,24}(?:通告書|報告書)(?:について)?$"
)
# 招集の告示。この日付だけの行は告示した日のことが多い（西米良村）。
_NOTICE_RE = re.compile(r"^[^\d]{0,12}第\d+号(?:の\d+)?$|招集する|招集告示|告示第")


# 日付の行の前にあっても、日付の見出しではない行。江田島市の頁の番号「-1-」。
_PAGE_NUMBER_RE = re.compile(r"^[\-−–—―ー‐]*\d{1,4}[\-−–—―ー‐]*$")
# 発言の始まる行。これより後ろに出てくる「は」「に」「から」の付いた日付は、話の中の日付である。
_SPOKEN_FROM_LINE = 15
# 年も言葉も付かない日付だけの行を、会議の日と読む範囲。
_LONE_LINES = 20


def meeting_mentions(lines: list[str]) -> list[_Mention]:
    """本文の頭から、会議の日と分かる書き方の月日だけを拾う。"""
    found: list[_Mention] = []
    if any(_LETTER_RE.search(line) for line in lines[:14]):
        return []
    has_notice = any(_NOTICE_RE.search(line) for line in lines[:14])
    used = 0
    for index, line in enumerate(lines[:_HEAD_LINES]):
        used += len(line)
        if used > _HEAD_CHARS:
            break
        for match in _DAY_RE.finditer(line):
            month, day = int(match.group("month")), int(match.group("day"))
            if not (1 <= month <= 12 and 1 <= day <= 31):
                continue
            lead, trail = line[: match.start()], line[match.end() :]
            alone = lead.strip("(〔[【◯○〇△□■◎・-") == ""
            dated = bool(match.group("era") or match.group("western"))
            weekday = match.group("weekday") or match.group("short") or match.group("bare") or ""
            above = lines[index - 1] if alone and index else ""
            if above and not (_DAY_RE.search(above) or _PAGE_NUMBER_RE.match(above)):
                # 「招集の年月日／令和５年９月８日」と、見出しが前の行にある（大台町）。文の続きの行もこれで除く。
                # 年と曜日までそろった日付の前の文は、別の文である（福島県金山町）。
                if not (dated and weekday and above.endswith("。")):
                    lead = above
            if not dated and lead.endswith("年"):
                # 年の書き方が読めていない。月日だけを使うと、別の年を付けてしまう。
                continue
            if not dated and ("。" in line or re.search(r"、(?!(?:本日|今日)$)", lead)):
                # 年の無い日付は、見出しにあるものだけを読む。発言の中の日付は会議の日ではない
                # （朝倉市の一般質問「〜の中で、NEWSポストセブン5月31日16時5分配信の記事に」）。
                continue
            if _NOT_DAY_LEAD_RE.search(lead) or _NOT_DAY_TRAIL_RE.match(trail):
                continue
            strength = _strength(lead, trail)
            if strength == 0 and index >= _LONE_LINES and not dated:
                continue
            if strength == 0:
                if not (alone and trail.strip(")〕]】-") == "") or has_notice:
                    continue
                if not _opens_a_meeting(lines, index):
                    continue
                strength = ALONE
            year = _written_year(match)
            found.append(
                _Mention(
                    month,
                    day,
                    weekday,
                    year,
                    strength,
                    index,
                    bool(_SITTING_LEAD_RE.search(lead) or _SITTING_TRAIL_RE.match(trail)),
                )
            )
    return found


def lone_days(lines: Iterable[str], *, with_weekday: bool = False) -> set[tuple[int, int]]:
    """日付だけの行に書かれた月日の全部。指宿市の目次は、会期のそれぞれの日を 1 行ずつ書く。"""
    found: set[tuple[int, int]] = set()
    for line in lines:
        if len(line) > 24 or "月" not in line:
            continue
        match = _DAY_RE.fullmatch(line.strip("()（）◯○・-."))
        if match and (match.group("weekday") or match.group("short") or not with_weekday):
            found.add((int(match.group("month")), int(match.group("day"))))
    return found


_OPENING_WORD_RE = re.compile(
    r"開議|開会|再開|出席(?:議員|委員|者)|議事日程|会議を開|午[前後]\d{1,2}時|議長|委員長|協議会|事件|発言者"
)
_PERIOD_RE = re.compile(r"\d日間|^会期|^自|^至|閉会")


def _opens_a_meeting(lines: list[str], index: int) -> bool:
    """日付だけの行が会議の頭にあるか。後ろの数行に会議の始まりの言葉があり、会期の両端ではないこと。"""
    around = lines[max(0, index - 2) : index] + lines[index + 1 : index + 3]
    if any(_PERIOD_RE.search(line) for line in around):
        return False
    return any(_OPENING_WORD_RE.search(line) for line in lines[index + 1 : index + 6])


# 尼崎市の議会報は「△会派代表者会／３月15日」の見出しを、会議の数だけ繰り返す。
_BULLET_HEADING_RE = re.compile(r"^[△▽◇◆■□][^。]{2,40}$")


# 会期の全部をまとめた会議録の目次は「第１日（９月６日）」「第２日（９月18日）」とだけ書いた行で日を分ける
# （南伊豆町）。会期日程の表の行には、曜日や会議の内容が続く。
_DAY_HEADING_RE = re.compile(r"第\d{1,3}日目?[(〔](\d{1,2})月(\d{1,2})日(?:[(〔]?[月火水木金土日](?:曜日?)?[)〕]?)?[)〕]")


def _with_later_headings(lines: list[str], text: str) -> list[str]:
    """本文の頭の行に、残りの本文から見出しらしい短い行だけを足す。"""
    rest = str(text or "")[_SCAN_CHARS:]
    if not rest:
        return lines
    later: list[str] = []
    for raw in rest.split("\n"):
        if ("月" in raw or raw[:1] in "△▽◇◆■□") and len(raw) <= _SESSION_LINE_MAX * 2:
            line = squeeze(raw)
            if line:
                later.append(line)
    # `session_days` は、行の番号で頭と残りを分ける。
    return [*lines, *[""] * (_HEAD_LINES * 2 + 1 - len(lines)), *later]


def session_days(
    lines: list[str], closed: set[tuple[int, int]] | None = None
) -> tuple[set[tuple[int, int]], set[tuple[int, int]]]:
    """見出しと目次に並ぶ会議の日。2 つ以上なら会期の全部をまとめた会議録。

    1 つめは「第２号（３月５日）」「３月５日午前10時開議」と、会議録の号や開議で分かる日。
    2 つめは「第２日 ３月５日」も含む。会期日程の表は 1 日分の会議録にも載る。
    """
    sessions: set[tuple[int, int]] = set()
    listed: set[tuple[int, int]] = set()
    for index, line in enumerate(lines):
        if len(line) > _SESSION_LINE_MAX or "月" not in line or _NOT_SESSION_RE.search(line):
            continue
        if index and _BULLET_HEADING_RE.match(lines[index - 1]):
            match = _DAY_RE.fullmatch(line.strip("()"))
            if match:
                sessions.add((int(match.group("month")), int(match.group("day"))))
        alone = _DAY_HEADING_RE.fullmatch(line)
        if alone:
            sessions.add((int(alone.group(1)), int(alone.group(2))))
        for pattern in (_NUMBERED_DAY_RE, _DAY_NUMBERED_RE):
            for match in pattern.finditer(line):
                if index > _HEAD_LINES * 2 and match.start() > 1:
                    # 後ろの方は、次の日の会議録の見出しだけを数える。質疑の文中の日付は数えない。
                    continue
                month, day = int(match.group("month")), int(match.group("day"))
                if not (1 <= month <= 12 and 1 <= day <= 31):
                    continue
                if closed and match.groupdict().get("opened") == "開会":
                    # 「３月５日開会／３月21日閉会」は会期の両端。号の日は別に書いてある（美幌町）。
                    continue
                listed.add((month, day))
                if (match.group("unit") or "号") == "号":
                    sessions.add((month, day))
    return sessions, listed | sessions


_NOT_SESSION_RE = re.compile(r"招集|告示|閉会(?!中)|散会|次回|予定")


@dataclass(frozen=True)
class YearHint:
    """会議の年の手がかり。`fiscal` は会計年度（1〜3 月は翌年）。"""

    year: int
    fiscal: bool
    source: str

    def for_month(self, month: int) -> int:
        return self.year + 1 if self.fiscal and month <= 3 else self.year


def heading_years(lines: Iterable[str], source: str = "heading") -> list[YearHint]:
    """「令和４年第１回定例会」のように、会議の名前に付いた年。"""
    hints: list[YearHint] = []
    for line in lines:
        for match in _HEADING_YEAR_RE.finditer(line):
            if _BILL_WORD_RE.search(line[match.end() : match.end() + 24]):
                continue
            hint = YearHint(
                _era_year(match.group("era"), match.group("year")), bool(match.group("fiscal")), source
            )
            if hint not in hints:
                hints.append(hint)
    return hints


_LABEL_YEAR_RE = re.compile(r"(昭和|平成|令和)\s*(元|\d{1,2})\s*年\s*(度)?")
_LABEL_WESTERN_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})\s*年\s*(度)?")


def label_years(labels: Iterable[str]) -> list[YearHint]:
    hints: list[YearHint] = []
    for label in labels:
        text = unicodedata.normalize("NFKC", str(label or ""))
        for match in _LABEL_YEAR_RE.finditer(text):
            hints.append(YearHint(_era_year(match.group(1), match.group(2)), bool(match.group(3)), "label"))
        for match in _LABEL_WESTERN_RE.finditer(text):
            hints.append(YearHint(int(match.group(1)), bool(match.group(2)), "label"))
    return list(dict.fromkeys(hints))


# URL に入った年。CMS の `docs/2016012100131/`・`uploads/2023/05/` は載せた日なので見ない。
# 元号の頭文字（`H29_1_1.pdf`・`r7_dai497`・`honkaigiR7`）、会議録の置き場の西暦
# （`gijiroku2003`・`g-2003-12.files`）、年と月（`202303.pdf`）だけを読む。
# 名前の途中の `r24kaigi`・`0217R12`・`28-R1`（臨時会の1回目）や、CMS の番号 `s011/`・`-s01-02` は年ではない。
_URL_ERA_RE = re.compile(
    r"(?<![A-Za-z0-9])(?<!\d-)(?:honkaigi|gikai|teirei|rinji|gijiroku|kaigiroku)?([RHSrhs])0?(\d{1,2})(?![\d])"
)
# 元号の最後の年と、会議録の残っている最初の年（昭和22年より前の議会は今の議会ではない）。
_URL_ERA_YEARS = {"S": range(22, 65), "H": range(1, 32), "R": range(1, 100)}
_URL_WESTERN_RE = re.compile(
    r"(?:gijiroku|kaigiroku|gikai|giji|(?<![A-Za-z])g-)[_-]?((?:19|20)\d{2})(?!\d)", re.I
)
# 「gikaigiziroku_H2803_01.pdf」（波佐見町）は 平成28年3月。昭和31年と読まれていた。
# 江田島市は「平成31年第１回定例会H310226.pdf」と、会議の日まで続ける。
_URL_ERA_MONTH_RE = re.compile(r"(?<![A-Za-z])([RHrh])(\d{2})(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])?(?!\d)")
_URL_YEAR_MONTH_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(0[1-9]|1[0-2])(?!\d)")


def url_path(url: str) -> str:
    return unicodedata.normalize("NFKC", unquote(urlsplit(str(url or "")).path))


def url_years(url: str) -> list[YearHint]:
    path = url_path(url)
    # 江差町の `h24-honkaigi/honkaigi30/` は、サイトを分けた年と会議の年が並ぶ。
    path = re.sub(r"/[hr]\d{1,2}-honkaigi/", "/", path)
    path = re.sub(r"/honkaigi(?=[23]\d/)", "/H", path)
    hints = heading_years([path], "url")
    for match in _URL_ERA_RE.finditer(path):
        letter, year = match.group(1).upper(), int(match.group(2))
        western = ERA_BASE_YEAR[ERA_LETTER[letter]] + year
        if year not in _URL_ERA_YEARS[letter] or western > date.today().year:
            continue
        hints.append(YearHint(western, False, "url"))
    for match in _URL_ERA_MONTH_RE.finditer(path):
        western = ERA_BASE_YEAR[ERA_LETTER[match.group(1).upper()]] + int(match.group(2))
        if western <= date.today().year:
            hints.append(YearHint(western, False, "url"))
    for match in _URL_WESTERN_RE.finditer(path):
        if int(match.group(1)) <= date.today().year:
            hints.append(YearHint(int(match.group(1)), False, "url"))
    for match in _URL_YEAR_MONTH_RE.finditer(path):
        if not 1980 <= int(match.group(1)) <= date.today().year:
            # 六戸町の `190605_kaigiroku.pdf` は 2019-06-05。1906年5月ではない。
            continue
        if 2001 <= int(match.group(1)) <= 2012:
            # 長与町の `200312.pdf` は 2020-03-12。2003年12月とも読めるので使わない。
            continue
        hints.append(YearHint(int(match.group(1)), False, "url"))
    return list(dict.fromkeys(hints))


def resolve_year(month: int, day: int, weekday: str, hints: list[YearHint]) -> int | None:
    """月日に付ける年を決める。曜日があれば曜日で、無ければ手がかりの一致で決める。"""
    years = list(dict.fromkeys(hint.for_month(month) for hint in hints))
    if weekday:
        for year in years:
            if _weekday_is(year, month, day, weekday):
                return year
        if month <= 3:
            # 年ラベルが会計年度のことがある（栃木県の「令和3年度」の 2月25日 は 2022 年）。
            for hint in hints:
                if not hint.fiscal and _weekday_is(hint.year + 1, month, day, weekday):
                    return hint.year + 1
        return None
    if len(years) == 1:
        return years[0]
    # 一覧の年ラベルだけが違うことがある（西和賀町の「令和1年」）。見出しと URL がそろえばそちら。
    strong = {hint.for_month(month) for hint in hints if hint.source == "heading"}
    strong_url = {hint.for_month(month) for hint in hints if hint.source == "url"}
    agreed = strong & strong_url
    return agreed.pop() if len(agreed) == 1 else None


_ANY_YEAR_RE = re.compile(r"(昭和|平成|令和)(元|\d{1,2})年")


def year_by_weekday(month: int, day: int, weekday: str, text: str, limit: date) -> int | None:
    """見出しにも URL にも年が無い会議録の年。曜日の合う年のうち、本文がいちばん話題にしている年の前後 1 年にあるもの。

    江田島市の「６月13日（火）第１日午前10時00分開議」は年を書かない。曜日の合う年は 5〜6 年おきなので、
    前後 1 年に 2 つ入ることは無い。
    """
    if not weekday:
        return None
    years = Counter(_era_year(era, raw) for era, raw in _ANY_YEAR_RE.findall(squeeze(str(text or "")[:_YEAR_TEXT_CHARS])))
    # 「昭和」の年は、地方自治法より前の会議録が無いので 1947 年から見る。
    ranked = [(year, count) for year, count in years.most_common() if 1947 <= year <= limit.year + 1]
    if not ranked or ranked[0][1] < 2:
        return None
    middle, most = ranked[0]
    found = {year for year in (middle - 1, middle, middle + 1) if _weekday_is(year, month, day, weekday)}
    # 本文に出てくるほかの年でも曜日が合うなら、どちらの年か分からない（浦添市 2014年6月16日の本文は平成21年の話が多い）。
    rivals = {year for year, count in ranked if count * 5 >= most and _weekday_is(year, month, day, weekday)} - found
    if len(found) != 1 or rivals:
        return None
    year = found.pop()
    # 曜日の書き違いは、隣の年に合ってしまう。江田島市の平成23年「3月18日（木）」は、本文が平成23年度予算ばかりなのに
    # 平成22年の曜日である。選んだ年も本文で十分に話しているときだけ採る。
    if years[year] < 2 or years[year] * 10 < most * 3:
        return None
    return year if date(year, month, day) <= limit else None


_YEAR_TEXT_CHARS = 40000

# 「平成24年第4回和木町議会定例会」「令和５年９月第３回定例会」のように、年と回数のそろった会議の名前。
_SESSION_HEADING_RE = re.compile(
    r"(昭和|平成|令和)(元|\d{1,2})年(?!度)[^。、「」]{0,20}?第?\d{1,3}回[^。、「」]{0,20}?(?:定例会|臨時会|定例議会|臨時議会|議会報|議会会議録)"
)


def session_heading_label(text: str, title: str = "") -> str:
    """題名と本文の先頭の見出しに書かれた、会議の年（`平成24年`）。1 つに決まらなければ空。"""
    lines = body_lines(str(text or "")[:2000])[:6]
    if any(_LETTER_RE.search(line) for line in lines):
        return ""
    labels = {
        f"{match.group(1)}{match.group(2)}年"
        for line in [squeeze(title), *lines]
        if len(line) <= 60 and not _BILL_WORD_RE.search(line)
        for match in _SESSION_HEADING_RE.finditer(line)
    }
    return labels.pop() if len(labels) == 1 else ""


def label_year(label: str) -> int | None:
    match = _LABEL_YEAR_RE.search(unicodedata.normalize("NFKC", str(label or "")))
    return _era_year(match.group(1), match.group(2)) if match else None


def meeting_year_label(text: str, *, title: str = "", source_url: str = "") -> str:
    """開催日は決まらないが年は分かる会議録の、年ラベル（`平成27年`）。分からなければ空。

    松崎町は一覧に年が無く「不明」になるが、本文は「平成27年松崎町議会第３回定例会」で始まる。
    見出し・題名・URL の順に見て、その中で年が 1 つに決まるものを使う。
    """
    lines = body_lines(str(text or "")[:_SCAN_CHARS])
    for group in ([squeeze(title), *lines[:8]], lines[:20]):
        labels = {
            f"{match.group('era')}{match.group('year')}年"
            for line in group
            for match in _HEADING_YEAR_RE.finditer(line)
            if not _BILL_WORD_RE.search(line[match.end() : match.end() + 24])
        }
        if labels:
            return labels.pop() if len(labels) == 1 else ""
    for hints in (label_years([title]), url_years(source_url)):
        years = {hint.year for hint in hints}
        if len(years) == 1:
            year = years.pop()
            if year == 2019:
                return "平成31年・令和元年"
            era = "令和" if year > 2019 else "平成" if year > 1988 else "昭和"
            return f"{era}{year - ERA_BASE_YEAR[era]}年".replace("平成1年", "平成元年")
    return ""


_TITLE_DAY_RE = re.compile(r"(?<![\d.])(\d{1,2})月(\d{1,2})日")
# 「10月5日～7日」「11月5,6日」は期間か複数の日。「12月06日－本文」「02月25日-04号」は 1 日。
_TITLE_RANGE_RE = re.compile(
    r"日(?:\([^)]*\))?[~〜～\-–―ー・、,](?:\d{1,2}月)?\d{1,2}日|\d{1,2}[~〜～\-・、,]\d{1,2}日|から|現在|付|発行|締切|公開|更新"
)


def title_day(title: str) -> tuple[int, int] | None:
    """題名に 1 つだけ書かれた月日。期間や複数の日なら決めない。"""
    text = squeeze(title)
    days = {(int(m), int(d)) for m, d in _TITLE_DAY_RE.findall(text)}
    if len(days) != 1 or _TITLE_RANGE_RE.search(text):
        return None
    month, day = days.pop()
    return (month, day) if 1 <= month <= 12 and 1 <= day <= 31 else None


# 6 桁の日付。`070913_3.pdf`・`300320.pdf`・`251211teirei09.pdf`。前後の数字とは切り離す。
_URL_SIX_RE = re.compile(r"(?<!\d)(\d{2})(\d{2})(\d{2})(?!\d)")
# 静岡県の質問文書は「質問日： 2023/12/12」と書く（1,081 件が空だった、2026-12-25）。
_ASKED_ON_RE = re.compile(r"(?:質問日|発言日):?\n?((?:19|20)\d{2})/(\d{1,2})/(\d{2})")


def _six_digit_days(path: str) -> list[tuple[int, int, int]]:
    return [
        (int(y), int(m), int(d))
        for y, m, d in _URL_SIX_RE.findall(path)
        if 1 <= int(m) <= 12 and 1 <= int(d) <= 31
    ]


def _six_digit_years(two_digits: int, body: str) -> list[int]:
    """6 桁の頭の 2 桁が指しうる年。本文に出てくる元号で絞る。"""
    years = []
    if "令和" in body:
        years.append(2018 + two_digits)
        if two_digits >= 19:
            years.append(2000 + two_digits)
    else:
        if 1 <= two_digits <= 31:
            years.append(1988 + two_digits)
        years.append((1900 if two_digits >= 80 else 2000) + two_digits)
    return years


_CLOSED_RE = re.compile(
    rf"(?:閉会(?:日時?|年月日)?[:(]*(?:{_ERA_YEAR})?(?P<m1>\d{{1,2}})月(?P<d1>\d{{1,2}})日"
    r"|(?<!\d)(?P<m2>\d{1,2})月(?P<d2>\d{1,2})日(?:[(〔]?[月火水木金土日](?:曜日?)?[)〕]?)?[(〔]?閉会)"
)


def closing_days(lines: Iterable[str]) -> set[tuple[int, int]]:
    """表紙に書かれた閉会の日。「令和６年９月20日閉会」。"""
    days: set[tuple[int, int]] = set()
    for line in lines:
        if len(line) > _SESSION_LINE_MAX:
            continue
        for match in _CLOSED_RE.finditer(line):
            days.add((int(match.group("m1") or match.group("m2")), int(match.group("d1") or match.group("d2"))))
    return days


# 会議録の本文にだけ出る書き方。発言者の行と、出席・署名の欄。
_SPEAKER_RE = re.compile(
    r"^[○◯〇◎●◆△]?(?:[^。]{0,12}(?:議長|委員長|議員|委員|町長|市長|村長|知事|課長|局長|部長|教育長)[(〔（]|\d{1,2}番[(〔]|(?:議長|委員長)(?=[^\d]))"
)
_ATTENDANCE_RE = re.compile(
    r"出席(?:を?した)?(?:議員|委員|者)|欠席(?:議員|委員|者)|応招|出欠|定足数|会議録署名|(?:本日の|これより|ただいまから).{0,12}(?:会議|委員会|定例会|臨時会)を(?:開|再開)"
    r"|議題と|議席番号|(?:協議|審査)に先立ち|審査事件|委員長(?:から|より)|開会の?(?:宣告|あいさつ|挨拶)|(?:会議|議事)(?:録|要旨|概要)|^[○◯〇][^:。]{1,12}[:：]"
)


def looks_like_minutes(lines: Iterable[str]) -> bool:
    """会議録の本文か。議会だよりの切れ端・説明資料・結果の一覧には、発言者の行も出席の欄も無い。"""
    return any(_ATTENDANCE_RE.search(line) or _SPEAKER_RE.match(line) for line in lines)


def _agreed_mention(mentions: list[_Mention], closed: set[tuple[int, int]]) -> _Mention | None:
    """いちばん強い書き方の日付が 1 日に決まるときだけ、それを返す。"""
    numbered = {(m.month, m.day) for m in mentions if m.strength == NUMBERED}
    sitting = {(m.month, m.day) for m in mentions if m.sitting}
    if len(closed) > 1:
        # 宇検村は、臨時会と定例会を 1 つの PDF に綴じる。
        return None
    if len(sitting) == 1 and not numbered - sitting:
        # 府中町・阿蘇市・大町町は、招集や開会の欄に会期の初日を書き、開議の欄にその日を書く。
        mentions = [m for m in mentions if (m.month, m.day) in sitting]
        closed = set()
    if closed and len(numbered) != 1:
        # 「９月５日開会／９月20日閉会」は会期の両端で、この会議録の日ではない。
        if any((m.month, m.day) not in closed for m in mentions if m.strength == OPENED):
            return None
    elif closed:
        # 「３月２日開会／３月16日閉会／３月14日第７号」（美幌町）は、号の日を採る。
        mentions = [m for m in mentions if m.strength != OPENED or (m.month, m.day) in numbered]
    # 本文の頭に曜日つきで 1 行だけ書かれた日付は、後ろに出てくる別の会議の予定より確か。
    dated = {(m.month, m.day) for m in mentions if m.strength <= NAMED and m.line < 6 and m.weekday}
    if len(dated) == 1 and any(m.strength >= NUMBERED and (m.month, m.day) not in dated for m in mentions):
        return None
    if len({(m.month, m.day) for m in mentions if m.strength == NAMED}) > 1:
        return None
    for strength in (OPENED, NUMBERED, NAMED, ALONE):
        level = [mention for mention in mentions if mention.strength == strength]
        if not level:
            continue
        if len({(mention.month, mention.day) for mention in level}) != 1:
            return None
        if strength == OPENED and numbered - {(level[0].month, level[0].day)}:
            return None
        same = [m for m in mentions if (m.month, m.day) == (level[0].month, level[0].day)]
        years = {mention.year for mention in same if mention.year}
        if len(years) > 1:
            return None
        if min(m.line for m in same) >= _LONE_LINES and not years:
            # 周防大島町の議会広報は「9月2日議会運営委員会」と、議会の動きを並べる。美浜町（福井）の全員協議会は
            # 「6月8日午前10時から総務文教常任委員会」と、これからの予定を報告する。
            if strength == NAMED or (strength == OPENED and not any(m.weekday for m in same)):
                return None
        return _Mention(
            level[0].month,
            level[0].day,
            next((mention.weekday for mention in same if mention.weekday), ""),
            years.pop() if years else None,
            strength,
            min(m.line for m in same),
        )
    return None


_SCHEDULE_HEAD_RE = re.compile(r"月日\(?曜日?|日次月日|期日曜日?")


def _in_schedule(lines: list[str], index: int) -> bool:
    """何日もある会期の日程表の行か。鞍手町の「3月議会全議事録」は「会期 ３月２日から17日まで16日間」の表で始まる。"""
    if not any(_SCHEDULE_HEAD_RE.search(line) for line in lines[:index]):
        return False
    return any(int(days) > 1 for line in lines[: index + 1] for days in re.findall(r"(?<!\d)(\d{1,2})日間", line))


_DAY_BLOCK_RE = re.compile(r"\s*[(（]第\s*[\d０-９]{1,2}\s*日目?[)）]\s*$")


_PLAN_HEAD_RE = re.compile(r"会期(?:予定|日程)表")
_PLAN_DAY_RE = re.compile(r"^(\d{1,2})月(\d{1,2})日\(?([月火水木金土日])曜日?\)?[、,]?本会議")
_FIRST_DAY_RE = re.compile(r"第1日|初日")


def _planned_first_day(lines: list[str]) -> tuple[int, int, str] | None:
    """「第１日」の会議録で事務局長が読み上げる会期予定表の、最初の日（和歌山県美浜町）。本文に開催日が無い。"""
    if not any(_FIRST_DAY_RE.search(line) for line in lines[:5]):
        return None
    for index, line in enumerate(lines[:60]):
        if _PLAN_HEAD_RE.search(line):
            for following in lines[index + 1 : index + 3]:
                found = _PLAN_DAY_RE.match(following)
                if found:
                    return int(found.group(1)), int(found.group(2)), found.group(3)
    return None


def find_meeting_day(
    text: str,
    *,
    title: str = "",
    meeting_name: str = "",
    labels: Iterable[str] = (),
    source_url: str = "",
    today: date | None = None,
    shaky_digits: bool = False,
) -> MeetingDay | None:
    """年と月日が離れて書かれた会議録の開催日を読む。決められなければ None。

    `certain` は、開いた時刻や号と並んだ日付が曜日か年まで裏付けられたもの。
    保存時の `Held-On:` や一覧の日付と食い違っても、こちらが正しい。

    `shaky_digits` は、文字化けから戻した本文で、数字が抜けたり逆に並んだりしうるとき
    （あわら市の「２月12日」は 21日）。曜日・題名・URL のどれかが裏付ける日だけを採る。
    """
    limit = today or date.today()
    if squeeze(title) == "議会報" or len({line for line in str(text or "").split("\n") if _DAY_BLOCK_RE.match(line)}) > 1:
        # 尼崎市の議会報は、会期の全部を「（第１日）」「（第２日）」に分けて書く。
        return None
    if len({(int(m), int(d)) for m, d in _TITLE_DAY_RE.findall(squeeze(title))}) > 1:
        # 「本会議（5月7日、5月26日、6月2日）」（板倉町）は、何日もの会議をまとめた会議録。
        return None
    lines = body_lines(str(text or "")[:_SCAN_CHARS])
    head = lines[:_HEAD_LINES]

    def accept(year: int | None, month: int, day: int, rule: str, certain: bool = False, line: int = -1) -> MeetingDay | None:
        iso = _iso(year, month, day) if year else None
        if iso is None or date.fromisoformat(iso) > limit:
            return None
        return MeetingDay(iso, rule, certain, line)

    asked = _ASKED_ON_RE.search("\n".join(head))
    if asked:
        return accept(int(asked.group(1)), int(asked.group(2)), int(asked.group(3)), "asked_on", True)

    if not looks_like_minutes(lines[:400]):
        return None

    hints = heading_years([squeeze(title), squeeze(meeting_name), *head[:15]])
    hints += url_years(source_url) + label_years(labels)
    named = title_day(title)
    mentions = meeting_mentions(lines)
    path = url_path(source_url)

    planned = _planned_first_day(lines) if named is None else None
    if planned is not None:
        year = resolve_year(*planned, hints)
        if year is not None and _weekday_is(year, *planned):
            return accept(year, planned[0], planned[1], "plan+year")

    closed = closing_days(head)
    mention = _agreed_mention(mentions, closed)
    if mention is not None and (named is None or named == (mention.month, mention.day)):
        month, day, weekday, year = mention.month, mention.day, mention.weekday, mention.year
        if mention.strength <= NUMBERED and _in_schedule(head, mention.line):
            return None
        every = _with_later_headings(lines, text)
        sessions, listed = session_days(every, closed)
        # 会期日程の表の行「第７日９月１日水」だけから、ほかの日を差し置いて決めない（長野県高山村）。
        in_table = mention.strength == NUMBERED and mention.line >= _SPOKEN_FROM_LINE
        others = (sessions if mention.strength >= NUMBERED and not in_table else listed) - {(month, day)}
        if mention.strength == ALONE:
            others |= lone_days(every) - {(month, day)}
        elif (month, day) not in (headed := lone_days(lines[:8], with_weekday=True)):
            # 表紙に「令和７年９月17日（水曜日）」と 1 行で書いた日は、その会議録の日である。
            # 美郷町（宮崎）は、その下の「開会日時」に会期の初日を書き残している。
            others |= headed
        if year and weekday and not _weekday_is(year, month, day, weekday):
            # 曜日の書き違い。題名の月日（川崎市「01月23日-01号」の「令和2年1月23日（金）」は木曜）か、
            # 会議を開いた時刻つきの日付（釧路町「平成31年4月25日（水曜日）午前10時00分開議」）で、
            # 年が一覧や見出しと合うなら、曜日よりも年月日を信じる。
            agreed = any(hint.for_month(month) == year for hint in hints)
            if not agreed or not (named == (month, day) or mention.strength == OPENED):
                year = None
        elif not year:
            year = resolve_year(month, day, weekday, hints)
            if year is None and mention.line < _SPOKEN_FROM_LINE and not any(hint.for_month(month) for hint in hints):
                # 年の手がかりがあって曜日だけ合わないときは、曜日の側の書き違い（士幌町「令和元年…9月13日(木曜日)」）。
                year = year_by_weekday(month, day, weekday, text, limit)
        if shaky_digits and not weekday and named != (month, day):
            if (month, day) not in {(m, d) for _, m, d in _six_digit_days(path)}:
                return None
        if year and not others:
            # 会議録の側にも書き間違いがある（更別村の表紙は 1 年ずれている）。曜日が合うか、
            # 見出し・URL・一覧のどれかと年が合うものだけを確かとする。
            backed = bool(weekday) or any(hint.for_month(month) == year for hint in hints)
            strong = mention.strength >= NUMBERED or (mention.line < 6 and bool(weekday and mention.year))
            rule = f"body{mention.strength}" + ("" if mention.year else "+year")
            return accept(year, month, day, rule, backed and strong, mention.line)
    if mention is not None and named is None:
        return None

    dated = {(m.month, m.day) for m in mentions if m.strength >= NAMED or m.year or m.weekday}
    if named is not None and dated and named not in {(m.month, m.day) for m in mentions}:
        # 題名と本文が食い違う（小野町の題名「2月5日」は 令和2年5月12日 の会議）。どちらとも決めない。
        return None
    if named is not None:
        # 題名の月日は、その会議録が何日の分かをじかに指す。年だけを外から補う。
        month, day = named
        same = [mention for mention in mentions if (mention.month, mention.day) == named]
        weekday = next((mention.weekday for mention in same if mention.weekday), "") or _weekday_of_day(head, day)
        year = resolve_year(month, day, weekday, hints)
        if year is not None:
            return accept(year, month, day, "title+year")
        # 「招集年月日 平成28年6月28日（水）」（知立市。火曜の書き違い）も、題名の月日と同じ日なら年の裏付けになる。
        written = {
            _written_year(match)
            for line in head
            for match in _DAY_RE.finditer(line)
            if (int(match.group("month")), int(match.group("day"))) == named
        } - {None}
        if len(written) == 1 and any(hint.for_month(month) in written for hint in hints):
            return accept(written.pop(), month, day, "title+year")
        for two_digits, url_month, url_day in _six_digit_days(path):
            if (url_month, url_day) != named:
                continue
            years = [
                value
                for value in _six_digit_years(two_digits, text)
                if 1980 <= value <= limit.year and (not weekday or _weekday_is(value, month, day, weekday))
            ]
            if len(years) == 1:
                return accept(years[0], month, day, "title+url")
        return None

    if mentions or session_days(_with_later_headings(lines, text))[1]:
        return None
    # 本文にも題名にも月日が無い。URL の 6 桁を、年ラベルと月の両方が裏付けるときだけ読む。
    months = {int(value) for value in re.findall(r"(?<!\d)(\d{1,2})月", squeeze(f"{title} {meeting_name}"))}
    months |= {int(match.group(2)) for match in _URL_YEAR_MONTH_RE.finditer(path)}
    for two_digits, month, day in _six_digit_days(path):
        if month not in months:
            continue
        for year in _six_digit_years(two_digits, text):
            if any(hint.for_month(month) == year for hint in hints):
                return accept(year, month, day, "url+year")
    return None


# その日付が会議の日ではないと、ことばが言い切っているもの。告示・閉会・決裁の日、人口や在籍の基準日、
# 条例を施行する日、任期の切れる日。
_NEVER_LEAD_RE = re.compile(
    r"(?:告示(?:年月日|日)?|閉会(?:日時?|年月日)?|散会(?:日時?|年月日)?|閉議|公布|施行(?:期)?日(?:[はをが、]|1,?)*|附則.{0,20}|決裁(?:期日|日)?|更新日?|発行日?|掲載日?"
    r"|作成日?|任期.{0,8}|昨年|前年|去る|さる|昨日|前回)[(:]*$"
)
_NEVER_TRAIL_RE = re.compile(
    r"^(?:\([月火水木金土日](?:曜日?)?\))?(?:現在|時点|付け?|をもっ|以降|以前|まで|告示|閉会|散会|公布|に?施行|から(?:の)?(?:施行|適用|開)|(?:から|より)施行|適用|発行|更新|掲載|に?発生|満了)"
)
_TODAY_LEAD_RE = re.compile(r"(?:本日|今日|きょう)は?[、,(]*$")


def is_another_day(held_on: str, text: str, *, title: str = "", source: str = "") -> bool:
    """読めている開催日が、本文では会議の日ではない日付としてしか出てこないか。

    取得時に、本文で最初に見つかった年月日を開催日にした会議録がある（境町の一般質問が「平成27年9月9日に
    発生しました関東・東北豪雨」、下川町が条例の施行日 2016-01-01、上富良野町が決裁の日、2026-12-25）。
    題名・URL（`source`）・本文の見出しのどれかがその日を会議の日として書いていれば、そのまま信じる。
    本文にまったく出てこない日は、一覧の頁から読んだものなので疑わない。
    """
    day = date.fromisoformat(held_on)
    if re.search(rf"(?<!\d)0?{day.month}[月.\-_/]0?{day.day}(?!\d)|{day.month:02d}{day.day:02d}", squeeze(f"{title} {source}")):
        return False
    lines = body_lines(str(text or "")[:_SCAN_CHARS])
    seen = False
    for index, line in enumerate(lines):
        if f"{day.day}日" not in line:
            continue
        for match in _DAY_RE.finditer(line):
            if (int(match.group("month")), int(match.group("day"))) != (day.month, day.day):
                continue
            if _written_year(match) not in (None, day.year):
                continue
            lead, trail = line[: match.start()], line[match.end() :]
            seen = True
            if lead.strip("(〔[") == "" and index and re.search(r"(?:告示|閉会|散会|決裁|発行|更新|掲載|作成)(?:年月)?日?時?[:(]*$", lines[index - 1]):
                continue
            if _TODAY_LEAD_RE.search(lead):
                return False
            if _NEVER_LEAD_RE.search(lead) or _NEVER_TRAIL_RE.match(trail):
                continue
            if index >= _SPOKEN_FROM_LINE and (_NOT_DAY_LEAD_RE.search(lead) or _NOT_DAY_TRAIL_RE.match(trail)):
                continue
            return False
    if not seen:
        # PDF は「平成28年1⏎月1日から施行される」と、日付の途中で折り返す（和歌山県美浜町）。
        joined = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or "")[:_SCAN_CHARS]))
        spots = list(re.finditer(rf"(?<!\d)0?{day.month}月0?{day.day}日", joined))
        if not spots or not all(
            _NEVER_LEAD_RE.search(joined[max(0, spot.start() - 24) : spot.start()])
            or _NEVER_TRAIL_RE.match(joined[spot.end() : spot.end() + 16])
            for spot in spots
        ):
            return False
    # 頭に無くても、後ろに「３月５日午前10時開議」と書いてあれば会議の日である。
    rest = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or "")[_SCAN_CHARS:]))
    return not re.search(rf"(?<!\d){day.month}月{day.day}日(?:\([月火水木金土日](?:曜日?)?\))?(?:午[前後]|\d{{1,2}}時|開議|開会)", rest)


_DAY_WEEKDAY_RE = re.compile(r"(?<!\d)(\d{1,2})日\(([月火水木金土日])曜?日?\)")


def _weekday_of_day(lines: Iterable[str], day: int) -> str:
    """「９日（火曜日）」のように、月の抜けた日付に付いた曜日。"""
    found = {
        match.group(2)
        for line in lines
        for match in _DAY_WEEKDAY_RE.finditer(line)
        if int(match.group(1)) == day
    }
    return found.pop() if len(found) == 1 else ""
