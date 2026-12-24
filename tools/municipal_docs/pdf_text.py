"""自治体の文書の PDF から、頁ごとの文字を取り出す。

pdfium で読み、開けなければ pypdf（`document_crawl.extract_pdf_pages`）で読む。pypdf は、文字の対応表の無い
日本語のフォント（Adobe-Japan1 の番号だけのもの）で番号をそのまま文字にしてしまい、「令和」が「ਓ」のように化ける。
2026-12-24 に本番の抜き取りで数えると、文字のある PDF の約 7% が化けていて、その半分強は pdfium なら読めた
（速さも 1 頁 17ms → 3ms）。

フォントの対応表そのものが誤っている PDF は、どの部品でも化ける。化けた頁は空にする（検索で屑に当たらないように）。
化けた頁が多ければ、呼び出し側が OCR に回す（`PdfText.mostly_garbled`）。
"""

from __future__ import annotations

import re
import sys
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from document_crawl import extract_pdf_pages, tidy_text  # noqa: E402

# 読み方の版。変えたら `reread_pdf_text.py` が読み直す。
READER = "pdfium-2"
# 日本語の公文書に出てくる字（かな・漢字・全角・ASCII・句読点・罫線や丸数字などの記号）。
READABLE = re.compile(
    "[\u0021-\u007e\u00a5\u00b1\u00b7\u00d7\u00f7\u2010-\u203b\u2100-\u22ff\u2460-\u266f\u2f00-\u30ff"
    "\u3200-\u33ff\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")
JAPANESE = re.compile("[\u3040-\u30ff\u4e00-\u9fff\uff10-\uff9f]")
PUNCTUATION = re.compile(r"[!-/:-@\[-`{-~]")
# 公文書の表や英文にはめったに出ない ASCII の記号（桁区切り・小数点・かっこ・％・＋－・斜線・コロンは除く）。
ODD_SYMBOLS = re.compile(r"[!\"#$&'*;<=>?@\[\\\]^_`{|}~]")
# 文字の代わりに字形の名前が出たもの（/edGj0・/g12 など）。
GLYPH_NAMES = re.compile(r"(?:/[A-Za-z]{1,4}\d{1,5}(?=[/\s]|$)){1,}")
CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f]")
KANGXI = re.compile("[\u2f00-\u2fdf]")
MIN_READABLE = 0.8
# これより字の少ない頁は、化けているかを決めない（記号 1 つの頁など）。
MIN_JUDGED_CHARS = 20

# pdfium は複数のスレッドから同時に呼べない（取得は --workers の数だけスレッドが走る）。
_PDFIUM_LOCK = threading.Lock()


@dataclass
class PdfText:
    pages: list[str]
    garbled: int = 0

    @property
    def body(self) -> str:
        """頁を改頁文字でつないだ本文。文字のある頁が無ければ空。"""
        return "\f".join(self.pages) if any(page.strip() for page in self.pages) else ""

    @property
    def mostly_garbled(self) -> bool:
        """化けた頁が、文字のある頁の半分以上か。OCR で読み直したほうがよい。"""
        return self.garbled > 0 and self.garbled >= sum(1 for page in self.pages if page.strip())


def is_garbled(text: str) -> bool:
    squeezed = re.sub(r"\s+", "", GLYPH_NAMES.sub("\x01", text))
    names = len(GLYPH_NAMES.findall(text))
    if names and len(squeezed) - names < MIN_JUDGED_CHARS:
        return True
    if len(squeezed) < MIN_JUDGED_CHARS:
        return False
    if len(READABLE.findall(squeezed)) < MIN_READABLE * len(squeezed):
        return True
    # 「!""#$%&'( %)*+」のように、番号が ASCII の記号に化けた頁。数字の表は数字が半分を超えるので当たらない。
    japanese = len(JAPANESE.findall(squeezed))
    if japanese == 0 and len(PUNCTUATION.findall(squeezed)) > 0.6 * len(squeezed):
        return True
    # 「&JKL4MMMM ,O1N,""""(@(PQ&」のように、番号が英字と記号に化けた頁（魚沼市）。抜き取りの 8 万頁では、
    # 日本語が 5% に満たず変わった記号が 1 割を超える頁は全部これで、英文と数字の表は 1 つも無かった。
    return japanese < 0.05 * len(squeezed) and len(ODD_SYMBOLS.findall(squeezed)) > 0.1 * len(squeezed)


def clean_page(text: str) -> str:
    """制御文字を落とし、部首の字（⽇・⽀ など）を普通の漢字にする。検索の言葉と合うように。"""
    text = CONTROL.sub("", tidy_text(text).replace("\f", "\n"))
    text = KANGXI.sub(lambda match: unicodedata.normalize("NFKC", match.group()), text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def pdfium_pages(raw: bytes) -> list[str] | None:
    """pdfium で読んだ頁ごとの文字。開けなければ None。"""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return None
    with _PDFIUM_LOCK:
        try:
            document = pdfium.PdfDocument(raw)
        except Exception:
            return None
        try:
            pages: list[str] = []
            for number in range(len(document)):
                try:
                    page = document[number]
                    textpage = page.get_textpage()
                    pages.append(textpage.get_text_bounded())
                    textpage.close()
                    page.close()
                except Exception:
                    pages.append("")
            return pages
        finally:
            document.close()


def read_pdf(raw: bytes) -> PdfText:
    pages = pdfium_pages(raw)
    if not pages:
        pages = extract_pdf_pages(raw)
    cleaned: list[str] = []
    garbled = 0
    for text in pages:
        if is_garbled(text):
            garbled += 1
            cleaned.append("")
        else:
            cleaned.append(clean_page(text))
    return PdfText(cleaned, garbled)
