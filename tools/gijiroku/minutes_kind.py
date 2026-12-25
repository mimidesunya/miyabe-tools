"""会議録として公開してよいかを、題名と本文から判定する。

独自スクレイパは議会サイト上の PDF を選別せず拾う。議案・資料・広報・表紙が
会議録の席を占めると、取れていないのではなく別の文書が正しい名前で出る。
判定をスクレイパに閉じると既に索引された分は残るので、索引側の
`classify_doc_type` からも呼べる純粋関数として置く。
"""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from urllib.parse import urlsplit


FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")
ERA_BASE_YEAR = {"昭和": 1925, "平成": 1988, "令和": 2018}
WEEKDAY_INDEX = {"月": 0, "火": 1, "水": 2, "木": 3, "金": 4, "土": 5, "日": 6}
# 年ラベルと 2 年以上ずれる開催日は、OCR の「６／７→９」か別文書の期限である。
YEAR_LABEL_GAP = 2

# 表紙・目次・資料は static-kaigiroku-dir が既に落としている。独自スクレイパにも
# 同じ種類の判定が要る。案件N・議会だよりは会議録の題名にはならない。
SKIP_LABEL_RE = re.compile(
    r"^(?:"
    # 「令和4年第1回熊野町議会定例会（目次）」（熊野町）は閉じ括弧で終わる。
    r".*目次[）)]?(?:\s*[\[［【].*[\]］】])?"
    r"|表紙|扉|奥付|索引"
    r"|資料(?:[①-⑳\d０-９一二三四五六七八九十]+)?"
    r"(?:\s*[（(].*[）)])?"
    # 「案件1」だけでなく「案件1_補足資料」「案件2-2」「報告事項1-5」もある。
    # 番号のあとに枝番や添え名が付いても、会議録ではなく資料である。
    r"|案件\s*[0-9０-９一二三四五六七八九十]+号?(?:[-‐－_.・][^\s]*)?"
    r"|報告(?:事項)?\s*[0-9０-９一二三四五六七八九十]+号?(?:[-‐－_.・][^\s]*)?"
    r"|議案概要"
    # 議会サイトには会議録と並んで、意見書・出席者一覧・議員名簿・
    # 一般質問の一覧が置いてある。題名がそれだけなら会議録ではない。
    # 「意見書について審議した委員会記録」のような長い題名は落とさない。
    r"|(?:.*意見書(?:案)?(?:一覧|集)?)"
    r"|(?:.*出席者?一覧(?:表)?)"
    r"|(?:.*議員名簿)"
    r"|(?:.*一般質問(?:事項)?一覧(?:表)?)"
    r"|(?:.*質問(?:者|事項)一覧(?:表)?)"
    r"|(?:.*議案付託一覧(?:表)?)"
    # 「○○一覧表」は会議の記録ではなく、その会議に付いた資料である。
    # 会議録が「一覧表」で終わる題名になることはない。
    r"|(?:.+一覧表)"
    # 飯塚市を取り直したあとも会議録の席に残っていたもの。会議に付いた
    # 書類であって、会議の記録ではない。
    r"|(?:.*会期日程(?:表)?)"
    r"|(?:.*請願(?:書|文書表))"
    r"|(?:.*陳情(?:書|文書表))"
    r"|(?:.*議案一覧(?:表)?)"
    # 会議録の隣に必ず並ぶ添え物。高千穂町・小野町・坂城町では、これらが
    # 会議録と同じ一覧に並んでいて、本文として保存されていた。
    r"|(?:.*議案件名(?:一覧)?)"
    r"|(?:.*審議結果(?:一覧)?(?:表)?)"
    r"|(?:.*議決結果(?:一覧)?(?:表)?)"
    r"|(?:.*採決結果(?:一覧)?(?:表)?)"
    r"|(?:.*付託表)"
    # 「03月12日－名簿」「議事日程・名簿」「３月定例会議決結果一覧」も
    # 会議の記録ではない。本番で「名簿」で終わる題名が 2,624 件、
    # 「一覧」で終わるものが 746 件あった。
    r"|(?:.*名簿)"
    r"|(?:.*(?:議決|審査|質問|採決)(?:結果)?一覧)"
    # 「議事日程・本文」は議事日程から始まる会議録そのもの（勝浦市 270 件）。
    # 後ろに本文・会議録が続く形は落とさず、本文で判定する。
    r"|(?:.*議事日程(?:・(?![^\s]*(?:本文|会議録|議事録))[^\s]*)?)"
    r"|(?:.*請願(?:・|、)?陳情一覧(?:表)?)"
    r")$"
)
COVER_IN_TITLE_RE = re.compile(r"表紙")
# 「議会広報広聴委員会」（江別市）「議会だより編集特別委員会」は会議の名前。
NEWSLETTER_RE = re.compile(r"(?:議会だより|議会広報)(?!\S{0,12}(?:委員会|協議会|部会))")
# 「広報広聴委員会会議録」は会議録。題名が広報そのものだけを落とす。
PUBLICITY_ONLY_RE = re.compile(r"^広報(?:紙|誌)?(?:\s|[第0-9０-９]|$)")
# 汎用 PDF の取得元で、会議録と同じ一覧に並んでいた会議の添え物。題名の後ろに
# 「（ＰＤＦ：42ＫＢ）」「(令和２年１１月２７日閉会).pdf」「【ＮＥＷ】」が付くので
# 全体一致ではなく語で探す。会議録の題名にはならない語だけを並べる。
# 直島町の日程表・審議内容、赤井川村の「第４回定例会結果」、村田町の
# 「一般質問項目」「開催予定表」、中標津町の「議会概要」、青木村の「議会報９３号」、
# 丹波山村の「No.3 平成３０年 １月発行」（議会だより）が会議録として公開されていた。
# 「一般質問」だけの題名は gijiroku.com などで本物の会議録の日の名前なので落とさない。
# 菊陽町の「8月臨時会会議結果」（議決の一覧の RTF）も会議の結果であって記録ではない。
NON_MINUTES_TITLE_RE = re.compile(
    r"日程表|予定表|審議内容"
    r"|(?:定例会|臨時会)(?:の)?(?:議決|審議|会議)?結果"
    r"|一般質問(?:通告)?(?:項目|一覧|通告)"
    r"|議会概要|諸般の報告|予算編成の内容"
    r"|議会報\s*(?:第|No|NO|№|Vol|[0-9０-９])"
    r"|議会のうごき"
    r"|[0-9０-９]\s*月?\s*発行"
)
# 本文の冒頭が議会だよりを名乗っている。大鹿村は保存名が「会議録」のまま
# 48 件、中身は「大鹿村議会だより●第３4号」だった。丹波山村は「議会」「だより」が
# 別の行に割れている。「議会だより編集委員会」の会議録は落とさない。
NEWSLETTER_BODY_RE = re.compile(r"議会だより|議会便り|ぎかいだより|議会報(?:第|No|NO|№|Vol|[0-9０-９])|議会のうごき")
NEWSLETTER_ISSUE_RE = re.compile(r"(?:No|NO|№|Vol)\.?[0-9０-９]+")
# 会議が開かれた記録にしか出てこない語。議会だよりにも「開会」「委員長」は出るので、
# 会議録と議会だよりを分けるときはこちらだけを見る。
COMMITTEE_MINUTES_LINE_RE = re.compile(r"^\S{2,30}(?:委員会|協議会)(?:会議録|会議記録|議事録|記録)$")
MINUTES_ONLY_MARKERS = ("出席議員", "欠席議員", "会議録署名", "これより会議を開", "出席委員", "欠席委員")
# 会議の添え物（日程表・結果・通告一覧）が本文の冒頭で名乗る語。
# 菊陽町の会議結果は「４　議決件数　５件」「５　議決の状況」で始まり、
# 「会議結果」の見出しは本文に出てこない。
AGENDA_BODY_RE = re.compile(
    r"日程表|予定表|議事日程|会期日程|審議結果|議決結果|議決事項|議決件数|議決の状況"
    r"|(?:定例会|臨時会)(?:の)?結果"
    r"|一般質問(?:通告)?(?:項目|一覧)|通告一覧"
)
# 添え物は短い。会議録は 1 日分でも数千字になる。
AGENDA_BODY_MAX_LENGTH = 3000
# 発言者の行。「○議長（山田太郎君）」「◎町長（佐藤）」「◆３番（鈴木議員）」。
# 直島町の日程表は「〇令和４年第２回定例会 日程表」と行頭に〇を使うので、
# 記号だけでなく役職か「君」を求める。
SPEAKER_LINE_RE = re.compile(
    r"^[○◯〇◎●◆◇□■△▲☆★]?\s*[^\s]{0,20}?"
    r"(?:議長|委員長|議員|委員|町長|市長|村長|区長|知事|課長|部長|局長|室長|参事|教育長|管理者|事務局長)"
    r"\s*[（(]"
    r"|君\s*[）)]"
    r"|^[○◯〇◎●◆]\s*[0-9０-９]+\s*番"
)
# 本文の行のうち、保存時に付けた見出し（`出典:` など）は中身ではない。
META_LINE_RE = re.compile(r"^(?:出典|開催日|Held-On|Source URL)\s*[:：]")
# 会議が始まった時刻の行。「午前10時35分　開会」「午前１０時０分開議」。
# gijiroku.com は 1 日の会議録を頁で割るので、議事日程だけの頁（藤沢市 P.55・
# 蕨市の議事日程の頁）がある。そこには開会の時刻か出席議員の欄が必ずある。
MEETING_OPENED_RE = re.compile(r"午[前後][0-9０-９]+時(?:[0-9０-９]+分)?(?:開会|開議|再開)")
# 議長が議事を進める言い回し。厚岸町の会議録は発言者を「議長ただいまより…」と
# かっこ無しで書くので、発言者の行としては拾えない。
MEETING_PROCEEDING_RE = re.compile(
    r"会議を開きます|(?:開会|開議|続会|再開|休憩|散会|延会|閉会)いたします|ここに署名する"
    r"|(?:開会|開議|休憩|再開|散会|延会|閉会)時刻"
)
# 農業委員会などの行政委員会の議事録は議会の会議録ではない（南富良野町）。
NON_ASSEMBLY_BODY_RE = re.compile(r"農業委員会(?:総会|定例総会|臨時総会)")
DIGIT_ONLY_RE = re.compile(r"^[0-9０-９]+$")
WEAK_TITLE_RE = re.compile(
    r"^(?:"
    r"[0-9０-９]+"
    r"|[0-9０-９]+日"
    r"|[0-9０-９]{1,2}月[0-9０-９]{1,2}日"
    r"|開議|開会|閉議|散会"
    r"|pdf|本文|詳細|会議録|議事録"
    # 保存名がリンク文言のままの取得元。会議の名前になっていないので、
    # 本文先頭が名乗っている会議名へ置き換える。本番で釧路町の「会議録」
    # 224 件、和木町の「初日」「最終日」、舟橋村の「招集告示」があった。
    r"|初日|最終日|中日|最終|議事日程"
    r"|招集告示|告示|会議録署名"
    r"|第[0-9０-９]{1,2}日(?:目)?"
    r")(?:-[0-9a-f]{6,})?$",
    re.IGNORECASE,
)
PDF_NOTE_RE = re.compile(
    r"\s*[\[\(（［【]\s*PDF(?:ファイル)?\s*[^\]\)）］】]*[\]\)）］】]\s*$",
    re.IGNORECASE,
)
PDF_FILE_NOTE_RE = re.compile(
    r"\s*[［\[(（]?\s*PDFファイル\s*[／/：:]\s*[^］\]）)]+[］\]）)]?\s*$",
    re.IGNORECASE,
)
SIZE_NOTE_RE = re.compile(
    r"\s*[（(][\d,.]+\s*(?:kb|mb|kbyte|mbyte|バイト)[）)]\s*$",
    re.IGNORECASE,
)

MINUTES_TITLE_HINTS = ("会議録", "議事録", "委員会記録", "審議録")
MINUTES_BODY_MARKERS = (
    "開議",
    "閉議",
    "散会",
    "出席議員",
    "欠席議員",
    "会議録署名",
    "議事日程",
    "会議に付した事件",
    "これより会議を開",
    # 委員会記録は本会議と語彙が違う。札幌市の常任委員会は「開　会」「閉　会」
    # 「委員長」しか無く、上の語がひとつも出ない。実データで 963 件がこの形で、
    # 本物の委員会記録を議案と読み違えていた。
    "開会",
    "閉会",
    "出席委員",
    "欠席委員",
    "委員長",
    "副委員長",
    "委員会記録",
    "会議録",
    "議事録",
    # 1 日分の本文のページだけを取る取得元（富山県の dbsr）は、出席議員や
    # 議事日程の一覧を持たない。「開議」しか当たらず、一般質問で議案に触れると
    # 議案と読まれて 325 日分が落ちていた（第75）。
    "本日の会議を開",
)
# 議長・委員長の発言の行（「◯議長（高野行雄君）」）。議案や資料には出ない。
_SPEECH_MARKER_RE = re.compile(r"[◯○〇◎]\s*(?:副?議長|副?委員長)\s*[（(]")
# 本文が「PDF をごらんください」だけの会議録がある。gijiroku.com の古い年で、
# 発言そのものは PDF の中にある。会議録として検索に載るが本文が無い。
# 本番で町田市 529 件・岩見沢市 212 件・港区 131 件（本文 120 字未満は全国 1,241）。
PDF_NOTICE_MARKERS = (
    "ＰＤＦファイルをごらんください",
    "PDFファイルをごらんください",
    "ＰＤＦファイルをご覧ください",
    "PDFファイルをご覧ください",
    "ＰＤＦをごらんください",
    "PDFをごらんください",
    # 取得元ごとに言い方が違う。完全一致の並びだけでは足りなかった
    # （岩見沢市 212 件・港区 131 件は別の言い方で残っていた）。
    "ＰＤＦファイルをご覧下さい",
    "PDFファイルをご覧下さい",
    "ＰＤＦファイルを御覧ください",
    "データを添付しています",
    "速記録のデータを添付",
    "添付ファイルをご覧",
    "添付ファイルをごらん",
    "下記のＰＤＦ",
    "下記のPDF",
    "【資料】",
)
# 会議が実際に開かれた手がかり。「会議録」のような文書の名前は、案内文にも
# 出てくるので含めない。
MEETING_HELD_MARKERS = (
    "開議",
    "閉議",
    "散会",
    "出席議員",
    "欠席議員",
    "会議録署名",
    "議事日程",
    "会議に付した事件",
    "これより会議を開",
    "開会",
    "閉会",
    "出席委員",
    "欠席委員",
    "委員長",
)
# 巻末資料・付録は会議の記録ではない。ただし本文に開議があるなら会議録である。
APPENDIX_ONLY_MARKERS = ("巻末資料", "巻末付録")
# 本文がこの長さに満たなければ、案内文や資料の見出しだけとみなす。
NOTICE_BODY_MAX_LENGTH = 400

BILL_OR_MATERIAL_MARKERS = (
    "議案第",
    "報告第",
    "専決処分",
    "提案理由",
    "予算書",
    "決算書",
    "事業計画",
    "別記様式",
    "議案概要",
    # 補正予算書の本文。坂祝町は議案の PDF を会議録の一覧に並べていた。
    "次に定めるところによる",
)

# 取得元は「令和４年（2022年）３月11日」と西暦を併記することがある。
# 「年」の直後に月を求めると、その括弧で切れて開催日が読めない。
_WESTERN_IN_PARENS = r"(?:\s*[（(]\s*(?:19|20)[\d０-９]{2}\s*年?\s*[）)])?"
ERA_DATE_RE = re.compile(
    r"(昭和|平成|令和)\s*([元\d０-９]+)\s*年" + _WESTERN_IN_PARENS + r"\s*"
    r"([\d０-９]{1,2})\s*月\s*"
    r"([\d０-９]{1,2})\s*日"
    r"(?:\s*[（(]?\s*([月火水木金土日])(?:曜日)?\s*[）)]?)?"
)
WESTERN_DATE_RE = re.compile(
    r"(19\d{2}|20\d{2})\s*年\s*"
    r"([\d０-９]{1,2})\s*月\s*"
    r"([\d０-９]{1,2})\s*日"
    r"(?:\s*[（(]?\s*([月火水木金土日])(?:曜日)?\s*[）)]?)?"
)
ISO_DATE_RE = re.compile(r"\b(19\d{2}|20\d{2})-(\d{2})-(\d{2})\b")
YEAR_LABEL_RE = re.compile(r"(昭和|平成|令和)\s*([元\d０-９]+)年")
# 原典ファイル名の R7_09_18 / R060912 は OCR を経由しない開催日の手がかり。
# 元号の頭文字はファイル名でも URL でも使われる。令和だけを見ていたので、
# 平成の `fileName=H160310A` が読めなかった（kensakusystem で 10,546 件）。
FILE_ERA_BASE_YEAR = {"R": ERA_BASE_YEAR["令和"], "H": ERA_BASE_YEAR["平成"], "S": ERA_BASE_YEAR["昭和"]}
ERA_FILE_DATE_RE = re.compile(
    r"(?:^|[=_\-/])([RHS])(\d{1,2})[_\-](\d{2})[_\-](\d{2})(?:[_\-.]|$)",
    re.IGNORECASE,
)
# ファイル名は西暦でも書かれる。`20240610.pdf` `2024-06-10.pdf` `2024.06.10.pdf`。
# 元号の形しか読んでいなかったので、これらでは題名との一致が効かなかった。
WESTERN_FILE_DATE_RE = re.compile(
    r"(?:^|[=_\-/.])((?:19|20)\d{2})[-_./]?(\d{2})[-_./]?(\d{2})(?![0-9])"
)
ERA_FILE_COMPACT_RE = re.compile(
    r"(?:^|[=_\-/])([RHS])(\d{2})(\d{2})(\d{2})(?:[A-Za-z_\-.]|$)",
    re.IGNORECASE,
)
# 元号の記号を付けずに `（010513）` と書く取得元がある。下田市の
# `会議録本文（010513）.pdf` は令和元年5月13日。6 桁の並びは議案番号にも
# 見えるので、**年ラベルの元号年と先頭 2 桁が一致するときだけ**日付として読む。
BARE_COMPACT_DATE_RE = re.compile(r"(?<![0-9])(\d{2})(\d{2})(\d{2})(?![0-9])")


# pypdf は、ToUnicode を持たない CID フォント（日本語 PDF の 90ms-RKSJ-H など）から
# Shift_JIS のバイト列をそのまま 1 バイト 1 文字として返す。保存すると本文が
# 文字化けしたまま索引され、日本語では二度と検索に当たらない。
# 小海町の `平 成 ２ ７ 年` は `½ ¬ Q V N` だった。
_LATIN1_SUPPLEMENT_RE = re.compile(r"[-ÿ]")


def repair_cp932_mojibake(text: str) -> str:
    """1 バイト文字として読まれた Shift_JIS を読み直す。直せないなら元のまま返す。

    保存ファイルは、スクレイパが日本語で `出典:` と題名を足してから PDF 本文を
    繋げている。全体をまとめて読み直そうとすると、日本語が 1 字でもあれば
    latin-1 へ戻せず、化けた本文が残る。**行ごとに見て、化けている行だけ直す。**
    """
    if text == "":
        return text
    lines = text.split("\n")
    repaired_lines: list[str] = []
    repaired_any = False
    for line in lines:
        fixed = _repair_line(line)
        if fixed != line:
            repaired_any = True
        repaired_lines.append(fixed)
    if not repaired_any:
        return text
    return "\n".join(repaired_lines)


def _repair_line(line: str) -> str:
    if line == "":
        return line
    latin1_count = len(_LATIN1_SUPPLEMENT_RE.findall(line))
    # 日本語の本文にラテン補助が 1 割も出ることはない。出るなら復号が誤っている。
    if latin1_count * 10 < len(line):
        return line
    try:
        repaired = line.encode("latin-1").decode("cp932")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return line
    # 直したつもりで壊さない。日本語が増えたときだけ採る。
    if _japanese_ratio(repaired) <= _japanese_ratio(line):
        return line
    return repaired


def _japanese_ratio(text: str) -> float:
    sample = text[:4000]
    if sample == "":
        return 0.0
    japanese = sum(
        1
        for ch in sample
        if "぀" <= ch <= "ヿ" or "一" <= ch <= "鿿" or "＀" <= ch <= "￯"
    )
    return japanese / len(sample)


# PDF から取り出した日付に康煕部首が混ざる（`平成20年12⽉4⽇` の `⽉` は
# U+2F49、`⽇` は U+2F47）。日付の正規表現は U+6708 の `月` しか見ないので、
# 開催日が読めない。清里町で 65 件あった。NFKC で普通の字へ寄せる。
def normalize_compatibility_forms(value: str) -> str:
    return unicodedata.normalize("NFKC", str(value or ""))


def normalize_space(value: str) -> str:
    value = html.unescape(str(value or "")).replace("\u200b", "")
    return re.sub(r"[ \t\r\n\u3000]+", " ", value).strip()


def to_ascii_digits(value: str) -> str:
    return str(value or "").translate(FULLWIDTH_DIGITS)


def japanese_year_to_int(value: str) -> int | None:
    raw = to_ascii_digits(value).strip()
    if raw == "元":
        return 1
    if raw.isdigit():
        return int(raw)
    return None


def era_to_gregorian(era: str, year_text: str) -> int | None:
    era_year = japanese_year_to_int(year_text)
    base_year = ERA_BASE_YEAR.get(era)
    if era_year is None or base_year is None:
        return None
    return base_year + era_year


# 年ラベルの元号年と、その元号の起点。`令和1年` なら (1, 2018)。
def _era_parts_from_label(year_label: str) -> tuple[int | None, int | None]:
    match = YEAR_LABEL_RE.search(normalize_space(year_label))
    if not match:
        return None, None
    era = match.group(1)
    raw = str(match.group(2))
    year = 1 if raw in {"元", "1", "01"} else None
    if year is None:
        try:
            year = int(to_ascii_digits(raw))
        except ValueError:
            return None, None
    base = ERA_BASE_YEAR.get(era)
    if base is None:
        return None, None
    return year, base


def gregorian_year_from_label(year_label: str, source_year: int | None = None) -> int | None:
    if isinstance(source_year, int) and source_year > 0:
        return source_year
    match = YEAR_LABEL_RE.search(normalize_space(year_label))
    if not match:
        return None
    return era_to_gregorian(match.group(1), match.group(2))


# リンク文言の末尾に付く操作の説明。会議の名前ではない。
# 川本町「「予算特別委員会（令和3年3月9日～11日）」をダウンロードする」など。
DOWNLOAD_NOTE_RE = re.compile(r"[をの]?ダウンロード(?:する|します)?[。．]?$")


def strip_download_note(value: str) -> str:
    """末尾の「をダウンロードする」と、それで開いたままになった括弧を落とす。"""
    label = normalize_space(value)
    stripped = DOWNLOAD_NOTE_RE.sub("", label).strip()
    if stripped == "":
        return label
    # `「…」をダウンロードする` は閉じ括弧だけが残る。対になっていれば外す。
    if stripped.startswith("「") and stripped.endswith("」"):
        stripped = stripped[1:-1].strip()
    elif stripped.endswith("」") and "「" not in stripped:
        stripped = stripped[:-1].strip()
    return stripped or label


def strip_pdf_notes(value: str) -> str:
    """リンク末尾のファイル種別・サイズ注記は題名ではない。"""
    label = normalize_space(value)
    label = strip_download_note(label)
    prev = None
    while label and label != prev:
        prev = label
        label = PDF_NOTE_RE.sub("", label).strip()
        label = PDF_FILE_NOTE_RE.sub("", label).strip()
        label = SIZE_NOTE_RE.sub("", label).strip()
        label = re.sub(r"\s*PDFファイル\s*$", "", label, flags=re.I).strip()
    return label


def looks_like_minutes_title(title: str) -> bool:
    return any(hint in title for hint in MINUTES_TITLE_HINTS)


# PDF の題名は「招 集 告 示」のように字間へ空白を入れて組むことがある。
# そのままでは弱い題名にも落とす題名にも当たらない。字間だけの空白は落とす。
def squeeze_letter_spacing(title: str) -> str:
    cleaned = normalize_space(title)
    if cleaned == "":
        return cleaned
    parts = cleaned.split(" ")
    # 1 文字ずつ並んでいるときだけ詰める。語の区切りは残す。
    if len(parts) >= 3 and all(len(part) == 1 for part in parts):
        return "".join(parts)
    return cleaned


def link_title_is_weak(title: str) -> bool:
    """リンク文言だけでは会議を名乗れないとき、本文先頭から題名を読む。"""
    cleaned = strip_pdf_notes(title)
    if cleaned == "":
        return True
    if WEAK_TITLE_RE.fullmatch(cleaned):
        return True
    if WEAK_TITLE_RE.fullmatch(squeeze_letter_spacing(cleaned)):
        return True
    if DIGIT_ONLY_RE.fullmatch(to_ascii_digits(cleaned).replace(" ", "")):
        return True
    return len(cleaned) <= 2


# 「議員名簿（令和8年2月20日現在）（PDFファイル／104KB）」のように、
# 注記を剥いでも括弧が残ると `.*議員名簿$` に当たらない。末尾の括弧も落として
# もう一度みる。中身のある題名まで削らないよう、末尾だけを対象にする。
_TRAILING_PARENS_RE = re.compile(r"(?:[\s　]*[（(][^（()）]*[）)])+$")


def strip_trailing_parens(title: str) -> str:
    stripped = _TRAILING_PARENS_RE.sub("", str(title or "")).strip()
    return stripped or str(title or "").strip()


# 題名が丸ごと括弧に入っていることがある。`（資料）`（出席表）は本番で
# **18,733 件**あり、うち 13,566 件は開催日も無い。会議に付いた資料であって
# 会議の記録ではない。囲みを外してからもう一度みる。
_WRAPPING_PARENS_RE = re.compile(r"^[（(【［\[]\s*(.+?)\s*[）)】］\]]$")


def strip_wrapping_parens(title: str) -> str:
    text = normalize_space(title)
    match = _WRAPPING_PARENS_RE.fullmatch(text)
    return match.group(1) if match else text


def _label_reason(title: str) -> str | None:
    cleaned = strip_pdf_notes(title)
    if cleaned == "":
        return None
    if looks_like_minutes_title(cleaned) and not COVER_IN_TITLE_RE.search(cleaned):
        # 「広報広聴委員会会議録」は広報ではなく会議録。
        if NEWSLETTER_RE.search(cleaned) or PUBLICITY_ONLY_RE.search(cleaned):
            return "non_minutes_label"
        if SKIP_LABEL_RE.match(cleaned):
            return "non_minutes_label"
        return None
    # 字間に空白を入れて組む取得元がある（`議 案 一 覧 表`）。弱い題名の判定では
    # 詰めていたのに、落とす題名の判定では詰めていなかった。同じ形を通す。
    candidates = {
        cleaned,
        strip_trailing_parens(cleaned),
        strip_wrapping_parens(cleaned),
        squeeze_letter_spacing(cleaned),
        strip_wrapping_parens(squeeze_letter_spacing(cleaned)),
    }
    if any(SKIP_LABEL_RE.match(candidate) for candidate in candidates if candidate):
        return "non_minutes_label"
    if COVER_IN_TITLE_RE.search(cleaned):
        return "cover_only"
    if NEWSLETTER_RE.search(cleaned) or PUBLICITY_ONLY_RE.search(cleaned):
        return "non_minutes_label"
    if NON_MINUTES_TITLE_RE.search(normalize_space(cleaned)):
        return "non_minutes_label"
    return None


def _head_lines(text: str, limit: int = 20) -> list[str]:
    lines: list[str] = []
    for raw in str(text or "").splitlines():
        line = normalize_space(raw)
        if line:
            lines.append(line)
        if len(lines) >= limit:
            break
    return lines


def _head_text(text: str, limit: int = 20) -> str:
    return "\n".join(_head_lines(text, limit=limit))


# 会議録は「開　会」のように語の中へ空白を入れて字下げする。素のまま探すと
# 当たらないので、空白（全角を含む）を落としてから照合する。
_MARKER_SPACE_RE = re.compile(r"[\s\u3000]+")


def minutes_marker_count(text: str) -> int:
    head = _head_text(text, limit=40) + "\n" + str(text or "")[:4000]
    squeezed = _MARKER_SPACE_RE.sub("", head)
    count = sum(1 for marker in MINUTES_BODY_MARKERS if marker in squeezed)
    return count + (1 if _SPEECH_MARKER_RE.search(head) else 0)


# PDF の抽出に失敗すると、文字ではなくグリフ名が並ぶ（垂水市の本文 190 万字は
# `/g5140 /g5777 /g14814` で始まる）。ラテン補助は 0 なので文字化けの判定には
# 当たらないが、日本語としては読めない。会議録として載せる意味がない。
# 美深町の PDF は全部の頁が `/TypeOne0/TypeOne1` の形になる（2026-12-25）。
_GLYPH_NAME_RE = re.compile(r"/(?:g[0-9]{2,}|TypeOne[0-9]+)")


def body_is_unreadable_glyph_names(text: str) -> bool:
    sample = str(text or "")[:4000]
    if sample.strip() == "":
        return False
    if _japanese_ratio(sample) >= 0.05:
        return False
    glyphs = _GLYPH_NAME_RE.findall(sample)
    # 本文の大半がグリフ名で埋まっているときだけ。
    return len("".join(glyphs)) * 2 >= len(sample)


# 字の対応表が無い PDF を読むと、日本語の代わりに使うはずのない文字が並ぶことがある。
# 西桂町の平成18〜20年度の会議録は `೔ʢॳ೔ʣ ࿨உ`（インド・チベットの文字）になり、
# 本文があるものとして保存されていた（2026-12-25）。
_FOREIGN_SCRIPT_RE = re.compile("[\u0250-\u02af\u0530-\u1fff\uac00-\ud7af]")


def body_is_wrong_script(text: str) -> bool:
    """日本語の会議録に出るはずのない文字が、本文の 2 割を超えて並んでいるか。"""
    sample = re.sub(r"\s+", "", str(text or "")[:4000])
    return len(_FOREIGN_SCRIPT_RE.findall(sample)) * 5 >= max(len(sample), 1)


def body_reads_as_japanese(text: str) -> bool:
    return _japanese_ratio(re.sub(r"\s+", "", str(text or ""))) >= 0.3


def body_is_only_a_pdf_notice(text: str) -> bool:
    """本文が PDF への案内文や巻末資料の見出しだけかを返す。

    発言が入っていないので、会議録として検索に載せる意味がない。
    長い本文にたまたま案内文が混ざっている場合は落とさない。"""
    body = normalize_space(text)
    if body == "" or len(body) > NOTICE_BODY_MAX_LENGTH:
        return False
    squeezed = _MARKER_SPACE_RE.sub("", body)
    if any(marker in squeezed for marker in MEETING_HELD_MARKERS):
        # 開議・出席議員などがあるなら、短くても会議の記録である。
        # 「会議録」という語そのものは案内文にも出るので、ここでは見ない。
        return False
    if any(marker in body for marker in PDF_NOTICE_MARKERS):
        return True
    return any(marker in body for marker in APPENDIX_ONLY_MARKERS)


def _body_head_lines(text: str, limit: int) -> list[str]:
    """保存時の見出し（`出典:` など）を除いた、本文の先頭の行。"""
    lines: list[str] = []
    for raw in str(text or "").splitlines():
        line = normalize_space(raw)
        if not line or META_LINE_RE.match(line):
            continue
        lines.append(line)
        if len(lines) >= limit:
            break
    return lines


def _body_without_meta(text: str) -> str:
    return "\n".join(
        line for line in str(text or "").splitlines() if not META_LINE_RE.match(line.strip())
    )


def _has_minutes_only_markers(text: str, count: int = 2) -> bool:
    squeezed = _MARKER_SPACE_RE.sub("", str(text or "")[:6000])
    return sum(1 for marker in MINUTES_ONLY_MARKERS if marker in squeezed) >= count


def body_is_newsletter(text: str) -> bool:
    """本文の冒頭が議会だより（議会報）を名乗っているかを返す。"""
    lines = _body_head_lines(text, limit=12)
    if not lines:
        return False
    if _has_minutes_only_markers(text):
        return False
    squeezed = [_MARKER_SPACE_RE.sub("", line) for line in lines]
    if any(COMMITTEE_MINUTES_LINE_RE.match(line) for line in squeezed[:3]):
        # 清水町の「広報広聴常任委員会会議録」は、議件が「議会だより第178号の発行について」。
        return False
    for index, line in enumerate(squeezed):
        # 「議会」「だより」が別の行に割れている（丹波山村）ので隣の行と繋げても見る。
        pair = line + (squeezed[index + 1] if index + 1 < len(squeezed) else "")
        for candidate in (line, pair):
            match = NEWSLETTER_BODY_RE.search(candidate)
            if match and "委員会" not in candidate:
                return True
    joined = "".join(squeezed)
    return bool(NEWSLETTER_ISSUE_RE.search(joined) and "発行" in joined)


def body_has_speaker_lines(text: str) -> bool:
    return any(SPEAKER_LINE_RE.search(normalize_space(line)) for line in str(text or "").splitlines())


# 題名が「…定例会議事日程（第１号）」でも、本文が会議の記録ならその日の会議録。
# 阿賀野市の日ごとの会議録ページは <title> が冒頭の議事日程の見出しのままで、
# 7 万字の会議録を題名だけで落とし、保存済みの本文まで退避していた（2026-10-08、
# 保存 272 件が 3 件に）。「議事日程・本文」（勝浦市）と同じく本文で判定する。
AGENDA_TITLE_RE = re.compile(r"議事日程")


def body_is_meeting_record(text: str) -> bool:
    """本文が会議の記録そのものか。

    添え物の上限より長く、会議録にしか出ない欄（出席議員・会議録署名など）があり、
    開会の時刻・議事の進行・発言者の行のどれかがあるものだけ。議事日程だけの頁
    （藤沢市 P.55）は短いので当たらない。"""
    body = _body_without_meta(text)
    if len(normalize_space(body)) <= AGENDA_BODY_MAX_LENGTH:
        return False
    if not _has_minutes_only_markers(body):
        return False
    squeezed = _MARKER_SPACE_RE.sub("", body)
    return bool(
        MEETING_OPENED_RE.search(squeezed)
        or MEETING_PROCEEDING_RE.search(squeezed)
        or body_has_speaker_lines(body)
    )


def body_is_agenda_only(text: str) -> bool:
    """本文が日程表・議決結果・一般質問の通告一覧だけかを返す。

    冒頭にその名乗りがあり、短く、発言者の行が 1 つも無いものだけ。
    発言が無いので、会議録として検索に載せても会議の中身は読めない。"""
    body = _body_without_meta(text)
    if len(normalize_space(body)) > AGENDA_BODY_MAX_LENGTH:
        return False
    head = "".join(_MARKER_SPACE_RE.sub("", line) for line in _body_head_lines(body, limit=8))
    if not AGENDA_BODY_RE.search(head):
        return False
    squeezed = _MARKER_SPACE_RE.sub("", body)
    if (
        _has_minutes_only_markers(body)
        or MEETING_OPENED_RE.search(squeezed)
        or MEETING_PROCEEDING_RE.search(squeezed)
    ):
        return False
    return not body_has_speaker_lines(body)


def body_is_non_assembly_minutes(text: str) -> bool:
    head = "".join(_MARKER_SPACE_RE.sub("", line) for line in _body_head_lines(text, limit=8))
    return bool(NON_ASSEMBLY_BODY_RE.search(head))


def looks_like_bill_or_material(text: str) -> bool:
    # 「次に定めるところに／よる」のように行をまたぐので、空白を詰めて探す。
    head = _MARKER_SPACE_RE.sub("", _head_text(text, limit=30))
    return sum(1 for marker in BILL_OR_MATERIAL_MARKERS if marker in head) >= 1


# PDF の OCR が段組を横に読むと、同じ塊が続けて並ぶ。釧路町では
# 「釧路町議会臨時会会議録」が 4 回繋がった題名が 7 件公開されていた。
# 原文は残し、公開する題名だけ 1 回へ畳む。
def collapse_repeated_run(text: str) -> str:
    cleaned = normalize_space(text)
    length = len(cleaned)
    if length < 6:
        return cleaned
    for unit in range(1, length // 2 + 1):
        if length % unit != 0:
            continue
        head = cleaned[:unit]
        if head * (length // unit) == cleaned and length // unit >= 2:
            return head
    return cleaned


def extract_meeting_title_from_text(text: str) -> str | None:
    """本文先頭が名乗っている会議名を返す。リンク文言よりこちらが会議の名前。"""
    for line in _head_lines(text, limit=20):
        if any(bad in line for bad in ("目次", "表紙", "索引", "出典:", "Source URL")):
            continue
        if not any(hint in line for hint in MINUTES_TITLE_HINTS):
            continue
        cleaned = strip_pdf_notes(line)
        cleaned = re.sub(r"^[\s\-‐－—・]+", "", cleaned).strip()
        cleaned = collapse_repeated_run(cleaned)
        if 8 <= len(cleaned) <= 140:
            return cleaned
    return None


def minutes_display_title(
    link_title: str,
    text: str = "",
    *,
    url: str = "",
    year_label: str = "",
) -> str:
    cleaned = strip_pdf_notes(link_title)
    if cleaned and not link_title_is_weak(cleaned):
        return cleaned
    extracted = extract_meeting_title_from_text(text)
    if extracted:
        label = normalize_space(year_label)
        if (
            label
            and label != "不明"
            and label not in extracted
            and not extracted.startswith(("昭和", "平成", "令和"))
        ):
            extracted = f"{label}{extracted}"
        return extracted
    if url:
        stem = urlsplit(url).path.rsplit("/", 1)[-1]
        stem = re.sub(r"\.pdf$", "", stem, flags=re.I)
        stem = stem.replace("_", " ").strip()
        extracted = extract_meeting_title_from_text(stem)
        if extracted:
            return extracted
    return cleaned or normalize_space(link_title)


def non_minutes_reason(title: str, text: str = "", *, url: str = "") -> str | None:
    """会議録として公開してはいけないとき、理由コードを返す。会議録なら None。

    索引の `classify_doc_type` からも同じ関数を呼ぶこと。スクレイパだけ直すと
    既に保存された議案 PDF が会議録のまま残る。
    """
    display = minutes_display_title(title, text, url=url)
    label_reason = _label_reason(display) or _label_reason(title)
    if label_reason and not (AGENDA_TITLE_RE.search(f"{display} {title}") and body_is_meeting_record(text)):
        return label_reason
    # 本文が案内文だけのときは、そこに「会議録」と書いてあっても会議の記録ではない。
    # 下の「名乗っているなら会議録」より先に見る。
    if body_is_only_a_pdf_notice(text):
        return "pdf_notice_only"
    if body_is_unreadable_glyph_names(text):
        return "unreadable_glyph_names"
    # 次の 3 つは「名乗っているなら会議録」より先に見る。日程表の「会議録署名議員の
    # 指名」が会議録の名乗りに当たってしまう（赤井川村）。
    if body_is_newsletter(text):
        return "newsletter_body"
    if body_is_agenda_only(text):
        return "agenda_only"
    if body_is_non_assembly_minutes(text):
        return "non_assembly_minutes"
    if looks_like_minutes_title(display) or looks_like_minutes_title(
        extract_meeting_title_from_text(text) or ""
    ):
        # 本文が「○○委員会記録」と名乗っているなら、それは会議録である。
        # 議案を引用していても議案本文ではない。ここで打ち切らないと、
        # 議案第○号に触れた委員会記録がまるごと落ちる。
        return None
    body = str(text or "").strip()
    if body == "":
        # 本文が無い段階では、題名だけでは切れないもの（数字のみ・「開議」）を残す。
        return None
    markers = minutes_marker_count(body)
    if markers >= 2:
        return None
    if markers >= 1 and looks_like_minutes_title(display):
        return None
    if looks_like_bill_or_material(body):
        return "non_minutes_body"
    if markers == 0 and (
        DIGIT_ONLY_RE.fullmatch(to_ascii_digits(strip_pdf_notes(display)))
        or link_title_is_weak(display)
    ):
        # 題名が「61」のままで会議録の手がかりも無い。議案本文がこの形。
        return "non_minutes_body"
    if markers == 0 and len(body) < 400 and COVER_IN_TITLE_RE.search(display + body):
        return "cover_only"
    return None


@dataclass(frozen=True)
class MinutesAdoption:
    accepted: bool
    reason: str | None
    title: str
    held_on: str | None


def adopt_minutes_document(
    link_title: str,
    text: str,
    *,
    url: str = "",
    year_label: str = "",
    source_year: int | None = None,
    today: date | None = None,
) -> MinutesAdoption:
    """PDF を会議録として採用するか、採用直前の題名と本文で決める。"""
    display = minutes_display_title(link_title, text, url=url, year_label=year_label)
    # 題名が議会だより・表紙なら、本文に会議録という言葉があっても会議録ではない。
    reason = non_minutes_reason(link_title, text, url=url)
    if reason:
        return MinutesAdoption(False, reason, display, None)
    held_on = extract_plausible_held_on(
        text,
        title=display,
        year_label=year_label,
        source_year=source_year,
        filename=url,
        today=today,
    )
    return MinutesAdoption(True, None, display, held_on)


def _safe_iso(year: int, month: int, day: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _weekday_matches(year: int, month: int, day: int, weekday: str | None) -> bool | None:
    if not weekday:
        return None
    expected = WEEKDAY_INDEX.get(weekday)
    if expected is None:
        return None
    try:
        return date(year, month, day).weekday() == expected
    except ValueError:
        return False


@dataclass(frozen=True)
class _DateCandidate:
    year: int
    month: int
    day: int
    weekday: str | None
    source: str


# ページの「更新日：2026年11月24日更新」のような、ページを直した日・載せた日。
# 会議の日ではない。新居浜市の会議録ページは頭にこの行があり、すぐあとの目次に
# 「出席議員」「開議」が並ぶので、開議行（+18）とみなされて本当の会議日
# （「令和８年９月９日（水曜日）」）に勝っていた。候補にしない。
_PAGE_STAMP_LEADS = ("更新日", "掲載日", "公開日")
_PAGE_STAMP_TAILS = ("更新", "掲載", "公開")


def _is_page_stamp_date(haystack: str, start: int, end: int) -> bool:
    lead = _MARKER_SPACE_RE.sub("", haystack[max(0, start - 12) : start]).rstrip("：:")
    if lead.endswith(_PAGE_STAMP_LEADS):
        return True
    tail = _MARKER_SPACE_RE.sub("", haystack[end : end + 6])
    return tail.startswith(_PAGE_STAMP_TAILS)


# 「令和８年」のように、月が続かない年だけの書き方。「令和6年度」は会計年度
# なので見ない。
BARE_ERA_YEAR_RE = re.compile(
    r"(昭和|平成|令和)\s*([元\d０-９]+)\s*年(?!\s*度)(?!\s*[\d０-９]{1,2}\s*月)"
)


def _bare_era_year_in_head(raw_text: str) -> int | None:
    """ページの頭に出る年だけの見出しの年。違う年が混じるなら使わない。"""
    head = normalize_compatibility_forms(str(raw_text or "")[:6000])
    years = {
        year
        for match in BARE_ERA_YEAR_RE.finditer(head)
        if (year := era_to_gregorian(match.group(1), match.group(2))) is not None
    }
    return years.pop() if len(years) == 1 else None


def _candidates_from_text(raw_text: str) -> list[_DateCandidate]:
    text = normalize_compatibility_forms(raw_text)
    found: list[_DateCandidate] = []
    seen: set[tuple[int, int, int, str]] = set()

    def add(year: int | None, month: int, day: int, weekday: str | None, source: str) -> None:
        if year is None:
            return
        key = (year, month, day, source)
        if key in seen:
            return
        seen.add(key)
        found.append(_DateCandidate(year, month, day, weekday, source))

    # 表紙・目次が長い取得元があるので、行数ではなく文字数で頭を切る。
    # 20 行で切ると、目次のあとに開議行が来る本文で日付が読めなかった。
    haystack = normalize_compatibility_forms(str(text or "")[:6000])
    for match in ERA_DATE_RE.finditer(haystack):
        if _is_page_stamp_date(haystack, match.start(), match.end()):
            continue
        add(
            era_to_gregorian(match.group(1), match.group(2)),
            int(to_ascii_digits(match.group(3))),
            int(to_ascii_digits(match.group(4))),
            match.group(5),
            "era",
        )
    for match in WESTERN_DATE_RE.finditer(haystack):
        if _is_page_stamp_date(haystack, match.start(), match.end()):
            continue
        add(
            int(match.group(1)),
            int(to_ascii_digits(match.group(2))),
            int(to_ascii_digits(match.group(3))),
            match.group(4),
            "western",
        )
    for match in ISO_DATE_RE.finditer(haystack):
        if _is_page_stamp_date(haystack, match.start(), match.end()):
            continue
        add(int(match.group(1)), int(match.group(2)), int(match.group(3)), None, "iso")
    return found


def _candidates_from_filename(
    filename: str, *, era_year: int | None = None, era_base: int | None = None
) -> list[_DateCandidate]:
    text = str(filename or "")
    found: list[_DateCandidate] = []
    for match in ERA_FILE_DATE_RE.finditer(text):
        base = FILE_ERA_BASE_YEAR.get(match.group(1).upper())
        if base is None:
            continue
        month = int(match.group(3))
        day = int(match.group(4))
        # 月日は 1 桁でも書かれる（長井市 `nagaigikai_R4_6_10_taira.pdf`）。
        # 桁を緩めた分、ここで暦として成り立つかを見る。
        if not (1 <= month <= 12 and 1 <= day <= 31):
            continue
        found.append(
            _DateCandidate(base + int(match.group(2)), month, day, None, "filename")
        )
    if found:
        return found
    for match in ERA_FILE_COMPACT_RE.finditer(text):
        base = FILE_ERA_BASE_YEAR.get(match.group(1).upper())
        if base is None:
            continue
        month = int(match.group(3))
        day = int(match.group(4))
        if not (1 <= month <= 12 and 1 <= day <= 31):
            continue
        found.append(
            _DateCandidate(base + int(match.group(2)), month, day, None, "filename")
        )
    if found:
        return found
    for match in WESTERN_FILE_DATE_RE.finditer(text):
        month = int(match.group(2))
        day = int(match.group(3))
        if not (1 <= month <= 12 and 1 <= day <= 31):
            continue
        found.append(
            _DateCandidate(int(match.group(1)), month, day, None, "filename")
        )
    if found:
        return found
    # 元号の記号が無い 6 桁。年ラベルの元号年と先頭 2 桁が一致するときだけ読む。
    if era_year is None or era_base is None:
        return found
    for match in BARE_COMPACT_DATE_RE.finditer(to_ascii_digits(text)):
        if int(match.group(1)) != int(era_year):
            continue
        month = int(match.group(2))
        day = int(match.group(3))
        if not (1 <= month <= 12 and 1 <= day <= 31):
            continue
        found.append(
            _DateCandidate(int(era_base) + int(era_year), month, day, None, "filename")
        )
    return found


# 題名やファイル名に同じ月日が書かれているかを見る。`6月10日` も `0610` も
# 同じ日を指す。どちらの形でも当たるようにする。
# 題名の中の「11月26日」。年は別の場所にあることがある。世田谷区の題名は
# `令和 元年 １２月 定例会 11月26日-01号` で、年と月日の間に会期名が挟まる。
# 年月日が続いていないので、日付として読めていなかった。
MONTH_DAY_ONLY_RE = re.compile(r"(?<![0-9])([0-9]{1,2})\s*月\s*([0-9]{1,2})\s*日")


def month_days_in_text(text: str) -> list[tuple[int, int]]:
    """文字列の中の月日をすべて返す。年は見ない。"""
    haystack = to_ascii_digits(normalize_compatibility_forms(str(text or "")))
    found: list[tuple[int, int]] = []
    for match in MONTH_DAY_ONLY_RE.finditer(haystack):
        month = int(match.group(1))
        day = int(match.group(2))
        if not (1 <= month <= 12 and 1 <= day <= 31):
            continue
        if (month, day) not in found:
            found.append((month, day))
    return found


def month_day_in_text(text: str, month: int, day: int) -> bool:
    haystack = to_ascii_digits(normalize_compatibility_forms(text or ""))
    if haystack == "":
        return False
    patterns = (
        rf"(?<![0-9]){month}\s*月\s*{day}\s*日",
        rf"(?<![0-9]){month:02d}\s*月\s*{day:02d}\s*日",
        rf"(?<![0-9]){month:02d}{day:02d}(?![0-9])",
    )
    return any(re.search(pattern, haystack) for pattern in patterns)


# 日付のすぐあとに「開議」「開会」が続く行を探す。会議録はその形で始まる。
# 題名とファイル名は会期の初日を指したままのことがあるので、実際に開いた日は
# 本文のこの行から取る。
_OPENING_MARKERS = ("開議", "開会", "開　議", "開　会", "出席議員", "出席委員")


# 題名が名乗る会議の月。「令和3年11月臨時会」「3月定例会」。
# 「12月定例会」「第3回（9月）定例会」「第3回定例会（9月）」。
_SESSION_MONTH_RE = re.compile(
    r"(?<![0-9])([0-9]{1,2})\s*月\s*[)）]?\s*(?:定例|臨時)|(?:定例|臨時)会?\s*[(（]([0-9]{1,2})\s*月[)）]"
)


def _far_from_session_month(title: str, month: int) -> bool:
    """題名が名乗る会議の月から 2 か月以上離れた月か。

    尾花沢市の「令和3年11月臨時会」は本文に日付が無く、報告に出てくる 9月28日 が開催日に
    なっていた（2026-12-25）。会期は前後の月へはみ出すので、隣の月までは認める。
    """
    match = _SESSION_MONTH_RE.search(to_ascii_digits(normalize_compatibility_forms(str(title or ""))))
    named = int(match.group(1) or match.group(2)) if match else 0
    if not 1 <= named <= 12:
        return False
    gap = abs(named - month)
    return min(gap, 12 - gap) >= 2


def _month_days_before_opening(text: str) -> set[tuple[int, int]]:
    # 表紙・目次が長い取得元があるので、行数ではなく文字数で頭を切る。
    head = normalize_compatibility_forms(str(text or "")[:6000])
    found: list[tuple[int, int]] = []
    for pattern in (ERA_DATE_RE, WESTERN_DATE_RE):
        for match in pattern.finditer(head):
            # 「招集告示 令和6年5月27日」のように、会議の日ではない日付が
            # 開議行の直前に並ぶことがある。手前に告示・招集の語があるなら見ない。
            lead = head[max(0, match.start() - 24) : match.start()]
            if any(word in lead for word in ("招集", "告示", "公示", "通知")):
                continue
            if _is_page_stamp_date(head, match.start(), match.end()):
                continue
            tail = head[match.end() : match.end() + 60]
            squeezed = _MARKER_SPACE_RE.sub("", tail)
            # 「閉議」「散会」が続く日付は、その会議が終わった日である。
            # 連日開催の本文には前日の閉議と当日の開議が並ぶ（前日を採っていた）。
            if any(word in squeezed[:12] for word in ("閉議", "閉会", "散会")):
                continue
            # 「平成25年5月27日招集告示」のように、告示の語が日付の後ろに来る
            # 取得元もある。前だけ見ていると会議日として拾ってしまう。
            if any(word in squeezed[:10] for word in ("招集", "告示", "公示", "通知")):
                continue
            if not any(marker.replace(" ", "").replace("　", "") in squeezed for marker in _OPENING_MARKERS):
                continue
            if pattern is ERA_DATE_RE:
                month = int(to_ascii_digits(match.group(3)))
                day = int(to_ascii_digits(match.group(4)))
            else:
                month = int(to_ascii_digits(match.group(2)))
                day = int(to_ascii_digits(match.group(3)))
            if 1 <= month <= 12 and 1 <= day <= 31:
                found.append((month, day))
    if not found:
        # 「開会」を日付の前に書く取得元。比布町は表に「開会令和８年３月１２日午後３時００分」と
        # あり、本文の視察の日程（令和7年10月28日（火））が曜日の分で勝っていた（2026-12-25）。
        # 時刻まで続くものだけを見る。会期の「開会 3月2日 閉会 3月20日」は拾わない。
        for match in ERA_DATE_RE.finditer(head):
            lead = _MARKER_SPACE_RE.sub("", head[max(0, match.start() - 12) : match.start()])
            tail = _MARKER_SPACE_RE.sub("", head[match.end() : match.end() + 12])
            if lead.endswith(("開会", "開議")) and tail.startswith(("午前", "午後")):
                month = int(to_ascii_digits(match.group(3)))
                day = int(to_ascii_digits(match.group(4)))
                if 1 <= month <= 12 and 1 <= day <= 31:
                    found.append((month, day))
    # 連日にわたる本文では、前の日の開議も同じ本文に載る。この号の会議日は
    # **最後に開いた日**ではなく最初の日でもなく、題名やファイル名と一致する日
    # である。一致が無いときは、本文に出た順の最初を採る（従来どおり）。
    return found


# 元号の頭文字と点だけで書いた題名の日付。芸西村の「R8.3.10　会議録」は、本文にも
# 日付の無い回があり、開催日が空か、本文のよその日付になっていた（2026-12-25）。
_SHORT_ERA_DATE_RE = re.compile(r"(?<![A-Za-z0-9])([RHS])(\d{1,2})[.．](\d{1,2})[.．](\d{1,2})(?!\d)")
_SHORT_ERA_NAMES = {"R": "令和", "H": "平成", "S": "昭和"}


def _spell_out_short_era_dates(title: str) -> str:
    return _SHORT_ERA_DATE_RE.sub(
        lambda m: f"{_SHORT_ERA_NAMES[m[1]]}{int(m[2])}年{int(m[3])}月{int(m[4])}日 ",
        str(title or ""),
    )


def extract_plausible_held_on(
    text: str,
    *,
    title: str = "",
    year_label: str = "",
    source_year: int | None = None,
    filename: str = "",
    today: date | None = None,
) -> str | None:
    """本文の和暦日付を開催日にする。曜日と年ラベルで OCR 誤読を落とす。

    先頭の「令和９年」は「６／７」の誤読であることがある。年ラベルやファイル名の
    R6/R7 より OCR が勝つと、まだ開かれていない日が新しい順の先頭に来る。
    """
    title = _spell_out_short_era_dates(title)
    expected_year = gregorian_year_from_label(year_label, source_year)
    if expected_year is None:
        # 年ラベルの位置に年が入っていない取得元がある。世田谷区は
        # `１２月 定例会－11月26日-01号` を年ラベルにし、年号は題名
        # `令和 元年 １２月 定例会 11月26日-01号` の側にある。
        expected_year = gregorian_year_from_label(title, None)
    today = today or date.today()
    haystack = "\n".join(
        # 表紙・目次が長い取得元があるので、行数ではなく文字数で頭を切る。
        part for part in (title, str(text or "")[:6000], filename) if part
    )
    candidates = _candidates_from_text(haystack)
    era_year, era_base = _era_parts_from_label(year_label)
    if era_year is None:
        era_year, era_base = _era_parts_from_label(title)
    filename_candidates = _candidates_from_filename(
        filename, era_year=era_year, era_base=era_base
    )
    # 題名に月日があって、年ラベルに年がある。年と月日が離れていて日付として
    # 読めない取得元がある（世田谷区 `令和 元年 １２月 定例会 11月26日-01号`）。
    # 二つを組み合わせた候補を足す。既に同じ月日の候補があれば足さない。
    candidates.extend(filename_candidates)
    # ファイル名（URL を含む）が指す月日。題名と一致するなら、それが会議の日である。
    filename_month_days = {(c.month, c.day) for c in filename_candidates}
    # 年ラベルにも題名にも年が無いときは、ページの頭にある年だけの見出し
    # （パンくずの「令和８年」）を、題名の月日に付ける年にする。和泊町は題名が
    # `９月９日（一般質問：…）` で年ラベルが「不明」、本文にも年つきの日付が無い。
    # 更新日を候補から外したので、これが無いと開催日が空になる。
    # 年の絞り込み（YEAR_LABEL_GAP）や加点には使わない。
    title_year = expected_year if expected_year is not None else _bare_era_year_in_head(text)
    if title_year is not None:
        seen = {(c.month, c.day) for c in candidates}
        for month, day in month_days_in_text(title):
            if (month, day) in seen:
                continue
            # ファイル名や原典 URL が同じ月日の日付を持っているなら、年もそちらが
            # 正しい。年ラベルは会計年度のことがある（出雲市の `令和6年度` の
            # 2月20日 は 2025 年）。推測した年でそれを上書きしない。
            if (month, day) in filename_month_days:
                continue
            candidates.append(_DateCandidate(title_year, month, day, None, "title"))
            seen.add((month, day))
    opening_month_days = _month_days_before_opening(text)

    scored: list[tuple[int, str]] = []
    for candidate in candidates:
        year = candidate.year
        weekday_ok = _weekday_matches(year, candidate.month, candidate.day, candidate.weekday)
        if weekday_ok is False:
            # OCR 年が合わないとき、年ラベル側の年で同じ月日・曜日になるならそちらを使う。
            if expected_year is not None:
                alt_ok = _weekday_matches(
                    expected_year, candidate.month, candidate.day, candidate.weekday
                )
                if alt_ok:
                    year = expected_year
                    weekday_ok = True
                else:
                    continue
            else:
                continue
        iso = _safe_iso(year, candidate.month, candidate.day)
        if iso is None:
            continue
        value = date(year, candidate.month, candidate.day)
        if value > today:
            continue
        if expected_year is not None and abs(year - expected_year) >= YEAR_LABEL_GAP:
            continue
        score = 0
        if weekday_ok:
            score += 8
        if expected_year is not None and year == expected_year:
            score += 6
        if candidate.source == "filename":
            score += 5
        if candidate.source == "era":
            score += 2
        # 題名とファイル名（URL を含む）が同じ月日を指しているなら、それが会議の日
        # である。本文の先頭には招集告示の日など別の日付が載ることがあり、
        # 曜日まで揃っているとそちらが勝ってしまう（出雲市の `fileName=H250610A`
        # と題名「第5号 6月10日」に対し、本文の 5月27日 が採られていた）。
        title_has_month_day = month_day_in_text(title, candidate.month, candidate.day)
        if title_has_month_day and (candidate.month, candidate.day) in filename_month_days:
            score += 14
        elif title_has_month_day:
            # 題名だけが月日を持つときも、本文のよその日付よりは強い。年ラベルと
            # 年が合うだけの日付に負けていた。横須賀市の `12月19日－02号`
            # （年ラベル `令和 ８年 ３月定例議会`）は、本文の 2026-01-09 が
            # 年一致の加点で勝ち、題名の 12月19日 を捨てていた。
            # 開議行（+18）よりは弱くする。題名は会期の初日を指すことがある。
            score += 10
        # 日付のすぐあとに「開議」「開会」が続く行は、その会議が開かれた日である。
        # 題名とファイル名は会期の初日を指したままのことがあり（`第5号` なのに
        # `6月10日開会`）、一致だけで決めると実際の開議日を捨てる。
        opened = (candidate.month, candidate.day) in opening_month_days
        if opened:
            score += 18
        elif (
            candidate.source != "filename"
            and not title_has_month_day
            and _far_from_session_month(title, candidate.month)
        ):
            continue
        scored.append((score, iso))
    if not scored:
        return None
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored[0][1]


def held_on_header_lines(held_on: str | None) -> list[str]:
    value = str(held_on or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return []
    return [f"開催日: {value}", f"Held-On: {value}"]
