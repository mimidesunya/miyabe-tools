#!/usr/bin/env python3
"""legal-square（ぎょうせい Super Reiki-Base インターネット版）の例規集を取得する。

JSF + RichFaces + クライアント側ビューアで構成され、本文(条文)は JavaScript
ビューア(ポップアップ SVDocumentView)でしか開けないため Playwright で取得する。
（一覧メタデータは requests でも取れるが本文が取れないため headless に統一。）

フロー:
1. SJSrbLogin.jsf を開くと onload で自動的に「例規一覧」へ遷移
2. 「詳細」タブ(#detailSearch) → 条件空のまま「検索」(#searchDetail) で全例規一覧
3. 一覧 1 行ごとに 例規名(a.viewerOpener)・公布日・番号・所管課 を取得
4. 行クリックでポップアップ(本文ビューア)が開き .viewer-jobun に条文 → 取得
5. 「次へ」でページ送り

制約: 1 回の検索で返る件数には取得元ごとの上限がある（100/250/500/1000 件など。
ページ送り自体は正しく動くが、上限に達すると総件数そのものが上限値で頭打ちになる）。
そのため条件を空にした 1 回の検索では取り切れない。

分割の方針:
1. 詳細検索の「種別」ツリー（条例・規則・告示・訓令など）で分ける
2. それでも上限に張り付く種別は「制定年月日」の範囲で二分し、上限を下回るまで
   細かくする（最小単位は 1 か月）
題名・番号・公布日から作る stem で重複を除くので、範囲が重なっても二重には取らない。
種別ツリーが無い取得元や、そもそも上限に達しない取得元は 1 回だけ検索する。

共通の正規化 HTML/Markdown/manifest 生成は static_catalog のヘルパを再利用する。
"""

from __future__ import annotations

import argparse
import calendar
import datetime
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from typing import NamedTuple

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

SCRAPER_DIR = Path(__file__).resolve().parent
MODULE_DIR = SCRAPER_DIR.parent
sys.path.append(str(MODULE_DIR))
sys.path.append(str(SCRAPER_DIR))
import host_rate_limit  # noqa: E402
import reiki_io  # noqa: E402
import reiki_targets  # noqa: E402
import static_catalog  # noqa: E402
from static_catalog import ParsedArticle  # noqa: E402


USER_AGENT = static_catalog.USER_AGENT
# 詳細検索結果に表示される行を取り出す JS（例規名アンカーと同じ行のセルを読む）。
ROW_EVAL = """
() => Array.from(document.querySelectorAll('a.viewerOpener')).map(a => {
  const tds = Array.from(a.closest('tr').querySelectorAll('td'));
  const cell = (kw) => { const t = tds.map(td => td.innerText.trim()); return t; };
  const texts = tds.map(td => td.innerText.trim());
  return { title: a.innerText.trim(), cells: texts };
})
"""


def stem_for(title: str, number: str, date: str) -> str:
    digest = hashlib.sha1(f"{title}|{number}|{date}".encode("utf-8")).hexdigest()[:16]
    return digest


def _cell_after_title(cells: list[str], title: str = "") -> tuple[str, str, str]:
    """一覧の行のセルから (公布日, 番号, 所管課) を読む。

    cells = [例規名, 公布日, 番号, 所管課, ...] の並び。title を渡すと題名のセルを除く。
    除かないと、題名に「第○号」を含む例規で番号に題名がそのまま入る
    （小牧市「小牧市第1号介護予防支援事業実施要綱」など、2026-12 に 406 行）。
    """
    rest = [c for c in cells if c]
    if title:
        for index, cell in enumerate(rest):
            if title in cell:
                del rest[index]
                break
    # 題名は a.viewerOpener 由来で別取得済みなので、日付/番号/所管を推定する。
    date = ""
    number = ""
    dept = ""
    for c in rest:
        if not date and static_catalog.extract_wareki(c):
            date = static_catalog.extract_wareki(c)
        elif not number and ("第" in c and "号" in c):
            number = c
        elif date and number and not dept:
            dept = c
    return date, number, dept


def read_row(html_dir: Path, title: str, cells: list[str]) -> tuple[str, str, str]:
    """一覧の行から (保存名, 公布日, 番号) を決める。

    保存名は題名・番号・公布日から作るので、番号の読み方を直すと名前が変わり、
    前のファイルが残ったまま同じ例規が二重に載る。題名のセルも読んでいたころの
    名前で保存したものがあれば、その名前を使い続ける。
    """
    date_text, number, _dept = _cell_after_title(cells, title)
    stem = stem_for(title, number, date_text)
    old_date, old_number, _dept = _cell_after_title(cells)
    old_stem = stem_for(title, old_number, old_date)
    if (
        old_stem != stem
        and reiki_io.existing_path(html_dir / f"{stem}.html") is None
        and reiki_io.existing_path(html_dir / f"{old_stem}.html") is not None
    ):
        stem = old_stem
    return stem, date_text, number


def open_search(page, source_url: str, timeout_ms: int) -> None:
    page.goto(source_url, wait_until="networkidle", timeout=timeout_ms)
    try:
        shown = page.evaluate(SOURCE_ERROR_EVAL) or {}
    except PlaywrightError:
        shown = {}
    if host_rate_limit.is_maintenance_text(shown.get("text")):
        raise host_rate_limit.SourceInMaintenance()
    # 詳細タブ → 検索（条件空＝全件）
    page.click("#detailSearch", timeout=timeout_ms)
    page.wait_for_timeout(1200)
    page.click("#searchDetail", timeout=timeout_ms)
    page.wait_for_selector("a.viewerOpener", timeout=timeout_ms)
    page.wait_for_timeout(1500)


# 詳細検索の「種別」ツリーを読む JS。第1階層（条例・規則・告示…）と、
# その下の第2階層を親子で返す。単日まで割っても上限に張り付く自治体が
# あり（合併の日に例規がまとめて制定されている）、そこでは種別を
# もう一段細かくするしか手が無い。
KIND_EVAL = """
() => {
  const label = (li) => Array.from(li.childNodes)
    .filter(n => n.nodeType === 3).map(n => n.textContent.trim()).join('');
  const out = [];
  document.querySelectorAll('ul.treeview li').forEach(li => {
    const cb = li.querySelector('input[type=checkbox]');
    if (!cb || !/kind_tree01$/.test(cb.id)) return;
    const text = label(li);
    if (!text) return;
    const children = [];
    li.querySelectorAll('li').forEach(sub => {
      const scb = sub.querySelector('input[type=checkbox]');
      if (!scb || !/kind_tree0[2-9]$/.test(scb.id)) return;
      const stext = label(sub);
      if (stext) children.push({id: scb.id, text: stext});
    });
    out.push({id: cb.id, text: text, children: children});
  });
  return out;
}
"""


def list_kind_segments(page) -> list[dict]:
    """種別ツリーの第1階層を返す。無ければ空。各要素は children を持つ。"""
    try:
        segments = page.evaluate(KIND_EVAL) or []
    except Exception:
        return []
    for segment in segments:
        segment.setdefault("children", [])
    return segments


# 1 回の検索で返る件数の上限としてありそうな値。取得元ごとに設定が違う。
CAP_HINTS = (100, 200, 250, 300, 400, 500, 1000, 2000, 3000, 5000)

# 元号ごとの (開始西暦, 使い始める年月日, 使い終わる年月日)。
# 詳細検索は実在しない和暦日付を「年月日(FROM) に正しい日付をご記入ください。」で
# 弾き、しかも前の検索結果を残したままにする。件数を読み違えないよう、
# 範囲の端は必ず実在する日付にする。
# 明治1年は弾かれるので 2 年から始める（明治元年の例規は実質存在しない）。
ERA_SPEC: tuple[tuple[str, int, tuple[int, int, int], tuple[int, int, int]], ...] = (
    ("明治", 1868, (2, 1, 1), (45, 7, 30)),
    ("大正", 1912, (1, 7, 30), (15, 12, 25)),
    ("昭和", 1926, (1, 12, 25), (64, 1, 7)),
    ("平成", 1989, (1, 1, 8), (31, 4, 30)),
)
REIWA_BASE = 2019

# 「1～10件目/100件」から総件数を読む JS。
TOTAL_EVAL = "() => { const d = document.querySelector('#pager dt'); return d ? d.innerText.trim() : ''; }"


def read_pager_text(page) -> str:
    """「1～50件目/1000件」のような件数表示をそのまま返す。"""
    try:
        return page.evaluate(TOTAL_EVAL) or ""
    except Exception:
        return ""


def read_result_total(page) -> int:
    """検索結果の総件数を返す。読めなければ 0。"""
    text = read_pager_text(page)
    match = re.search(r"/\s*([0-9,]+)\s*件", text) or re.match(r"\s*([0-9,]+)\s*件", text)
    return int(match.group(1).replace(",", "")) if match else 0


def read_page_range(page_text: str) -> tuple[int, int] | None:
    """件数表示から (このページの末尾の番号, 総件数) を読む。読めなければ None。"""
    match = re.search(
        r"([0-9,]+)\s*[〜～~-]\s*([0-9,]+)\s*件目\s*/\s*([0-9,]+)\s*件", page_text
    )
    if match is None:
        return None
    return int(match.group(2).replace(",", "")), int(match.group(3).replace(",", ""))


def detect_cap(page, total: int) -> int:
    """この取得元の検索件数上限を推定する。上限に達していなければ 0。"""
    try:
        over = page.query_selector("text=/件を超え/") is not None
    except Exception:
        over = False
    return total if (over or total in CAP_HINTS) and total > 0 else 0


class MonthSlot(NamedTuple):
    """分割の刻み 1 つ。端の月は元号の開始日・終了日に丸めてある。"""

    era: str
    year: int
    month: int
    first_day: int
    last_day: int


def month_slots() -> list[MonthSlot]:
    """明治2年1月から今月までを 1 か月刻みで並べる。"""
    today = datetime.date.today()
    # 末尾は今年いっぱいまで取る。今日までで切ると、公布日が先の例規が
    # どの区間にも入らず、期間で割ったときに取りこぼす。
    specs = list(ERA_SPEC) + [
        ("令和", REIWA_BASE, (1, 5, 1), (today.year - REIWA_BASE + 1, 12, 31))
    ]
    slots: list[MonthSlot] = []
    for era, base, (from_year, from_month, from_day), (to_year, to_month, to_day) in specs:
        year, month = from_year, from_month
        while (year, month) <= (to_year, to_month):
            first = from_day if (year, month) == (from_year, from_month) else 1
            if (year, month) == (to_year, to_month):
                last = to_day
            else:
                last = calendar.monthrange(base + year - 1, month)[1]
            slots.append(MonthSlot(era, year, month, first, last))
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return slots


MONTH_SLOTS = month_slots()


# 種別と制定年月日を詳細検索フォームへ流し込む JS。
FILTER_EVAL = """
(a) => {
  const setValue = (id, value) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.value = value;
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
  };
  const setChecked = (id, on) => {
    const el = document.getElementById(id);
    if (!el || el.checked === on) return;
    el.checked = on;
    el.dispatchEvent(new Event('click', {bubbles: true}));
  };
  document.querySelectorAll('ul.treeview input[type=checkbox]').forEach(c => { c.checked = false; });
  if (a.kindId) {
    const el = document.getElementById(a.kindId);
    if (el) { el.checked = true; el.dispatchEvent(new Event('click', {bubbles: true})); }
  }
  setChecked('ymdClass_Seitei', a.from !== null);
  ['ymdClass_Revise', 'ymdClass_LastRevise', 'ymdClass_Abolish']
    .forEach(id => setChecked(id, false));
  setValue('ymdFrom', a.from ? a.from[0] : '');
  setValue('ymdFrom-Y', a.from ? String(a.from[1]) : '');
  setValue('ymdFrom-M', a.from ? String(a.from[2]) : '');
  setValue('ymdFrom-D', a.from ? String(a.from[3]) : '');
  setValue('ymdTo', a.to ? a.to[0] : '');
  setValue('ymdTo-Y', a.to ? String(a.to[1]) : '');
  setValue('ymdTo-M', a.to ? String(a.to[2]) : '');
  setValue('ymdTo-D', a.to ? String(a.to[3]) : '');
  // 件名のキーワード。単日まで割っても上限に張り付く区間を、
  // 「その語を含む」と「含まない」に分けて取り切るために使う。
  // 語を入れないときは 5 欄すべてを空に戻す（前の条件が残ると取りこぼす）。
  const words = a.words || [];
  if (words.length) {
    const titleOnly = document.getElementById('searchWordClass4DetailTerm:0');
    if (titleOnly && !titleOnly.checked) {
      titleOnly.checked = true;
      titleOnly.dispatchEvent(new Event('click', {bubbles: true}));
    }
    const andMode = document.getElementById('logicalFormulaSearchClass4DetailTerm:0');
    if (andMode && !andMode.checked) {
      andMode.checked = true;
      andMode.dispatchEvent(new Event('click', {bubbles: true}));
    }
  }
  ['A', 'B', 'C', 'D', 'E'].forEach((slot, i) => {
    const entry = words[i];
    setValue('searchWord-' + slot, entry ? entry[0] : '');
    setChecked('not_' + slot, Boolean(entry && entry[1]));
  });
}
"""


def apply_filters(
    page,
    kind_id: str,
    span: tuple[int, int] | None,
    days: tuple[int, int] | None = None,
    words: tuple[tuple[str, bool], ...] = (),
) -> None:
    """種別・制定年月日の範囲・件名のキーワードを設定する。

    span は MONTH_SLOTS の添字 [lo, hi]。days を渡すと、単月の中を
    さらに日で絞る。合併の月に例規がまとめて制定されている自治体では、
    単月まで割っても上限に届かない（飛騨市の平成16年2月など）。

    words は (語, 除外するか) の並び。単日かつ種別を細かくしても上限に
    張り付く区間を、件名にその語を「含む」側と「含まない」側へ分ける。
    2 つ合わせれば元の区間と過不足なく一致するので、取りこぼしが出ない。
    """
    payload: dict = {
        "kindId": kind_id or None,
        "from": None,
        "to": None,
        "words": [[word, bool(negate)] for word, negate in words],
    }
    if span is not None:
        head, tail = MONTH_SLOTS[span[0]], MONTH_SLOTS[span[1]]
        first_day, last_day = head.first_day, tail.last_day
        if days is not None and span[0] == span[1]:
            first_day, last_day = days
        payload["from"] = [head.era, head.year, head.month, first_day]
        payload["to"] = [tail.era, tail.year, tail.month, last_day]
    page.evaluate(FILTER_EVAL, payload)


def slot_day_range(span: tuple[int, int]) -> tuple[int, int]:
    """単月の中で割れる日の範囲。元号の切れ目では月の途中から始まる。"""
    slot = MONTH_SLOTS[span[0]]
    return slot.first_day, slot.last_day


def slot_day_count(span: tuple[int, int] | None) -> int:
    if span is None:
        return 0
    first, last = slot_day_range(span)
    return max(0, last - first + 1)


# 単日かつ種別を細かくしても上限に張り付く区間を割るための語。
# 「含む」と「含まない」で元の区間を覆うので、どの語で割っても取りこぼしは
# 増えない。効くかどうかだけの問題なので、件名によく出る語を並べておき、
# 実際に二つに分かれた語を選ぶ（分かれない語で枠を使うと、5 枠を空振りで
# 使い切ってしまう）。種別で既に絞っているので「条例」「規則」は入れない。
#
# 後半の語は、合併の日の「の」を含まない題名（「〇〇市公告式条例」など）を
# 割るためのもの。栃木市の条例は「センター」18/104、久喜市の告示は
# 「要綱」95/101、静岡市の規則は「施行」76/109 で、どれも最後の 1 枠で
# 取り切れた（2026-10 に取得元で確かめた件数）。
TITLE_SPLIT_WORDS = (
    "の",
    "に関する",
    "等",
    "会",
    "職員",
    "管理",
    "設置",
    "基金",
    "手数料",
    "特別",
    "施行",
    "要綱",
    "センター",
    "事業",
    "補助",
    "交付",
    "施設",
    "福祉",
    "館",
)
# 詳細検索のキーワード欄は searchWord-A〜E の 5 つ。AND でつなぐので、
# 5 段まで割れる（1 区間あたり最大 32 分割）。
MAX_TITLE_SPLIT_DEPTH = 5
# 分割語を選ぶために試す回数。1 回ごとに検索が 1 度増えるので、
# 上限に張り付いた区間だけで使う。
#
# 以前は 4 回で、最初に「分かれた」語を採っていた。「含まない」側は枠を
# 1 つずつ使いながら少ししか減らず、栃木市は「等」2 件・「職員」2 件で枠を
# 使い切って、残り 100 件超を取り切れなかった。今はすべての語を試し、
# 「含む」側が上限未満でいちばん大きい語を採る（半分を超えたらそこで止める）。
# 祖先の区間で 0 件だった語は、その内側でも 0 件なので試さない。
MAX_TITLE_SPLIT_PROBES = len(TITLE_SPLIT_WORDS)


def pick_split_word(probes: list[tuple[str, int]], total: int) -> str:
    """試した語のうち、「含む」側が上限未満でいちばん大きい語を返す。

    上限に張り付いた区間の本当の件数は分からない。「含む」側を上限未満で
    できるだけ大きく取れば、「含まない」側がいちばん小さくなる。
    分かれる語が無ければ空文字。
    """
    best_word = ""
    best_inside = 0
    for word, inside in probes:
        if 0 < inside < total and inside > best_inside:
            best_word, best_inside = word, inside
    return best_word


def split_is_good_enough(inside: int, total: int) -> bool:
    """これ以上の語を試さなくてよいほど、よく分かれたか。"""
    return total > 0 and total // 2 <= inside < total


def split_accounts_for(parent_total: int, child_totals: list[int | None]) -> bool:
    """上限に張り付いた区間を割った先の件数が、元の件数に届いているか。

    期間・日・件名の「含む／含まない」で割った先は、元の区間をちょうど
    覆う。だから合計は元の件数以上になるはずで、届かないなら割った先の
    どこかで検索結果を取り違えている。割った先に取り切れなかった区間
    （None）があるときは、そちらで未完了として記録済みなので判断しない。
    """
    if any(total is None for total in child_totals):
        return True
    return sum(int(total) for total in child_totals) >= parent_total


# 番号に種別の名前がそのまま入る種別。規程・要綱は「訓令第…号」「告示第…号」で
# 出ることが多く、番号からは見分けられないので入れない。
KIND_NUMBER_WORDS = ("条例", "規則", "告示", "訓令")


def numbers_contradict_kind(kind_text: str, numbers: list[str]) -> bool:
    """検索した種別と、結果に並んだ番号が食い違っているか。

    前の検索の結果が残ったまま読むと、規則を検索したのに条例が並ぶ。
    栃木市 9/28 は「規則 全期間」が直前の「条例 平成29.3〜令和8.12」と同じ
    64 件を返し、上限に届かないので取り切れたと扱われ、規則 291 件が
    一覧から消えた。番号の付いた行が**どれも別の種別の名前を持ち**、
    検索した種別の名前を持つ行が無いときだけ取り違えとみなす
    （「達第1号」のような番号は、どちらとも言えないので数えない）。
    番号から見分けられない種別では判断しない。
    """
    word = next(
        (w for part in str(kind_text).split("／") for w in KIND_NUMBER_WORDS if w in part),
        "",
    )
    if word == "":
        return False
    others = [other for other in KIND_NUMBER_WORDS if other != word]
    numbered = [str(number) for number in numbers if str(number).strip()]
    if not numbered:
        return False
    return all(
        word not in number and any(other in number for other in others)
        for number in numbered
    )


def title_split_candidates(words: tuple[tuple[str, bool], ...]) -> list[str]:
    """まだ使っていない分割語を、試す順に返す。使い切ったら空。"""
    if len(words) >= MAX_TITLE_SPLIT_DEPTH:
        return []
    used = {word for word, _negate in words}
    return [word for word in TITLE_SPLIT_WORDS if word not in used]


def words_label(words: tuple[tuple[str, bool], ...]) -> str:
    if not words:
        return ""
    return " 件名" + "".join(
        f"[{'除く' if negate else ''}{word}]" for word, negate in words
    )


def span_label(span: tuple[int, int] | None, days: tuple[int, int] | None = None) -> str:
    if span is None:
        return "全期間"
    head, tail = MONTH_SLOTS[span[0]], MONTH_SLOTS[span[1]]
    if days is not None and span[0] == span[1]:
        if days[0] == days[1]:
            return f"{head.era}{head.year}.{head.month}.{days[0]}"
        return f"{head.era}{head.year}.{head.month}.{days[0]}〜{days[1]}"
    return f"{head.era}{head.year}.{head.month}〜{tail.era}{tail.year}.{tail.month}"


# 検索前に古い件数表示へ印を付け、印が消える＝結果が差し替わったとみなす。
STAMP_EVAL = """
() => { const d = document.querySelector('#pager dt');
        if (!d) return false; d.setAttribute('data-stale', '1'); return true; }
"""
FRESH_EVAL = """
() => { const d = document.querySelector('#pager dt');
        return !d || !d.hasAttribute('data-stale'); }
"""


# 日付を弾かれると検索が実行されず、前の結果が残る。件数を読み違えないよう見張る。
DATE_ERROR_EVAL = "() => /に正しい日付をご記入ください/.test(document.body.innerText)"


# run_search の結果。
#   "ok"       … 結果が差し替わり、件数を信用してよい
#   "empty"    … 0 件。取得元がその条件では何も持っていない
#   "rejected" … 条件を弾かれて検索が実行されていない。0 件とは意味が違う
#   "stale"    … 差し替えを確認できなかった。表示は前の検索のままかもしれない
SEARCH_OK = "ok"
SEARCH_EMPTY = "empty"
SEARCH_REJECTED = "rejected"
SEARCH_STALE = "stale"

# 差し替えを確認できない検索が続くとき、どこまで粘るか。
# 取得元が遅くなっただけなら数回で戻る。戻らないなら期間を二分し続けても
# 数十時間かかるだけなので、そこで諦めて失敗として終わらせる。
MAX_STALE_SEARCHES = 20
# 件数表示が本当に「0件」かを見分ける。「100件」の末尾に釣られないよう桁の続きを除く。
ZERO_COUNT_RE = re.compile(r"(?<![0-9,])0\s*件")
# 画面操作がタイムアウトしたとき、検索画面を開き直してやり直す回数。
SEARCH_RECOVERY_ATTEMPTS = 2
# 本文ビューアが空で返ったときに、開き直す回数（初回を含む）。
BODY_FETCH_ATTEMPTS = 2
# 本文が空だった記録は最初の数件だけ詳しく出す。熊本市は 571 件が黙って落ちていた。
EMPTY_BODY_REPORT_LIMIT = 10

# 取得元の処理エラー画面（「Reiki-Base Error 処理エラーが発生しました」）。
# 取得元はこの画面を返すときにセッションを捨て、新しい JSESSIONID を渡す。
# メイン画面に残った検索画面は古いセッションのものなので、そのあとの
# 検索・「次へ」・本文はどれも効かない（2026-10 に白浜町で確かめた）。
SOURCE_ERROR_MARK = "処理エラーが発生しました"
SOURCE_ERROR_EVAL = (
    "() => ({ id: document.body ? document.body.id : '',"
    " text: document.body ? document.body.innerText : '' })"
)
# セッションを作り直す回数の上限（1 回の走査あたり）。入り直しは入口を開いて
# 検索を 1 回するだけで軽いが、取得元が止まっているときに際限なく入り直さない。
MAX_SESSION_RENEWALS = 30
# 入り直す前に空ける秒数。続けて入り直せないときは、その回数に応じて延ばす。
SESSION_RENEW_WAIT_SECONDS = 5
# 1 つの検索結果を歩く途中でセッションが切れたとき、入り直して歩き直す回数。
HARVEST_RESUME_LIMIT = 5
# 入り直した直後に開いても処理エラーになる本文は、取得元の側で開けないものと
# して失敗に数えない。数が多いときは取得元かこちらの不具合なので完了にしない。
MAX_MISSING_AT_SOURCE = 5

# ---- 取りすぎの制限（HTTP 429 Too Many Requests） ----
# 2026-09〜11 に本文ビューアが 429 を返し、本文が空のまま 1.5 秒あけて 1 度だけ
# 開き直して失敗にしていた（20 自治体で 146 本の更新が取れなかった）。
# 取得元は全自治体で裏側が 1 つ（*.legal-square.com）なので、速さは
# 取得元全体で抑える（host_rate_limit.rate_limit_host）。
#
# 本文を開く間隔。ふだんは本文ビューアの読み込み（1〜3 秒）より短く、
# ほとんど待たない。
BODY_INTERVAL_SECONDS = 1.0
# 429 を受けたら（この 1 日に受けたと覚えていたら最初から）広げる。
# 続けて受けるたびに倍にし、上限まで。
BODY_INTERVAL_AFTER_RATE_LIMIT_SECONDS = 4.0
BODY_INTERVAL_MAX_SECONDS = 15.0
# 429 のあとの待ち。30 秒から倍にしていき、1 回は 10 分まで。Retry-After が
# それより長ければそちらを守る。10 分を超えて待てと言われたら待たない。
RATE_LIMIT_BASE_WAIT_SECONDS = 30
RATE_LIMIT_MAX_WAIT_SECONDS = 600
# 同じものに対して待つ回数（30+60+120+240+480 秒で約 15 分）。
RATE_LIMIT_MAX_ATTEMPTS = 5
# 1 回の走査で 429 のために待つ合計の上限。
RATE_LIMIT_WAIT_BUDGET_SECONDS = 3600
# 待ちきれずに残りを後で取り直すとき、次に試すまで最低これだけ空ける。
RATE_LIMIT_DEFER_MIN_SECONDS = 3 * 3600
# 長く待つあいだも、見張り（--target-stall-seconds）に動いていると知らせる。
RATE_LIMIT_HEARTBEAT_SECONDS = 60


class SessionLost(Exception):
    """取得元がセッションを捨てた。入り直さないと先へ進めない。"""

    def __init__(self, reason: str, *, fresh_session: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        # そのセッションで最初に開いた本文で起きたか（is_broken_at_source）。
        self.fresh_session = fresh_session


def is_source_error_page(body_id: str, text: str) -> bool:
    """取得元の処理エラー画面か。本文ビューアの代わりにこれが返る。"""
    return str(body_id or "") == "ERROR" or SOURCE_ERROR_MARK in str(text or "")


def is_session_lost_request(resource_type: str, url: str) -> bool:
    """メイン画面の非同期要求が入口へ戻されたか。

    セッションが切れると、検索や「次へ」の要求は入口（SJSrbLogin.jsf）へ
    転送される。転送先が http:// なので https の画面からは mixed content と
    して止められ、結果が差し替わらないまま timeout_ms 待つことになる。
    大阪市はこれが 20 回続いて走査ごと中断した。健全なときに入口を読むのは
    画面遷移（document）だけで、非同期要求では読まない。
    """
    if resource_type not in ("xhr", "fetch"):
        return False
    path = str(url).split("?", 1)[0].split("#", 1)[0]
    return path.endswith("/SJSrbLogin.jsf")


def is_broken_at_source(previous_errors: int, fresh_session: bool) -> bool:
    """処理エラーになった本文を、取得元の側で開けないものと決めてよいか。

    処理エラーは、セッションがほかの理由で切れたときにも出る。白浜町立保育園
    条例は本番で処理エラーになったが、新しいセッションでは何度でも開けた。
    前にも処理エラーになり、入り直した直後（そのセッションで最初に開く本文）
    でもまた処理エラーになったときだけ、その本文のせいとみなす。
    """
    return previous_errors >= 1 and fresh_session


def missing_at_source_exceeded(missing: int, collected: int) -> bool:
    """取得元の側で開けないとした本文が、欠けとして見過ごせないほど多いか。

    1 本ずつの欠けなら取得元の不具合だが、まとまって出るならセッションの
    壊れ方を見誤っている。そのときは完了にせず、一覧の縮みも許さない。
    """
    if missing <= 0:
        return False
    return missing > MAX_MISSING_AT_SOURCE or missing * 5 >= collected + missing


def last_retry_after(hits: list[float | None]) -> float | None:
    """受けた 429 のうち、最後に Retry-After が付いていたものの秒数。"""
    for value in reversed(hits):
        if value is not None:
            return value
    return None


def load_manifest_rows(path: Path) -> list[dict]:
    """保存済みの一覧の行。無ければ空。"""
    try:
        existing = reiki_io.existing_path(path)
        if existing is None:
            return []
        rows = json.loads(reiki_io.read_text_auto(existing))
    except Exception:
        return []
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def merge_previous_manifest(previous: list[dict], current: list[dict]) -> list[dict]:
    """途中で止めた走査の一覧に、前回の一覧のうち今回まだ歩いていない行を足す。

    取りすぎの制限で途中で止めたとき、歩けた分だけで一覧を書こうとすると
    縮みのガードで書かれず、新しく取れた本文も一覧に載らない。今回の行を
    先に置き、前回の行は source_file が重ならないものだけ足す。
    """
    seen = {str(row.get("source_file") or "") for row in current}
    merged = list(current)
    for row in previous:
        key = str(row.get("source_file") or "")
        if key and key not in seen:
            seen.add(key)
            merged.append(row)
    return merged


def rate_limit_retry_at(retry_after: float | None, *, now: float) -> int:
    """後で取り直すとき、次に試してよい時刻（epoch 秒）。"""
    delay = max(float(RATE_LIMIT_DEFER_MIN_SECONDS), float(retry_after or 0))
    return int(now + delay)


def run_search(page, timeout_ms: int) -> str:
    """検索を実行し、結果が差し替わるのを待つ。SEARCH_* のいずれかを返す。"""
    try:
        stamped = bool(page.evaluate(STAMP_EVAL))
    except Exception:
        stamped = False
    page.click("#searchDetail", timeout=timeout_ms)
    stale = False
    if stamped:
        try:
            page.wait_for_function(FRESH_EVAL, timeout=timeout_ms)
        except PlaywrightTimeoutError:
            # 前の検索結果が残っている可能性がある。件数を信用してはいけない。
            print("[WARN] 検索結果の差し替えを待ちきれませんでした", flush=True)
            stale = True
    try:
        page.wait_for_selector("#pager", timeout=timeout_ms)
    except PlaywrightTimeoutError:
        # 0 件でも件数表示は出る（「0件」と表示される）。出ないのは検索が
        # 終わっていないか画面が変わったときなので、0 件として扱わない。
        print("[WARN] 件数表示が出ませんでした", flush=True)
        return SEARCH_STALE
    page.wait_for_timeout(600)
    try:
        if page.evaluate(DATE_ERROR_EVAL):
            print("[WARN] 日付が不正として弾かれました（この範囲は取得できません）", flush=True)
            # 0 件ではなく「検索していない」。同じ値にすると取りこぼしが
            # 「その期間には何も無い」として通ってしまう。
            return SEARCH_REJECTED
    except Exception:
        pass
    if stale:
        return SEARCH_STALE
    total = read_result_total(page)
    if total <= 0:
        # 差し替え直後は途中経過の表示を読むことがある。「0件」を信じて
        # 種別ごと落とすと、その種別の例規が全部消える（新宿区の規則 281 件）。
        page.wait_for_timeout(1500)
        total = read_result_total(page)
        if total <= 0 and not ZERO_COUNT_RE.search(read_pager_text(page)):
            print("[WARN] 件数表示を読めませんでした", flush=True)
            return SEARCH_STALE
    return SEARCH_OK if total > 0 else SEARCH_EMPTY


def reopen_detail(page, timeout_ms: int) -> None:
    """検索結果から詳細検索タブへ戻る。"""
    page.click("#detailSearch", timeout=timeout_ms)
    page.wait_for_timeout(1200)


def extract_body_html(popup) -> str:
    # networkidle に到達しないビューアがあるので、待ちには必ず上限を付ける。
    try:
        popup.wait_for_load_state("networkidle", timeout=15_000)
    except PlaywrightTimeoutError:
        pass
    # 本文は networkidle の後に描かれることがある。要素が現れるまで待つ。
    # 処理エラー画面なら本文は来ないので、それが出た時点で待つのをやめる。
    try:
        popup.wait_for_selector(".viewer-jobun, body#ERROR", timeout=10_000)
    except PlaywrightTimeoutError:
        pass
    popup.wait_for_timeout(400)
    body = _read_viewer_body(popup)
    if not body.strip() and popup.query_selector("body#ERROR") is None:
        popup.wait_for_timeout(2000)
        body = _read_viewer_body(popup)
    return body


def _read_viewer_body(popup) -> str:
    parts = popup.eval_on_selector_all(
        ".viewer-jobun", "els => els.map(e => e.innerHTML)"
    )
    return "\n".join(p for p in parts if p and p.strip())


def run(slug: str, expected_system: str, *, force: bool, check_updates: bool, limit: int, headful: bool, timeout_ms: int) -> int:
    target = reiki_targets.load_reiki_target(slug, expected_system=expected_system)
    source_dir = Path(target["source_dir"])
    html_dir = Path(target["html_dir"])
    markdown_dir = Path(target["markdown_dir"])
    work_root = Path(target["work_root"])
    manifest_path = work_root / "source_manifest.json.gz"
    # 走っている最中の一覧。正本とは分ける。
    partial_manifest_path = work_root / "source_manifest.partial.json.gz"
    state_path = work_root / "scrape_state.json"
    source_url = str(target["source_url"])
    for d in (source_dir, html_dir, markdown_dir):
        d.mkdir(parents=True, exist_ok=True)

    print(f"Target: {target['name']} ({target['slug']}, {target['system_type']})", flush=True)
    print(f"Source URL: {source_url}", flush=True)

    # 取りすぎの制限への備え。429 を受けた記憶は taikei.php と同じ
    # work/reiki/host_rate_limits.json に置き、取得元全体（legal-square.com）で覚える。
    rate_host = host_rate_limit.rate_limit_host(source_url)
    rate_memory_path = host_rate_limit.host_rate_limit_path(work_root.parent)
    rate_remembered = host_rate_limit.host_rate_limited_recently(rate_host, rate_memory_path)
    pacer = host_rate_limit.Pacer(
        normal_interval=BODY_INTERVAL_SECONDS,
        slow_interval=BODY_INTERVAL_AFTER_RATE_LIMIT_SECONDS,
        max_interval=BODY_INTERVAL_MAX_SECONDS,
        remembered=rate_remembered,
        # テストが差し替える time.sleep を使う。
        sleep=lambda seconds: time.sleep(seconds),
    )
    backoff = host_rate_limit.Backoff(
        base=RATE_LIMIT_BASE_WAIT_SECONDS,
        max_wait=RATE_LIMIT_MAX_WAIT_SECONDS,
        max_attempts=RATE_LIMIT_MAX_ATTEMPTS,
        budget=RATE_LIMIT_WAIT_BUDGET_SECONDS,
    )
    if rate_remembered:
        print(
            f"[INFO] {rate_host} からはこの 1 日のうちに取りすぎの制限（HTTP 429）を受けているので、"
            f"本文を {pacer.interval:g} 秒おきに開きます",
            flush=True,
        )

    manifest: list[dict] = []
    seen_stems: set[str] = set()
    downloaded = failed = 0

    # 歩き直しの印はブラウザを起動する前に置く。起動や最初の検索で
    # 殺されると、前回の complete がそのまま残ってしまう。
    reiki_io.mark_walk_started(work_root, time.strftime("%Y%m%d_%H%M%S"))

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not headful, args=["--ignore-certificate-errors"])
        context = None
        page = None
        # メイン画面の要求が入口へ戻された（取得元がセッションを捨てた）か。
        session_lost = False
        session_renewals = 0
        renew_failures = 0
        # いまのセッションで開いた本文の数。0 なら入り直した直後。
        bodies_in_session = 0
        # 取得元が返した 429。値は Retry-After の秒数（無ければ None）。
        # メイン画面の検索・「次へ」も、本文ビューアも、同じコンテキストで見る。
        rate_limit_responses: list[float | None] = []
        rate_limit_marked = False
        # 待ちきれずに走査を止めた理由。止めたら残りは後で取り直す。
        deferral: host_rate_limit.RateLimitDeferred | None = None
        stopped = False

        def on_main_request(request) -> None:
            nonlocal session_lost
            if is_session_lost_request(request.resource_type, request.url):
                session_lost = True

        def on_response(response) -> None:
            try:
                if int(response.status) != 429:
                    return
                headers = response.headers or {}
                rate_limit_responses.append(host_rate_limit.parse_retry_after(headers.get("retry-after")))
            except Exception:
                pass

        def wait_for_rate_limit(where: str, attempt: int, retry_after: float | None) -> None:
            """429 を受けた。覚えて、間隔を広げ、待つ。

            attempt は同じものに対して何回目の待ちか（1 始まり）。待ちきれない
            ときは host_rate_limit.RateLimitDeferred を投げる（defer_rest で受ける）。
            """
            nonlocal rate_limit_marked
            if not rate_limit_marked:
                host_rate_limit.remember_host_rate_limit(rate_host, rate_memory_path)
                rate_limit_marked = True
            interval = pacer.slow_down()
            wait = backoff.next_wait(attempt, retry_after)
            print(
                f"[WARN] {where}: 取得元が取りすぎの制限（HTTP 429）を返したので、{int(wait)}秒待って"
                f"取り直します（{attempt}回目。以後は本文を{interval:g}秒おきに開きます）",
                flush=True,
            )
            remaining = float(wait)
            while remaining > 0:
                step = min(remaining, float(RATE_LIMIT_HEARTBEAT_SECONDS))
                time.sleep(step)
                remaining -= step
                if remaining > 0:
                    print(f"[INFO] 取りすぎの制限が解けるのを待っています（残り{int(remaining)}秒）", flush=True)

        def defer_rest(exc: host_rate_limit.RateLimitDeferred) -> None:
            """待ちきれない。ここで走査を止め、残りは後で取り直す（失敗に数えない）。"""
            nonlocal deferral, stopped
            if deferral is None:
                deferral = exc
                print(
                    f"[WARN] {exc.reason}ので、走査をここで止めて残りは後で取り直します（失敗には数えません）",
                    flush=True,
                )
            stopped = True

        def start_session() -> None:
            """クッキーの無い新しいコンテキストで入口から入り、検索画面を開く。"""
            nonlocal context, page, session_lost, bodies_in_session
            context = browser.new_context(ignore_https_errors=True, locale="ja-JP", user_agent=USER_AGENT)
            context.on("response", on_response)
            # ポップアップ(本文ビューア)にも既定のタイムアウトを効かせる。
            context.set_default_timeout(timeout_ms)
            page = context.new_page()
            page.set_default_timeout(timeout_ms)
            page.on("request", on_main_request)
            session_lost = False
            bodies_in_session = 0
            open_search(page, source_url, timeout_ms)

        def renew_session(reason: str) -> bool:
            """コンテキストごと捨てて、入口から入り直す。

            取得元は処理エラーのときにセッションを捨てる。同じ画面のまま操作を
            続けても効かず、白浜町・平戸市・大阪市は本文 1 件の処理エラーの
            あと検索が軒並み時間切れになって取り切れなかった。クッキーも
            残さず、人が開き直すのと同じ形で入り直す。入り直せたら True。
            """
            nonlocal session_renewals, renew_failures
            if session_renewals >= MAX_SESSION_RENEWALS:
                print(
                    f"[WARN] {reason}が、セッションの作り直しは上限の"
                    f"{MAX_SESSION_RENEWALS}回に達しています",
                    flush=True,
                )
                return False
            session_renewals += 1
            print(
                f"[WARN] {reason}ので、セッションを作り直して入り直します"
                f"（{session_renewals}回目）",
                flush=True,
            )
            try:
                context.close()
            except Exception:
                pass
            # 取得元の負担を考えて間を空ける。続けて入り直せないときは長く待つ。
            time.sleep(SESSION_RENEW_WAIT_SECONDS * (1 + renew_failures))
            try:
                start_session()
            except host_rate_limit.RateLimitDeferred as exc:
                defer_rest(exc)
                return False
            except PlaywrightError as exc:
                renew_failures += 1
                print(f"[WARN] 入り直しましたが検索画面を開けませんでした: {str(exc)[:120]}", flush=True)
                return False
            renew_failures = 0
            return True

        def open_first_session() -> None:
            """最初の入口を開く。429 で開けなければ待って開き直す。"""
            attempt = 0
            while True:
                seen = len(rate_limit_responses)
                try:
                    start_session()
                    return
                except host_rate_limit.RateLimitDeferred as exc:
                    defer_rest(exc)
                    return
                except PlaywrightError:
                    hits = rate_limit_responses[seen:]
                    if not hits:
                        raise
                attempt += 1
                try:
                    context.close()
                except Exception:
                    pass
                try:
                    wait_for_rate_limit("入口", attempt, last_retry_after(hits))
                except host_rate_limit.RateLimitDeferred as exc:
                    defer_rest(exc)
                    return

        open_first_session()

        emit_total = 0
        stale_searches = 0
        # 取り切れた区間と、取り切れなかった区間を分けて控える。
        # 総数ひとつでは完了判定にならない（上限に当たると総数自体が上限値になる）。
        # 上限に当たっても、そのあと期間で割って取り切れたなら取りこぼしではない。
        # 記録するのは**それ以上割らないと決めた地点**だけにする。
        coverage_leaves: list[dict] = []
        coverage_unresolved: list[dict] = []

        def note_leaf(
            kind: dict,
            span: tuple[int, int] | None,
            total: int,
            walked: int,
            days: tuple[int, int] | None = None,
            words: tuple[tuple[str, bool], ...] = (),
        ) -> None:
            # 取得元が言った件数と、実際に歩いた行数がずれていたら取り落としている。
            coverage_leaves.append(
                {
                    "kind": kind["text"],
                    "span": span_label(span, days) + words_label(words),
                    "total": total,
                    "walked": walked,
                }
            )
            if walked < total:
                note_unresolved(
                    kind,
                    span,
                    f"{total}件のうち{walked}件しか辿れなかった",
                    days=days,
                    words=words,
                )

        def note_unresolved(
            kind: dict,
            span: tuple[int, int] | None,
            reason: str,
            days: tuple[int, int] | None = None,
            words: tuple[tuple[str, bool], ...] = (),
        ) -> None:
            if deferral is not None:
                # 取りすぎの制限で止めた走査。止めたあとの区間は歩いていないだけで、
                # 取り切れなかった区間ではない（次の走査で確かめる）。
                return
            coverage_unresolved.append(
                {
                    "kind": kind["text"],
                    "span": span_label(span, days) + words_label(words),
                    "reason": reason,
                }
            )

        empty_body_reports = 0

        def fetch_body(anchor, title: str) -> str:
            """本文ビューアを開いて本文を返す。空なら開き直して 1 度だけやり直す。

            空のまま黙って失敗にすると、何が起きたか後から分からない。
            熊本市は 1,366 件のうち 571 件が記録なしで落ちていた。

            取得元が処理エラー画面を返したら SessionLost を投げる。取得元は
            もうセッションを捨てているので、同じ画面で開き直しても処理エラーが
            返るだけになる。入り直すのは呼んだ側（walk_result_pages）。

            取得元が取りすぎの制限（429）を返したら、Retry-After と指数的な
            待ちを守って同じ本文を開き直す（開き直しの回数には数えない）。
            待ちきれないときは host_rate_limit.RateLimitDeferred を投げる。
            メンテナンスの断りが出たときも、開き直さずに同じ例外（SourceInMaintenance）を投げる。
            本文を開く間隔は pacer が保つ。
            """
            nonlocal empty_body_reports, bodies_in_session
            attempt = 0
            rate_waits = 0
            while attempt < BODY_FETCH_ATTEMPTS:
                body_html = ""
                popup_url = ""
                snippet = ""
                source_error = False
                rate_limited = False
                in_maintenance = False
                fresh_session = bodies_in_session == 0
                pacer.wait_turn()
                seen = len(rate_limit_responses)
                try:
                    with page.expect_popup(timeout=timeout_ms) as pi:
                        anchor.click()
                    popup = pi.value
                    bodies_in_session += 1
                    try:
                        popup_url = popup.url
                        body_html = extract_body_html(popup)
                        if not body_html.strip():
                            try:
                                shown = popup.evaluate(SOURCE_ERROR_EVAL) or {}
                                text = str(shown.get("text") or "")
                                source_error = is_source_error_page(str(shown.get("id") or ""), text)
                                rate_limited = host_rate_limit.is_rate_limited_text(text)
                                in_maintenance = host_rate_limit.is_maintenance_text(text)
                                snippet = re.sub(r"\s+", " ", text)[:120]
                            except Exception:
                                snippet = ""
                    finally:
                        popup.close()
                except PlaywrightTimeoutError:
                    print(f"[WARN] popup timeout: {title[:30]}", flush=True)
                except Exception as exc:
                    print(f"[WARN] body fetch failed {title[:30]}: {exc}", flush=True)
                    return ""
                if body_html.strip():
                    return body_html
                if in_maintenance:
                    raise host_rate_limit.SourceInMaintenance()
                if source_error:
                    print(
                        f"[WARN] 本文を開くと取得元が処理エラーを返しました {title[:30]}: {popup_url[:80]}",
                        flush=True,
                    )
                    raise SessionLost(
                        f"本文「{title[:30]}」で取得元が処理エラーを返した",
                        fresh_session=fresh_session,
                    )
                hits = rate_limit_responses[seen:]
                if rate_limited or hits:
                    rate_waits += 1
                    wait_for_rate_limit(f"本文「{title[:30]}」", rate_waits, last_retry_after(hits))
                    continue
                if empty_body_reports < EMPTY_BODY_REPORT_LIMIT:
                    empty_body_reports += 1
                    print(
                        f"[WARN] 本文が空でした {title[:30]}: {popup_url[:80]} {snippet}",
                        flush=True,
                    )
                attempt += 1
                if attempt < BODY_FETCH_ATTEMPTS:
                    page.wait_for_timeout(1500)
            return ""

        def search_with_recovery(
            kind: dict,
            span: tuple[int, int] | None,
            days: tuple[int, int] | None,
            words: tuple[tuple[str, bool], ...] = (),
        ) -> str | None:
            """条件を設定して検索を 1 回実行する。

            画面操作がタイムアウトしたら入り直してやり直す。日立市は 30 秒
            待っても検索ボタンが押せず、1 度の例外で走査全体が落ちていた。
            白浜町・平戸市は同じコンテキストのまま開き直しても時間切れが
            続いたので、クッキーごと捨てて入り直す。検索の要求が入口へ戻されたとき
            （is_session_lost_request）も、結果は差し替わらないので入り直す。
            検索の要求に取得元が取りすぎの制限（429）を返したときは、入り直さずに
            待って同じ検索をやり直す（入り直すと要求がかえって増える）。待ちきれ
            なければ走査を止める（defer_rest）。
            諦めたとき・止めたときは None を返す。
            """
            if deferral is not None:
                return None
            label = f"{kind['text']} {span_label(span, days)}{words_label(words)}"
            for attempt in range(SEARCH_RECOVERY_ATTEMPTS + 1):
                rate_waits = 0
                while True:
                    seen = len(rate_limit_responses)
                    timed_out = False
                    outcome = None
                    try:
                        reopen_detail(page, timeout_ms)
                        apply_filters(page, kind["id"], span, days, words)
                        outcome = run_search(page, timeout_ms)
                    except PlaywrightTimeoutError:
                        timed_out = True
                    hits = rate_limit_responses[seen:]
                    if not hits or outcome == SEARCH_OK:
                        break
                    # 429 のあとの「0件」や差し替わらない結果は当てにならない。
                    rate_waits += 1
                    try:
                        wait_for_rate_limit(f"{label} の検索", rate_waits, last_retry_after(hits))
                    except host_rate_limit.RateLimitDeferred as exc:
                        defer_rest(exc)
                        return None
                if timed_out:
                    if attempt >= SEARCH_RECOVERY_ATTEMPTS:
                        print(f"[WARN] {label}: 画面操作がタイムアウトしたので諦めます", flush=True)
                        return None
                    if not renew_session(f"{label}: 画面操作がタイムアウトした"):
                        if deferral is not None:
                            return None
                        # 作り直せないときは、これまでどおり同じ画面で開き直す。
                        print(f"[WARN] {label}: 検索画面を開き直します", flush=True)
                        try:
                            open_search(page, source_url, timeout_ms)
                        except host_rate_limit.RateLimitDeferred as exc:
                            defer_rest(exc)
                            return None
                        except PlaywrightTimeoutError:
                            pass
                    continue
                if (
                    outcome == SEARCH_STALE
                    and session_lost
                    and attempt < SEARCH_RECOVERY_ATTEMPTS
                    and renew_session(f"{label}: 検索の要求が入口へ戻された（セッション切れ）")
                ):
                    continue
                return outcome
            return None

        # 本文が処理エラーになった回数と、取得元の側で開けないと決めた本文。
        source_error_counts: dict[str, int] = {}
        missing_at_source: dict[str, dict] = {}

        def note_missing_at_source(
            stem: str, title: str, number: str, iso_date: str, filename: str, clean_path: Path
        ) -> None:
            nonlocal emit_total
            missing_at_source[stem] = {"title": title, "number": number, "enactment_date": iso_date}
            print(
                f"[WARN] 入り直した直後に開いても処理エラーになるので、取得元の側で"
                f"開けない例規として扱います: {title[:40]}",
                flush=True,
            )
            if reiki_io.existing_path(clean_path) is not None:
                # 前回までに取れた本文は残す。ここで一覧から落とすと収録が縮む。
                seen_stems.add(stem)
                manifest.append(_manifest_row(filename, source_url, title, number, iso_date))
                emit_total += 1

        def resume_harvest(label: str, reason: str, redo, expected_total: int) -> bool:
            """入り直して同じ検索結果を出し直す。出し直せたら True。

            redo は同じ条件で検索し直す関数。None なら入口が開く条件なしの
            検索結果をそのまま使う。総数が変わっていたら同じ結果とは言えない
            ので、歩き直さない（歩いた行数を申告件数と突き合わせられない）。
            """
            if not renew_session(f"{label}: {reason}"):
                return False
            if redo is not None and redo() != SEARCH_OK:
                print(f"[WARN] {label}: 入り直したあとの検索結果を確かめられませんでした", flush=True)
                return False
            total = read_result_total(page)
            if total != expected_total:
                print(
                    f"[WARN] {label}: 入り直したあとの総数{total}件が元の{expected_total}件と"
                    "違うので歩き直しません",
                    flush=True,
                )
                return False
            return True

        def harvest_pages(label: str, redo=None) -> tuple[int, int]:
            """いま表示中の検索結果をページ送りしながら取り込む。

            返すのは (新しく取り込んだ件数, 実際に歩いた行数)。歩いた行数は、
            取得元が言った件数と突き合わせるために要る。件数だけ合っていて
            途中のページを取り落としている、という形を見つけられない。

            途中で取得元がセッションを捨てたら、入り直して同じ検索を出し直し
            （resume_harvest）、1 ページ目から歩き直す。取り込み済みの行は
            読み飛ばすので、本文を開き直すのは処理エラーになった行から先だけ。
            以前は同じ画面で続けたため、本文 1 件の処理エラーでその後の検索が
            すべて時間切れになっていた（白浜町・平戸市・大阪市）。
            """
            start_total = emit_total
            expected_total = read_result_total(page)
            # この呼び出しの中で本文を取り損ねた行。歩き直しで開き直さない。
            settled: set[str] = set()
            for resumes in range(HARVEST_RESUME_LIMIT + 1):
                walked, lost = walk_result_pages(label, settled)
                if lost is None:
                    break
                if resumes >= HARVEST_RESUME_LIMIT:
                    print(f"[WARN] {label}: 歩き直しが{HARVEST_RESUME_LIMIT}回に達したので諦めます", flush=True)
                    break
                if not resume_harvest(label, lost, redo, expected_total):
                    break
            return emit_total - start_total, walked

        def walk_result_pages(label: str, settled: set[str]) -> tuple[int, str | None]:
            """検索結果を 1 ページ目から最後まで 1 回歩く。

            返すのは (歩いた行数, セッションが切れた理由)。最後まで歩けたら
            理由は None。切れたときの行数は、処理を終えた行までしか数えない。

            取得済みの例規は読み飛ばすだけなので何も出力せずに何分も進むことがある。
            見張りに故障と誤解されないよう、ページ送りのたびに現在地を知らせる。
            """
            nonlocal emit_total, downloaded, failed, stopped
            walked = 0
            page_no = 0
            while True:
                page_no += 1
                pager_text = read_pager_text(page)
                print(f"[INFO] {label}: {page_no}ページ目（累計 {emit_total}件）", flush=True)
                rows = page.evaluate(ROW_EVAL)
                anchors = page.query_selector_all("a.viewerOpener")
                count = min(len(rows), len(anchors))
                walked += count
                for i in range(count):
                    meta = rows[i]
                    title = str(meta.get("title", "")).strip()
                    stem, date_text, number = read_row(html_dir, title, meta.get("cells", []))
                    if stem in seen_stems or stem in settled or stem in missing_at_source:
                        continue
                    filename = f"{stem}.html"
                    clean_path = html_dir / filename
                    markdown_path = markdown_dir / f"{stem}.md"
                    iso_date = static_catalog.to_seireki(date_text)

                    if not force and not check_updates and reiki_io.existing_path(clean_path) is not None:
                        seen_stems.add(stem)
                        manifest.append(_manifest_row(filename, source_url, title, number, iso_date))
                        emit_total += 1
                        continue

                    try:
                        body_html = fetch_body(anchors[i], title)
                    except SessionLost as lost:
                        errors = source_error_counts.get(stem, 0)
                        source_error_counts[stem] = errors + 1
                        if is_broken_at_source(errors, lost.fresh_session):
                            note_missing_at_source(stem, title, number, iso_date, filename, clean_path)
                        # この行から先は処理していない。
                        return walked - (count - i), lost.reason
                    except host_rate_limit.RateLimitDeferred as exc:
                        # 失敗に数えない。前回までの本文は、最後に前回の一覧と
                        # 合わせるときに残る（merge_previous_manifest）。
                        defer_rest(exc)
                        return walked - (count - i), None

                    if not body_html.strip():
                        failed += 1
                        settled.add(stem)
                        if reiki_io.existing_path(clean_path) is not None:
                            # 取り直しに失敗しただけで、本文は既にある。
                            # ここでマニフェストから落とすと収録が縮む
                            # （毎日の巡回は --check-updates で走る）。
                            seen_stems.add(stem)
                            manifest.append(
                                _manifest_row(filename, source_url, title, number, iso_date)
                            )
                            emit_total += 1
                            continue
                        # 本文がまだ無いものは seen_stems へ入れない。期間を割った
                        # 別の検索で同じ例規に当たったとき、もう一度試せるようにする。
                        continue

                    seen_stems.add(stem)
                    parsed = ParsedArticle(title=title, content_html=body_html, date_text=date_text, number=number)
                    content_text = static_catalog.html_to_plain(body_html)
                    reiki_io.write_text(source_dir / filename, body_html, compress=True)
                    reiki_io.write_text(clean_path, static_catalog.build_clean_html(parsed, iso_date))
                    reiki_io.write_text(markdown_path, static_catalog.build_markdown(parsed, iso_date, content_text), compress=True)
                    manifest.append(_manifest_row(filename, source_url, title, number, iso_date))
                    downloaded += 1
                    emit_total += 1
                    static_catalog.emit_progress(emit_total, max(emit_total, len(rows) * page_no), state_path)
                    # 途中経過は別ファイルへ。正本をここで上書きすると、
                    # 走り始めた瞬間に 1 行まで縮み、途中で死ねばそのまま残る。
                    # 縮小ガードは最後の 1 回にしか掛からない。
                    reiki_io.write_json(partial_manifest_path, manifest, compress=True)
                    time.sleep(0.1)
                    if limit > 0 and emit_total >= limit:
                        break

                if limit > 0 and emit_total >= limit:
                    stopped = True
                    break
                # 最終ページかどうかは件数表示で判断する。「次へ」は最終ページでも
                # 無効にならず、押しても同じページが返るだけで永久に回ってしまう。
                span_seen = read_page_range(pager_text)
                if span_seen is not None and span_seen[0] >= span_seen[1]:
                    break
                nxt = page.query_selector("a:has-text('次へ')")
                if nxt is None:
                    break
                cls = (nxt.get_attribute("class") or "")
                if "disable" in cls.lower():
                    break
                advanced = False
                click_failed = False
                rate_waits = 0
                while True:
                    seen = len(rate_limit_responses)
                    try:
                        nxt.click()
                    except Exception:
                        click_failed = True
                        break
                    # 固定時間で待つと、遅い応答を「進めない」と誤判定して
                    # 残りのページを捨ててしまう。表示が変わるまで待つ。
                    try:
                        page.wait_for_function(
                            "(previous) => {"
                            " const d = document.querySelector('#pager dt');"
                            " return d && d.innerText.trim() !== previous; }",
                            arg=pager_text,
                            timeout=timeout_ms,
                        )
                        advanced = True
                        break
                    except PlaywrightTimeoutError:
                        pass
                    hits = rate_limit_responses[seen:]
                    if not hits or session_lost:
                        break
                    # 「次へ」の要求に 429 が返った。待って同じページから押し直す。
                    rate_waits += 1
                    try:
                        wait_for_rate_limit(f"{label}: {page_no}ページ目の「次へ」", rate_waits, last_retry_after(hits))
                    except host_rate_limit.RateLimitDeferred as exc:
                        defer_rest(exc)
                        return walked, None
                    nxt = page.query_selector("a:has-text('次へ')")
                    if nxt is None:
                        click_failed = True
                        break
                if click_failed:
                    break
                if not advanced:
                    if session_lost:
                        # 「次へ」の要求が入口へ戻された。入り直せば続きを歩ける。
                        return walked, f"{page_no}ページ目の「次へ」の要求が入口へ戻された（セッション切れ）"
                    # 件数表示を読めなかったときのほか、最終ページでないのに
                    # 差し替えが timeout_ms 以内に来なかったときもここへ来る。
                    # つまり残りのページを捨てている可能性がある。
                    print(
                        f"[WARN] {label}: {page_no}ページ目の次が開けませんでした"
                        "（以降を取得できていない可能性があります）",
                        flush=True,
                    )
                    break
                page.wait_for_timeout(400)
            return walked, None

        def choose_split_word(
            kind: dict,
            span: tuple[int, int] | None,
            days: tuple[int, int] | None,
            words: tuple[tuple[str, bool], ...],
            total: int,
            known_empty: frozenset[str],
        ) -> tuple[str, frozenset[str]]:
            """この区間を実際に二つに分ける語を選ぶ。

            件名の欄は 5 つしかない。分かれない語で枠を使うと、空振りのまま
            枠を使い切って結局取り切れない。先に「含む」側の件数を見て、
            上限未満でいちばん大きく分かれる語を採る（pick_split_word）。
            全部空振りなら先頭の語を返し、次の段でさらに割らせる。
            あわせて、この区間で 0 件だった語を返す。内側の区間でも 0 件なので、
            割った先ではもう試さない。
            """
            candidates = [
                word for word in title_split_candidates(words) if word not in known_empty
            ]
            probes: list[tuple[str, int]] = []
            empties: set[str] = set()
            for candidate in candidates[:MAX_TITLE_SPLIT_PROBES]:
                if stopped:
                    break
                outcome = search_with_recovery(
                    kind, span, days, words + ((candidate, False),)
                )
                if outcome == SEARCH_EMPTY:
                    empties.add(candidate)
                    continue
                if outcome != SEARCH_OK:
                    continue
                inside = read_result_total(page)
                probes.append((candidate, inside))
                if split_is_good_enough(inside, total):
                    break
            chosen = pick_split_word(probes, total) or (candidates[0] if candidates else "")
            return chosen, frozenset(empties)

        def result_contradicts_kind(kind: dict) -> bool:
            """いま表示中の結果が、検索した種別と食い違っているか。"""
            try:
                rows = page.evaluate(ROW_EVAL) or []
            except Exception:
                return False
            numbers = [
                _cell_after_title(row.get("cells", []), str(row.get("title", "")).strip())[1] for row in rows
            ]
            return numbers_contradict_kind(str(kind.get("text", "")), numbers)

        def settle_split(
            kind: dict,
            span: tuple[int, int] | None,
            days: tuple[int, int] | None,
            words: tuple[tuple[str, bool], ...],
            total: int,
            label: str,
            parts: list,
        ) -> int | None:
            """割った先を集め、その合計が元の件数に届くかを確かめる。

            上限に張り付いた区間を割れば、割った先の合計は元の件数以上になる
            はずである。届かないのは、割った先の検索で前の検索の「0件」を
            読んだときの形で、黙って通すとその区間の例規が一覧から消える
            （久喜市 9/29: 規則 平成19.4〜平成24.3 が上限の 100 件なのに、割った
            先がどちらも 0 件と読めて、規則 193 件が落ちた。同じ検索は手で
            やり直すと 100 件を返した）。0 件と答えた側だけ 1 度聞き直し、
            それでも届かなければ取り切れなかった区間として残す。
            """
            counts = [part() for part in parts]
            if not split_accounts_for(total, counts):
                print(
                    f"[WARN] {label}: 割った先の合計{sum(counts)}件が元の{total}件に"
                    "届かないので、0 件と答えた側を聞き直します",
                    flush=True,
                )
                counts = [part() if count == 0 else count for part, count in zip(parts, counts)]
                if not split_accounts_for(total, counts):
                    note_unresolved(
                        kind,
                        span,
                        f"割った先の合計が元の{total}件に届かない（検索結果の取り違えの可能性）",
                        days=days,
                        words=words,
                    )
                    return None
            return None if any(count is None for count in counts) else sum(counts)

        def collect(
            kind: dict,
            span: tuple[int, int] | None,
            depth: int,
            days: tuple[int, int] | None = None,
            words: tuple[tuple[str, bool], ...] = (),
            known_empty: frozenset[str] = frozenset(),
        ) -> int | None:
            """種別 × 制定年月日 × 件名で検索し、上限に張り付くなら割ってやり直す。

            割る順序は 期間 → 日 → 種別の第2階層 → 件名のキーワード。
            単月まで割ってもまだ上限なら、その月の中を日で割る。合併の月に
            例規がまとめて制定されている自治体（飛騨市の平成16年2月など）は、
            月単位では割り切れない。単日かつ種別も細かくできないときは、
            件名にその語を「含む」側と「含まない」側へ分ける。2 つ合わせれば
            元の区間と一致するので、取りこぼしを増やさずに上限を越えられる。

            返すのは、この区間について取得元が答えた件数（割ったときは割った先の
            合計）。取り切れなかった区間を含むときは None。割った先の合計が元の
            件数に届くかを、呼んだ側で確かめるのに使う（settle_split）。
            """
            nonlocal stale_searches
            if stopped:
                return None
            label = f"{kind['text']} {span_label(span, days)}{words_label(words)}"
            outcome = search_with_recovery(kind, span, days, words)
            if outcome == SEARCH_STALE:
                # 一時的な遅れのことが多いので、まず同じ条件で 1 度だけやり直す。
                # 期間指定なしの検索は、制定年月日を持たない例規を拾う保険なので、
                # ここで諦めると分割してもその分を取り戻せない。
                outcome = search_with_recovery(kind, span, days, words)
            if (
                outcome == SEARCH_STALE
                and stale_searches + 1 >= MAX_STALE_SEARCHES
                and renew_session(f"{label}: 検索結果の差し替えを続けて確認できなかった")
            ):
                # 走査ごと中断する前に、1 度だけ入り直して聞き直す。セッション切れが
                # 要求から見分けられない形でも、入り直せば戻ることがある。
                outcome = search_with_recovery(kind, span, days, words)
            if outcome == SEARCH_EMPTY and span is None and kind["id"] and not words:
                # 種別を選んだだけで 0 件は珍しい。読み違いなら 1 度のやり直しで戻る。
                # 黙って通すと、その種別の例規が一覧から丸ごと消える。
                outcome = search_with_recovery(kind, span, days, words)
                if outcome == SEARCH_EMPTY:
                    print(f"[INFO] {kind['text']} 全期間: 0件", flush=True)
            if outcome == SEARCH_OK and result_contradicts_kind(kind):
                # 前の検索の結果を読んでいる。上限に届かない件数だと取り切れたと
                # 扱われ、この種別の例規が一覧から消える（numbers_contradict_kind）。
                print(f"[WARN] {label}: 種別と結果の番号が食い違うので検索し直します", flush=True)
                outcome = search_with_recovery(kind, span, days, words)
                if outcome == SEARCH_OK and result_contradicts_kind(kind):
                    note_unresolved(
                        kind,
                        span,
                        "種別と結果の番号が食い違う（前の検索結果を読んだ可能性）",
                        days=days,
                        words=words,
                    )
                    return None
            if outcome is None:
                note_unresolved(kind, span, "画面操作がタイムアウトした", days=days, words=words)
                return None
            if outcome == SEARCH_STALE:
                stale_searches += 1
                if stale_searches >= MAX_STALE_SEARCHES:
                    raise RuntimeError(
                        f"検索結果の差し替えを{stale_searches}回確認できませんでした。"
                        "取得元が応答していない可能性があります。"
                    )
            if outcome == SEARCH_OK:
                # 続けて失敗したときだけ諦める。ときどき遅いだけの取得元は落とさない。
                stale_searches = 0
            if outcome == SEARCH_REJECTED:
                # 検索が実行されていないので、この区間は取り切れていない。
                note_unresolved(kind, span, "検索条件を弾かれた", days=days, words=words)
                return None
            if outcome == SEARCH_EMPTY:
                return 0
            if outcome == SEARCH_STALE:
                # 件数を信用できないので、取り込まずに期間を割って確かめ直す。
                if span is not None and span[0] >= span[1]:
                    print(f"[WARN] {label}: 検索結果を確認できませんでした", flush=True)
                    note_unresolved(
                        kind, span, "検索結果を確認できなかった", days=days, words=words
                    )
                    return None
                lo, hi = (0, len(MONTH_SLOTS) - 1) if span is None else span
                mid = (lo + hi) // 2
                # 元の件数が分からないので、割った先の合計は突き合わせられない。
                counts = [
                    collect(kind, (lo, mid), depth + 1, words=words, known_empty=known_empty),
                    collect(kind, (mid + 1, hi), depth + 1, words=words, known_empty=known_empty),
                ]
                return None if any(count is None for count in counts) else sum(counts)
            total = read_result_total(page)
            if total <= 0:
                return 0
            capped = cap > 0 and total >= cap
            single_month = span is not None and span[0] >= span[1]
            single_day = days is not None and days[0] >= days[1]
            # 期間ではこれ以上割れないのは、単月かつ単日まで来たとき。
            indivisible = single_month and (days is None or single_day) and (
                days is not None or slot_day_count(span) <= 1
            )
            children = kind.get("children") or []
            if capped and indivisible and children:
                # 日でも割り切れないが、種別をもう一段細かくできる。
                # 合併の日にまとめて制定された例規はここで分かれる。
                print(
                    f"[INFO] {label}: 日で割り切れないので種別を{len(children)}件に分けます",
                    flush=True,
                )
                counts = []
                for child in children:
                    if stopped:
                        break
                    counts.append(
                        collect(
                            {"id": child["id"], "text": f"{kind['text']}／{child['text']}",
                             "children": []},
                            span,
                            depth + 1,
                            days,
                            words,
                            known_empty,
                        )
                    )
                # 第2階層を持たない例規もあるので、合計は元の件数と突き合わせない。
                if stopped or any(count is None for count in counts):
                    return None
                return sum(counts)
            split_word, empties = (
                choose_split_word(kind, span, days, words, total, known_empty)
                if capped and indivisible
                else ("", frozenset())
            )
            if split_word:
                # 期間でも種別でも割れない。件名で「含む」「含まない」に分ける。
                # 取り込みはそれぞれの側で行う。ここで取り込むと、割った先と
                # 二重に歩くことになる（重複自体は stem で落ちるが時間を捨てる）。
                print(
                    f"[INFO] {label}: 日でも種別でも割り切れないので"
                    f"件名『{split_word}』の有無で分けます",
                    flush=True,
                )
                inner_empty = known_empty | empties
                return settle_split(
                    kind,
                    span,
                    days,
                    words,
                    total,
                    label,
                    [
                        lambda: collect(
                            kind, span, depth + 1, days, words + ((split_word, False),), inner_empty
                        ),
                        lambda: collect(
                            kind, span, depth + 1, days, words + ((split_word, True),), inner_empty
                        ),
                    ],
                )
            if capped and indivisible:
                note_unresolved(kind, span, f"単日でも上限{cap}件", days=days, words=words)
            # 上限に張り付いた中間ノードは、どうせ二分するので本文取得は省く。
            # ただし期間指定なしの初回だけは、制定年月日が無い例規を拾う保険として取り込む。
            if not capped or indivisible:
                got, walked = harvest_pages(
                    label, lambda: search_with_recovery(kind, span, days, words)
                )
                if not capped:
                    # 上限に当たっていない区間だけが「取り切れた」と言える。
                    note_leaf(kind, span, total, walked, days=days, words=words)
                print(
                    f"[INFO] {label}: 総数{total}件 → 新規{got}件"
                    f"（累計 {emit_total}件）",
                    flush=True,
                )
            else:
                # 見張りが無出力を故障とみなすので、分割の途中も必ず知らせる。
                print(
                    f"[INFO] {label}: 上限{cap}件に達したので期間を二分します",
                    flush=True,
                )
            if not capped:
                return total
            if indivisible:
                print(
                    f"[WARN] {label}: 件名で割っても上限{cap}件に達しており取り切れません。",
                    flush=True,
                )
                return None
            if single_month:
                # 月の中を日で割る。合併の月はここでしか割れない。
                lo_day, hi_day = days if days is not None else slot_day_range(span)
                mid_day = (lo_day + hi_day) // 2
                return settle_split(
                    kind,
                    span,
                    days,
                    words,
                    total,
                    label,
                    [
                        lambda: collect(kind, span, depth + 1, (lo_day, mid_day), words, known_empty),
                        lambda: collect(kind, span, depth + 1, (mid_day + 1, hi_day), words, known_empty),
                    ],
                )
            lo, hi = (0, len(MONTH_SLOTS) - 1) if span is None else span
            mid = (lo + hi) // 2
            halves = [
                lambda: collect(kind, (lo, mid), depth + 1, words=words, known_empty=known_empty),
                lambda: collect(kind, (mid + 1, hi), depth + 1, words=words, known_empty=known_empty),
            ]
            if span is None:
                # 期間指定なしの件数には、制定年月日を持たない例規も入っている。
                # 期間で割った先の合計が届かなくても、取り違えとは限らない。
                counts = [half() for half in halves]
                return None if any(count is None for count in counts) else sum(counts)
            return settle_split(kind, span, days, words, total, label, halves)

        # 入口から取りすぎの制限で開けず、待ちきれなかったときは歩かない。
        cap = 0
        if deferral is None:
            total0 = read_result_total(page)
            cap = detect_cap(page, total0)
            if cap == 0:
                print(f"[INFO] 条件なしで全{total0}件を取得します", flush=True)
                _got, walked_all = harvest_pages("全件")
                if deferral is not None:
                    # 取りすぎの制限で途中で止めた。歩いていない分は取りこぼしではない。
                    pass
                elif total0 <= 0:
                    # 件数表示が読めないと歩数と突き合わせられない。
                    # 取り切れた証拠が無いので、完了とは言わない。
                    coverage_unresolved.append(
                        {"kind": "全件", "span": "指定なし", "reason": "件数表示を読めなかった"}
                    )
                elif walked_all < total0:
                    # 上限が無いはずでも、途中で「次へ」が止まれば取り落とす。
                    # 分割走査と同じく、申告件数と歩いた行数を突き合わせる。
                    coverage_unresolved.append(
                        {
                            "kind": "全件",
                            "span": "指定なし",
                            "reason": f"{total0}件のうち{walked_all}件しか辿れなかった",
                        }
                    )
            else:
                print(f"[INFO] 1回の検索は{cap}件で打ち切られます。種別と制定年月日で分割します。", flush=True)
                # 分割の前に、条件なしの結果をそのまま取り込む。上限までしか取れないが、
                # 種別ツリーの読み取りが漏らした例規や、どの種別にも属さない例規の保険になる。
                got, _walked = harvest_pages("条件なし")
                print(f"[INFO] 条件なし: 総数{total0}件 → 新規{got}件", flush=True)
                segments = []
                if deferral is None:
                    reopen_detail(page, timeout_ms)
                    segments = list_kind_segments(page)
                    if not segments:
                        print("[INFO] 種別ツリーが無いので制定年月日だけで分割します", flush=True)
                        segments = [{"id": "", "text": "全件", "children": []}]
                    else:
                        print(f"[INFO] 種別 {len(segments)} 件で分割します", flush=True)
                before_segments = emit_total
                for seg_index, segment in enumerate(segments, 1):
                    if stopped:
                        break
                    collect(segment, None, 0)
                    print(
                        f"[INFO] {seg_index}/{len(segments)} {segment['text']} 完了（累計 {emit_total}件）",
                        flush=True,
                    )
                # 種別で絞ると 1 件も返らない取得元がある。浦安市はどの種別を
                # 選んでも「0件」で、上限 100 件のまま終わっていた。種別の分割が
                # 何も足さなかったのなら、種別を使わず日付だけで割り直す。
                if not stopped and emit_total == before_segments and segments and segments[0]["id"]:
                    print(
                        "[INFO] 種別で絞ると 0 件になる取得元です。制定年月日だけで分割し直します。",
                        flush=True,
                    )
                    collect({"id": "", "text": "全件", "children": []}, None, 0)
                    print(f"[INFO] 制定年月日での分割 完了（累計 {emit_total}件）", flush=True)

        browser.close()

    rate_limit_record = {
        # 取得元全体で数える単位（*.legal-square.com はまとめて legal-square.com）。
        "host": rate_host,
        # この走査で 429 を受けて待つか止めるかした回数と、待った秒数の合計。
        "hits": backoff.hits,
        "waited_seconds": int(backoff.total_waited),
        # 走査の終わりの、本文を開く間隔。
        "body_interval_seconds": pacer.interval,
        "remembered_at_start": rate_remembered,
        # 待ちきれずに止めたか。止めたら残りは後で取り直す（失敗に数えない）。
        "deferred": deferral is not None,
        # 止めたわけ。rate_limit（HTTP 429）か maintenance（取得元のメンテナンス）。
        "cause": deferral.cause if deferral is not None else "",
        "reason": deferral.reason if deferral is not None else "",
        "retry_at": None,
        "retry_at_text": "",
    }
    if deferral is not None:
        retry_at = rate_limit_retry_at(deferral.retry_after, now=time.time())
        rate_limit_record["retry_at"] = retry_at
        rate_limit_record["retry_at_text"] = datetime.datetime.fromtimestamp(
            retry_at, tz=datetime.timezone(datetime.timedelta(hours=9))
        ).strftime("%Y-%m-%d %H:%M:%S+09:00")
        # 歩けたところまでの一覧に、前回の一覧のうちまだ歩いていない行を足す。
        # 前回の本文は消さず、新しく取れた本文も一覧に載せる。
        manifest = merge_previous_manifest(load_manifest_rows(manifest_path), manifest)

    if not manifest and deferral is None:
        raise RuntimeError("No ordinances collected; refusing to mark target as scraped.")

    # 母数の記録は manifest が確定してから書く。先に書くと、
    # このあと例外で落ちたときに「新しい complete と古い manifest」が残る。
    # 正本を書けたら途中経過は要らない。
    try:
        existing_partial = reiki_io.existing_path(partial_manifest_path)
        if existing_partial is not None:
            existing_partial.unlink()
    except Exception:
        pass
    # 入り直しても開けなかった本文は取得元の側の欠けなので、失敗には数えない。
    # ただしまとまって出たときは見誤りなので完了にしない（missing_at_source_exceeded）。
    missing_exceeded = missing_at_source_exceeded(len(missing_at_source), emit_total)
    # 取り切れた走査なら、減ったのは取得元から消えたということ。上書きしてよい。
    walk_complete = (
        not coverage_unresolved
        and failed == 0
        and not stopped
        and limit <= 0
        and not missing_exceeded
    )
    if manifest:
        manifest_result = reiki_io.write_manifest_guarded(
            manifest_path,
            manifest,
            label=f"{target['name']}の例規一覧",
            walk_complete=walk_complete,
        )
    else:
        # 取りすぎの制限で入口から先へ進めず、前回の一覧も無い。何も書かない。
        manifest_result = {"written": False, "previous": 0, "current": 0}
    reiki_io.save_source_coverage(
        work_root,
        {
            # 2 … 取り切れなかった区間を unresolved に積み、歩いた行数と
            #      申告件数を突き合わせる形。1 は上限に当たった葉をそのまま
            #      未完了としていたので、判定の意味が違う。混ぜて読めない。
            "version": 2,
            "kind": "search",
            "declares": True,
            "observed_at": time.strftime("%Y%m%d_%H%M%S"),
            "cap_value": cap or None,
            # 上限を検出できたか。検出できていないだけで、取得元が黙って
            # 打ち切っている可能性は否定できない。
            "cap_detected": cap > 0,
            "leaves": coverage_leaves,
            "unresolved": coverage_unresolved,
            # 取り切れなかった区間が 1 つでもあれば完了ではない。
            # 上限に当たっても、そのあと期間で割って取り切れたなら取りこぼしではない。
            # --limit で打ち切ったときも完了ではない。
            "limited": bool(limit > 0),
            "stopped_early": bool(stopped),
            "complete": (
                not coverage_unresolved
                and failed == 0
                and not stopped
                and limit <= 0
                and not missing_exceeded
                # 前回より減ったなら取り切れたとは言えない。
                and manifest_result["written"]
            ),
            "collected": emit_total,
            "failed": failed,
            # 取得元が本文を開かせない例規。失敗とは別に数える（d1_law と同じ名前）。
            "missing_at_source": len(missing_at_source),
            "missing_at_source_examples": [
                row["title"] for row in list(missing_at_source.values())[:10]
            ],
            "missing_share_exceeded": missing_exceeded,
            # 取得元がセッションを捨てたなどで入り直した回数。
            "session_renewals": session_renewals,
            # 前回より少ない行数で終わったなら、走査が短かった可能性がある。
            "manifest_shrunk": bool(manifest) and not manifest_result["written"],
            "manifest_previous": manifest_result["previous"],
            # 取りすぎの制限（HTTP 429）。deferred なら途中で止めたので、残りは
            # retry_at（epoch 秒）より後に取り直す。失敗ではない
            # （scrape_all_reiki.scrape_completion_error・priority.reiki_rate_limit_deferral）。
            "rate_limit": rate_limit_record,
        },
    )
    if deferral is not None:
        why = "取得元のメンテナンス" if deferral.cause == "maintenance" else "取りすぎの制限（HTTP 429）"
        print(
            f"[WARN] {why}で走査を途中で止めました（{deferral.reason}）。"
            f"残りは {rate_limit_record['retry_at_text']} より後に取り直します。失敗には数えません。",
            flush=True,
        )
    elif backoff.hits:
        print(
            f"[INFO] 取りすぎの制限（HTTP 429）を {backoff.hits} 回受け、合わせて"
            f"{int(backoff.total_waited)}秒待って取り直しました",
            flush=True,
        )
    if coverage_unresolved:
        print(
            f"[WARN] 取り切れなかった区間が {len(coverage_unresolved)} 件あります",
            flush=True,
        )
    if missing_at_source:
        names = "、".join(row["title"][:30] for row in list(missing_at_source.values())[:5])
        if missing_exceeded:
            print(
                f"[WARN] 入り直しても開けなかった本文が {len(missing_at_source)} 件あります（{names}）。"
                "多すぎるので完了にしていません。",
                flush=True,
            )
        else:
            print(
                f"[INFO] 入り直しても開けなかった本文が {len(missing_at_source)} 件あります（{names}）。"
                "取得元の側の欠けとして失敗に数えません。",
                flush=True,
            )

    # 取り切れなかった区間や失敗があるなら n/n にしない。バッチの成功判定と
    # snapshot はここを見るので、n/n にすると「取れた」記録が残ってしまう。
    shortfall = len(coverage_unresolved) + failed
    if missing_exceeded:
        shortfall += len(missing_at_source)
    if deferral is not None:
        shortfall += 1
    static_catalog.emit_progress(emit_total, emit_total + shortfall, state_path)
    print(f"Finished. downloaded={downloaded} failed={failed} manifest={len(manifest)} -> {manifest_path}", flush=True)
    return 0


def _manifest_row(filename: str, source_url: str, title: str, number: str, iso_date: str) -> dict:
    return {
        "source_file": filename,
        "detail_url": source_url,
        "source_url": source_url,
        "title": title,
        "number": number,
        "enactment_date": iso_date,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Download ordinances from legal-square (Reiki-Base) systems.")
    parser.add_argument("--slug", default="")
    parser.add_argument("--system-type", default="")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--check-updates", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--headful", action="store_true")
    parser.add_argument("--timeout-ms", type=int, default=30000)
    args = parser.parse_args()

    slug = args.slug.strip() or reiki_targets.default_slug_for_system("legal-square")
    target = reiki_targets.load_reiki_target(slug)
    return run(
        slug,
        str(target["system_type"]),
        force=args.force,
        check_updates=args.check_updates,
        limit=args.limit,
        headful=args.headful,
        timeout_ms=args.timeout_ms,
    )


if __name__ == "__main__":
    raise SystemExit(main())
