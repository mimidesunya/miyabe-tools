"""国連文書の収集の道具の試験（python -m pytest tools/un_docs/test_un_docs.py -q）。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.append(str(HERE.parent))

import build_catalog  # noqa: E402
import collect_treaty_bodies as tb  # noqa: E402

COUNTRY_ROW = """
<tr class="rgRow&#32;InnerItemStyle" id="x"> <td>Concluding observations</td><td>CERD/C/JPN/CO/10-11</td><td>&nbsp;</td><td>&nbsp;</td>
<td style="display:none;">26 Sep 2018</td><td><a title="More"
href="/_layouts/15/treatybodyexternal/Download.aspx?symbolno=CERD%2FC%2FJPN%2FCO%2F10-11&amp;Lang=en">View document</a></td>
<td style="display:none;">CERD_C_JPN_CO_10-11_32238_E.pdf</td></tr>
<tr class="rgAltRow" id="y"><td>Info from Civil Society Organizations</td><td>INT/CERD/NGO/JPN/1</td><td></td><td></td><td></td>
<td><a href="/_layouts/15/treatybodyexternal/Download.aspx?symbolno=INT%2FCERD%2FNGO%2FJPN%2F1&amp;Lang=en">View</a></td></tr>
"""

SEARCH_ROW = """
<tr class="rgRow" id="z"><td>General recommendation No. 35 - Combatting racist hate speech</td><td>General Comment/recommendation</td>
<td>CERD</td><td>CERD/C/GC/35</td><td>26 Sep 2013</td><td><a href="/_layouts/15/treatybodyexternal/Download.aspx?symbolno=CERD%2FC%2FGC%2F35&amp;Lang=en">View document</a></td></tr>
"""

DOWNLOAD_PAGE = """
<a id="a" title="English&#32;doc" href="https://docstore.ohchr.org/SelfServices/FilesHandler.ashx?enc=DOC">x</a>
<a id="b" title="English&#32;pdf" href="https://docstore.ohchr.org/SelfServices/FilesHandler.ashx?enc=PDF">x</a>
<a id="c" title="French&#32;pdf" href="https://docstore.ohchr.org/SelfServices/FilesHandler.ashx?enc=FR">x</a>
"""

DRAFT_PAGE = """
<a id="d" title="English&#32;docx" href="/_layouts/15/TreatyBodyExternal/DownloadDraft.aspx?key=ABC">x</a>
"""


def test_parse_listing_reads_symbol_type_and_date():
    docs = tb.parse_listing(COUNTRY_ROW)
    assert [d["symbol"] for d in docs] == ["CERD/C/JPN/CO/10-11", "INT/CERD/NGO/JPN/1"]
    assert docs[0]["type"] == "Concluding observations"
    assert docs[0]["date"] == "26 Sep 2018"
    assert docs[0]["body"] == "CERD"
    assert docs[1]["body"] == "CERD" and docs[1]["date"] == ""


def test_parse_search_rows_reads_title_and_date():
    docs = tb.parse_search_rows(SEARCH_ROW)
    assert docs == [{"symbol": "CERD/C/GC/35", "body": "CERD",
                     "title": "General recommendation No. 35 - Combatting racist hate speech",
                     "type": "General Comment/recommendation", "date": "26 Sep 2013"}]


def test_choose_file_prefers_english_pdf():
    url, variant = tb.choose_file(DOWNLOAD_PAGE, "https://tbinternet.ohchr.org/x")
    assert url.endswith("enc=PDF") and variant == "English pdf"


def test_choose_file_accepts_draft_links():
    url, variant = tb.choose_file(DRAFT_PAGE, "https://tbinternet.ohchr.org/_layouts/15/treatybodyexternal/Download.aspx?x=1")
    assert url == "https://tbinternet.ohchr.org/_layouts/15/TreatyBodyExternal/DownloadDraft.aspx?key=ABC"
    assert variant == "English docx"


def test_body_of_handles_cescr_and_int_symbols():
    assert tb.body_of("E/C.12/JPN/CO/3") == "CESCR"
    assert tb.body_of("INT/CCPR/CSS/JPN/1") == "CCPR"
    assert tb.body_of("CRC/C/JPN/CO/4-5") == "CRC"


def test_topic_counts_picks_discrimination_topics():
    text = ("The Committee is concerned about discrimination against Buraku people and the Ainu, "
            "hate speech against Koreans in Japan and Korean schools, and the situation in Okinawa. "
            "The Republic of Korea recommended ratification.")
    counts = build_catalog.topic_counts(text)
    assert counts["buraku"] == 1 and counts["ainu"] == 1 and counts["hate_speech"] == 1
    assert counts["korean"] == 2  # Koreans in Japan・Korean schools（Republic of Korea は数えない）
    assert counts["ryukyu_okinawa"] == 1
    assert counts["leprosy"] == 0


def test_iter_json_array_stops_at_truncated_end(tmp_path):
    path = tmp_path / "x.json"
    path.write_text('[{"a": 1}, {"a": 2}, {"a": "trunc', encoding="utf-8")
    assert [item["a"] for item in build_catalog.iter_json_array(path)] == [1, 2]


# ---- 公開用の束（build_public.py）と索引（un_search.py） ----

# tools/gyosei にも同じ名前の build_public.py がある。先に読まれた方が import で返るので、場所を決めて読む。
_spec = importlib.util.spec_from_file_location("un_docs_build_public", HERE / "build_public.py")
build_public = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = build_public
_spec.loader.exec_module(build_public)
import un_search  # noqa: E402


def test_slug_and_dates():
    assert build_public.slug("CERD%2FC%2FJPN%2FCO%2F10-11") == "cerd-c-jpn-co-10-11"
    assert build_public.slug("///") == "doc"
    assert build_public.parse_date("26 Sep 2018") == "2018-09-26"
    assert build_public.parse_date("2024-10-30T00:00:00") == "2024-10-30"
    assert build_public.parse_date("someday") == ""


def test_upr_type_reads_the_symbol():
    assert build_public.upr_type({"symbol": "A/HRC/WG.6/42/JPN/1"}) == "日本政府の報告"
    assert build_public.upr_type({"symbol": "A/HRC/WG.6/42/JPN/3"}) == "関係者の情報の要約"
    assert build_public.upr_type({"symbol": "A/HRC/53/15/Add.1"}) == "勧告への日本政府の回答"
    assert build_public.upr_type({"symbol": "", "key": "Advance%20Questions%20Japan.pdf"}) == "各国からの事前質問"


def test_chunk_text_keeps_paragraphs_together():
    text = "\n\n".join(f"Paragraph {number} " + "word " * 40 for number in range(30))
    chunks = build_public.chunk_text(text, size=1000)
    assert len(chunks) > 3
    assert all(len(chunk) <= 2000 for chunk in chunks)
    assert all(chunk.startswith("Paragraph ") for chunk in chunks)
    assert "".join(chunks).count("Paragraph ") == 30


def test_clean_page_drops_barcode_glyphs():
    assert build_public.clean_page("GE.18-15994(E)\n\ue000\ue001\ue002\nCommittee") == "GE.18-15994(E)\n\nCommittee"


def test_lead_line_skips_un_boilerplate():
    pages = ["United Nations\nCERD/C/JPN/10-11\n26 September 2018\nNGO Network for the Elimination of\n"
             "Racial Discrimination Japan (ERD Net)\nCivil Society Report"]
    lead = build_public.lead_line(pages)
    assert lead.startswith("NGO Network for the Elimination of / Racial Discrimination Japan")


def test_index_entries_from_a_small_bundle(tmp_path):
    (tmp_path / "docs").mkdir()
    index = {"documents": [
        {"id": "int-cerd-ngo-jpn-1", "symbol": "INT/CERD/NGO/JPN/1", "source": "tb", "body": "CERD", "type": "NGO",
         "type_ja": "NGO などの情報", "title": "", "lead": "IMADR report", "title_ja": "人種差別撤廃委員会のNGO などの情報",
         "topics": {"buraku": 3}, "date": "2018-07-25", "year": 2018, "paged": True},
    ]}
    (tmp_path / "index.json").write_text(json.dumps(index), encoding="utf-8")
    (tmp_path / "docs" / "int-cerd-ngo-jpn-1.json").write_text(json.dumps({"pages": ["Buraku people", "  ", "Ainu"],
                                                                         "ja_pages": ["部落の人々"]}), encoding="utf-8")
    (tmp_path / "recommendations.json").write_text(json.dumps({"items": [
        {"id": "rec-0123456789ab", "symbol": "A/HRC/53/15", "body": "UPR", "text": "Adopt a law", "recommending": ["Sierra Leone"],
         "positions": ["Noted"], "topics": ["anti_discrimination_law"], "upr_cycle": "Cycle 4", "year": 2023},
        {"id": "bad id", "text": "x"},
    ]}), encoding="utf-8")
    pages = list(un_search.document_entries(tmp_path))
    assert [doc_id for doc_id, _ in pages] == ["un:int-cerd-ngo-jpn-1:1", "un:int-cerd-ngo-jpn-1:3", "un:int-cerd-ngo-jpn-1:ja:1"]
    assert [doc["lang"] for _, doc in pages] == ["en", "en", "ja"] and pages[2][1]["doc_key"] == "un:int-cerd-ngo-jpn-1"
    assert pages[0][1]["title"] == "IMADR report" and pages[0][1]["topics"] == ["buraku"] and pages[0][1]["year"] == 2018
    recs = list(un_search.recommendation_entries(tmp_path))
    assert [doc_id for doc_id, _ in recs] == ["un:rec-0123456789ab"]
    assert recs[0][1]["kind"] == "recommendation" and recs[0][1]["recommending"] == ["Sierra Leone"]


def test_recommendation_bodies_fold_into_site_keys():
    assert build_public.recommendation_body("SR IDPs") == ("SP", "国内避難民の人権に関する特別報告者")
    assert build_public.recommendation_body("CRC-OP-SC")[0] == "CRC"
    assert build_public.recommendation_body("SR Something new") == ("SP", "SR Something new")
    assert build_public.recommendation_body("CERD") == ("CERD", "")


# ---- OCR（ocr_pdfs.py）と、束づくりへの差し込み ----

import ocr_pdfs  # noqa: E402

TSV_HEAD = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"


def test_mean_confidence_uses_words_only():
    tsv = TSV_HEAD + "4\t1\t1\t1\t1\t0\t0\t0\t9\t9\t-1\t\n5\t1\t1\t1\t1\t1\t0\t0\t9\t9\t90\tAinu\n" \
        "5\t1\t1\t1\t1\t2\t0\t0\t9\t9\t70\tpeople\n5\t1\t1\t1\t1\t3\t0\t0\t9\t9\t95\t \n"
    assert ocr_pdfs.mean_confidence(tsv) == 80.0
    assert ocr_pdfs.mean_confidence(TSV_HEAD) == 0.0


def test_tidy_closes_gaps_between_japanese_characters():
    assert ocr_pdfs.tidy("部 落 差 別 の 解 消\fCERD 29", "jpn") == "部落差別の解消CERD 29"
    assert ocr_pdfs.tidy("Hate  speech\n\n\n\nAct", "eng") == "Hate  speech\n\nAct"


def test_read_image_falls_back_to_japanese_only_when_better():
    calls = []

    def runner(image, lang):
        calls.append(lang)
        return {"eng": ("garbled", 40.0), "jpn": ("在 日 コ リ ア ン", 85.0)}[lang]

    assert ocr_pdfs.read_image(Path("x.png"), runner) == {"text": "在日コリアン", "lang": "jpn", "confidence": 85.0}
    calls.clear()
    clear = ocr_pdfs.read_image(Path("x.png"), lambda image, lang: ("Committee", 93.0))
    assert clear["lang"] == "eng"


def test_bundle_uses_ocr_text_for_image_pages(tmp_path):
    fitz = pytest.importorskip("fitz")  # PyMuPDF は CI のテストの依存に無い（gyosei の試験と同じ扱い）

    folder = tmp_path / "JPN"
    (folder / "source").mkdir(parents=True)
    pdf = fitz.open()
    pdf.new_page().insert_text((72, 72), "Concluding observations on the report of Japan " * 2)
    pdf.new_page()  # 文字の無い頁（画像の頁の代わり）
    source = folder / "source" / "x.pdf"
    pdf.save(source)
    pdf.close()
    (folder / "ocr").mkdir()
    digest = __import__("hashlib").sha256(source.read_bytes()).hexdigest()
    (folder / "ocr" / "x.pdf.json").write_text(json.dumps({"sha256": digest, "pages": {
        "1": {"text": "should not replace real text"}, "2": {"text": "Letter to the Permanent Mission of Japan"}}}), encoding="utf-8")
    pages, paged, ocr = build_public.read_pages(folder, {"file": "source/x.pdf", "file_type": "pdf"})
    assert paged and ocr == [2]
    assert pages[0].startswith("Concluding observations") and pages[1] == "Letter to the Permanent Mission of Japan"
    (folder / "ocr" / "x.pdf.json").write_text(json.dumps({"sha256": digest, "pages": {
        "2": {"text": "fod coro. a DEinong", "confidence": 26.4}}}), encoding="utf-8")
    assert build_public.read_pages(folder, {"file": "source/x.pdf", "file_type": "pdf"})[2] == []  # 図などの読み違いは入れない
    (folder / "ocr" / "x.pdf.json").write_text(json.dumps({"sha256": "other", "pages": {"2": {"text": "stale"}}}), encoding="utf-8")
    assert build_public.read_pages(folder, {"file": "source/x.pdf", "file_type": "pdf"})[2] == []


import collect_ja_translations as ja  # noqa: E402


def test_translation_rows_are_classified_by_their_title():
    assert ja.row_title("第4回・第5回政府報告（2017年6月） 英語（PDF／849KB） 仮訳（PDF／389KB） 別添1：関係法令の概要") == "第4回・第5回政府報告（2017年6月）"
    assert ja.classify("第4回・第5回政府報告（2017年6月） 英語（PDF） 仮訳（PDF） 別添資料") == "report"  # 後ろの別添に引きずられない
    assert ja.classify("第９回報告書別添資料 英語 [PDF] ／ 仮訳 [PDF]") == "annex"
    assert ja.classify("女子差別撤廃委員会最終見解に対する日本政府コメント（平成30年3月） 英語 [PDF]") == "followup"
    assert ja.classify("女子差別撤廃委員会最終見解に対する日本政府コメントについての同委員会見解（平成30年12月） 英語") == "letter"
    assert ja.classify("第９回報告に対する女子差別撤廃委員会最終見解（令和６年10月） 英語") == "co"
    assert ja.classify("第６回報告審査に関する女子差別撤廃委員会からの質問事項に対する回答 英語") == "replies"
    assert ja.round_of("第７回及び第８回報告書") == "7-8" and ja.round_of("第4回・第5回政府報告") == "4-5" and ja.round_of("第９回") == "9"


def _doc(key, type_, body="CEDAW", folder="JPN", year=0, words=()):
    return {"key": key, "symbol": ja.normalize_symbol(key), "type": type_, "body": body, "folder": folder, "year": year,
            "title": "", "words": set(words)}


def test_translations_match_only_documents_of_the_same_kind():
    docs = [_doc("CEDAW/C/JPN/7-8", "State party's report", year=2014), _doc("CEDAW/C/JPN/CO/7-8", "Concluding observations"),
            _doc("CEDAW/C/5/Add.48", "State party's report", year=1987), _doc("CEDAW/C/JPN/2", "State party's report", year=1992),
            _doc("CEDAW/C/JPN/Q/6/Add.1", "Reply to List of Issues", words="replies question article women".split())]
    co = ja.candidates(docs, "CEDAW", "co")
    # 最終見解の訳の頭に報告の記号しか無くても、報告ではなくその最終見解に付ける
    assert ja.match_translation("日本の第7回及び第8回合同定期報告（CEDAW/C/JPN/7-8）を審議した", co, "co")[0] == "CEDAW/C/JPN/CO/7-8"
    reports = ja.candidates(docs, "CEDAW", "report")
    assert ja.match_round("第2回報告", reports, "CEDAW", "report")[0] == "CEDAW/C/JPN/2"
    assert ja.match_round("第1回報告", reports, "CEDAW", "report")[0] == "CEDAW/C/5/Add.48"  # 第 1 回は記号の形が違う
    assert ja.match_english("CEDAW/C/JPN/CO/7-8 something", reports)[0] == ""  # 種類の違う文書には付けない
    replies = ja.candidates(docs, "CEDAW", "replies")
    assert ja.match_english("The replies to the question on article 2 for women", replies)[0] == "CEDAW/C/JPN/Q/6/Add.1"


def test_general_recommendations_match_by_number():
    docs = [_doc("CEDAW/C/GC/31/CRC/C/GC/18", "", folder="GENERAL-CEDAW"), _doc("CEDAW/C/GC/33", "", folder="GENERAL-CEDAW")]
    docs[0]["title"] = "Joint general recommendation/general comment No. 31 of the Committee"
    docs[1]["title"] = "General recommendation on women's access to justice"
    assert ja.match_general(31, "CEDAW", docs) == "CEDAW/C/GC/31/CRC/C/GC/18"
    assert ja.match_general(33, "CEDAW", docs) == "CEDAW/C/GC/33"  # 題名に番号が無ければ記号で


def test_bundle_attaches_translations(tmp_path):
    import gzip

    folder = tmp_path / "ja" / "gender"
    (folder / "text").mkdir(parents=True)
    with gzip.open(folder / "text" / "a.txt.gz", "wt", encoding="utf-8") as handle:
        handle.write("最終見解（仮訳）\n\n\n\n委員会は\f2 頁目\f")
    (folder / "manifest.json").write_text(json.dumps({"source": "gender", "entries": [
        {"matched_key": "CEDAW/C/JPN/CO/9", "text": "text/a.txt.gz", "chars": 20, "file_type": "pdf", "kind": "co",
         "label": "第９回報告に対する女子差別撤廃委員会最終見解（令和６年10月） 英語 [PDF形式:317KB] ／ 仮訳 [PDF形式:502KB]",
         "source_name": "内閣府男女共同参画局", "site": "内閣府男女共同参画局ホームページ", "url": "https://example.go.jp/a_j.pdf",
         "page_url": "https://example.go.jp/", "ocr_pages": [2]},
        {"matched_key": "CEDAW/C/JPN/CO/9", "text": "text/a.txt.gz", "chars": 20, "file_type": "pdf"},  # 同じ文書の 2 つ目は入れない
        {"matched_key": "", "text": "text/a.txt.gz", "chars": 20},
    ]}), encoding="utf-8")
    found = build_public.load_translations(tmp_path)
    assert list(found) == ["CEDAW/C/JPN/CO/9"]
    meta, pages = found["CEDAW/C/JPN/CO/9"]
    assert pages == ["最終見解（仮訳）\n\n委員会は", "2 頁目"] and meta["pages"] == 2 and meta["ocr_pages"] == [2]
    assert meta["title"] == "第９回報告に対する女子差別撤廃委員会最終見解（令和６年10月）"
    assert build_public.translation_title({"kind": "general", "link_text": "一般勧告第26号 女性移住労働者（2008年）[PDF:230KB]"}) == "一般勧告第26号 女性移住労働者（2008年）"
    assert build_public.translation_title({"kind": "statement", "label": "4. 審査は、" + "あ" * 100}) == "政府代表の発言"
