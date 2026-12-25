"""会議録の一覧に混ざる、会議録ではない文書を索引の側で分ける。

共通の判定は `tools/gijiroku/minutes_kind.py` の `non_minutes_reason` が持つ。ここで見るのは、
それを通り抜けて「開催日の無い会議録」として並んでいたもの（2026-12-25 に開催日の空だった
23,364 件のうち約 4 割が、通告書・日程表・議決結果・政務活動費・議会だよりの切れ端だった）。

**題名だけでは決めない。** 会議録の細切れは「議案第３号」「一般質問 山田議員」のような題名を
持つ。題名・ファイルの名前・本文の頭のどれかが会議録以外を名乗り、しかも本文に発言・出席・議事の
跡が無いときだけ分ける。
"""

from __future__ import annotations

import re

from minutes_meeting_day import body_lines, looks_like_minutes, squeeze, url_path


# 題名の末尾に付くファイルの大きさや番号。「会議結果.pdf (63KB)」。
_TITLE_TAIL_RE = re.compile(r"(?:-[0-9a-f]{8})?(?:\.pdf)?(?:[\[(][^\])]*(?:KB|MB|PDF|pdf|バイト)[^\])]*[\])])?$")

_SIDE_TITLES: tuple[tuple[str, re.Pattern[str]], ...] = (
    # 一般質問の通告。「一般質問要旨」（米沢市）「一般質問表」（南陽市・尾鷲市）「質問内容」（武雄市）
    # 「12月定例会 中山議員通告書」（大津町）「一般質問順序・通告内容」（室戸市）「発言順序表」（飯塚市）「一般質問の一覧はこちら」（津南町）。
    (
        "question_notice",
        re.compile(
            r"通告(?:書|一覧|内容|表|者)|質問(?:要旨|事項|内容|順位?|順番|順序|総括表|一覧表?|者一覧|表$|のお知らせ|日程)"
            r"|発言順(?:位|序)?表|発言通告|^一般質問(?:の一覧)?はこちら$"
        ),
    ),
    # 会期の予定。「定例会日程」（米沢市・甲良町）「会期及び審議予定」（伊根町）「日割表」（宇美町）。
    ("schedule", re.compile(r"日程表?$|会期日程|会期予定|審議予定|日割表|会期[及お]よ?び日程|予定表$")),
    # 議決の結果。「賛否公表」（村上市）「会議結果」（大鰐町・紋別市）「請願・陳情結果表」（南さつま市）。
    (
        "vote_result",
        re.compile(r"賛否(?:の?公表|一覧|表|結果|状況)|(?:議決|審議|会議|採決|審査|議案)の?結果|結果表|議決一覧|審議結果"),
    ),
    # 政務活動費と交際費。会派ごとの支出の表で、会議の話ではない（高浜市・糸魚川市・飯塚市）。
    (
        "expense_report",
        re.compile(r"政務(?:活動|調査)|収支(?:報告|状況)|支出報告|交際費|領収書|^(?:事務|研修|調査研究|広報|人件|資料購入)費$"),
    ),
    # 議員の動き。「2月の活動状況」（基山町）「議会活動報告」（周防大島町）「視察概要書」（中間市）。
    (
        "activity_report",
        re.compile(r"活動状況|議会活動|議長公務|議員派遣|視察(?:概要|報告|受入|実績)|研修報告|出席簿|請負(?:の?状況)|選挙公報|議会要覧|アンケート|正誤表"),
    ),
    # 議案・予算書・条例そのもの。「中間市職員の…条例の一部を改正する条例」「補正予算事項別明細書」（網走市）。
    (
        "bill",
        re.compile(
            r"^(?:\d{1,3}[.|]?|\()?(?:委員会提出議案|議員提出議案|議案?|議題|発議|発委|意見書案?|決議案?|請願|陳情|同意|承認|認定|諮問|選任|報告)第?\d+号"
            r"|(?:条例|規則|規程)(?:案|について|の制定について)?$|(?:支出|交際費).{0,8}基準$|運用(?:方針|要綱)$|(?:する|改正|廃止)条例"
            r"|予算(?:書|説明書|事項別明細書|に関する説明書|資料|\(第\d+号\)(?:説明書)?)$|予算事項別明細書|(?:決算|剰余金処分|利益の処分).{0,12}認定について$"
            r"|(?:求める|関する|対する)(?:意見書|決議|請願|陳情)|意見書(?:の提出について)?$"
        ),
    ),
    # 議会だより。号と発行日、頁だけを題名にする（中間市「第106号【06月10日】」・当別町「P10-14」）。
    # 「第1号（3月12日）」（壱岐市）は会議録の号なので、号だけのものは 20 号から先に限る。
    (
        "newsletter",
        re.compile(
            r"^(?:No\.?|[○◯〇]?第)(?:[2-9]\d|\d{3})号?(?:[\[(【].*)?$|^P\.?\d+(?:[-~]\d+)?$|^\d{4}年\d{1,2}月号|\d{1,2}月\d{1,2}日発行"
            r"|全ページ一括|議会だより|お知らせ版|チラシ|ポスター"
        ),
    ),
)

# 題名が「会議録」や議員の名前だけのとき、本文の頭の名乗りで分ける。
_SIDE_HEADS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # 「質問者順番と質問事項」（基山町）「一般質問通告内容」（伊方町）「一般質問者一覧表」（川本町）「質問者件名答弁者」（釧路町）
    # 「一般質問の通告について」（津南町）「質問する議員と質問内容は次のとおり」（福島県金山町）。
    (
        "question_notice",
        re.compile(r"質問者?(?:の?順番|一覧|件名|氏名.{0,8}質問)|質問する議員と質問|質問の?通告|通告(?:内容|一覧|書$)|通告(?:要旨|順位)|質問事項(?:と|及び|$)|発言順位"),
    ),
    # 「会期日程」「月日曜会議等」（甲良町）。
    ("schedule", re.compile(r"会期(?:日程|予定)|^月日曜日?会議|日割表|審議予定表|^\(?会期\d+日間\)?$")),
    # 議案や意見書そのもの。題名は「認定第１号」「発委第１号」、本文は「令和4年9月6日提出」（八幡浜市・三宅町・中間市）。
    ("bill", re.compile(r"^(?:昭和|平成|令和)(?:元|\d{1,2})年\d{1,2}月\d{1,2}日提出$|議会の議決を求める。?$|^上記の(?:意見書|決議|議案)を")),
    # 「議案番号件名議決」（長与町・栗山町）「賛否一覧」（新ひだか町）。
    ("vote_result", re.compile(r"議決年月日.{0,6}結果|議決日審議結果|提案区分|番号件名.{0,10}(?:議決|結果)|(?:審議|議決|採決)結果(?:一覧|表|$)|賛否(?:一覧|公表|表|状況)")),
    ("expense_report", re.compile(r"政務(?:活動|調査)費|交際費|支出日種別|収支報告")),
    # 「議会広報2022」（周防大島町）「このページは質問者本人の原稿」（榛東村）「町政を問う」「編集後記」（松田町・飯南町）。
    ("newsletter", re.compile(r"議会広報|議会だより|会だより|質問者本人の原稿|[町村市]政を問う|編集後記|表紙の(?:ことば|言葉|写真)|^P\.?\d{1,2}$|^\d{1,2}(?:議会|ぎかい)|(?:発行|編集)[:/・]")),
)
_HEAD_LINES = 8
_HEAD_CHARS = 3000

# 取得元がファイルの名前で種類を分けている町。釧路町は会議録・賛否表・質問の件名・議会だよりを同じ
# 題名「会議録」で並べ、名前だけが `kaigi348.pdf`・`kekka.pdf`・`shitsumon.pdf`・`gikaidayori/` と違う。
_SIDE_PATHS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("vote_result", re.compile(r"/kekka[^/]*\.pdf$", re.I)),
    ("question_notice", re.compile(r"/(?:shitsumon|situmon|tuukoku|tsuukoku|tsukoku)[^/]*\.pdf$", re.I)),
    ("newsletter", re.compile(r"/(?:gikaidayori|gikai_?dayori|dayori|gikaikouhou|gikaikoho)[^/]*(?:/|\.pdf$)", re.I)),
)

# 会議録検索システムが会議録として配るもの。付録の「質問通告内容」（豊中市）も会議録の一部なので、本文の頭では分けない。
_MINUTES_SYSTEM_RE = re.compile(r"//[^/]*(?:dbsr|kensakusystem|gijiroku|kaigiroku)[^/]*/|[?&]fileName=|voiweb", re.I)

# 題名が会議の記録を名乗るもの。中身がほかの文書だと、本文の頭か URL が名乗っているときだけ分ける。
_RECORD_TITLE_RE = re.compile(r"会議録|議事録|会議記録|委員会記録|本文")
# 発言の跡。議事の細切れは、議長の行も出席の欄も持たないことがある。
_SPOKEN_RE = re.compile(r"ございます|いただきます|いたしました。|おります。|でしょうか|お願いし|ください。|思います。|質問を(?:許|終)|答弁を求め(?!る者)")


# 発行日と編集者を頭に書いた議会だより。一般質問の書き起こしに「○議長」や出席の欄があっても、会議録ではない
# （吉備中央町「第38号／平成26年10月20日発行」、曽爾村の題名「会議録➁」）。
_ISSUED_RE = re.compile(r"\d{1,2}(?:日|月)発行|発行(?:日|責任者|所|者)?[/:・]|編集[/:・]|^発行$|^編集(?!特別|委員|会)|^\d{4}\.\d{1,2}(?:\.\d{1,2})?$")
_SLOGAN_RE = re.compile(r"[町村市]政を問う|^▶?CONTENTS$")
_ISSUE_NAME_RE = re.compile(r"議会だより|議会広報|会だより|みんなの議会|(?i:gikaidayori)|^(?:[○◯〇]?第|No\.?|№)\d{1,3}号?$|^号外$")


# 「周防大島町議会広報2021(令和3年)第66号」。頁の頭に、名前と号を 1 行で書く。
_ISSUE_LINE_RE = re.compile(r"^.{0,10}議会(?:広報|だより)(?:\d{4})?(?:\([^)]*\))?(?:第|No\.?)\d+(?:号\d{0,3})?$")


# 題名やファイルの名前が議会だよりの号を名乗る。厚沢部町「132号（2025.9月号）」、八幡浜市「５１号」の `gikaidayori51.pdf`。
# 中間市「第106号【06月10日】」は、本文が文字化けのままで頭の名乗りが読めない。
_ISSUE_TITLE_RE = re.compile(r"^第?\d{2,3}号\(.{0,8}月号\)$|^\d{4}年\d{1,2}月号|^第\d{3}号【\d{1,2}月\d{1,2}日】$")
_ISSUE_PATH_RE = re.compile(r"/[^/]*gikai_?dayori(?:[^/]*\.pdf$|/)", re.I)


_ISSUE_NAME_LINES = 30
# 「平成24年5月1日発行」だけの行。基山町は議会だよりを「平成24年第1回定例会」の題名で並べる。
_ISSUED_LINE_RE = re.compile(r"^(?:昭和|平成|令和)(?:元|\d{1,2})年\d{1,2}月\d{1,2}日発行$")


_POLITE_RE = re.compile(r"(?:ます|です|ません|ました|でした|ください)(?:[。、]|が|ので|から|よう|けれ|$)|なしの声")


def polite_lines(text: str) -> int:
    """「です・ます」で終わる行の数。議案や決議は「である」で書くので、字の欠けた会議録と見分けられる。

    平取町の本会議 7 件と中間市の本会議 22 件は 16 行以上、中間市の議案・決議 12 件は 4 行以下（2026-12-25）。
    """
    # 平取町は「ご 審 議 い た し ま す」と 1 字ずつ空いているので、詰めた行で見る。
    return sum(1 for line in body_lines(text) if _POLITE_RE.search(line))


def is_minutes_system(source_url: str) -> bool:
    return bool(_MINUTES_SYSTEM_RE.search(source_url or ""))


def is_newsletter_head(lines: list[str]) -> bool:
    head = [line for line in lines[:_HEAD_LINES] if len(line) <= 60 and not re.search("[、。]", line)]
    if any(_ISSUE_LINE_RE.match(line) for line in head[:3]):
        return True
    if any(_ISSUED_LINE_RE.match(line) for line in lines[:_ISSUE_NAME_LINES]) and not any(
        _RECORD_TITLE_RE.search(line) for line in head
    ):
        return True
    # 発行の日・号や誌名・決まり文句のうち、別の行に 2 つ以上あること。釧路町は目次の後ろに誌名を書く。
    signs = [any(pattern.search(line) for line in head) for pattern in (_ISSUED_RE, _ISSUE_NAME_RE, _SLOGAN_RE)]
    signs[1] = signs[1] or "議会だより" in lines[:_ISSUE_NAME_LINES]
    return sum(signs) >= 2


_RULE_NAME_RE = re.compile(r"(?:条例|規則|規程|基準|要綱|要領|方針)$")
_ARTICLE_RE = re.compile(r"^第\d+条")
_SPEAKER_LINE_RE = re.compile(r"^[○◯〇◎●◆]")
# 質問通告の箇条。NFKC でそろえると「① 他市町では」は「1他市町では」になる。
_NOTICE_ITEM_RE = re.compile(r"^(?:\(\d{1,2}\)|\d{1,2}[、.．,)]?(?!\d|番|月|日|年|時|人|円|件|号|%|億|万|千|・|/))")
_SCHEDULE_HEAD_RE = re.compile(r"会期日程$|^(?:日次)?月日曜日?会議")
_NOTICE_NAME_RE = re.compile(r"^(?:一般)?質問\d?(?:\(.*更新\))?$")


def _is_schedule_sheet(name: str, lines: list[str]) -> bool:
    """会期日程の 1 枚。会議録と見まがう書き方が混ざるので、表の見出しで決める。

    甲良町は傍聴の人へのお願い（「…をお願いしております」）を添え、五所川原市・多良木町は
    「会議録署名議員の指名」も予定として並べる。
    """
    if not re.search(r"日程表?$", name) or len(lines) > 200:
        return False
    return any(_SCHEDULE_HEAD_RE.search(line) for line in lines)


def _is_notice_sheet(lines: list[str], spoken: int) -> bool:
    """題名が「一般質問」だけの質問通告。議員ごとに、尋ねることを箇条で並べる（甲良町）。

    同じ題名で一般質問の書き起こしを並べる町もあるので、発言の跡がほとんど無く、箇条が 8 行以上のものに限る。
    """
    return spoken <= 2 and sum(1 for line in lines if _NOTICE_ITEM_RE.match(line)) >= 8


def side_document_reason(title: str, text: str, *, source_url: str = "") -> str | None:
    """会議録ではないとき、その種類を返す。決められなければ None。"""
    name = _TITLE_TAIL_RE.sub("", squeeze(title))
    head = body_lines(str(text or "")[:_HEAD_CHARS])
    listed = is_minutes_system(source_url)
    if not listed and (is_newsletter_head(head) or _ISSUE_TITLE_RE.search(name) or _ISSUE_PATH_RE.search(url_path(source_url))):
        return "newsletter"
    reason = None
    if not _RECORD_TITLE_RE.search(name):
        reason = _first(_SIDE_TITLES, name)
    if reason is None and not listed:
        reason = _first(_SIDE_PATHS, url_path(source_url)) or next(
            filter(None, (_first(_SIDE_HEADS, line) for line in head[:_HEAD_LINES] if len(line) <= 60)), None
        )
    # 題名が「一般質問」だけでは書き起こしと見分けられないので、箇条書きのときだけ分ける。
    maybe_notice = not listed and bool(_NOTICE_NAME_RE.search(name))
    if reason is None and not maybe_notice:
        return None
    # 本文の全部を見るのは、会議録以外を名乗ったときだけ（全国 133 万件を読む）。
    lines = body_lines(text)
    if reason == "schedule" and re.search("日割表|会期日程", name) and not any(_SPEAKER_LINE_RE.match(line) for line in lines):
        # 宇美町の「3月定例会 日割表」は、「会議録署名議員の指名」も予定として並べる。
        return reason
    if reason == "schedule" and not listed and _is_schedule_sheet(name, lines) and not any(_SPEAKER_LINE_RE.match(line) for line in lines):
        return reason
    if name.startswith("議会要覧"):
        # 会津坂下町の「議会要覧（令和元年5月現在）」。会議規則を丸ごと載せるので、本文の「出席」では見分けられない。
        return reason
    spoken = sum(1 for line in lines if _SPOKEN_RE.search(line))
    if maybe_notice and not any(_SPEAKER_LINE_RE.match(line) for line in lines) and _is_notice_sheet(lines, spoken):
        return reason or "question_notice"
    if reason is None:
        return None
    if _RULE_NAME_RE.search(name) and spoken < 3 and sum(1 for line in lines if _ARTICLE_RE.match(line)) >= 3:
        # 中間市・基山町は、議会基本条例や処務規程の本文も並べる。条文の「出席」は会議の記録ではない。
        # 永平寺町の会議録「310307補正・条例.pdf」は、質疑の中で条文を読み上げている。
        return reason
    if looks_like_minutes(lines):
        return None
    if spoken >= 3 and reason != "newsletter":
        return None
    return reason


def _first(table: tuple[tuple[str, re.Pattern[str]], ...], value: str) -> str | None:
    return next((label for label, pattern in table if pattern.search(value)), None)
