"""予算書・決算書・住民監査請求・情報公開審査会の答申・政務活動費の探索と取得の判定のテスト。

    python -m pytest tools/municipal_docs/test_municipal_docs.py -q
"""

from __future__ import annotations

import gzip
import hashlib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pdf_text  # noqa: E402
import requests  # noqa: E402
import reread_pdf_text  # noqa: E402
import scrape_docs  # noqa: E402
from discover_docs import KIND_BY_KEY, crawl_kind, link_priority, names_kind, score_page  # noqa: E402
from document_crawl import (  # noqa: E402
    HostBlocked,
    FetchedDocument,
    file_lock,
    load_manifest,
    SiteOwners,
    same_organization,
    write_bytes,
    write_json,
)
from scrape_docs import (  # noqa: E402
    NotADocument,
    RunResult,
    Seed,
    carry_ocr_results,
    classify_document,
    collect_candidates,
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
    # 議会の頁に並ぶ議案・日程は、種類が政務活動費の頁から来ても取らない（美濃加茂市）
    assert classify_document("提出議案", "u.pdf", "令和4年 第1回定例会", "議会", "seimu") == ""
    assert classify_document("（開明）広報費", "u.pdf", "第1回定例会", "政務活動費（令和5年）", "seimu") == "seimu"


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


# ---- 取り方（頁の辿り方・やり直し・OCR との同時の書き込み） ----

class FakeFetcher:
    def __init__(self, pages: dict[str, str]):
        self.pages = pages
        self.opened: list[str] = []

    def html(self, url: str):
        self.opened.append(url)
        return (url, self.pages[url]) if url in self.pages else None


def crawl(pages: dict[str, str], seed: Seed):
    result = RunResult(slug="x")
    found = collect_candidates(FakeFetcher(pages), [seed], max_pages=20, max_depth=2, result=result)
    return {candidate.url.rsplit("/", 1)[-1]: candidate.kind for candidate in found}


def test_html_article_behind_a_pdf_note_is_a_page():
    # 熊本市・長与町: 「（PDF）」と書いたリンクの先が、PDF を 1 本置いた HTML の記事
    label = "歳入（PDF：1.2MB）"
    url = "https://www.city.example.jp/kiji001/index.html"
    assert not is_document_link(url, label)
    assert descend_priority(label, url, "yosan") > 0
    assert is_document_link("https://www.city.example.jp/dl/123/", label)
    pages = {
        "https://www.city.example.jp/yosan.html":
            f"<title>令和6年度当初予算書</title><a href='/kiji001/index.html'>{label}</a>",
        url: "<title>歳入</title><a href='a.pdf'>歳入（PDF：1.2MB）</a>",
    }
    assert crawl(pages, Seed("yosan", "https://www.city.example.jp/yosan.html", "high")) == {"a.pdf": "yosan"}


def test_low_seed_takes_only_what_names_the_kind():
    # 「財政」までは来たが言い切れない頁。種類を名乗る文書と頁だけを拾う
    pages = {
        "https://www.city.example.jp/zaisei.html":
            "<title>財政のページ</title><a href='a.pdf'>令和6年度一般会計予算書</a>"
            "<a href='b.pdf'>財政状況資料集</a><a href='/kessan.html'>令和5年度決算の概要</a>",
        "https://www.city.example.jp/kessan.html": "<title>令和5年度決算の概要</title><a href='c.pdf'>一般会計</a>",
    }
    assert crawl(pages, Seed("yosan", "https://www.city.example.jp/zaisei.html", "low")) == {
        "a.pdf": "yosan", "c.pdf": "kessan"}


def test_low_seed_naming_another_thing_is_not_used(tmp_path):
    path = tmp_path / "d.csv"
    path.write_text(
        "jis_code,kind,confidence,url,title,candidates\n"
        "28100,kessan,low,https://a.example.jp/tokubetsu.html,神戸市会 決算特別委員会,\n"
        "14150,kessan,low,https://b.example.jp/kessan.html,決算,\n", encoding="utf-8")
    assert list(load_seeds(path, {"high", "medium", "low"})) == ["14150"]
    assert not load_seeds(path, {"high", "medium"})


def run_with(monkeypatch, tmp_path, answers):
    """answers: URL の末尾 -> 返すもの（bytes か例外）の列。"""
    names = list(answers)
    page = "<title>令和6年度予算書</title>" + "".join(f"<a href='{name}'>予算書 {name}</a>" for name in names)
    calls: list[str] = []

    def fake_fetch(_fetcher, url, entry, work_dir, **_options):
        name = url.rsplit("/", 1)[-1]
        calls.append(name)
        answer = answers[name].pop(0)
        answer = answer(work_dir) if callable(answer) else answer
        if isinstance(answer, HostBlocked):
            raise answer
        if isinstance(answer, Exception):
            return FetchedDocument("failed", error=answer)
        return FetchedDocument("fetched", raw=answer, headers={"Content-Type": "application/pdf"})

    monkeypatch.setattr(scrape_docs, "fetch_document", fake_fetch)
    monkeypatch.setattr(scrape_docs, "extract_text", lambda raw, _type: ("", 3))
    result = scrape_docs.scrape_one(
        "00000", "00000-x", "例", [Seed("yosan", "https://www.city.example.jp/yosan.html", "high")],
        FakeFetcher({"https://www.city.example.jp/yosan.html": page}), tmp_path)
    return result, calls, load_manifest(tmp_path / "00000-x")


def test_a_dropped_connection_is_tried_once_more_at_the_end(monkeypatch, tmp_path):
    result, calls, manifest = run_with(monkeypatch, tmp_path, {
        "a.pdf": [requests.ReadTimeout("slow"), b"%PDF-1.4 a"],
        "b.pdf": [requests.HTTPError("HTTP 404")],
        "c.pdf": [requests.ConnectionError("x"), requests.ConnectionError("x")],
    })
    assert calls == ["a.pdf", "b.pdf", "c.pdf", "a.pdf", "c.pdf"]
    assert (result.downloaded, result.failed, result.dead_links, result.status) == (1, 1, 1, "partial")
    assert len(manifest["documents"]) == 3


def test_dead_links_on_the_source_page_are_not_our_failure(monkeypatch, tmp_path):
    # 北海道池田町は、頁に残っている切れたリンク 53 本で毎回「一部失敗」になっていた
    result, _calls, manifest = run_with(monkeypatch, tmp_path, {
        "a.pdf": [b"%PDF-1.4 a"], "b.pdf": [requests.HTTPError("HTTP 404")], "c.pdf": [requests.HTTPError("HTTP 410")],
        "d.pdf": [NotADocument("文書ではない応答: 'text/html'")]})
    assert (result.failed, result.dead_links, result.status) == (0, 3, "ok")
    assert manifest["last_run"]["dead_links"] == 3
    assert sum("last_error" in entry for entry in manifest["documents"].values()) == 3


def test_a_site_that_answers_every_file_with_a_page_is_a_failure(monkeypatch, tmp_path):
    # 締め出しや工事中の頁が 200 で返ると、どのファイルも「文書ではない応答」になる。リンク切れと数えて隠さない。
    names = [f"{letter}.pdf" for letter in "abcde"]
    result, _calls, manifest = run_with(monkeypatch, tmp_path, {name: [NotADocument("html")] for name in names})
    assert (result.failed, result.dead_links, result.status) == (5, 0, "partial")
    assert manifest["last_run"]["failed"] == 5


def test_a_resting_host_does_not_stop_the_other_hosts(monkeypatch, tmp_path):
    # 北斗市は、つながらない古い ftp. のホストの文書が先に来て、本体の文書を 1 本も取らなかった
    result, calls, _manifest = run_with(monkeypatch, tmp_path, {
        "a.pdf": [HostBlocked("ftp.city.example.jp")], "b.pdf": [HostBlocked("ftp.city.example.jp")], "c.pdf": [b"%PDF-1.4 c"]})
    assert calls == ["a.pdf", "b.pdf", "c.pdf"]
    assert (result.downloaded, result.status) == (1, "host_blocked")
    assert result.errors == ["ホストを休止中: ftp.city.example.jp"]


def test_a_resting_page_does_not_stop_the_other_seeds():
    class Resting(FakeFetcher):
        def html(self, url):
            if "old." in url:
                raise HostBlocked("old.example.jp")
            return super().html(url)

    result = scrape_docs.RunResult(slug="x")
    page = "https://www.city.example.jp/yosan.html"
    found = scrape_docs.collect_candidates(
        Resting({page: "<title>令和6年度予算書</title><a href='a.pdf'>予算書</a>"}),
        [Seed("yosan", "https://old.example.jp/y.html", "high"), Seed("yosan", page, "high")],
        max_pages=5, max_depth=1, result=result)
    assert [candidate.url for candidate in found] == ["https://www.city.example.jp/a.pdf"]
    assert result.status == "host_blocked"


def test_kinds_not_walked_are_not_called_missing(monkeypatch, tmp_path):
    # 予算の入口だけで流した回。前の回に取った政務活動費は見に行っていない。
    write_json(tmp_path / "00000-x" / "manifest.json", {"documents": {
        "s": {"kind": "seimu", "source_url": "https://www.city.example.jp/s.pdf"},
        "y": {"kind": "yosan", "source_url": "https://www.city.example.jp/old.pdf"},
    }})
    result, _calls, manifest = run_with(monkeypatch, tmp_path, {"a.pdf": [b"%PDF-1.4 a"]})
    assert (result.status, result.missing) == ("ok", 1)
    assert "missing_since" in manifest["documents"]["y"]
    assert "missing_since" not in manifest["documents"]["s"]


def test_ocr_written_while_scraping_is_kept(monkeypatch, tmp_path):
    def ocr_meanwhile(work_dir):
        # a を取って途中の台帳が書かれたあと、別の容器の OCR が a を本文にした
        manifest = load_manifest(work_dir)
        for entry in manifest["documents"].values():
            entry.update({"text_status": "ok", "text_file": "text/a.txt.gz", "text_source": "ocr:ndlocr-lite",
                          "text_chars": 500, "ocr_at": "2026-12-24T00:00:00+09:00"})
        write_json(work_dir / "manifest.json", manifest)
        return b"%PDF-1.4 b"

    monkeypatch.setattr(scrape_docs, "CHECKPOINT_EVERY", 1)
    _result, _calls, manifest = run_with(monkeypatch, tmp_path, {"a.pdf": [b"%PDF-1.4 a"], "b.pdf": [ocr_meanwhile]})
    status = {entry["source_url"][-5:]: entry["text_status"] for entry in manifest["documents"].values()}
    assert status == {"a.pdf": "ok", "b.pdf": "needs_ocr"}


def test_ocr_of_an_older_version_is_not_carried_over():
    documents = {"d": {"text_status": "needs_ocr", "sha256": "new"}}
    saved = {"d": {"text_status": "ok", "text_source": "ocr:ndlocr-lite", "sha256": "old"}}
    assert carry_ocr_results(documents, saved) == 0
    assert documents["d"]["text_status"] == "needs_ocr"


def test_the_same_municipality_is_not_scraped_twice_at_once(tmp_path):
    with file_lock(tmp_path / "00000-x", "scrape") as held:
        assert held
        result = scrape_docs.scrape_one("00000", "00000-x", "例", [], FakeFetcher({}), tmp_path)
    assert result.status == "busy"
    assert not (tmp_path / "00000-x" / "manifest.json").exists()


def test_gazette_issue_is_not_a_budget_book():
    assert classify_document("広報もがみ 全ページ", "/a.pdf", "令和6年度予算", "広報もがみ 5月号", "") == ""
    assert classify_document("広報もがみ 令和6年度当初予算", "/a.pdf", "", "", "") == "yosan"


def test_review_board_page_without_the_word_report_in_its_title():
    # 青梅市: 題名は審査会の名前だけで、文書が「答申第3号」と名乗る
    title = "青梅市情報公開・個人情報保護審査会"
    assert classify_document("答申第3号（令和5年度）", "/a.pdf", "", title, "") == "toshin"
    assert classify_document("委員名簿", "/b.pdf", "", title, "") == ""
    assert classify_document("答申第3号", "/a.pdf", "", "総合計画審議会", "") == ""


OWNERS = SiteOwners({
    "11000": "https://www.pref.saitama.lg.jp/", "11219": "https://www.city.ageo.lg.jp/",
    "13101": "https://www.city.chiyoda.lg.jp/", "28000": "https://web.pref.hyogo.lg.jp/",
})


def test_site_owners_know_other_municipalities():
    seimu = "https://www.pref.saitama.lg.jp/f1603/seimukatsudouhi/index.html"
    assert OWNERS.belongs_to_other(seimu, "11219")
    assert not OWNERS.belongs_to_other(seimu, "11000")
    assert OWNERS.belongs_to_other("https://gikai.pref.saitama.lg.jp/a.html", "11219")
    assert not OWNERS.belongs_to_other("https://gikai.city.ageo.lg.jp/a.html", "11219")
    # 持ち主の分からない議会のサイトは止めない。
    assert not OWNERS.belongs_to_other("https://gikai-chiyoda-tokyo.jp/", "13101")


def test_seeds_on_another_municipality_are_dropped(tmp_path):
    path = tmp_path / "d.csv"
    path.write_text(
        "jis_code,kind,confidence,url,title,candidates\n"
        "11219,seimu,high,https://www.pref.saitama.lg.jp/seimu.html,政務活動費,"
        "high|政務活動費|https://www.city.ageo.lg.jp/seimu.html\n", encoding="utf-8")
    assert [seed.url for seed in load_seeds(path, {"high"}, OWNERS)["11219"]] == ["https://www.city.ageo.lg.jp/seimu.html"]


def test_discovery_does_not_enter_the_prefectural_assembly():
    pages = {
        "https://www.city.ageo.lg.jp/": "<a href='/gikai/'>上尾市議会</a>",
        "https://www.city.ageo.lg.jp/gikai/": "<title>市議会</title>"
            "<a href='https://www.pref.saitama.lg.jp/gikai/'>埼玉県議会</a><a href='https://ageo-gikai.example.jp/'>市議会</a>",
        "https://www.pref.saitama.lg.jp/gikai/": "<title>政務活動費</title><a href='a.pdf'>政務活動費収支報告書</a>",
        "https://ageo-gikai.example.jp/": "<title>市議会</title>",
    }
    opened = []

    class FakePages:
        fetched = 0

        def expired(self):
            return False

        def get(self, url):
            opened.append(url)
            return (url, pages[url]) if url in pages else None

    crawl_kind(FakePages(), "https://www.city.ageo.lg.jp/", SEIMU, max_pages=20, max_depth=6,
               is_foreign=lambda url: OWNERS.belongs_to_other(url, "11219"))
    assert "https://www.pref.saitama.lg.jp/gikai/" not in opened
    assert "https://ageo-gikai.example.jp/" in opened


def test_pdf_pages_are_kept_apart_and_page_breaks_are_not_counted(monkeypatch):
    monkeypatch.setattr(pdf_text, "pdfium_pages", lambda _raw: ["歳入", "", "歳出"])
    body, pages = scrape_docs.extract_text(b"%PDF", "pdf")
    assert (body, pages) == ("歳入\f\f歳出", 3)
    assert scrape_docs.text_length(body) == 4
    # 画像だけの 300 頁は「文字あり」にしない（OCR 待ちになる）。
    monkeypatch.setattr(pdf_text, "pdfium_pages", lambda _raw: [""] * 300)
    assert scrape_docs.extract_text(b"%PDF", "pdf") == ("", 300)


GARBLED = "ͱỏ̓ɾ̒ˋͷ૿ͱͳỳ͍ͯ·͢Ố ҰൠձܭỏΞϑλồίϩφΛ ਓ\x01\x13\x14 ਓ\x15\x16"


def test_garbled_pages_are_dropped_and_sent_to_ocr(monkeypatch):
    good = "令和6年度一般会計予算書 歳入歳出予算の総額は 1,234千円と定める。"
    assert pdf_text.is_garbled(GARBLED)
    assert pdf_text.is_garbled("/edGj0/edGj0 /edGj0/edGj0\n/edGj0")
    assert not pdf_text.is_garbled(good)
    assert not pdf_text.is_garbled("- 12 -")
    assert pdf_text.is_garbled("!\"\"#$ %&'( %)*+,-- %)-+' !\"#$%&'()*+")
    assert not pdf_text.is_garbled("1,234 △ 5.6 12,345 (6.7) 890 1,234 56.7")
    assert not pdf_text.is_garbled("https://www.city.example.jp/a1/b2 を見る。会計課 電話 012-345-6789")
    monkeypatch.setattr(pdf_text, "pdfium_pages", lambda _raw: [good, GARBLED, good])
    result = pdf_text.read_pdf(b"%PDF")
    assert (result.garbled, result.mostly_garbled, result.pages[1]) == (1, False, "")
    monkeypatch.setattr(pdf_text, "pdfium_pages", lambda _raw: [GARBLED, good])
    assert scrape_docs.extract_text(b"%PDF", "pdf") == ("", 2)


def test_radicals_and_control_characters_are_cleaned():
    assert pdf_text.clean_page("⽇\x01本の⽀出\x0c") == "日本の支出"


def test_reread_adds_page_breaks_and_sends_garbled_documents_to_ocr(monkeypatch, tmp_path):
    work = tmp_path / "14130-kawasaki-shi"
    good = "令和6年度一般会計予算書 歳入歳出予算の総額は 1,234千円と定める。" * 8
    texts = {b"%PDF good": [good, "", "二枚目"], b"%PDF bad": [GARBLED, GARBLED], b"%PDF none": []}
    documents = {}
    for name, raw in (("good", b"%PDF good"), ("bad", b"%PDF bad"), ("none", b"%PDF none"), ("ocr", b"%PDF ocr")):
        write_bytes(work / "source" / f"{name}.pdf", raw)
        write_bytes(work / "text" / f"{name}.txt.gz", gzip.compress("前の本文".encode()))
        documents[name] = {"title": name, "file": f"source/{name}.pdf", "file_type": "pdf", "text_status": "ok",
                           "sha256": hashlib.sha256(raw).hexdigest(), "pages": 3, "text_file": f"text/{name}.txt.gz"}
    documents["ocr"]["text_source"] = "ocr:ndlocr-lite"
    write_json(work / "manifest.json", {"documents": documents})
    monkeypatch.setattr(pdf_text, "pdfium_pages", lambda raw: texts[raw])

    assert dict(reread_pdf_text.reread_one(work)) == {"reread": 1, "to_ocr": 1, "kept_old": 1, "pages": 5}
    after = load_manifest(work)["documents"]
    body = gzip.decompress((work / "text" / "good.txt.gz").read_bytes()).decode()
    assert body.endswith("\f\f二枚目\n") and "題名: good" in body
    assert (after["good"]["text_status"], after["good"]["text_reader"]) == ("ok", pdf_text.READER)
    assert (after["bad"]["text_status"], after["bad"]["text_file"], after["bad"]["garbled_pages"]) == ("needs_ocr", "", 2)
    assert gzip.decompress((work / "text" / "ocr.txt.gz").read_bytes()).decode() == "前の本文"
    # 読めなかった文書だけ、次の回にまた試す。
    assert dict(reread_pdf_text.reread_one(work)) == {"kept_old": 1}
    # 取得の最中の自治体は飛ばす。
    with file_lock(work, "scrape"):
        assert dict(reread_pdf_text.reread_one(work)) == {"busy": 1}
