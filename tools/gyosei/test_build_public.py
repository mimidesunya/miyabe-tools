"""tools/gyosei/build_public.py の、PDF でない文書（zip・Word・Excel）の扱いの試験。PyMuPDF が無い所（CI）では飛ばす。"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

import pytest

pytest.importorskip("fitz")
pytest.importorskip("numpy")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_public as bp  # noqa: E402


def make_pdf(path: Path, text: str = "test") -> None:
    import fitz

    doc = fitz.open()
    doc.new_page().insert_text((72, 72), text, fontsize=12)
    doc.save(path)


def pdf_bytes(text: str = "test") -> bytes:
    import fitz

    doc = fitz.open()
    doc.new_page().insert_text((72, 72), text, fontsize=12)
    return doc.tobytes()


def jpeg_bytes() -> bytes:
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(buffer, "JPEG")
    return buffer.getvalue()


class Cp932Info(zipfile.ZipInfo):
    def _encodeFilenameFlags(self):  # noqa: N802 （zipfile の中の名前に合わせる）
        return self.filename.encode("cp932"), self.flag_bits


def add_cp932_member(handle: zipfile.ZipFile, name: str, data: bytes) -> None:
    """Windows の zip のように、UTF-8 の印を立てずに cp932 の名前で入れる。"""
    handle.writestr(Cp932Info(name), data)


def test_safe_member_parts() -> None:
    assert bp.safe_member_parts("R3(施行)/R3_1.pdf") == ["R3(施行)", "R3_1.pdf"]
    assert bp.safe_member_parts("./a//b.pdf") == ["a", "b.pdf"]
    assert bp.safe_member_parts("a/b?.pdf") == ["a", "b_.pdf"]
    for bad in ("../x.pdf", "a/../../x.pdf", "/etc/x.pdf", "C:/x.pdf", "c:x.pdf", ""):
        assert bp.safe_member_parts(bad) is None


def test_collect_items_opens_zip_and_takes_office(tmp_path: Path) -> None:
    case = tmp_path / "case"
    case.mkdir()
    (case / "case.json").write_text("{}", encoding="utf-8")
    make_pdf(case / "2025-01-10_開示文書_本体.pdf")
    (case / "2025-01-10_開示文書_本体_ocr.txt").write_text("控え", encoding="utf-8")
    (case / "2025-01-10_開示文書_表.xlsx").write_bytes(b"x")
    (case / "2025-01-10_資料_古い文書.doc").write_bytes(b"x")
    (case / "2025-01-10_資料_当日資料.xdw").write_bytes(b"x")
    (case / "2025-01-10_決定通知.pdf").write_bytes(b"x")
    with zipfile.ZipFile(case / "2025-00-00_開示文書_R3施行文書一式.zip", "w") as handle:
        add_cp932_member(handle, "R3(施行)/R3_2.pdf", pdf_bytes("2"))
        add_cp932_member(handle, "R3(施行)/R3_10.pdf", pdf_bytes("10"))
        add_cp932_member(handle, "R3(施行)/メモ.txt", b"x")
        handle.writestr("R3(施行)/", b"")
    with zipfile.ZipFile(case / "2021-00-00_資料_写真.zip", "w") as handle:
        for number in ("１", "２"):
            add_cp932_member(handle, f"貸付金{number}.jpg", jpeg_bytes())
    expand_root = tmp_path / "expanded"

    items, unsupported = bp.collect_items(case, expand_root)

    by_name = {item["name"]: item for item in items}
    assert "2025-01-10_開示文書_本体" in by_name
    assert "2025-01-10_開示文書_表" in by_name and not by_name["2025-01-10_開示文書_表"]["image"]
    assert "2025-01-10_資料_古い文書" in by_name
    member = by_name["2025-00-00_開示文書_R3施行文書一式.zip/R3(施行)/R3_2"]
    assert member["kind"] == "開示文書" and member["date"] == "2025-00-00" and member["detail"] == "R3-2"
    assert member["group"] == "2025-00-00_開示文書（R3施行文書一式）"
    assert member["sources"][0].is_relative_to(expand_root) and member["sources"][0].read_bytes()[:5] == b"%PDF-"
    # 中の文書は番号の順（2 の後に 10）。
    zipped = [item["detail"] for item in items if item["group"] == "2025-00-00_開示文書（R3施行文書一式）"]
    assert zipped == ["R3-2", "R3-10"]
    # 写真は番号だけ違う物を 1 つにまとめる（全角の数字でも）。
    photos = [item for item in items if item["group"] == "2021-00-00_資料（写真）"]
    assert len(photos) == 1 and len(photos[0]["sources"]) == 2 and photos[0]["detail"] == "貸付金"
    assert sorted(unsupported) == [
        "2025-00-00_開示文書_R3施行文書一式.zip/R3(施行)/メモ.txt",
        "2025-01-10_資料_当日資料.xdw",
    ]
    # 2 度目は開き直さない。
    marker = next(expand_root.glob(f"*/{bp.EXPANDED_MARK}"))
    stamp = marker.stat().st_mtime_ns
    bp.collect_items(case, expand_root)
    assert marker.stat().st_mtime_ns == stamp


def test_pdf_wins_over_office_with_same_name(tmp_path: Path) -> None:
    case = tmp_path / "case"
    case.mkdir()
    (case / "case.json").write_text("{}", encoding="utf-8")
    make_pdf(case / "2026-02-20_開示文書_届出書.pdf")
    (case / "2026-02-20_開示文書_届出書.docx").write_bytes(b"x")
    (case / "2026-02-20_開示文書_別の表.xlsx").write_bytes(b"x")
    items, unsupported = bp.collect_items(case, tmp_path / "expanded")
    assert [(item["name"], item["path"].suffix) for item in items] == [
        ("2026-02-20_開示文書_別の表", ".xlsx"),
        ("2026-02-20_開示文書_届出書", ".pdf"),
    ]
    assert unsupported == []


def test_zip_slip_is_refused(tmp_path: Path) -> None:
    case = tmp_path / "case"
    case.mkdir()
    (case / "case.json").write_text("{}", encoding="utf-8")
    with zipfile.ZipFile(case / "2025-00-00_開示文書_悪い.zip", "w") as handle:
        handle.writestr("../../outside.pdf", pdf_bytes())
    items, unsupported = bp.collect_items(case, tmp_path / "expanded")
    assert items == []
    assert len(unsupported) == 1 and unsupported[0].startswith("2025-00-00_開示文書_悪い.zip（開けない")
    assert not (tmp_path / "outside.pdf").exists()
    assert not list((tmp_path / "expanded").glob(f"*/{bp.EXPANDED_MARK}"))


def test_tracked_changes(tmp_path: Path) -> None:
    clean = tmp_path / "clean.docx"
    changed = tmp_path / "changed.docx"
    with zipfile.ZipFile(clean, "w") as handle:
        handle.writestr("word/document.xml", "<w:document><w:p><w:r><w:t>本文</w:t></w:r></w:p></w:document>")
    with zipfile.ZipFile(changed, "w") as handle:
        handle.writestr("word/document.xml", '<w:document><w:p><w:del w:id="1"><w:r><w:delText>消した</w:delText></w:r></w:del></w:p></w:document>')
    assert not bp.tracked_changes(clean)
    assert bp.tracked_changes(changed)
    with pytest.raises(RuntimeError, match="変更履歴"):
        bp.office_to_pdf(changed, tmp_path)


def test_raster_job_converts_office(tmp_path: Path) -> None:
    try:
        bp.soffice_path()
    except RuntimeError:
        pytest.skip("LibreOffice が無い")
    import fitz
    import openpyxl

    source = tmp_path / "2025-01-10_資料_表.xlsx"
    book = openpyxl.Workbook()
    book.active["A1"] = "見出し"
    book.active["B2"] = 12345
    book.save(source)
    destination = tmp_path / "out" / "01.pdf"
    pages = bp.raster_job([str(source)], str(destination), "試し")
    assert pages == 1
    bp.check_published(destination)  # 文字の層が無い（画像だけ）
    doc = fitz.open(destination)
    assert doc.metadata["title"] == "試し" and len(doc[0].get_images()) == 1
    doc.close()


def test_collect_items_treats_procedure_dir_as_case_root(tmp_path: Path) -> None:
    """請求書・決定通知などを `手続き` に分けても、文書の名前・まとまり・並びは変わらない。"""
    names = ("2025-01-05_請求書.pdf", "2025-01-10_決定通知_部分公開.pdf")
    photos = ("2025-01-10_送付状_写真1.jpg", "2025-01-10_送付状_写真2.jpg")
    results = []
    for folder in ("", bp.PROCEDURE_DIR):
        case = tmp_path / f"case{len(results)}"
        (case / folder).mkdir(parents=True)
        make_pdf(case / "2025-01-10_開示文書_本体.pdf")
        for name in names:
            make_pdf(case / folder / name)
        for name in photos:
            (case / folder / name).write_bytes(jpeg_bytes())
        items, unsupported = bp.collect_items(case, kinds=tuple(bp.KIND_ORDER))
        assert unsupported == []
        assert all(source.is_file() for item in items for source in item["sources"])
        results.append([(item["name"], item["group"], item["detail"], len(item["sources"])) for item in items])
        assert [item["name"] for item in bp.collect_items(case)[0]] == ["2025-01-10_開示文書_本体"]
    assert results[0] == results[1]
    assert len(results[0]) == 4


def test_split_pages_accepts_marker_variants() -> None:
    """区切りの空白が 2 つでも、紙の頁の番号や「続き」の印が付いていても、頁の文字がずれない。"""
    markdown = (
        "### -- Begin Page 1 --\n\n一頁\n\n### -- End (Printed Page 1) --\n\n"
        "### -- Begin Page 2  --\n\n二頁\n\n### -- End  --\n\n"
        "### -- Begin Page 3 (Continuation) --\n\n三頁\n\n### -- End (Printed Page 3) (Continuation) --\n\n"
        "### -- Begin Page 4 -- (Continuation)\n\n四頁### -- End  (Continuation) --\n\n"
        "### -- Begin Page 5 --\n\n五頁\n\n--- End  ---\n\n"
        "### -- Begin Page 6 --\n\n六頁 -- End of file\n\n### -- End (Printed Page 6) -- (Continuation)\n"
    )
    assert bp.split_pages(markdown, 6) == ["一頁", "二頁", "三頁", "四頁", "五頁", "六頁 -- End of file"]
