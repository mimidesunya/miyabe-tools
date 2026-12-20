"""国連文書の収集の道具の試験（python -m pytest tools/un_docs/test_un_docs.py -q）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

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

import build_public  # noqa: E402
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
    (tmp_path / "docs" / "int-cerd-ngo-jpn-1.json").write_text(json.dumps({"pages": ["Buraku people", "  ", "Ainu"]}), encoding="utf-8")
    (tmp_path / "recommendations.json").write_text(json.dumps({"items": [
        {"id": "rec-0123456789ab", "symbol": "A/HRC/53/15", "body": "UPR", "text": "Adopt a law", "recommending": ["Sierra Leone"],
         "positions": ["Noted"], "topics": ["anti_discrimination_law"], "upr_cycle": "Cycle 4", "year": 2023},
        {"id": "bad id", "text": "x"},
    ]}), encoding="utf-8")
    pages = list(un_search.document_entries(tmp_path))
    assert [doc_id for doc_id, _ in pages] == ["un:int-cerd-ngo-jpn-1:1", "un:int-cerd-ngo-jpn-1:3"]
    assert pages[0][1]["title"] == "IMADR report" and pages[0][1]["topics"] == ["buraku"] and pages[0][1]["year"] == 2018
    recs = list(un_search.recommendation_entries(tmp_path))
    assert [doc_id for doc_id, _ in recs] == ["un:rec-0123456789ab"]
    assert recs[0][1]["kind"] == "recommendation" and recs[0][1]["recommending"] == ["Sierra Leone"]


def test_recommendation_bodies_fold_into_site_keys():
    assert build_public.recommendation_body("SR IDPs") == ("SP", "国内避難民の人権に関する特別報告者")
    assert build_public.recommendation_body("CRC-OP-SC")[0] == "CRC"
    assert build_public.recommendation_body("SR Something new") == ("SP", "SR Something new")
    assert build_public.recommendation_body("CERD") == ("CERD", "")
