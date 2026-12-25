#!/usr/bin/env python3
"""汎用 PDF 巡回（gikai_pdf）に渡す、自治体ごとの短い決まり。

自治体サイトの会議録の一覧は、リンク文字列だけでは会議の名前が分からないことがある。
美深町は見出しの下に「会議録」、日之影町は表の行の右端に「会議録（3月3日）」、
斜里町は「第7回・令和5年3月1日」の行に「会議記録」とだけ書いている。汎用の巡回は
文字列しか見ないので、題名が「会議録」だけになったり、同じ頁の議決結果・質問の一覧・
部ごとの抜き出しまで拾ったりする。

取得器を 1 自治体ごとに書く代わりに、「どのリンクを辿るか・どの文書を採るか・題名を
どこから組むか」だけをここへ書く。ここに無い自治体の巡回は何も変わらない。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urljoin

from bs4.element import NavigableString

from kami_city_pdf import clean_pdf_label, extract_year_info, normalize_href, normalize_space


@dataclass(frozen=True)
class SiteRule:
    """1 自治体ぶんの決まり。正規表現は全角の英数字を半角に直した文字列に当てる。"""

    # 辿るリンク（「リンク文字列 URL」に当てる）。既定では入口の頁だけを見る。
    follow: str = r"(?!)"
    # 採る文書と落とす文書（リンク文字列に当てる）。
    keep: str = ""
    drop: str = r"(?!)"
    # 落とす見出し（「議事日程」の見出しの下に、会議録と同じ「定例会1日目」が並ぶ頁）。
    skip_heading: str = r"(?!)"
    # 拡張子の無い文書の URL（「リンク文字列 URL」に当てる）。
    document: str = r"(?!)"
    # 題名の部品。page（頁の題）・upper（1 つ上の見出し）・heading（直前の見出し）・row（表の行の見出し）・
    # row_head（そのうち見出しの欄だけ）・shelf（たどってきた年）・lead（直前の本文から
    # lead の正規表現で抜いた字）・label（リンク文字列。最後に置く）。
    # `=` で始まるものはその字をそのまま入れる。
    title: tuple[str, ...] = ("label",)
    heading: str = r"h[2-5]"
    # 1 つ上の見出しの要素（「令和8年」の h2 の下に「定例会」の h3 が並ぶ頁）。
    upper: str = ""
    lead: str = ""
    # 文書を名乗らないリンク文字列（「（PDF269KB）」だけなど）。当たったら、前のリンクや
    # 見出しからこのリンクまでの本文（「11月28日（開会日）」）をリンク文字列とみなす。
    bare: str = ""
    # 頁の題から落とす字。
    page_trim: str = r"(?!)"
    # 見出し（heading・upper）から落とす字。
    heading_trim: str = r"(?!)"
    # リンク文字列から落とす字。
    label_trim: str = r"(?!)"
    # 開催年を探す順。
    year: tuple[str, ...] = ("title", "page", "shelf")
    # 登録した入口のほかに見る頁。会議録が委員会ごとに別の頁へ分かれているときに使う。
    entry_urls: tuple[str, ...] = ()


SITE_RULES: dict[str, SiteRule] = {
    # 赤井川村（2026-12-25）: 1 頁に全部の会議録が並ぶ。同じ頁から定例会の結果・日程へも
    # 飛べるので、頁の外へは出ない。
    # 議員が一般質問で配った資料の PDF も混じる。
    "01409": SiteRule(keep=r"会議"),
    # 比布町（2026-12-25）は決まり無しで取れる（「令和8年議会会議記録」の頁に並ぶ）。
    # 美深町（2026-12-25）: 「議会開催状況（令和8年）」の頁に、会議名の見出し（h3）と
    # 「会議録」「議決結果」が並ぶ。議会の頁には議会だより・所管事務調査報告・
    # 政策提案書の PDF もあるので、開催状況の頁だけを辿る。特別委員会の見出しは
    # 「決算審査特別委員会（平成30年度決算）」なので、開催年は頁の題から取る。
    "01469": SiteRule(
        follow=r"議会開催状況",
        drop=r"決結果|審査日程",
        title=("heading", "label"),
        heading=r"h3",
        year=("page", "title"),
    ),
    # 猿払村（2026-12-25）: 「令和７年村議会議事録」の頁に、定例会の見出しごとに
    # 「一般質問全員分」と、それを議員ごとに切り出した PDF が並ぶ。全員分だけを採る。
    # 質問が 1 人だけの回は「一般質問（小山内議員）」と書く。
    "01511": SiteRule(
        follow=r"村議会議事録|^一般質問 .*/category/",
        keep=r"一般質問",
        title=("page", "heading", "label"),
        year=("title",),
    ),
    # 斜里町（2026-12-25）: 本会議の会議録は無いが、委員会の会議記録が表に並ぶ。
    # 表の行は「第7回｜令和5年3月1日｜議案・資料｜会議記録」。
    "01545": SiteRule(
        follow=r"委員会|全員協議会",
        keep=r"会議記録",
        title=("page", "row", "label"),
        year=("title",),
    ),
    # 浦河町（2026-12-25）: 審議の結果 → 年 → 会議の種類 → 会議 と深く、リンク文字列は
    # 「本会議」や「厚生文教常任委員会」だけ。1 つの会議の頁に日ごとの会議録が並び、
    # 文書の文字列は「令和7年12月11日」だけなので、会議の名前は頁の題から取る。
    "01607": SiteRule(
        follow=r"/gyosei/council/\?(?:category=(?!157|159|216|220)|content=(?!1075))\d+",
        keep=r"(?:令和|平成)[\d元]+年\d+月\d+日|会議録",
        title=("page", "=会議録", "label"),
        year=("title", "page"),
    ),
    # 中標津町（2026-12-25）: 本会議の会議録は無いが、予算・決算の審査特別委員会の会議録が
    # ある。「全体」と、同じ中身を部ごとに切り出した PDF が並ぶので「全体」だけを採る。
    "01692": SiteRule(
        keep=r"全体",
        title=("page", "=会議録", "lead", "label"),
        page_trim=r"からのお知らせ$",
        # 「3月10日（全体）」「0全体」。日はその上の文から取れる。
        label_trim=r"[（(][^（(]*全体[^）)]*[）)]$|^0全体$",
        lead=r"((?:令和|平成)[\d元]+年[^に。]*)に議場で行われた委員会会議録",
        year=("title",),
        entry_urls=("https://www.nakashibetsu.jp/gikai/yosansinsa/",),
    ),
    # 平泉町（2026-12-25）: 2 頁に 500 件あまり。1 日ごとに「出席者名簿・議事日程」と
    # 「会議経過」に分かれ、発言は会議経過にしかない。
    "03402": SiteRule(
        follow=r"会議録[（(](?:令和|平成)",
        keep=r"会議の?経過|議案上程・審議",
        year=("title",),
    ),
    # 尾花沢市（2026-12-25）: 「令和元年（平成31年）」→「3月定例会」と辿った先の文書は
    # 「【3月4日（月）本会議会議録】」で、年も会議名も書いていない。同じ頁に、同じ日の
    # 議事日程（「平成31年3月4日（月）本会議」）も並ぶ。
    "06212": SiteRule(
        # 令和4年9月からは「会議録」と書かず「令和6年9月5日本会議」「本会議9月5日」とだけ書く。
        # 曜日の付いた「令和4年6月14日（火）本会議」は議事日程なので採らない。
        follow=r"/gikai-kaigiroku/gikai-r",
        keep=r"会議録|^「?(?:(?:令和|平成)\d+年\d+月(?:\d+日)?(?:臨時会)?(?:本会議|決算特別|予算特別|臨時会)|(?:本会議|(?:決算|予算)特別委員会)\d)",
        drop=r"目次|日程表",
        title=("shelf", "page", "=会議録", "label"),
        label_trim=r"^「|」$|」をダウンロードする.*$",
        year=("title", "shelf"),
    ),
    # 刈羽村（2026-12-25）: 「会議録」の分類（life_genre=169）を 10 件ずつめくり、
    # 1 回ずつの記事に号ごとの PDF が並ぶ。お知らせ全体の一覧へは出ない。
    "15504": SiteRule(
        follow=r"会議録.*/info/detail\.jsp|/info/result\.jsp\?.*life_genre=169&.*p=\d+",
        keep=r"会議録|議事録",
    ),
    # 神津島村（2026-12-25）: 1 回ずつの記事に PDF が 1 つ。リンク文字列はどれも
    # 「神津島村議会定例会会議録：PDF」で、回は記事の題「…会議録(令和8年第3回)」にある。
    "13364": SiteRule(
        follow=r"会議録",
        title=("page",),
        year=("title",),
    ),
    # 池田町（福井、2026-12-25）: 「令和5年度定例会・臨時会結果報告」の頁に
    # 「会議録です。原本とは一部異なる場合があります」として日ごとの PDF が並ぶ。
    # 文字列は「令和5年6月定例会 初日」で、会議録とは書いていない。
    "18382": SiteRule(
        # 平成26年度からの年の頁は「定例会・臨時会結果報告」の下に「平成28年度」と並ぶ。
        follow=r"定例会・臨時会|^(?:令和|平成)(?:\d+|元)年度 .*/1946/",
        keep=r"定例会|臨時",
        title=("=池田町議会会議録", "label"),
        year=("title",),
    ),
    # 西桂町（2026-12-25）: 議会掲示板 → 年度 → 会議 と辿った記事に「本会議録」「議決結果」
    # 「議事日程」「総務委員会議案審査報告書」が並ぶ。記事の題は「３月定例会」だけなので、
    # 年度は掲示板の名前から取る。
    "19423": SiteRule(
        follow=r"年度議会掲示板|(?:定例|臨時)(?:町?議)?会 .*/[Ii]nfo/\d+",
        keep=r"会議録",
        title=("shelf", "page", "label"),
        page_trim=r"^.*- 西桂町 - ",
        year=("shelf",),
    ),
    # 宇多津町（2026-12-25）: 会議録の棚と同じ「site/gikai」に、濁点が離れた字で書いた
    # 議会だより（「議会た゛より71号」）があり、題名の判定に当たらない。棚の外へは出ない。
    "37386": SiteRule(follow=r"会議録", keep=r"会議録"),
    # 有田町（2026-12-25）: 公開しているのは一般質問の会議録だけ。文字列は
    # 「一般質問（池田議員、諸隈議員、中島議員）」で、会議名は見出し、日は表の行にある。
    "41401": SiteRule(
        follow=r"^20\d{2} .*/list\d+",
        keep=r"一般質問[（(]",
        title=("heading", "=会議録", "row", "label"),
        heading=r"h3",
        year=("title",),
    ),
    # 南阿蘇村（2026-12-25）: 会議録・審議結果・中継の年の棚が、どれも「令和8年」の
    # 文字列で並ぶ。年の棚は全部開き、「会議録」と付いた記事だけを辿る。
    "43433": SiteRule(
        follow=r"^(?:令和|平成)[^ ]*年 .*/list\d+|会議録.*/kiji\d+",
        keep=r"会議録",
    ),
    # 牟岐町（2026-12-25）: 1 回ごとの記事に、一般質問の逐語（質問者ごと）だけが PDF で並ぶ。
    # 文字列は「01 木本議員」で、開催日はその上の「第２日 令和８年６月１２日（金）」にある。
    "36383": SiteRule(
        follow=r"^(?:令和|平成)[^ ]*年 *第\d+回牟岐町議会(?:定例会|臨時会) .*/doc/\d+|/category/gikai/teirei/more@",
        keep=r"議員",
        # 「議員提案説明」「議員議案提案説明」は提案理由の説明文。質問と答弁だけの文書は
        # 出席者も開議も書いていないので、題名に「会議録」が無いと本文の判定で落ちる。
        drop=r"提案",
        title=("page", "lead", "=会議録（一般質問及び答弁）", "label"),
        lead=r"^((?:令和|平成)[\d元]+年\d+月\d+日)",
        label_trim=r"^[\d\s.．、]+",
        year=("title",),
    ),
    # 芸西村（2026-12-25）: 「会議録及び議会の結果(令和８年)」の頁に「R8.3.10　会議録」と並ぶ。
    # 同じ頁に表紙・目次、一般質問の通告、議決結果もある。
    "39307": SiteRule(
        follow=r"^会議録及び議会の結果",
        keep=r"会議録",
        drop=r"目次|表紙|通告",
        title=("=芸西村議会", "label"),
        year=("page",),
    ),
    # 日之影町（2026-12-25）: 年の棚は「令和8年本会議」。表の行の見出しが会議名、
    # 右端に「会議録（3月3日）」。同じ行に会期日程と一般質問の通告も並ぶ。
    "45442": SiteRule(
        follow=r"年本会議",
        keep=r"会議録",
        title=("shelf", "row_head", "label"),
        year=("shelf", "page"),
    ),
    # --- 2026-12-25 に入口を直した自治体（ここから下は自治体コード順） ---
    # 赤平市（2026-12-25）: 「会議録」の記事に令和6年から、下のリンクの先に平成20年からの年の頁が
    # ある。古い年の文書は「12月10日会議録」だけなので、会期は見出しから取る。
    "01218": SiteRule(
        follow=r"年会議録 ",
        keep=r"会議録",
        title=("heading", "=会議録", "label"),
        heading=r"h[23]",
        heading_trim=r"[（(].*$",
        label_trim=r"会議録$",
        year=("title",),
    ),
    # 浦臼町（2026-12-25）: 見出し「令和８年 一般質問通告、議決結果、会議録」の下の表に、会期ごと
    # に通告・議決結果・会議録が並ぶ。
    "01431": SiteRule(
        keep=r"^会議録",
        title=("heading", "row", "label"),
        heading=r"h2",
        heading_trim=r"\s*(?:一般質問通告|会議録).*$",
        year=("title",),
    ),
    # 雨竜町（2026-12-25）: 「令和8年」（h2）→「定例会」（h3）→「第1回」（文）→「会議録」と分か
    # れ、同じ所に議案・議決結果が並ぶ。公開しているのは令和6年から。
    "01436": SiteRule(
        keep=r"会議録",
        title=("upper", "heading", "lead", "label"),
        heading=r"h3",
        upper=r"h2",
        lead=r"^(第\d+回)$",
        year=("title",),
    ),
    # 浦幌町（2026-12-25）: 本会議は平成17年から「令和8年浦幌町議会会議録」の頁、委員会は「令和8年
    # 浦幌町議会会議記録」の頁に分かれている。本会議の文字列は「第3回第1号【9月1日開催】」。委員会
    # の頁には、会議録と並んで議会へ出した調査報告書もある。
    "01649": SiteRule(
        follow=r"年浦幌町議会会議録|会議記録|委員会.*会議録|会議録.*委員会",
        drop=r"報告書|報告$",
        title=("page", "heading", "label"),
        heading=r"h3",
        heading_trim=r"[（(]会期.*$",
        year=("page",),
        entry_urls=("https://www.urahoro.jp/council/?category=120",),
    ),
    # 野辺地町（2026-12-25）: 年 → 会議の記事と辿る。文書の URL に拡張子が無く（
    # /download_file/view/）、文字列は「本会議第１号（１２月 ８日）【開会、提案理由説明、委員会報
    # 告】」。
    "02401": SiteRule(
        follow=r"/gikai/2787/",
        drop=r"目次",
        document=r"/download_file/view/",
        title=("page", "=会議録", "label"),
        year=("title",),
    ),
    # 七戸町（2026-12-25）: 年ごとの「定例会・臨時会 会議録」の頁に PDF が並ぶ。文字列に年が無い。
    "02402": SiteRule(
        follow=r"定例会・臨時会 会議録",
        title=("shelf", "=七戸町議会会議録", "label"),
        year=("shelf",),
    ),
    # 南部町（青森）（2026-12-25）: 会議録の棚に、年度の頁が令和元年度以前から並ぶ。議会トップには
    # 令和3年度からしか出ない。会期は見出しにある。
    "02445": SiteRule(
        follow=r"年度(?:以前の)?(?:議会)?会議録",
        title=("heading", "=会議録", "label"),
        heading=r"h2",
        year=("title", "shelf"),
    ),
    # 新郷村（2026-12-25）: 「令和8年会議録」の頁に PDF が並ぶ。頁の題は「新郷村｜令和8年会議録」。
    "02450": SiteRule(
        follow=r"年会議録",
        title=("page", "label"),
        page_trim=r"^新郷村[|｜]",
        year=("title", "shelf"),
    ),
    # 西和賀町（2026-12-25）: 「会議日程・質問通告・議決結果」の 2 頁（令和5年4月まで・5月から）に、
    # 会期の見出しと日程・通告・議案と並んで会議録がある。会議録の文字列は「R050302（本会議）施政
    # 方針・教育方針・条例」「230510（本会議）」。
    "03366": SiteRule(
        follow=r"会議日程・質問通告・議決結果",
        keep=r"^[RH]?\d{6}|会議録",
        drop=r"日程",
        title=("heading", "=会議録", "label"),
        heading=r"h3",
        year=("title",),
    ),
    # 塩竈市（2026-12-25）: 本会議・常任委員会・特別委員会・全員協議会などの会議録が、同じ分類の別
    # の頁に分かれている。どの頁も名前に「会議録」が付く。
    "04203": SiteRule(
        follow=r"会議録",
        keep=r"会|日",
        year=("title",),
    ),
    # 大玉村（2026-12-25）: 「令和8年分会議録」の頁に、会期の見出しと「1月21日（第1日目）」が並ぶ。
    # 静的な置き場とみなしていた間（static-kaigiroku-dir）は 65 件だけだった。
    "07322": SiteRule(
        follow=r"年分会議録",
        title=("page", "heading", "label"),
        heading=r"h3",
        year=("page",),
    ),
    # 柳津町（福島）（2026-12-25）: 「令和7年議会会議録」の頁に、会期の見出しと「第1日」が並ぶ。令
    # 和元・2年の頁は 404。
    "07423": SiteRule(
        follow=r"議会会議録",
        title=("heading", "=会議録", "label"),
        heading=r"h[2-4]",
        year=("title", "page"),
    ),
    # 境町（茨城）（2026-12-25）: 公開しているのは一般質問の会議録だけで、質問者ごとに PDF が分か
    # れている。文字列は議員の名前だけなので、会期は頁の題から取る。去年より前は「それ以前」の棚に
    # ある。
    "08546": SiteRule(
        follow=r"一般質問(?:会議録)? \S*/page\d+|^(?:令和|平成)[^ ]*年 \S*/dir\d+|^それ以前 \S*/dir001489",
        drop=r"移住応援ガイド",
        title=("page", "=会議録", "label"),
        page_trim=r"会議録$",
        year=("title",),
    ),
    # 上三川町（2026-12-25）: 議会会議録 → 年 → 会期の記事と辿り、文書は「11月28日」だけ。頁の題
    # は「令和7(2025)年第5回議会定例会(12月)会議録」。
    "09301": SiteRule(
        follow=r"年.*/genre3-|会議録 .*/info-|/genre3-\d+-0*[2-9]",
        keep=r"^\d+月\d+日",
        title=("page", "label"),
        page_trim=r"[（(]\d{4}[）)](?=年)",
        year=("title",),
    ),
    # 高山村（群馬）（2026-12-25）: URL が変わり、前の頁は 404。見出しに会期、リンク文字列は「第1
    # 号 3月5日」。
    "10428": SiteRule(
        keep=r"定例会|臨時会|会議録",
        title=("heading", "label"),
        heading=r"h2",
        year=("heading",),
    ),
    # 玉村町（2026-12-25）: 「令和8年玉村町議会会議録」の頁に、会期ごとの表があり「第1号【9月1日】」
    # と並ぶ。目次だけの PDF もある。
    "10464": SiteRule(
        follow=r"議会の会議録",
        drop=r"目次",
        title=("lead", "=会議録", "label"),
        lead=r"^((?:令和|平成)[\d元]+年第\d+回(?:定例会|臨時会).*)$",
        year=("title",),
    ),
    # 邑楽町（2026-12-25）: 年の頁（「令和8年」「平成28年」）に、会期の見出しと「6月8日 日程第1号」
    # が並ぶ。臨時会の会議録は「5月21日 議事日程」と書いてあるが、中身は会議録（21 件）。
    "10525": SiteRule(
        follow=r"/s049/070/020/\S+(?:roku|R\d+)\.html$",
        keep=r"日程|\d+月\d+日|会議録",
        title=("page", "heading", "=会議録", "label"),
        heading=r"h[23]",
        label_trim=r"\s*議事日程$",
        year=("title", "shelf"),
    ),
    # 中川村（長野）（2026-12-25）: 年ごとの棚が 10 件ずつめくる形で、「令和８年９月定例会はこちら
    # から」の頁に PDF がある。文字列は「中川村議会定例会 令和８年９月11日」で、会議録とは書いてい
    # ない。
    "20386": SiteRule(
        follow=r"(?:定例会|臨時会).*こちら|/list30-185-\d",
        title=("=中川村議会会議録", "label"),
        year=("title", "page"),
    ),
    # 小布施町（2026-12-25）: 議会の「会議録」の棚。年 → 会議の記事と辿る。文書は「令和８年６月２
    # 日会議録 第１号」、古い年は「小布施町R02年６月会議３号」。
    "20541": SiteRule(
        follow=r"年 小布施町議会 |会議 .*/docs/",
        keep=r"会議録|会議\d+号",
        title=("page", "=会議録", "label"),
        page_trim=r"\s*-\s*小布施町$",
        year=("title",),
    ),
    # 八百津町（2026-12-25）: 「2026年議会会議録」の頁に「第1回臨時会」とだけ書いた PDF が並ぶ。年
    # は頁の題から取る。
    "21505": SiteRule(
        follow=r"年議会会議録",
        title=("page", "label"),
        label_trim=r"[（(]pddf.*$",
        year=("title",),
    ),
    # 美浜町（愛知）（2026-12-25）: 「美浜町議会開催状況」の 1 頁に、年の見出しごとの表で平成24年
    # から並ぶ。同じ行に議案があり、令和3・4年には「令和4年11月臨時会」とだけ書いた議決の一覧もあ
    # る。平成30年までの会議録は「平成30年3月定例会」とだけ書いてある。
    "23446": SiteRule(
        keep=r"会議録|^平成\d+年\d+月(?:第\d+回)?(?:定例会|臨時会)",
        drop=r"議案",
        year=("title",),
    ),
    # 玉城町（2026-12-25）: 「令和8年 議会議事録」の頁に、会期の見出しと「第1号」が並ぶ。
    "24461": SiteRule(
        follow=r"年 ?議会議事録",
        title=("heading", "=会議録", "label"),
        heading=r"h2",
        year=("title",),
    ),
    # 和束町（2026-12-25）: 年 → 会期 → 「議事録」と深い。過去の分は年の範囲ごとに棚が分かれてい
    # るので、棚を全部入口にする。日程・審議結果・通告も並ぶ。令和元年は臨時会の会議録しか載ってい
    # ない。
    "26365": SiteRule(
        follow=r"年 ?議会|年 (?:定例会|臨時会)|^議事録|第\d+回|過去の会議",
        drop=r"日程|審議結果|通告|議案書",
        skip_heading=r"議事日程|審議結果|議案|一般質問|会期",
        title=("shelf", "page", "=会議録", "heading", "label"),
        heading=r"h[2-4]",
        page_trim=r"^(?:令和|平成)[\d元]+年議会$",
        heading_trim=r"^議事録$|^キーワードから探す$",
        year=("title",),
        entry_urls=(
            "https://www.town.wazuka.lg.jp/kakukanogoannai/gikaijimukyoku/machigikai/1/index.html",
            "https://www.town.wazuka.lg.jp/kakukanogoannai/gikaijimukyoku/machigikai/1/kakonogikai_reiwa5-/index.html",
            "https://www.town.wazuka.lg.jp/kakukanogoannai/gikaijimukyoku/machigikai/1/kakonogikai_reiwa1-5/index.html",
            "https://www.town.wazuka.lg.jp/kakukanogoannai/gikaijimukyoku/machigikai/1/kakonogikai_heisei26-30/index.html",
        ),
    ),
    # 明日香村（2026-12-25）: 「本会議（議会日程・会議録）」から会議の頁へ辿る。会議録を載せ始めた
    # のは令和7年第4回定例会から。
    "29402": SiteRule(
        follow=r"/gyosei_gikai_nittei",
        keep=r"会議録",
        title=("heading", "label"),
        year=("title",),
    ),
    # 美浜町（和歌山）（2026-12-25）: URL が変わり、前の頁は 404。「令和8年会議録」の頁に、会期の
    # 見出しと「第1号」が並ぶ。平成26年までの分は新しいサイトに無い。
    "30381": SiteRule(
        follow=r"年 ?会議録",
        drop=r"目次",
        title=("heading", "=会議録", "label"),
        heading=r"h2",
        year=("title",),
    ),
    # 那智勝浦町（2026-12-25）: 議会の分類に「令和8年 那智勝浦町議会 会議録」の頁が並ぶ。
    "30421": SiteRule(
        follow=r"年 ?那智勝浦町議会 会議録",
        keep=r"会議録",
        year=("title",),
    ),
    # 若桜町（2026-12-25）: 1 頁に、会期の見出しと「1日目」が平成30年から並ぶ。
    "31325": SiteRule(
        title=("heading", "=会議録", "label"),
        heading=r"h2",
        year=("title",),
    ),
    # 矢掛町（2026-12-25）: 議会の頁に、議会だよりや日程と並んで会議録がある。令和5年の途中までは
    # 1 会期が 1 つの PDF で、「議会会議録一覧」の頁にある。
    "33461": SiteRule(
        follow=r"^(?:令和|平成)[\d元]+年\d+月(?:定例会|臨時会) .*\.html|過去の会議録",
        skip_heading=r"日程|審議結果|名簿|だより|委員会|選挙",
        title=("page", "=会議録", "label"),
        heading=r"h2",
        page_trim=r"^議会$|^議会会議録一覧$",
        year=("title",),
    ),
    # 海田町（2026-12-25）: 本会議（平成13年から）と委員会（平成25年から）の会議録が別の一覧にある。
    # 年の頁の文書は「令和7年第9回定例会第1日目（12月2日）」。
    "34304": SiteRule(
        follow=r"年[^ ]* \S*/soshiki/33/\d+\.html",
        title=("=海田町議会会議録", "label"),
        year=("title", "page"),
        entry_urls=("https://www.town.kaita.lg.jp/site/gikai/15804.html",),
    ),
    # 綾川町（2026-12-25）: 町議会の専用サイト。文書の URL に拡張子が無く、文字列は「会議録（PDF）」。
    # 回の名前は頁の題にある。
    "37387": SiteRule(
        follow=r"^\d+月(?:第\d+回)?(?:定例会|臨時会)",
        keep=r"^会議録",
        document=r"^会議録\(PDF",
        title=("page", "label"),
        label_trim=r"[（(]PDF.*$",
        year=("title",),
    ),
    # 松前町（愛媛）（2026-12-25）: 会議録の棚の隣に議会だよりの棚があり、題名の判定に当たらない切
    # り抜きが混ざっていた。「会議録」の付いた頁だけを辿る。文字列は「会議録（令和8（2026）年9月定
    # 例会）」、平成30年までは「会議録（2018年12月定例会）」。令和4年第1回臨時会だけ、文字列に「会
    # 議録」が無い。
    "38401": SiteRule(
        follow=r"会議録",
        keep=r"会議録|第\d+回(?:定例会|臨時会)",
        title=("=松前町議会", "=会議録", "label"),
        label_trim=r"[（(]\d{4}[）)](?=年)|^[（(](?=令和|平成)",
        year=("title", "page"),
    ),
    # 仁淀川町（2026-12-25）: 「令和８年 仁淀川町議会 会議録」の頁に「令和８年 第１回 臨時会」と並
    # ぶ。
    "39387": SiteRule(
        follow=r"年 仁淀川町議会 会議録",
        title=("=仁淀川町議会会議録", "label"),
        year=("title",),
    ),
    # 佐川町（2026-12-25）: 「令和8年 議事録」の頁に、会期の見出しと「1日目（R8.3.6）」が並ぶ。文
    # 書の URL は /file/?t=LD で拡張子が無く、名前に「臨時会」と入った文書だけが採れていた。
    "39402": SiteRule(
        follow=r"年 議事録 .*hdnKey=",
        document=r"/file/\?t=LD",
        title=("page", "heading", "label"),
        heading=r"h3",
        page_trim=r"[（(]議事録[）)]|\s*議事録",
        year=("title",),
    ),
    # 八女市（2026-12-25）: 1 会期が 1 頁で、日ごとの見出しの下に PDF が並ぶ。文字列は「令和8年2月
    # 25日」だけなので、会期は頁の題から取る。日程・議決結果・通告も同じ頁にある。
    "40210": SiteRule(
        follow=r"八女市議会.*会議録|/shisei/12/7/(?:kako|R\d|H\d)",
        keep=r"^(?:令和|平成)[\d元]+年\d+月\d+日",
        title=("page", "label"),
        year=("title",),
    ),
    # 大川市（2026-12-25）: 1 頁に「令和8年9月定例会」の見出し（h2）と「8月31日」のリンクが並ぶ。
    # 題名が日付だけだと、本文から読んだ会議名も同じになり、名前がぶつかって 14 件しか残らなかった。
    "40212": SiteRule(
        keep=r"^\d*月\d+日",
        title=("heading", "=会議録", "label"),
        heading=r"h2",
        year=("title",),
    ),
    # 筑前町（2026-12-25）: 会議録の分類に年の頁があり、会期ごとの頁に PDF が並ぶ。静的な置き場と
    # みなしていた間（static-kaigiroku-dir）は 101 件だけだった。
    "40447": SiteRule(
        follow=r"会議録|/li/100/050/\d+/|議事録",
        title=("page", "label"),
        year=("title",),
    ),
    # 大刀洗町（2026-12-25）: 「令和8年 会議録」の頁だけを辿る。議会のお知らせには一般質問の一覧表
    # の PDF がある。文字列の終わりに「PDF：1367KB」と付く。
    "40503": SiteRule(
        follow=r"年(?:\(平成31年\))? *会議録 .*/kiji\d+/",
        label_trim=r"\s*PDF[:：]\s*[\d,.]+.*$",
        year=("title", "shelf"),
    ),
    # 添田町（2026-12-25）: 「会議録を公開します」の頁が今年の分で、下の「令和7年」などの先が年ご
    # との頁。文字列は「第1回定例会（第1日）」、年は表の見出しにある。
    "40602": SiteRule(
        follow=r"^(?:令和|平成)[^ ]*年 .*/site/gikai/\d+\.html",
        keep=r"定例会|臨時会|会議録",
        title=("row", "=添田町議会会議録", "label"),
        year=("title", "shelf"),
    ),
    # 鹿島市（2026-12-25）: 年ごとの頁に、会期の見出しと「11月28日（開会日）（PDF269KB）」が並ぶ。
    # リンクになっているのは大きさの字だけなので、その前の文を文字列とみなす。平成25年などは「12
    # 月2日」と空白が入る。目次・議決の一覧も並ぶ。
    "41207": SiteRule(
        follow=r"^(?:令和|平成)[\d元]+年(?:・令和元年)? .*/main/\d+\.html",
        keep=r"\d+ ?月 ?\d+ ?日",
        drop=r"目次|概要|議決",
        title=("shelf", "heading", "=会議録", "label"),
        heading=r"h[2-3]",
        bare=r"^[（(]*(?:PDF)?[\s\d.,]*(?:KB|MB)?[）)]*$",
        heading_trim=r"会議録.*$|【会期】.*$",
        year=("shelf", "title"),
    ),
    # 水上村（2026-12-25）: 1 頁の中で「【令和8年】」の文の下に「第1回定例会」が並ぶ。
    "43507": SiteRule(
        follow=r"議会会議録",
        keep=r"第\d+回",
        title=("lead", "=水上村議会会議録", "label"),
        lead=r"^【((?:令和|平成)[\d元]+年)】$",
        label_trim=r"^[○〇]",
        year=("title",),
    ),
    # 日置市（2026-12-25）: 1 頁に平成17年からの全部が並ぶ。文字列は「会議録（PDF：4,157KB）」（平
    # 成29年9月だけ「議事録」）で、会期の名前は直前の文にしか無い。
    "46216": SiteRule(
        keep=r"会議録|議事録",
        title=("lead", "label"),
        lead=r"^((?:令和|平成)[\d元]+年第\d+回(?:定例会|臨時会).*)$",
        year=("title",),
    ),
    # 今帰仁村（2026-12-25）: 年の頁と会期ごとの頁に「12月21日（第4号）一般質問」と並ぶ。平成23年
    # から29年は「議会議事録」の先の、総務課の区画にある。目次・通告書・会期日程・議決結果の PDF
    # は採らない。令和元年の分は ZIP なので採れない。
    "47306": SiteRule(
        follow=r"/gijiroku/(?:heisei|\d+\.html|index)|議会議事録 .*/somuka/3/5/2/2/\d+\.html",
        keep=r"\d+月\d+[日号]|議事録|会議録|定例|臨時",
        drop=r"目次|通告|議決結果|^(?!.*会議録).*日程",
        skip_heading=r"議事日程",
        title=("page", "heading", "=議事録", "label"),
        heading=r"h[23]",
        page_trim=r"\s*(?:議会)?\s*議事録$",
        year=("title", "shelf"),
    ),
    # 伊平屋村（2026-12-25）: 議会が載せているのは、定例会の一般質問の逐語だけ（令和6年から）。
    "47359": SiteRule(
        follow=r"定例会【一般質問】",
        keep=r"定例会一般質問",
        title=("=伊平屋村議会会議録（一般質問）", "label"),
        year=("title",),
    ),
}


def site_rule(code: str) -> SiteRule | None:
    return SITE_RULES.get(str(code or "").strip())


@dataclass(frozen=True)
class SiteDocument:
    url: str
    title: str
    year_label: str
    source_year: int | None


def _plain(value: str) -> str:
    return normalize_space(unicodedata.normalize("NFKC", str(value or "")))


# 「…（議案審議等）.pdf [123KB pdfファイル]」（平泉町）のように、文字列の末尾に
# ファイル名の拡張子や大きさの注記が残る。閉じ括弧を書き損じた「[1[29KB」もある。
# 池田町（福井）は「（ＰＤＦ形式 1,030キロバイト）」と全角で、牟岐町の古い年は
# 「.pdf(360KBytes)」と書く。
_FILE_NOTE_RE = re.compile(
    r"\s*[\[［][^\]］]*(?:KB|MB|pdf)[^\]］]*[\]］」]?\s*$"
    r"|\s*[（(][^（(）)]*(?:ＰＤＦ|キロバイト|メガバイト)[^（(）)]*[）)]\s*$"
    r"|\s*[（(][\d.,]+\s*[KM]Bytes[）)]\s*$"
    r"|\s*[.．]?pdf\s*$",
    re.IGNORECASE,
)


_STARTS_WITH_YEAR_RE = re.compile(r"\s*(?:令和|平成|昭和)\s*[\d０-９元]+\s*年")


def document_label(pieces: list[str]) -> str:
    """同じ文書へのリンクを 1 つの文字列にする。

    平泉町・赤井川村には、1 つの題名が 2 つの a 要素に割れている文書がある
    （「第２回臨時会本会議 第１日(」「令和５年５月２２日開催)」）。池田町（福井）は同じ PDF に
    題名を 2 つ付けている（「平成29年9月定例会終日会議録」「平成29年9月定例会（第2日）」）ので、
    年から始まる 2 つ目の題名はつながない。
    """
    joined = ""
    for piece in pieces:
        if not piece or piece in joined:
            continue
        if joined and _STARTS_WITH_YEAR_RE.match(piece) and extract_year_info(joined)[1] is not None:
            continue
        joined += piece
    label = normalize_space(joined)
    previous = None
    while label and label != previous:
        previous = label
        label = _FILE_NOTE_RE.sub("", clean_pdf_label(label)).strip()
    return label


def page_name(soup) -> str:
    """頁の題。h1 がサイト名の取得元（中標津町）があるので title を先に見る。"""
    title = soup.find("title")
    text = normalize_space(title.get_text(" ", strip=True)) if title is not None else ""
    if text:
        parts = [part.strip() for part in re.split(r"\s*[|｜／]\s*|\s+/\s+", text)]
        # 「鹿児島県霧島市｜常任委員会会議録」のように、自治体の名前を先に書くサイトがある。
        named = [part for part in parts if part and not re.fullmatch(r"\S{1,12}(?:都|道|府|県|市|区|町|村)", part)]
        return (named or parts)[0]
    heading = soup.find("h1")
    return normalize_space(heading.get_text(" ", strip=True)) if heading is not None else ""


def _row_cells(anchor, names: list[str]) -> str:
    """文書と同じ行の、文書を含まない欄をつなぐ。"""
    row = anchor.find_parent("tr")
    if row is None:
        return ""
    # 表が入れ子の取得元（有田町）で外側の表の字まで拾わないよう、自分の欄だけを見る。
    cells = [cell for cell in row.find_all(names, recursive=False) if cell.find("a") is None]
    return normalize_space(" ".join(cell.get_text("", strip=True) for cell in cells))


def _lead_text(anchor, pattern: re.Pattern[str]) -> str:
    for text in anchor.find_all_previous(string=True):
        match = pattern.search(_plain(text))
        if match:
            return match.group(1)
    return ""


def _text_before(anchor) -> str:
    """前のリンクか見出しから、このリンクまでの本文。"""
    parts: list[str] = []
    for node in anchor.previous_elements:
        name = getattr(node, "name", None)
        if name and (re.fullmatch(r"h[1-6]", name) or (name == "a" and node.get_text(strip=True))):
            break
        if name is None and type(node) is NavigableString and node.find_parent(["a", "script", "style"]) is None:
            parts.append(str(node))
    return normalize_space(" ".join(reversed(parts)))


def _heading_text(anchor, name: str, trim: str) -> str:
    heading = anchor.find_previous(re.compile(rf"^(?:{name})$")) if name else None
    if heading is None:
        return ""
    return normalize_space(re.sub(trim, "", normalize_space(heading.get_text(" ", strip=True))))


def _year_info(values: list[str]) -> tuple[str, int | None]:
    """開催年。元号が無く「2018年12月定例会」とだけ書いた文書（愛媛県松前町）は西暦から読む。"""
    label, year = extract_year_info(*values)
    if year is not None:
        return label, year
    for value in values:
        western = re.search(r"(?<!\d)((?:19|20)\d{2})年", value)
        if western:
            year = int(western.group(1))
            era, first = ("令和", 2018) if year >= 2019 else ("平成", 1988) if year >= 1989 else ("昭和", 1925)
            return f"{era}{year - first}年", year
    return label, None


def _compose(parts: list[str]) -> str:
    """部品をつなぐ。ほかの部品に書いてあることは重ねない。

    美深町の古い年は見出しとリンク文字列が同じで、尾花沢市は頁の題（3月臨時会）を
    リンク文字列が含む。最後の部品（リンク文字列）は、同じ字がもう出ているときだけ省く。
    """
    plains = [_plain(part).replace(" ", "") for part in parts]
    chosen: list[int] = []
    for index, plain in enumerate(plains):
        if not plain or any(plain == plains[used] for used in chosen):
            continue
        is_last = index == len(parts) - 1
        if not is_last and any(plain in other and plain != other for other in plains):
            continue
        chosen.append(index)
    return normalize_space(" ".join(parts[index] for index in chosen))


def page_documents(
    rule: SiteRule,
    soup,
    base_url: str,
    *,
    shelf: str,
    is_document: Callable[[str, str], bool],
) -> tuple[list[SiteDocument], list[str]]:
    """頁に並ぶ文書のうち (採るもの, 決まりで落とした URL) を返す。"""
    page = re.sub(rule.page_trim, "", page_name(soup)).strip()
    keep = re.compile(rule.keep) if rule.keep else None
    drop = re.compile(rule.drop)
    document = re.compile(rule.document)
    skip_heading = re.compile(rule.skip_heading)
    bare = re.compile(rule.bare) if rule.bare else None
    lead_pattern = re.compile(rule.lead) if rule.lead else None

    pieces: dict[str, list[str]] = {}
    first: dict[str, object] = {}
    for anchor in soup.find_all("a", href=True):
        href = normalize_href(anchor.get("href", ""))
        if not href:
            continue
        absolute = urljoin(base_url, href).split("#", 1)[0]
        text = normalize_space(anchor.get_text(" ", strip=True))
        if absolute not in first and not (is_document(absolute, text) or document.search(f"{_plain(text)} {absolute}")):
            continue
        first.setdefault(absolute, anchor)
        pieces.setdefault(absolute, []).append(text)

    documents: list[SiteDocument] = []
    dropped: list[str] = []
    for url, anchor in first.items():
        label = document_label(pieces[url])
        if bare is not None and bare.search(_plain(label)):
            label = _text_before(anchor)
        plain = _plain(label)
        if not label or (keep is not None and not keep.search(plain)) or drop.search(plain):
            dropped.append(url)
            continue
        if skip_heading.search(_plain(_heading_text(anchor, rule.heading, r"(?!)"))):
            dropped.append(url)
            continue
        values = {
            "page": page,
            "heading": _heading_text(anchor, rule.heading, rule.heading_trim),
            "upper": _heading_text(anchor, rule.upper, rule.heading_trim),
            "row": _row_cells(anchor, ["th", "td"]),
            "row_head": _row_cells(anchor, ["th"]),
            "shelf": shelf,
            "lead": _lead_text(anchor, lead_pattern) if lead_pattern else "",
            "label": re.sub(rule.label_trim, "", label).strip(),
        }
        title = _compose([part[1:] if part.startswith("=") else values[part] for part in rule.title])
        year_sources = {**values, "title": title, "page": normalize_space(soup.title.get_text()) if soup.title else page}
        year_label, source_year = _year_info([_plain(year_sources[name]) for name in rule.year])
        documents.append(SiteDocument(url, title, year_label, source_year))
    return documents, dropped


def page_links(rule: SiteRule, soup, base_url: str) -> list[tuple[str, str]]:
    """この頁から辿る (URL, リンク文字列)。"""
    follow = re.compile(rule.follow)
    links: list[tuple[str, str]] = []
    for anchor in soup.find_all("a", href=True):
        href = normalize_href(anchor.get("href", ""))
        if not href:
            continue
        absolute = urljoin(base_url, href).split("#", 1)[0]
        text = _plain(anchor.get_text(" ", strip=True))
        if follow.search(f"{text} {absolute}"):
            links.append((absolute, text))
    return links


def shelf_name(link_text: str, current: str) -> str:
    """辿ったリンクの文字列が年（年度）を名乗っていれば、それを「たどってきた年」にする。"""
    return year_text(link_text) or current


def year_text(value: str) -> str:
    match = re.search(r"(?:令和|平成|昭和)\s*(?:\d+|元)\s*年度?(?:\s*[（(](?:令和|平成)\s*(?:\d+|元)\s*年[）)])?", _plain(value))
    return match.group(0) if match else ""
