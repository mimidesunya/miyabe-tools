"""2 つ目の置き場（`tools/gijiroku/second_sources.py`）を歩くときの、自治体ごとの決まり。

書き方は `gikai_pdf_sites.SITE_RULES` と同じ。1 つ目の入口の決まりと混ざらないように分けておく。
"""

from __future__ import annotations

from dataclasses import replace

import second_sources
from gikai_pdf_sites import SiteRule

_ERA = r"(?:令和|平成|昭和)(?:\d+|元)年度?"
# 会議録と並んでいるが、会議録ではないもの。
_NOT_MINUTES = (
    r"議決|議案|審議結果|審査結果|結果一覧|会議結果|通告|日程|賛否|付託|目次|名簿|次第|資料|請願|陳情|だより|広報|質問一覧|質問事項|"
    r"録画|中継|映像|視察|報告書|要望書|意見書|傍聴|申込|様式|規則|条例|要綱|速報|暫定|議案書|農業委員|教育委員|審議会|協議会委員|選定委員|"
    r"事件一覧|審査経過|チラシ|ポスター|正誤表|付録|諸報告|議会改革とは|とは$|"
    r"庁舎案内|直通番号|議会の概要|質問の概要"
)
# 決まりを個別に書いていない自治体に使う。入口は会議録の一覧の頁そのものなので、会議録・年・会議の名前の付いた
# リンクだけを辿り、題名は頁の題・見出し・リンク文字列をつなぐ。
DEFAULT_RULE = SiteRule(
    follow=(
        # 一覧が何枚かに分かれている頁の「次へ」。
        r"^(?:次へ|次の\d*件?|次の?ページ|[>＞»]+) |"
        rf"^(?!.*(?:{_NOT_MINUTES}))(?=.*\S )"
        rf"(?:[^/]*(?:会議録|議事録|委員会記録|委員会の?記録)|[^/]*{_ERA}(?:[（(][^）)]*[）)])?(?: |の?会議| ?第?\d*回?.{{0,3}}(?:定例|臨時))"
        r"|第\d+回.{0,12}(?:定例会|臨時会)|\d+月.{0,3}(?:定例会|臨時会|議会)|[^ /]*(?:常任|特別|運営)委員会 )"
    ),
    drop=_NOT_MINUTES,
    title=("page", "heading", "label"),
    # 「鳥栖市ホームページ - 委員会記録」「宮崎県議会：常任委員会の会議録」のように前に付くものと、後ろに付くもの。
    page_trim=(
        r"^[^|｜/／:：]*?(?:市|町|村|県|都|府|道|区|市議会|町議会|村議会|県議会|サイト|ホームページ|ＨＰ|HP)\s*(?:[|｜/／:：]|[-–‐] )\s*"
        r"(?=.*(?:会議録|議事録|記録|委員会|定例会|臨時会|本会議))"
        r"|\s*(?:[|｜/／:：]|[-–‐] ).*$"
        # 南箕輪村「本会議議事録をアップしました」、別府市「別府市議会＊市議会の活動＊過去の会議録」。
        r"|をアップしました(?=\s|$)|^[^＊]{2,12}議会＊(?:[^＊]+＊)?"
    ),
    heading=r"h[2-5]|caption",
    # 会議の名前でない見出し（左の柱や頁の部品）。
    heading_trim=(
        r"^(?:関連(?:ファイル|書類|資料)|ダウンロード|添付ファイル|ファイルのダウンロード|PDF|現在(?:位置|の位置)|本文|お問い?合わ?せ|"
        r"[市町村県]政情報|行政情報|注目ワード|目的の情報|トップページ|(?:この)?ページの目次|サブサイト|開催日時).*$"
    ),
    # 笠間市は「pdfファイル（114.1KB）令和8年11月9日…」と、大きさが前に付く。
    label_trim=r"^pdfファイル\s*[（(][^）)]*[）)]|[（(\[［]\s*(?:PDF|ＰＤＦ|pdf|Word|ワード|新しいウインドウ).*$",
    year=("label", "title", "page", "shelf"),
)

SECOND_RULES: dict[str, SiteRule] = {
    # 共通の決まりのうえで、切り出しや別の文書が並ぶ頁だけを分ける自治体（どれも 2026-12-25）。
    # むつ市・別府市は議会の頁だけを入口に登録している。
    "02208": replace(DEFAULT_RULE, follow=r"会議録|委員会", drop=_NOT_MINUTES + r"|総会"),
    "04362": replace(DEFAULT_RULE, keep=r"本文"),  # 山元町: 「本文」と「付録」
    # 上山市: 観光の案内が混じる。古い分の頁の題「平成28年以前の会議録」は、その会議の年ではない。
    "06207": replace(DEFAULT_RULE, keep=r"\d月|本会議|委員会", year=("label",)),
    "08216": replace(DEFAULT_RULE, keep=r"委員会"),  # 笠間市: 本会議は会議録検索に全部ある
    "09205": replace(DEFAULT_RULE, keep=r"委員会"),  # 鹿沼市: お知らせの PDF が混じる
    "11361": replace(DEFAULT_RULE, follow=r"(?!)", keep=r"議会.*(?:定例会|臨時会)"),  # 横瀬町: 町の資料が全部並ぶ
    # 富山市: 年の頁が「議事録・関連資料（令和8年分）」。委員会の名前は h2 にあり、直前の見出しは日付だけ。
    "16201": replace(
        DEFAULT_RULE, follow=r"^委員会等の議事録", title=("upper", "label"), upper=r"h2", heading=r"h4", year=("page", "label")
    ),
    # 瑞浪市: 会議ごとの頁が「平成27年12月会議録目次」。
    "21208": replace(DEFAULT_RULE, follow=r"会議録目次 ", title=("page", "=会議録", "label"), page_trim=r"会議録目次.*$"),
    "33207": replace(DEFAULT_RULE, follow=r"^\d+月分 "),  # 井原市: 月ごとの頁
    "23238": replace(DEFAULT_RULE, keep=r"委員会|協議会|分科会|会議録"),  # 長久手市: 課ごとの資料が並ぶ
    "24443": replace(DEFAULT_RULE, drop=_NOT_MINUTES + r"|議員議事録"),  # 大台町: 日ごとの全部と、議員ごとの切り出し
    "31372": replace(DEFAULT_RULE, follow=r"会議録", keep=r"\d月\d+日"),  # 北栄町: 議決の結果が並ぶ
    "33215": replace(DEFAULT_RULE, keep=r"議事録|会議録"),  # 美作市: 「議事録：」と「議会結果：」
    "40221": replace(DEFAULT_RULE, drop=_NOT_MINUTES + r"|全文"),  # 太宰府市: 定例会の全文と、日ごと
    "41345": replace(DEFAULT_RULE, drop=_NOT_MINUTES + r"|^一般質問[（(](?:令和|平成)"),  # 上峰町: 質問の通告
    "44202": replace(DEFAULT_RULE, keep=r"会議録", drop=_NOT_MINUTES + r"|教育会議"),
    # 古殿町（2026-12-25）: 1 頁に「令和７年９月定例会」の行と「１号（９月１２日議案上程）」の PDF が並ぶ。
    "07505": SiteRule(
        keep=r"\d+号",
        title=("lead", "=会議録", "label"),
        lead=r"((?:令和|平成)[\d元]+年\d+月(?:定例会|臨時会))",
        year=("title",),
    ),
    # 常陸太田市（2026-12-25）: 1 会議 1 頁。頁の題が「令和5年第5回定例会（9月）」、文書は
    # 「9月1日（金）：開会，議案説明」。同じ PDF が「関連ファイル」にもう一度並ぶ。
    "08212": SiteRule(
        follow=r"(?:定例会|臨時会).*/kaigiroku/page\d+",
        title=("page", "=会議録", "label"),
        page_trim=r" *\| 常陸太田市公式ホームページ$",
        # 「12月1日（金）：開会，議案説明R05.12.01 令和５年常陸太田市第７回定例会（第１号）」。後ろは同じことの書き直し。
        label_trim=r"(?<=\S)(?:[RＲHＨ]\s*[\d０-９]|令和|平成).*$",
        year=("title",),
    ),
    # 米子市（2026-12-25）: 委員会ごとの頁 → 「令和7年度」の頁に「令和8年3月16日会議録」と並ぶ。
    # 委員会の名前は、委員会の頁では頁の題、年度の頁では h3 の見出しにある。もう片方は年度だけなので落とす。
    "31202": SiteRule(
        follow=r"委員会(?:会議録)? .*/\d+\.htm|^(?:令和|平成)(?:\d+|元)年度 .*/\d+\.htm",
        keep=r"会議録",
        title=("page", "heading", "label"),
        page_trim=r"/米子市ホームページ$|^(?:令和|平成)(?:\d+|元)年度(?=/|$)",
        heading=r"h3",
        heading_trim=r"^(?:令和|平成)(?:\d+|元)年度$|^委員会会議録$",
        year=("label",),
    ),
    # 大木町（2026-12-25）: 「2023年（令和5年)」→「会議録」→「12月定例会会議録」の頁に日ごとに並ぶ。
    "40522": SiteRule(
        follow=r"^20\d{2}年.*/teirei/|会議録 .*/teirei/",
        keep=r"定例会|臨時会|会議録",
        title=("page", "label"),
        page_trim=r"／大木町$",
        year=("label", "shelf"),
    ),
}


def site_rule(code: str) -> SiteRule:
    code = str(code or "").strip()
    rule = SECOND_RULES.get(code, DEFAULT_RULE)
    extra = second_sources.entry_urls(code)[1:]
    return replace(rule, entry_urls=(*rule.entry_urls, *extra)) if extra else rule
