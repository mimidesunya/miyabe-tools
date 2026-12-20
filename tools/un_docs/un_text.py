"""国連文書の本文の抜き出し（PDF・Word・古い Word）。"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from document_crawl import extract_docx_text, extract_pdf_text  # noqa: E402


def extract_doc_text(raw: bytes) -> str:
    """古い Word（.doc）は antiword で読む（無ければ空）。"""
    with tempfile.NamedTemporaryFile(suffix=".doc", delete=False) as handle:
        handle.write(raw)
        name = handle.name
    try:
        result = subprocess.run(["antiword", "-m", "UTF-8.txt", name], capture_output=True, timeout=120)
        return result.stdout.decode("utf-8", "replace") if result.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""
    finally:
        Path(name).unlink(missing_ok=True)


SOFFICE = Path("C:/Program Files/LibreOffice/program/soffice.exe")


def extract_rtf_text(raw: bytes) -> str:
    """RTF は LibreOffice で文字にする（無ければ空）。"""
    soffice = str(SOFFICE) if SOFFICE.is_file() else "soffice"
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "doc.rtf"
        source.write_bytes(raw)
        try:
            profile = "-env:UserInstallation=" + (Path(folder) / "profile").as_uri()  # 開いている LibreOffice と分ける
            subprocess.run([soffice, profile, "--headless", "--convert-to", "txt:Text (encoded):UTF8", "--outdir", folder, str(source)],
                           capture_output=True, timeout=180)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        out = Path(folder) / "doc.txt"
        return out.read_text(encoding="utf-8-sig", errors="replace") if out.is_file() else ""


def sniff_extra_type(raw: bytes) -> str:
    """document_crawl.sniff_document_type が知らない形（RTF）を見分ける。"""
    return "rtf" if raw[:5] == b"{\\rtf" else ""


def extract_text(raw: bytes, file_type: str) -> str:
    if file_type == "pdf":
        return extract_pdf_text(raw)[0]
    if file_type == "docx":
        return extract_docx_text(raw)
    if file_type == "doc":
        return extract_doc_text(raw)
    if file_type == "rtf":
        return extract_rtf_text(raw)
    return ""
