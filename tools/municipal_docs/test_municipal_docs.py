"""予算書・決算書・住民監査請求・情報公開審査会の答申・政務活動費の探索と取得の判定のテスト。

    python -m pytest tools/municipal_docs/test_municipal_docs.py -q
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from discover_docs import KIND_BY_KEY, link_priority, names_kind, score_page  # noqa: E402
from document_crawl import same_organization  # noqa: E402
from scrape_docs import (  # noqa: E402
    classify_document,
    descend_priority,
    is_document_link,
    load_seeds,
    next_page_kind,
    page_kind_for,
)

YOSAN = KIND_BY_KEY["yosan"]
KESSAN = KIND_BY_KEY["kessan"]
JUMIN = KIND_BY_KEY["jumin_kansa"]
TOSHIN = KIND_BY_KEY["toshin"]
SEIMU = KIND_BY_KEY["seimu"]


def test_budget_and_settlement_names():
    assert names_kind(YOSAN, "令和8年度当初予算の概要")
    assert names_kind(YOSAN, "令和3年度予算")
    assert names_kind(KESSAN, "令和6年度一般会計歳入歳出決算書")
    assert names_kind(KESSAN, "令和3年度決算")
    # 決算の言葉を含むが決算書ではないもの
    assert not names_kind(KESSAN, "平成26年度決算に基づく健全化判断比率・資金不足比率について")
    assert not names_kind(KESSAN, "令和5年度決算審査意見書")
    assert not names_kind(KESSAN, "都島区令和7年度決算財務諸表")
    assert not names_kind(YOSAN, "予算特別委員会")


def test_resident_audit_names():
    assert names_kind(JUMIN, "住民監査請求監査結果（令和元年8月21日付け）")
    assert names_kind(JUMIN, "職員措置請求に係る監査結果")
    assert not names_kind(JUMIN, "包括外部監査結果報告書")


def test_review_board_reports_need_disclosure_context():
    assert names_kind(TOSHIN, "情報公開・個人情報保護審査会答申")
    assert names_kind(TOSHIN, "公文書開示請求にかかる答申一覧")
    assert names_kind(TOSHIN, "千葉市情報公開審査会の答申（第120号）")
    # 情報公開の不服を行政不服審査会で扱う団体がある（岡山県）
    assert names_kind(TOSHIN, "岡山県行政不服等審査会の答申")
    # 計画や報酬の審議会の答申は別
    assert not names_kind(TOSHIN, "総合計画審議会の答申")
    assert not names_kind(TOSHIN, "答申")
    # サイトの案内に「情報公開」があるだけでは足りない（言葉が離れている）
    assert not names_kind(TOSHIN, "情報公開 くらし 子育て 観光 イベント 環境審議会 答申について。")


def test_link_priority_prefers_kind_words():
    assert link_priority("令和7年度当初予算", "https://example.lg.jp/a.html", [YOSAN]) == 100
    assert link_priority("財政", "https://example.lg.jp/zaisei/", [YOSAN]) == 60
    assert link_priority("観光情報", "https://example.lg.jp/kanko/", [YOSAN]) == 0
    assert link_priority("サイトマップ", "https://example.lg.jp/sitemap.html", [TOSHIN]) == 50
    assert link_priority("くらし・行政", "https://example.lg.jp/dir3.html", [JUMIN]) == 10


def test_score_page_year_list_is_high():
    html = """<html><head><title>予算 | 例市</title></head><body><h1>例市</h1><h2>予算</h2>
    <ul><li><a href="/r7yosan.html">令和7年度当初予算</a></li>
    <li><a href="/r6yosan.html">令和6年度当初予算</a></li>
    <li><a href="/r7.pdf">令和7年度予算書（PDF 2MB）</a></li></ul></body></html>"""
    found = score_page(YOSAN, "https://example.lg.jp/yosan/", html, "予算")
    assert found.confidence == "high"
    assert found.strong_links >= 2


def test_score_page_site_logo_h1_uses_title():
    html = """<html><head><title>令和6年度予算 - 豊後大野市</title></head><body><h1>豊後大野市</h1>
    <a href="/a.pdf">一般会計予算書</a></body></html>"""
    assert score_page(YOSAN, "https://example.lg.jp/docs/1/", html, "").confidence == "high"


def test_classify_document():
    assert classify_document("令和8年度一般会計予算説明書（PDF 3MB）", "u.pdf", "", "令和8年度当初予算", "yosan") == "yosan"
    # 予算の頁に並んでいても、決算と名乗れば決算
    assert classify_document("令和6年度決算の概要", "u.pdf", "", "予算・決算", "yosan") == "kessan"
    # 種類を名乗らない PDF は、来た頁の種類
    assert classify_document("第1款 議会費", "u.pdf", "歳出", "令和8年度当初予算", "yosan") == "yosan"
    assert classify_document("住民監査請求書（様式）", "u.docx", "", "住民監査請求", "jumin_kansa") == ""
    assert classify_document("住民監査請求の手引", "u.pdf", "", "住民監査請求", "jumin_kansa") == ""
    assert classify_document("監査結果（令和6年10月1日）", "u.pdf", "", "住民監査請求", "jumin_kansa") == "jumin_kansa"
    assert classify_document("健全化判断比率", "u.pdf", "", "令和6年度決算", "kessan") == ""
    assert classify_document("固定資産台帳（1）", "u.xlsx", "", "財務書類", "kessan") == ""
    # 答申の頁でも、答申と名乗らない資料（委員名簿など）は取らない
    assert classify_document("委員名簿", "u.pdf", "", "情報公開審査会", "toshin") == ""
    assert classify_document("答申第120号", "u.pdf", "", "情報公開審査会", "toshin") == "toshin"


def test_document_link_and_descend():
    assert is_document_link("https://example.lg.jp/a/b.pdf", "")
    assert is_document_link("https://example.lg.jp/documents/d/x", "予算書（PDF：1.2MB）")
    assert not is_document_link("https://example.lg.jp/a/b.jpg", "")
    assert descend_priority("令和5年度当初予算", "https://example.lg.jp/r5.html", "yosan") == 100
    assert descend_priority("令和5年度", "https://example.lg.jp/r5.html", "yosan") == 60
    assert descend_priority("令和5年度", "https://example.lg.jp/r5.html", "") == 0
    assert descend_priority("申請書のダウンロード", "https://example.lg.jp/s.html", "yosan") == 0


def test_load_seeds_reads_candidates(tmp_path):
    path = tmp_path / "d.csv"
    path.write_text(
        "jis_code,pref_name,name,kind,confidence,url,title,attachments,strong_links,evidence,candidates,homepage,pages_fetched,note\n"
        "20202,長野県,松本市,yosan,high,https://e.lg.jp/a,予算,1,2,x,"
        "high|令和8年度|https://e.lg.jp/b ; low|x|https://e.lg.jp/c,https://e.lg.jp/,10,\n"
        "20202,長野県,松本市,toshin,low,https://e.lg.jp/d,情報公開,0,0,x,,https://e.lg.jp/,10,\n",
        encoding="utf-8",
    )
    seeds = load_seeds(path, {"high", "medium"})
    assert [(seed.kind, seed.url) for seed in seeds["20202"]] == [
        ("yosan", "https://e.lg.jp/a"), ("yosan", "https://e.lg.jp/b"),
    ]


def test_sibling_hosts_of_one_organization():
    # 東京都の予算書は財務局の頁（zaimu）から zaimu1 に置かれている。
    assert same_organization("www.zaimu.metro.tokyo.lg.jp", "www.zaimu1.metro.tokyo.lg.jp")
    assert same_organization("www.city.kawasaki.jp", "kansa.city.kawasaki.jp")
    assert same_organization("www.town.shiraoi.hokkaido.jp", "kosodate.town.shiraoi.hokkaido.jp")
    # 県と県庁所在地の市は別の自治体
    assert not same_organization("www.pref.okayama.lg.jp", "www.city.okayama.lg.jp")
    assert not same_organization("www.city.sapporo.jp", "www.city.sendai.jp")
    assert not same_organization("www.city.kawasaki.jp", "www.example.co.jp")


def test_gazette_page_does_not_pass_its_kind_down():
    assert page_kind_for("東京都公報", "kessan") == ""
    assert page_kind_for("広報かわさき 12月号", "yosan") == ""
    assert page_kind_for("令和8年度予算", "kessan") == "yosan"
    assert page_kind_for("財政のページ", "kessan") == "kessan"


def test_council_expense_names_and_links():
    assert names_kind(SEIMU, "令和5年度政務活動費収支報告書")
    # 2013 年より前の名前
    assert names_kind(SEIMU, "政務調査費交付条例")
    assert link_priority("市議会", "https://example.lg.jp/gikai/", [SEIMU]) == 60
    assert link_priority("横浜市会", "https://example.lg.jp/shikai/", [SEIMU]) == 60
    # 「協議会」「審議会」にも「議会」の字がある
    assert link_priority("地域公共交通活性化協議会", "https://example.lg.jp/a.html", [SEIMU]) == 0
    assert link_priority("都市計画審議会", "https://example.lg.jp/b.html", [SEIMU]) == 0
    assert link_priority("議会だより", "https://example.lg.jp/c.html", [SEIMU]) == 0
    # 議員の選挙の頁は選挙管理委員会
    assert link_priority("中野区議会議員選挙", "https://example.lg.jp/senkyo/", [SEIMU]) == 0


def test_council_site_on_another_domain():
    # 千代田区議会 gikai-chiyoda-tokyo.jp・渋谷区議会 shibukugi.tokyo・滋賀県議会 shigaken-gikai.jp
    pattern = SEIMU.off_site_label
    for label in ("区議会（外部リンク）", "渋谷区議会", "滋賀県議会", "県議会", "議会", "横浜市会"):
        assert re.search(pattern, label), label
    for label in ("全国市議会議長会", "区議会議員選挙", "千代田区 第4回区議会定例会 閉会（令和8年12月7日配信）", "町会"):
        assert not re.search(pattern, label), label
    # ほかの種類は別のドメインへ行かない
    assert not YOSAN.off_site_label


def test_council_expense_documents():
    # 会派の名前と費目だけの PDF も、題名が政務活動費と名乗る頁にあれば取る
    assert classify_document("（開明）広報費", "u.pdf", "", "政務活動費（令和5年）", "seimu") == "seimu"
    assert classify_document("収支報告書様式", "u.xlsx", "", "政務活動費", "seimu") == ""


def test_council_expense_kind_is_not_passed_to_unrelated_pages():
    # 議会の頁の横の欄の年度入りの新着（名古屋市・座間市）
    assert next_page_kind("【令和8年度】年末年始の資源・ごみ収集日のお知らせ", "seimu") == ""
    assert next_page_kind("名古屋市地域防災計画（令和7年6月修正）", "seimu") == ""
    assert next_page_kind("令和5年度", "seimu") == "seimu"
    assert next_page_kind("2024年度分", "seimu") == "seimu"
    assert next_page_kind("令和7年度 政務活動費収支報告書", "") == "seimu"
    # 会派ごとの頁は URL が政務活動費を名乗る（神戸市）
    kobe = "https://www.city.kobe.lg.jp/a91127/shise/municipal/jyouhoukoukai/seimukatudouhi/netr07/netr07_13_komei.html"
    assert next_page_kind("公明党神戸市会議員団", "seimu", kobe) == "seimu"
    assert descend_priority("公明党神戸市会議員団", kobe, "seimu") == 70
    assert descend_priority("公明党神戸市会議員団", "https://www.city.kobe.lg.jp/a/b.html", "seimu") == 0
    # ほかの種類は今までどおり引き継ぐ
    assert next_page_kind("【令和8年度】年末年始の資源・ごみ収集日のお知らせ", "yosan") == "yosan"
    assert descend_priority("公明党神戸市会議員団", kobe, "yosan") == 0
