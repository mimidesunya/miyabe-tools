"""議会の頁にあった、政務活動費ではない文書を見分ける。

政務活動費の頁が見つからない自治体では、議会の頁そのものを取得の起点にする。そこに並ぶ議案・日程・
会議録・議会だよりが、政務活動費として検索に出ていた（美濃加茂市の 412 件など、2026-12-25 に
95,723 件のうち約 1,500 件）。取得（scrape_docs.py）と索引（zaisei_search.py）の両方で外す。

違うと言えるものだけを外す。画像だけの文書や、議員の名前だけの文書（浜田市の「≪個人≫」）は、
本文にも手がかりが無いことがあるので残す。
"""

from __future__ import annotations

import re
from typing import Iterable
from urllib.parse import urlsplit

# 名前・見出し・頁の題のどれかにあれば、政務活動費の文書とみる。視察・研修の報告と、会派ごとの支出も含む。
EXPENSE_RE = re.compile(r"政務|政調費|収支報告|領収|会計帳簿|調査研究費|会派別(?!名簿)|支出状況|視察|研修|出張|活動報告")
# 鹿児島市の seimuchousa は政務調査課のフォルダで、議会の広報（調査時報）も入る。seimuchousahi は政務調査費。
EXPENSE_URL_RE = re.compile(r"seimu(?!cho?u?sa(?!hi))|seicho|seikatsuhi|syushi|shushi|ryoshu", re.I)
OTHER_RE = re.compile(
    r"議案|発議|議決|会期|日程|通告|請願|陳情|定例会|臨時会|一般質問|調査時報|意見書|決議|議会だより|会議録|議事録"
    r"|傍聴|議席|名簿|議員定数|政治倫理|基本条例|申し?合わ?せ|交際費|[市町村]政の概要|補足説明資料"
    r"|会議規則|規程|要領|仕様書|契約書"
)
OTHER_URL_RE = re.compile(r"chosajiho|/koho/|gijiroku|kaigiroku|dayori|teirei|nittei", re.I)


def is_other_council_document(texts: Iterable[str], urls: Iterable[str]) -> bool:
    """政務活動費ではない議会の文書か。`texts` は文書の名前・見出し・頁の題。"""
    names = " ".join(texts)
    links = " ".join(urlsplit(str(url or "")).path for url in urls)
    if EXPENSE_RE.search(names) or EXPENSE_URL_RE.search(links):
        return False
    return bool(OTHER_RE.search(names) or OTHER_URL_RE.search(links))
