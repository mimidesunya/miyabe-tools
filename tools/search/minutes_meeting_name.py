"""会議録の会議名を、年だけ・日付だけ・画面の言葉のときに補う。

保存ファイルの 2 行目は、取得元によって会議名のことも年ラベルのことも画面の言葉のこともある。
新潟市・世田谷区など gijiroku.com は「06月22日-05号／令和4年」と並ぶので会議名が「令和4年」だけになり
（2026-12-25 に 177 自治体、67,226 件）、神戸市・桑名市など dbsr は「01月13日－本文／全ての」と並ぶので
「01月13日」になっていた（115 自治体、38,405 件）。会議の名前は、本文の頭・一覧の行・保存先の
ディレクトリのどれかに書いてある。**書いてある名前だけを使い、組み立てない。**
"""

from __future__ import annotations

import re
import unicodedata


_YEAR_RE = re.compile(r"(?:明治|大正|昭和|平成|令和)(?:元|\d{1,2})年?度?|(?<!\d)(?:18|19|20)\d{2}年?度?")


def is_year_only(name: str | None) -> bool:
    """「令和4年」「平成２９年」「平成31年・令和元年」「令和元〔平成31〕年」「2022年度」か。"""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(name or "")))
    if not _YEAR_RE.search(text):
        return False
    return re.sub(r"[年度・_/()〔〕\[\]~〜～\-―、,.]+", "", _YEAR_RE.sub("", text)) == ""


# 画面の言葉とファイルの種類。どれも会議の名前ではない。
# 「表示する」（飯綱町）「PDF資料」（由仁町）「全ページ・一括表示」（壱岐市）「PDFの一括」（奥尻町）も同じ。
_SCREEN_WORDS = (
    r"(?:会議録|議事録|会議記録|本会議録|本文|全文|トップページ|全ての|全て|不明|一覧|PDF資料|PDFの一括|PDF|pdf"
    r"|表示する|閲覧する|目次|全ページ|一括(?:表示|ダウンロード)?|ダウンロード)"
)
# 目次から拾った議事日程の行。「〇日程第１会議録署名議員の指名 ···· ５頁」（五所川原市ほか 56 自治体、780 件）。
_AGENDA_LINE_RE = re.compile(r"会議録署名(?:議員|委員|人)?の?(?:指名|選任)")
_FILE_NOTE_RE = re.compile(r"[\[(]?(?:PDF)?[^\[\]()]{0,8}?\d[\d,.]*[ ]?[KMkm]B[\])]?|[\[(]PDF[^\[\]()]*[\])]|\.pdf$")
_DAY_RE = re.compile(
    r"(?:(?:明治|大正|昭和|平成|令和)(?:元|\d{1,2})年|(?:18|19|20)\d{2}年)?\d{1,2}月\d{1,2}日(?:\([月火水木金土日](?:曜日?)?\)|[月火水木金土日]曜日?)?"
)
_DAY_NOTE_RE = re.compile(r"議事日程|日程|第?\d{1,3}(?:号|日目?)|初日|最終日|開催|目次|分$|[\-－―ー・_/、,.()\[\]〔〕◆●■○◎]")
_MEETING_LIKE_RE = re.compile(r"会議(?!録|記録)|委員会|定例|臨時|協議会|審査会|部会|懇談会|分科会|議会|総会")


def name_weakness(name: str | None) -> str:
    """会議名として使えない値の種類。使えるなら空文字。

    year（令和4年）・day（03月03日、12月6日会議録 [PDF]）・word（全ての、トップページ）は、名前が見つからなければ
    空にする。note（3月10日（一般質問）、議事日程第1号）は、見つかったときだけ置き換える。
    """
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(name or "")))
    if text == "":
        return "empty"
    if is_year_only(text):
        return "year"
    if _AGENDA_LINE_RE.search(text):
        return "word"
    text = _FILE_NOTE_RE.sub("", text)
    if re.sub(rf"{_SCREEN_WORDS}|[◆●■○◎・\[\]()【】]", "", text) == "":
        return "word"
    if re.fullmatch(r"[年度()/]*\d{1,2}月分?", _YEAR_RE.sub("", text)):
        # 奥尻町「2018（平成30）年5月」
        return "note"
    rest = _DAY_RE.sub("", text)
    if re.sub(rf"{_SCREEN_WORDS}", "", _DAY_NOTE_RE.sub("", rest)) == "":
        return "day" if rest != text and "日程" not in rest else "note"
    if rest != text and _DAY_RE.match(text) and not _MEETING_LIKE_RE.search(rest):
        return "note"
    return ""


# 会議の名前の終わりになる言葉。
_MEETING_WORD = (
    r"(?:定例会議?|臨時会議?|定例議会|臨時議会|本会議|\d{1,2}月(?:定例|臨時)?(?:議会|会議)|全員協議会|協議会|委員会|分科会"
    r"|審査会|懇談会|通常会議|代表者会議|委員長会議"
    # 須恵町「令和７年第１回（定例）須恵町議会会議録」、飯塚市「令和７年第５回飯塚市議会会議録第１号」
    r"|第\d+回[ ]?(?:[（(](?:定例|臨時)[)）][ ]?)?[^ 0-9０-９、。（）()]{1,8}[都道府県市区町村]議会)"
)
_PAREN = r"(?:[ 　]*[（(〔][^（）()〔〕]{1,30}[)）〕])"
# 会議名のあとに続いてよいもの。続きがこれ以外なら、文や議案の名前である。
_REST = (
    r"[ 　\-－―–—・:：]*(?:$|(?:の)?(?:会議録|議事録|記録|会議記録|審査記録|会議結果|会議概要|会議要録|目[ 　]*次|議事日程|会期日程|一般質問"
    r"|[（(〔\[｜|」]|第[ 　]*[\d一二三四五六七八九十]+|\d{1,2}[月日/]|初日|最終日))"
)
_NAME_RE = re.compile(
    rf"^(?P<name>[^。「」『』|｜]{{0,60}}?{_MEETING_WORD}(?!の|で|に|を|は|が|と|へ|会(?!議録|議記録|議結果|議概要|議要録)|長|録|報告|事務){_PAREN}?)(?={_REST})"
)
_DATE_PAREN_RE = re.compile(r"[ 　]*[（(〔][^（）()〔〕]*(?:\d{1,2}月|\d日目?|第\d+号|号)[^（）()〔〕]*[)）〕]$")
# 名前ではなく、手続きや案内の行。
_NOT_NAME_RE = re.compile(r"招集|告示|傍聴|公開|お知らせ|ください|ました|します|について|に関する(?!.{0,20}(?:委員会|協議会))|提出|付託|議案第|報告第|日程第|資料|だより|広報|名簿|検索"
    # 日程表の行（香美町「3月5日火9:00 全員協議会」）・様式の見出し（和水町「４．会議の区別臨時会」）・連絡先
    r"|\d時|\d[:：]\d|\d日?[ ]?[（(]?[月火水木金土日][）)]?[ ]?(?:午[前後]|本会議|[○◯〇])|^\d{1,2}日?[ ]?[（(]?[火水木金土]|区別|[@＠]|[ではをが]、"
    # 栗山町の議会だより「議会が住民に信頼され民主的なまちづくり…」
    r"|議会[がは]"
    # 議会の会議ではないもの（答弁者の所属・ほかの機関の名前）
    r"|(?:選挙管理|教育|農業|監査|公平)委員会$")
# 発言や説明の文の切れ端（厚沢部町「委員長ただいまの出席委員数は９名であり 、 … 特別委員会」）と、頭の欠けた名前
# （周防大島町「報編集特別委員会」、平群町「会定例会」）、どの委員会か分からないもの（奥尻町「特別委員会」）。
_SENTENCE_RE = re.compile(
    # 松前町「12定例会12定例会」
    r"^(.{3,})\1$|"
    r"[ではをがりしに]、|ただいま|ので|であり|まして|ました|ます|です|君[)）]|(?:委員長|議長)[(（]|、.*、"
    # 松前町（愛媛）「かく収集できるよう２つの常任委員会」
    r"|できる|つの(?:常任|特別)"
    r"|^(?:会(?!派|計|社|議)|報編集|0|(?:定例会|臨時会)(?:定例会|臨時会)|(?:特別|常任)?委員会$)"
)
# ここから先は会議の中身で、会議の名前は出ない。
_BODY_STARTS_RE = re.compile(r"^(?:議事日程|出席(?:議員|委員|者)|応招|開議|本日の会議|日程第|[○◯〇◎])")
_HEADER_RE = re.compile(r"^(?:出典|原典(?:URL)?|Source URL|List URL|開催日|Held-On)\s*[:：]", re.I)
_RULE_RE = re.compile(r"^[\s\-_=─━―－—*＊・.…|｜]+$")
_HEAD_LINES = 14


# 見出しが無く、議長の開会の言葉や招集の告示にだけ名前がある会議録。朝倉市「これより平成24年第３回朝倉市議会臨時会を
# 開会し」、ときがわ町「平成２７年第３回ときがわ町議会定例会を下記のとおり招集する」。回数の書かれたものだけを使う。
_SPOKEN_RE = re.compile(
    r"((?:(?:平成|令和|昭和)(?:元|\d{1,2})年)?第\d{1,3}回(?:\([^()]{1,12}\))?[^。、「」()\d]{0,16}(?:定例会|臨時会))(?:\([^()]{1,12}\))?を、?(?:次の|下記の|開会|開議|再開|開催|招集)"
)


def _tidy(value: str) -> str:
    """空白をそろえる。「札　幌　市　議　会」のように 1 字ずつ空けた行は詰める。"""
    text = re.sub(r"[ \t\u3000\xa0]+", " ", str(value or "")).strip()
    parts = text.split(" ")
    if len(parts) >= 5 and sum(1 for part in parts if len(part) == 1) >= len(parts) * 0.7:
        return "".join(parts)
    return text


def meeting_name_in(line: str) -> str:
    """1 行から会議の名前を取り出す。「平成２８年第４回定例会会議録（第２号）」は 平成２８年第４回定例会。"""
    text = re.sub(r"^[\s\-－―–—・○◯〇◎●◇◆■□【『「]+", "", _tidy(line))
    # 南さつま市「第２回南さつま市議会＜定例会＞会議録」、笠置町「令和７年第４回（定例会）」
    text = re.sub(r"[＜<〈](定例会|臨時会)[＞>〉]|(?<=回)[（(](定例会|臨時会)[)）]", lambda m: m.group(1) or m.group(2), text)
    # 小城市「小城市議会会議録：平成25年小城市議会（８月）第３回臨時会」
    text = re.sub(r"^[^ :：]{2,12}議会会議録[:：][ ]?", "", text)
    # 郡上市「１．令和４年第２回郡上市議会臨時会議事日程」
    text = re.sub(r"^[\d０-９]{1,2}[.．、)）][ ]?(?=\D)", "", text)
    match = _NAME_RE.match(text)
    if match is None:
        return ""
    name = _DATE_PAREN_RE.sub("", match.group("name")).strip(" -－―–—・")
    name = re.sub(r"^(?:[（(]?[\d一二三四五六七八九十]+[)）．.、][ ]?)?(?:会議)?名[ ]?称[ :：]*", "", name)
    # 壱岐市・土佐清水市「令和７年壱岐市議会定例会９月会議会議録」は、９月会議までが会議の名前。
    month_meeting = re.match(r"[ ]*[\d０-９]{1,2}[ ]?月(?:定例|臨時)?会議(?!録)", text[match.end("name") :])
    if month_meeting and name == match.group("name"):
        name += month_meeting.group(0).strip()
    if name.count("（") + name.count("(") > name.count("）") + name.count(")"):
        # 太良町「令和元年第６回太良町議会 （ 定例会第２日 ）」
        name = re.sub(r"[ ]*[（(][ ]*", " ", name)
    if _SENTENCE_RE.search(re.sub(r"\s+", "", unicodedata.normalize("NFKC", name))):
        return ""
    if len(name) < 4 or name_weakness(name) or _NOT_NAME_RE.search(unicodedata.normalize("NFKC", name)) or re.match(r"\d+回", name):
        return ""
    return name


def _paired_heading(lines: list[str], title: str) -> str:
    """gijiroku.com の本文は「会議名－題名」「会議名」の 2 行で始まる。後ろの行が会議の名前。"""
    for first, second in zip(lines, lines[1:]):
        if len(second) >= 3 and first.startswith(second) and re.match(r"\s*[－\-|｜―]", first[len(second) :]):
            if not name_weakness(second) and second != title:
                return second
    return ""


# dbsr の文書の見出し。神戸市「令和３年未来都市創造に関する特別委員会　本文」、碧南市
# 「2015年12月08日：平成27年第６回定例会（第４日）　　本文」、南房総市「文書閲覧 平成26年第２回定例会（第４号） 本文 |」。
_DOCUMENT_HEADING_RE = re.compile(
    r"^(?:文書閲覧[ ]*)?(?:\d{4}年[ ]*\d{1,2}月[ ]*\d{1,2}日[ ]*(?:[（(].[)）])?[ ]*[:：][ ]*)?(?P<name>[^。|｜]{2,80}?)[ ]*本文(?:[ ]*[（(][^（）()]*[)）])?[ |｜]*$"
)
_DOCUMENT_NOTE_RE = re.compile(
    r"[ ]*(?:[（(〔［\[][^（）()〔〕［］\[\]]*(?:\d{1,2}月[ ]*\d{1,2}日|\d日目?|号|初日|最終日)[^（）()〔〕［］\[\]]*[)）〕］\]]|(?:議事)?日程第?\d+号?|第\d+(?:号|日目?)|[－\-]\d{1,2})$"
)


def _document_heading(lines: list[str]) -> str:
    for line in lines[:10]:
        match = _DOCUMENT_HEADING_RE.match(line)
        if match is None:
            continue
        name = match.group("name").strip()
        while _DOCUMENT_NOTE_RE.search(name):
            name = _DOCUMENT_NOTE_RE.sub("", name).strip()
        if len(name) >= 3 and not name_weakness(name):
            return name
    return ""


def _usable(value: str, title: str) -> str:
    """一覧の会議名や保存先のディレクトリ名。「文教常任」「決算」のような短い種別名もそのまま使う。"""
    text = re.sub(r"[－―\-]\s*(?:\d{1,2}月\s*\d{1,2}日.*|\d{1,2})$", "", _tidy(value)).strip()
    # 一覧の会議名が空の行は、照合の表に「None」と入っている（安八町）。
    if text in ("その他", "None", _tidy(title)) or name_weakness(text):
        return ""
    return text


def fill_meeting_name(
    name: str | None, *, title: str = "", text: str = "", hint: str | None = None, meeting_dir: str = ""
) -> str | None:
    """会議名が空・年だけ・日付だけ・画面の言葉のとき、書いてある会議名で補う。どこにも無ければ None。

    ほかの会議名は変えない。照合に使う会議名（`extract_meeting_name`）とは別で、公開する値だけに使う。
    """
    weakness = name_weakness(name)
    if weakness == "":
        return name
    return _written_name(title, text, hint, meeting_dir) or (name if weakness == "note" else None)


def _written_name(title: str, text: str, hint: str | None, meeting_dir: str) -> str:
    raw = [line for line in (_tidy(value) for value in str(text or "")[:4000].split("\n")) if line and not _RULE_RE.match(line)]
    # 保存ファイルの頭には題名・年・一覧の見出しと原典の URL が付いている。会津坂下町は一覧の見出しに
    # ほかの会議（第4回臨時会）が入るので、本文の側に回数や年の書かれた名前があれば、そちらを先に採る。
    start = max((index + 1 for index, line in enumerate(raw[:14]) if _HEADER_RE.match(line)), default=0)
    listed = [line for line in raw[:start] if not _HEADER_RE.match(line)]
    lines = raw[start : start + _HEAD_LINES]
    found = _paired_heading(lines, _tidy(title)) or _document_heading(lines)
    if found:
        return found
    named: list[str] = []
    for line in lines:
        if _BODY_STARTS_RE.match(line):
            break
        named.append(meeting_name_in(line))
    numbered = [name for name in named if re.search(r"年|第[ ]?\d+回|\d月", name)]
    if numbered:
        return numbered[0]
    for name in [meeting_name_in(line) for line in listed] + named:
        if name:
            return name
    spoken = _SPOKEN_RE.search(re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or "")[:4000])))
    if spoken:
        return spoken.group(1)
    return meeting_name_in(title) or _usable(hint or "", title) or _usable(meeting_dir, title)


# 見出しの行をそのまま題名にしてよい、会議名のあとの続き。「会議録（第２号）」「一般質問【髙田浩樹議員】」。
_HEADING_TAIL_RE = re.compile(
    r"(?:[ ]*(?:の?会議録|議事録|会議記録|記録|一般質問|第?[\d０-９]+(?:号|日目?)|[（(〔【\[][^（）()〔〕【】\[\]]{1,30}[)）〕】\]]))*[ ]*"
)


_LEADING_DAY_RE = re.compile(r"^([0-9０-９]{1,2})月([0-9０-９]{1,2})日[ 　]*(?=[^ 　])")


def year_month_written_as_day(title: str, held_on: str | None) -> str:
    """「2月10日議案の上程」が令和2年10月の会議なら、「令和2年10月 議案の上程」と言い直す。

    小野町は「2.10議案の上程」（2 年 10 月）のつもりの行が、月日の形で載っている
    （2020-10-19 の会議の題名が「2月10日…」）。月日として合っている題名には触らない。
    """
    match = _LEADING_DAY_RE.match(title)
    parts = re.match(r"(\d{4})-(\d{2})-(\d{2})", str(held_on or ""))
    if not match or not parts:
        return title
    first, second = (int(unicodedata.normalize("NFKC", value)) for value in match.groups())
    year, month, day = (int(value) for value in parts.groups())
    if (first, second) == (month, day):
        return title
    for era, base in (("令和", 2018), ("平成", 1988)):
        if (first, second) == (year - base, month):
            return f"{era}{first}年{second}月 {title[match.end():]}"
    return title


def readable_title(
    title: str, *, meeting_name: str | None, text: str, saved_title: str = "", held_on: str | None = None
) -> str:
    """公開する題名が「会議録」「表示する」や目次の行だけのとき、本文の見出しか会議名で言い直す。

    釧路町は 224 件の題名が「会議録」、五所川原市は 178 件が「〇日程第１会議録署名議員の指名 ···· ５頁」だった。
    見出しにも会議名にも名前が無ければ、元の題名のまま。目次の行のときは、保存名（`saved_title`）へ戻す。
    """
    title = year_month_written_as_day(title, held_on)
    if name_weakness(title) != "word":
        return title
    raw = [_tidy(line) for line in str(text or "")[:4000].split("\n")]
    start = max((index + 1 for index, line in enumerate(raw[:14]) if _HEADER_RE.match(line)), default=0)
    for line in [line for line in raw[start:] if line][:_HEAD_LINES]:
        name = meeting_name_in(line)
        if len(line) <= 60 and re.search(r"年|第[ ]?\d+回", unicodedata.normalize("NFKC", name)):
            tail = line.partition(name)[2]
            return name + tail.rstrip() if _HEADING_TAIL_RE.fullmatch(tail) else name
    if meeting_name and name_weakness(meeting_name) == "":
        return meeting_name
    if _AGENDA_LINE_RE.search(title) and saved_title and not _AGENDA_LINE_RE.search(saved_title):
        # 五所川原市「会議録 (300KB)」、大館市「第１日目（404KB）」
        return re.sub(r"[ ]*[\[(（［][^\[\](（)）［］]*(?:[KMkm]B|PDF|pdf)[^\[\](（)）［］]*[\])）］]|\.pdf$", "", saved_title).strip() or title
    return title
