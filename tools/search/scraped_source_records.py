"""スクレイパ成果物を OpenSearch 登録用レコードへ変換する。

index builder が保存レイアウトごとの癖を直接知らなくて済むようにする層。
会議録・例規集の source ファイルを読み、タイトルや日付を正規化し、
build_opensearch_index.py が投入する tokenizer 用フィールドを準備する。
"""

from __future__ import annotations

import gzip
import html
import json
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qs, unquote_to_bytes, urlsplit, urlunsplit

try:
    import japanese_search_tokenizer  # type: ignore
except Exception:  # pragma: no cover
    japanese_search_tokenizer = None


# この階層だけを sys.path に入れて読むときも、`tools.search` として読むときも、同じ台本を使う。
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.append(str(Path(__file__).resolve().parent))
from identity_cid_text import decode_identity_cid  # noqa: E402
from minutes_meeting_day import (  # noqa: E402
    MeetingDay,
    find_meeting_day,
    is_another_day,
    label_year,
    meeting_year_label,
    session_heading_label,
    squeeze,
    title_day,
    url_path,
)
from minutes_meeting_name import fill_meeting_name, readable_title  # noqa: E402
from minutes_side_documents import is_minutes_system, polite_lines, side_document_reason  # noqa: E402


TEXT_ENCODINGS = ("utf-8", "utf-8-sig", "cp932", "shift_jis", "euc_jp")
FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")
ERA_BASE_YEAR = {"昭和": 1925, "平成": 1988, "令和": 2018}
ERA_MAX_YEAR = {"昭和": 64, "平成": 31, "令和": 99}
# 取得元は「令和４年（2022年）３月11日」と西暦を併記することがある。
# 「年」の直後に月を求めると、その括弧で切れて開催日が読めない。
_WESTERN_IN_PARENS = r"(?:\s*[（(]\s*(?:19|20)[\d０-９]{2}\s*年?\s*[）)])?"
MINUTES_DATE_PATTERN = re.compile(
    r"(昭和|平成|令和)\s*([元\d０-９]+)年(?:・(昭和|平成|令和)元年)?"
    + _WESTERN_IN_PARENS
    + r"\s*([\d０-９]{1,2})月\s*([\d０-９]{1,2})日"
)
YEAR_LABEL_PATTERN = re.compile(r"(昭和|平成|令和)\s*([元\d０-９]+)年(?:・(昭和|平成|令和)元年)?")
# 題名の日付はゼロ埋め 2 桁とは限らない。`第3日目 3月 5日` のように 1 桁で
# 空白が入る取得元がある（宇都宮市の空開催日 771 件）。全角数字も来る。
# 題名に月日があって開催日が空の文書は全国 44,581 件あった。
FILE_DATE_PATTERN = re.compile(
    r"([0-9０-９]{1,2})\s*月\s*([0-9０-９]{1,2})\s*日"
)
REIKI_DATE_PATTERN = re.compile(r'<div class="law-date">.*?\((\d{4}-\d{2}-\d{2})\)</div>', re.IGNORECASE | re.DOTALL)
REIKI_TITLE_PATTERN = re.compile(r'<div class="law-title">([^<]+)</div>', re.IGNORECASE)
REIKI_NUMBER_PATTERN = re.compile(r'<div class="law-number">([^<]+)</div>', re.IGNORECASE)
TAG_PATTERN = re.compile(r"<[^>]+>")
SPACE_PATTERN = re.compile(r"[ \t\u3000]+")
LINEBREAK_PATTERN = re.compile(r"\n{3,}")
SOURCE_URL_HEADER_PATTERN = re.compile(
    r"^\s*(?:Source URL|出典|原典URL?|原サイト|URL)\s*[:：]\s*(https?://\S+)",
    re.IGNORECASE,
)
TRAILING_SOURCE_URL_CHARS = " \t\r\n、。)]）>\"'"
D1_OPENSEARCH_INIT_PATH_RE = re.compile(r"/opensearch/sr[a-z0-9]+/init$", re.IGNORECASE)
TAIKEI_LIKE_SYSTEMS = {"taikei", "g-reiki"}


@dataclass(frozen=True)
class MinutesSourceMeta:
    title: str
    year_label: str
    meeting_name_hint: str | None
    source_url: str
    source_year: int | None
    source_fino: int | None


@dataclass(frozen=True)
class MinuteRecord:
    rel_path: str
    title: str
    meeting_name: str | None
    year_label: str
    held_on: str | None
    gregorian_year: int | None
    month: int | None
    day: int | None
    doc_type: str
    ext: str
    source_fino: int | None
    source_year: int | None
    source_url: str | None
    content: str
    title_terms: str
    meeting_name_terms: str
    content_terms: str
    indexed_at: str


def read_bytes(path: Path) -> bytes:
    raw = path.read_bytes()
    if path.suffix.lower() == ".gz":
        return gzip.decompress(raw)
    return raw


def read_text_auto(path: Path) -> str:
    raw = read_bytes(path)
    for encoding in TEXT_ENCODINGS:
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def load_json(path: Path, default: Any, *, strict: bool = False) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(read_text_auto(path))
    except Exception as exc:
        if strict:
            raise ValueError(f"failed to load JSON path={path}: {exc}") from exc
        return default


def logical_path(path: Path) -> Path:
    return path.with_suffix("") if path.suffix.lower() == ".gz" else path


def logical_suffix(path: Path) -> str:
    suffixes = [suffix.lower() for suffix in path.suffixes]
    if suffixes and suffixes[-1] == ".gz":
        suffixes = suffixes[:-1]
    return suffixes[-1] if suffixes else ""


def normalize_space(value: str) -> str:
    return SPACE_PATTERN.sub(" ", value).strip()


def clean_source_url(value: object) -> str:
    text = html.unescape(str(value or "")).strip().strip(TRAILING_SOURCE_URL_CHARS)
    if text == "":
        return ""
    parts = urlsplit(text)
    if parts.scheme.lower() not in {"http", "https"} or parts.netloc == "":
        return ""
    return text


def extract_source_url_from_text(text: str, *, line_limit: int = 50) -> str:
    head = "\n".join(text.splitlines()[:line_limit])
    for line in head.splitlines():
        match = SOURCE_URL_HEADER_PATTERN.search(line)
        if not match:
            continue
        source_url = clean_source_url(match.group(1))
        if source_url:
            return source_url
    return ""


def terms_text(value: str) -> str:
    if value == "":
        return ""
    if japanese_search_tokenizer is not None:
        try:
            return str(japanese_search_tokenizer.document_terms_text(value)).strip()
        except Exception:
            pass
    return " ".join(part for part in re.split(r"[\s\u3000]+", value) if part)


def html_to_text(value: str) -> str:
    text = re.sub(r"<script[\s\S]*?</script>", "", value, flags=re.IGNORECASE)
    text = re.sub(r"<style[\s\S]*?</style>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(div|p|li|tr|table|section|article|h[1-6])>", "\n", text, flags=re.IGNORECASE)
    text = TAG_PATTERN.sub("", text)
    text = html.unescape(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = LINEBREAK_PATTERN.sub("\n\n", text)
    return text.strip()


def markdown_to_text(value: str) -> str:
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", value)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"^[#>*`\-\+\s]+", "", text, flags=re.MULTILINE)
    text = re.sub(r"\*{1,2}([^*]+)\*{1,2}", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = LINEBREAK_PATTERN.sub("\n\n", text)
    return text.strip()


def minutes_source_key(path: Path, root: Path) -> str:
    relative = path.relative_to(root)
    if relative.suffix.lower() == ".gz":
        relative = relative.with_suffix("")
    return relative.with_suffix("").as_posix()


def choose_minutes_source_files(downloads_dir: Path) -> list[Path]:
    preferred: dict[str, Path] = {}
    for file_path in sorted(downloads_dir.rglob("*")):
        if not file_path.is_file():
            continue
        ext = logical_suffix(file_path)
        if ext not in {".txt", ".html", ".htm"}:
            continue
        rel_stem = minutes_source_key(file_path, downloads_dir)
        current = preferred.get(rel_stem)
        if current is None or (logical_suffix(current) != ".txt" and ext == ".txt"):
            preferred[rel_stem] = file_path
    # 2 つ目の置き場の分は後に回す。同じ会議が両方にあれば、1 つ目の方を残す。
    return sorted(
        preferred.values(), key=lambda path: (second_sources.on_shelf(path.relative_to(downloads_dir).as_posix()), path)
    )


# 同じ保存名が 2 件目以降にぶつかると、保存側が SHA1 先頭 8 桁を足す
# （`gijiroku_storage.disambiguated_stem()`）。それは保存先を分けるための印で、
# 会議の名前ではない。付いたまま一覧行と照合すると当たらず、原典 URL も
# 開催日も落ちる。本番で suffix 付き 45,731 件のうち 10,696 件がこの形だった。
DISAMBIGUATION_SUFFIX_PATTERN = re.compile(r"-[0-9a-f]{8}$")


def strip_disambiguation_suffix(title: str) -> str:
    stripped = DISAMBIGUATION_SUFFIX_PATTERN.sub("", str(title or "").strip())
    # 題名が印だけになるなら落とさない。名前が消える方が困る。
    return stripped or str(title or "").strip()


def normalize_title(file_path: Path) -> str:
    logical = logical_path(file_path)
    stem = logical.stem.strip() or logical.name
    return strip_disambiguation_suffix(stem)


def decode_query_component(value: str) -> str:
    if value == "":
        return ""
    try:
        raw = unquote_to_bytes(value)
    except Exception:
        return ""
    for encoding in ("cp932", "shift_jis", "utf-8"):
        try:
            return normalize_space(raw.decode(encoding))
        except Exception:
            continue
    return normalize_space(raw.decode("utf-8", errors="ignore"))


def raw_query_values(url: str) -> dict[str, list[str]]:
    values: dict[str, list[str]] = {}
    for part in urlsplit(url).query.split("&"):
        if not part:
            continue
        key, _, value = part.partition("=")
        values.setdefault(key, []).append(value)
    return values


def to_ascii_digits(value: str) -> str:
    return value.translate(FULLWIDTH_DIGITS)


def japanese_year_to_int(value: str) -> int | None:
    raw = to_ascii_digits(value.strip())
    if raw == "元":
        return 1
    return int(raw) if raw.isdigit() else None


def collapse_repeated_era_year(value: str) -> str:
    if len(value) <= 2:
        return value
    for width in range(len(value) // 2, 0, -1):
        if len(value) % width != 0:
            continue
        unit = value[:width]
        if unit * (len(value) // width) == value and unit.isdigit():
            return unit
    return value


def era_to_gregorian(era: str, year_text: str) -> int | None:
    max_year = ERA_MAX_YEAR.get(era)
    normalized_year_text = to_ascii_digits(year_text.strip())
    if max_year is not None and normalized_year_text.isdigit():
        normalized_year_text = collapse_repeated_era_year(normalized_year_text)
    era_year = japanese_year_to_int(normalized_year_text)
    if era_year is None:
        return None
    base_year = ERA_BASE_YEAR.get(era)
    if base_year is None or (max_year is not None and era_year > max_year):
        return None
    return base_year + era_year


def parse_optional_int(value: object) -> int | None:
    text = str(value or "").strip()
    if text == "":
        return None
    try:
        return int(text)
    except ValueError:
        return None


def first_nonempty_lines(text: str, limit: int = 8) -> list[str]:
    lines: list[str] = []
    for line in text.splitlines():
        clean = normalize_space(line)
        if clean:
            lines.append(clean)
        if len(lines) >= limit:
            break
    return lines


def joined_head_text(text: str, limit: int = 8) -> str:
    return "\n".join(first_nonempty_lines(text, limit=limit))


def extract_year_label(text: str, fallback: str | None = None) -> str | None:
    match = YEAR_LABEL_PATTERN.search(joined_head_text(text, limit=6))
    if not match:
        return fallback
    label = f"{match.group(1)}{to_ascii_digits(match.group(2))}年"
    if match.group(3):
        label += f"・{match.group(3)}元年"
    return label


def canonical_year_label(value: str | None) -> str:
    """照合用の年ラベル。空白と `_` を落として比べる。

    保存先のディレクトリ名は、一覧行の年ラベルから作られるが、改行や空白が
    `_` に置き換わる。`平成31年・令和元年` が `平成31年・_令和元年` になり、
    そのままでは一覧行に当たらない。"""
    return re.sub(r"[\s_]+", "", str(value or ""))


# OCR が段組を横に読むと、年ラベルも `平成28282828年` のように繰り返しになる。
# 平川市で 20 件あった。日付順には載るが、年ラベルでの検索と集計が壊れる。
#
# **`平成11年` を `平成1年` に畳んではいけない。**元号の年は 2 桁までありうるので、
# 桁数が 2 桁以内のものは繰り返しに見えても実在の年である。畳むのは、
# 元号の最大年（昭和64・平成31・令和は当面 99）を超える桁数のときだけにする。
ERA_MAX_YEAR_FOR_LABEL = {"昭和": 64, "平成": 31, "令和": 99}


def collapse_repeated_year_label(value: str) -> str:
    text = normalize_space(value)
    match = re.fullmatch(r"(昭和|平成|令和)([0-9０-９]+)年", text)
    if not match:
        return text
    era = match.group(1)
    digits = to_ascii_digits(match.group(2))
    if len(digits) <= 2:
        # 実在しうる年。畳まない。
        return text
    for unit in (1, 2):
        if len(digits) % unit != 0:
            continue
        head = digits[:unit]
        if head * (len(digits) // unit) != digits:
            continue
        year = int(head)
        if 1 <= year <= ERA_MAX_YEAR_FOR_LABEL.get(era, 99):
            return f"{era}{head}年"
    return text


def normalize_year_label_candidate(value: str) -> str | None:
    match = YEAR_LABEL_PATTERN.fullmatch(normalize_space(value))
    if not match:
        match = YEAR_LABEL_PATTERN.fullmatch(canonical_year_label(value))
    if not match:
        return None
    label = f"{match.group(1)}{to_ascii_digits(match.group(2))}年"
    if match.group(3):
        label += f"・{match.group(3)}元年"
    return label


def warn_invalid_minutes_date(candidate: str, *, year: int | None, month: int, day: int, source: str) -> None:
    print(
        "[WARN] invalid minutes date skipped "
        f"source={source} candidate={candidate!r} year={year!r} month={month} day={day}",
        file=sys.stderr,
        flush=True,
    )


def accept_minutes_date(
    candidate: str,
    year: int,
    month: int,
    day: int,
    source: str,
    today: date | None = None,
) -> tuple[str, int, int, int] | None:
    """会議録の開催日として妥当なときだけ採用する。"""
    try:
        value = date(year, month, day)
    except ValueError:
        warn_invalid_minutes_date(candidate, year=year, month=month, day=day, source=source)
        return None
    # 会議録は開催後に公開されるので、未来の日付は抽出の誤り。
    # そのまま入れると新しい順の先頭に居座り続ける。
    if value > (today or date.today()):
        print(
            f"[WARN] future minutes date skipped candidate={candidate!r} "
            f"date={value.isoformat()} source={source}",
            file=sys.stderr,
        )
        return None
    return value.isoformat(), year, month, day


# 曜日と年ラベルで開催日を検算する。取得側と同じ判定を借りる。
# PDF の OCR が「６／７」を「９」と読むと、年ラベルが令和6年なのに開催日が
# 2027 年になる（田川市）。本文の曜日はその年と合わないので、そこで落とせる。
# 年ラベルから西暦を読む。会議の年が分かっているなら、本文中の別の日付を
# 開催日として採らないための当たりに使う。
# 年ラベルとの差をこれ以上離すと、本文が引用している別の年を拾っている。
# 取得側（`minutes_kind`）と同じ値・同じ比較にする。**年度会期は 1 年ずれる**
# ので、1 に締めてはいけない（出雲市の令和6年度第6回定例会は 2025-02-20）。
YEAR_LABEL_GAP = 2


def normalize_compatibility_forms(value: str) -> str:
    """康煕部首などの互換字を普通の字へ寄せる。取得側と同じ扱いにする。"""
    try:
        from tools.gijiroku import minutes_kind
    except Exception:
        return str(value or "")
    return minutes_kind.normalize_compatibility_forms(value)


def year_from_label(year_label: str) -> int | None:
    match = YEAR_LABEL_PATTERN.search(normalize_space(year_label))
    if not match:
        return None
    return era_to_gregorian(match.group(1), match.group(2))


def _plausible_held_on(
    text: str,
    title: str,
    year_label: str,
    source_year: int | None,
    source_hint: str,
) -> str | None:
    try:
        from tools.gijiroku import minutes_kind
    except Exception:
        return None
    try:
        return minutes_kind.extract_plausible_held_on(
            text,
            title=title,
            year_label=year_label,
            source_year=source_year,
            filename=source_hint,
        )
    except Exception as exc:
        print(f"[WARN] held-on sanity check failed source={source_hint}: {exc}", file=sys.stderr)
        return None


def extract_held_on(
    text: str,
    title: str,
    source_year: int | None,
    *,
    source_hint: str = "",
    year_label: str = "",
) -> tuple[str | None, int | None, int | None, int | None]:
    source_label = source_hint or title
    explicit_match = re.search(r"(?im)^Held-On:\s*(\d{4})-(\d{2})-(\d{2})\s*$", text)
    if explicit_match:
        accepted = accept_minutes_date(
            explicit_match.group(0),
            int(explicit_match.group(1)),
            int(explicit_match.group(2)),
            int(explicit_match.group(3)),
            source_label,
        )
        if accepted is not None:
            return accepted
    # 明示の Held-On が無いときは、曜日と年ラベルで検算した候補を先に使う。
    # 本文先頭の最初の和暦をそのまま採ると、OCR の誤読が未来日になる。
    plausible = _plausible_held_on(text, title, year_label, source_year, source_label)
    if plausible:
        accepted = accept_minutes_date(
            plausible,
            int(plausible[0:4]),
            int(plausible[5:7]),
            int(plausible[8:10]),
            source_label,
        )
        if accepted is not None:
            return accepted
    label_year = year_from_label(year_label)
    # 康煕部首（`12⽉4⽇`）は日付の正規表現に当たらない。読む直前に寄せる。
    head_text = normalize_compatibility_forms(joined_head_text(text, limit=20))
    for match in MINUTES_DATE_PATTERN.finditer(head_text):
        gregorian_year = era_to_gregorian(match.group(1), match.group(2))
        if gregorian_year is None:
            continue
        # 年ラベルと大きく離れた年は、本文中の別の日付を拾っている。
        # 「平成16年」の委員会記録に 1932-10-01 が入っていた（本番で 10 件）。
        # 判定は取得側と揃える。片方が `>=`、片方が `>` だと、2 年差の引用が
        # 後段だけ通る（多度津・周防大島の 2 件が実際にそうだった）。
        if label_year is not None and abs(gregorian_year - label_year) >= YEAR_LABEL_GAP:
            continue
        accepted = accept_minutes_date(
            match.group(0),
            gregorian_year,
            int(to_ascii_digits(match.group(4))),
            int(to_ascii_digits(match.group(5))),
            source_label,
        )
        if accepted is not None:
            return accepted
    match = FILE_DATE_PATTERN.search(title)
    # 年は一覧行の `source_year` が正だが、無いなら年ラベルから読む。
    # 年が分からないだけで題名の月日を捨てていた。
    title_year = source_year if source_year is not None else label_year
    if match and title_year is not None:
        accepted = accept_minutes_date(
            match.group(0),
            title_year,
            int(to_ascii_digits(match.group(1))),
            int(to_ascii_digits(match.group(2))),
            source_label,
        )
        if accepted is not None:
            return accepted
    return None, source_year, None, None


def extract_meeting_name(text: str) -> str | None:
    lines = first_nonempty_lines(text, limit=5)
    if len(lines) >= 2:
        second = lines[1]
        if "－" not in second and len(second) >= 4:
            return second
    if lines:
        first = re.sub(r"－[^－]+$", "", lines[0]).strip()
        if len(first) >= 4:
            return first
    return None


def looks_like_minutes_listing_page(text: str) -> bool:
    head = joined_head_text(text, limit=12)
    markers = (
        "会議日程一覧",
        "会議検索結果一覧",
        "件の日程がヒットしました",
        "をクリックすると発言者を表示します",
    )
    matched = sum(1 for marker in markers if marker in head)
    return matched >= 2 or ("会議日程一覧" in head and re.search(r"\d+件の日程がヒットしました", head) is not None)


def trim_meta_meeting_name(label: str, title: str) -> str:
    trimmed = normalize_space(label)
    trimmed = re.sub(r"^(昭和|平成|令和)\s*[元\d０-９]+年\s*", "", trimmed)
    trimmed = re.sub(rf"[｜|－-]\s*{re.escape(normalize_space(title))}$", "", trimmed).strip()
    return normalize_space(trimmed)


def extract_meta_meeting_name(source_url: str, title: str) -> str | None:
    query = raw_query_values(source_url)
    title_hint = decode_query_component((query.get("TITL") or [""])[0])
    title_subt = decode_query_component((query.get("TITL_SUBT") or [""])[0])
    candidates = [value for value in [title_hint, trim_meta_meeting_name(title_subt, title) if title_subt else ""] if value]
    for candidate in candidates:
        if candidate != normalize_space(title):
            return candidate
    return None


def minutes_source_numbers_from_url(source_url: str) -> tuple[int | None, int | None]:
    query = parse_qs(urlsplit(source_url).query)
    source_year = parse_optional_int((query.get("YEAR") or query.get("year") or [None])[0])
    source_fino = parse_optional_int((query.get("FINO") or query.get("fino") or [None])[0])
    return source_year, source_fino


# 目次だけの文書は短い（実測で最大 24,000 文字弱）。一方、本文の冒頭に
# 目次を載せる会議録があり、そちらは数万〜数十万文字になる。本文中の
# 手がかりだけで目次と決めると、本文まるごと検索対象から外れてしまう。
TOC_TEXT_MAX_LENGTH = 30_000


# 会議録かどうかの判定は取得側と索引側で必ず同じものを使う。別々に持つと、
# 片方だけ直したときに食い違う。取得側が正本なので、そこから借りる。
def _non_minutes_reason(title: str, text: str) -> str | None:
    try:
        from tools.gijiroku import minutes_kind
    except Exception:
        # 取得側を読み込めない環境（索引だけを切り出して動かす場合）では、
        # 判定を諦めて従来どおり会議録として扱う。黙って全部落とす方が危ない。
        return None
    try:
        return minutes_kind.non_minutes_reason(title, text)
    except Exception as exc:
        print(f"[WARN] non-minutes check failed title={title!r}: {exc}", file=sys.stderr)
        return None


# 議長・委員長の発言の行。目次にも「○出席議員」「○議事日程」は並ぶので、記号だけでは見分けられない。
_CHAIR_LINE_RE = re.compile(r"(?m)^[ \t\u3000]*[◯○〇◎◆][^\n]{0,24}?(?:議長|委員長|会長|座長)")
SPOKEN_CHAIR_LINES = 3
SPOKEN_POLITE_LINES = 10


def is_spoken_record(text: str) -> bool:
    """本文が、会議のやり取りそのものか。

    入善町の会議録検索は 1 日を「目次」「名簿」「本文」に分けて載せ、取得器はそれを 1 件に
    まとめて最初の名前（「09月02日－定例会 目次」「12月09日－名簿」）を題名にする。題名だけで
    落としていたので、2000 年からの 475 日のうち 1 日しか検索に出ていなかった（2026-12-25）。
    府中市（東京都）の「02月28日－名簿」、坂出市の「（資料）」、大治町の「本会議（表紙・上程・
    提案説明等）《本文》」、葉山町の「議会広報常任委員会(10月30日)」など 19 自治体に同じ形があった。
    """
    return (
        len(_CHAIR_LINE_RE.findall(text)) >= SPOKEN_CHAIR_LINES
        and polite_lines(text) >= SPOKEN_POLITE_LINES
    )


# 議会だよりそのもの。一般質問の書き起こしに議長の発言が載っていても会議録ではない。
# 「議会だより編集委員会」「議会広報特別委員会」は、その委員会の会議録。
_NEWSLETTER_TITLE_RE = re.compile(r"(?:議会だより|議会広報|^広報)(?!.*委員会)")
_SHEET_NAME_RE = re.compile(r"[\s\u3000・－\-]*(?:議事日程・名簿|目次|名簿)$")
_BARE_DAY_RE = re.compile(r"[0-9０-９]{1,2}月[0-9０-９]{1,2}日")


def title_of_spoken_record(title: str) -> str:
    """本文まで入った文書の題名から、頭に綴じてある「目次」「名簿」の名前を外す。"""
    base = _SHEET_NAME_RE.sub("", title)
    if base == title or not base:
        return title
    return f"{base}－本文" if _BARE_DAY_RE.fullmatch(base) else base


def classify_doc_type(
    title: str,
    text: str,
    *,
    ext: str = "",
    from_minutes_system: bool = False,
    source_url: str = "",
    restored: bool = False,
) -> str:
    """`from_minutes_system` は、会議録検索が会議録の本文として出している文書のとき。

    `restored` は、文字化けから戻した本文のとき。発言者の「○議長」が欠けていることがある。
    """
    toc_title = normalize_space(title).endswith(("目次", "目次）", "目次)"))
    spoken = toc_title and is_spoken_record(text)
    if normalize_space(title).endswith("目次") and not spoken:
        return "toc"
    if toc_title and not spoken and len(text) <= TOC_TEXT_MAX_LENGTH:
        # 安八町は会議録と別に「会議録（目次）」「臨時会（目次）」の PDF を並べる。
        return "toc"
    if "会議録目次" in joined_head_text(text, limit=6) and len(text) <= TOC_TEXT_MAX_LENGTH:
        return "toc"
    if ext.lower() in {".html", ".htm"} and looks_like_minutes_listing_page(text):
        return "aux"
    # 議案・資料・広報・表紙を会議録として公開しない。スクレイパ側だけを直しても、
    # 既にディスクにある PDF は次の索引更新でまた会議録として出る。同じ判定を
    # ここでも通す（飯塚市の「案件1」、長与町の題名「61」など）。
    reason = _non_minutes_reason(title, text)
    # 「議案らしい本文」の判定は、取得元のサイトで拾った PDF のためのもの。会議録検索の
    # 委員会の記録は、題名が「11月20日－本文」で、出席議員の欄も無いので当たってしまう。
    # 取得元が「本文」と名付けたもの（島根県の委員会・全員協議会、質疑を「○　」だけで
    # 書く西尾市の委員会）と、発言者の行があるものは会議録である。
    if (
        reason == "non_minutes_body"
        and from_minutes_system
        and (normalize_space(title).endswith("本文") or _SPEECH_LINE_RE.search(text))
    ):
        return "minutes"
    if reason in ("non_minutes_body", "agenda_only") and restored and polite_lines(text) >= RESTORED_POLITE_LINES:
        # 中間市の本会議「平成29年02月28日」と平取町の「第5回平取町議会（臨時会）」は、発言者の名前の字が抜けている。
        # 頭に会期日程が付いていても会議録である。議会だよりだけを分ける。
        side = side_document_reason(title, text, source_url=source_url)
        return "aux" if side == "newsletter" else "minutes"
    if reason in ("non_minutes_label", "cover_only") and not _NEWSLETTER_TITLE_RE.search(title) and (spoken or is_spoken_record(text)):
        reason = None
    if reason is None and not from_minutes_system:
        # 通告書・日程表・賛否表・議会だよりの切れ端。基山町の「一般質問の質問者順番と質問事項」、釧路町の `kekka.pdf`。
        reason = side_document_reason(title, text, source_url=source_url)
    return "aux" if reason else "minutes"


RESTORED_POLITE_LINES = 10
_SPEECH_LINE_RE = re.compile(r"(?m)^[ \t\u3000]*[◯○〇◎]\S")


# 会議名の候補一覧を同じ辞書へ間借りさせるための印。実在しない会議名を使う。
MEETING_CANDIDATES_KEY = "﻿会議名の候補"


def meeting_dir_from_path(file_path: Path, downloads_dir: Path) -> str:
    """保存先の会議ディレクトリ名。年ディレクトリと本文ファイルの間にある。"""
    try:
        parts = file_path.relative_to(downloads_dir).parts
    except ValueError:
        return ""
    if second_sources.on_shelf(parts[0]):
        parts = parts[1:]
    return normalize_space(parts[-2]) if len(parts) >= 3 else ""


def pick_meta_by_meeting_dir(
    meta_map: dict[tuple[str, str, str], Any],
    title: str,
    year_labels: Iterable[str | None],
    meeting_dir: str,
) -> MinutesSourceMeta | None:
    """保存先の会議ディレクトリと会議名が重なる候補を選ぶ。

    ディレクトリ名は会議名を短くしたものなので、前方一致で足りる。
    重なる候補が二つ以上あるなら選べないので、選ばない。"""
    hint = normalize_space(meeting_dir)
    if hint == "":
        return None
    # 保存先の会議ディレクトリは、同じ日に開かれた会議をまとめて
    # 「建設常任,建設協議,建設企業」のような名前になることがある。
    # そのままでは前方一致が 1 件も当たらない（八戸市で最大 9 文書が
    # 同じ原典 URL を指していた）。区切って 1 つずつ試す。
    hints = [part for part in (normalize_space(h) for h in hint.split(",")) if part]
    for label in year_labels:
        for candidate_label in year_label_variants(label):
            candidates = meta_map.get((candidate_label, title, MEETING_CANDIDATES_KEY))
            if not isinstance(candidates, list) or len(candidates) < 2:
                continue
            for part in hints:
                matched = [
                    meta
                    for meta in candidates
                    if normalize_space(meta.meeting_name_hint or "").startswith(part)
                ]
                if len(matched) == 1:
                    return matched[0]
    return None


def parse_minutes_source_meta(
    index_json: Path, *, strict: bool = False
) -> dict[tuple[str, str, str], MinutesSourceMeta]:
    rows = load_json(index_json, [], strict=strict)
    metas: dict[tuple[str, str, str], MinutesSourceMeta] = {}
    if not isinstance(rows, list):
        if strict:
            raise ValueError(f"minutes source metadata must be a list: {index_json}")
        return metas
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title", "")).strip()
        year_label = normalize_space(str(row.get("year_label", "")))
        source_url = str(row.get("url", "")).strip()
        if title == "" or year_label == "" or source_url == "":
            continue
        query = parse_qs(urlsplit(source_url).query)
        source_year = parse_optional_int(row.get("source_year")) or parse_optional_int((query.get("YEAR") or [None])[0])
        source_fino = parse_optional_int(row.get("source_fino")) or parse_optional_int((query.get("FINO") or [None])[0])
        meeting_name_hint = normalize_space(str(row.get("meeting_name", "") or row.get("meeting_group", ""))) or None
        if meeting_name_hint is None:
            meeting_name_hint = extract_meta_meeting_name(source_url, title)
        meta = MinutesSourceMeta(title, year_label, meeting_name_hint, source_url, source_year, source_fino)
        meeting_key = normalize_space(meeting_name_hint or "")
        for label_key in {year_label, canonical_year_label(year_label)}:
            metas.setdefault((label_key, title, meeting_key), meta)
            metas.setdefault((label_key, title, ""), meta)
            if meeting_key:
                # 同じ年・同じ題名の行が複数あると、会議名なしの鍵は最初の
                # 1 件に固定される。飯塚市では 75 文書が同じ PDF を指していた。
                # 保存先の会議ディレクトリで選び直せるよう、候補を控えておく。
                candidates = metas.setdefault(
                    (label_key, title, MEETING_CANDIDATES_KEY), []
                )
                if isinstance(candidates, list):
                    candidates.append(meta)
    return metas


def fallback_year_label_from_path(file_path: Path, downloads_dir: Path) -> str | None:
    for parent in file_path.parents:
        if parent == downloads_dir:
            break
        label = normalize_year_label_candidate(parent.name)
        if label:
            return label
    if file_path.parent != downloads_dir:
        return normalize_space(file_path.parent.name) or None
    return None


def year_label_variants(label: str | None) -> list[str]:
    """`平成31年・令和元年` のような複合ラベルを、片方ずつでも照合できるようにする。"""
    text = normalize_space(label or "")
    if text == "":
        return []
    variants = [text]
    for candidate in (canonical_year_label(text), *text.split("・")):
        candidate = normalize_space(candidate)
        if candidate and candidate not in variants:
            variants.append(candidate)
        canonical = canonical_year_label(candidate)
        if canonical and canonical not in variants:
            variants.append(canonical)
    return variants


def lookup_minutes_source_meta(
    meta_map: dict[tuple[str, str, str], MinutesSourceMeta],
    title: str,
    meeting_name: str | None,
    year_labels: Iterable[str | None],
    *,
    allow_any_meeting: bool = True,
) -> MinutesSourceMeta | None:
    meeting_key = normalize_space(meeting_name or "")
    seen: set[str] = set()
    for label in year_labels:
        for candidate in year_label_variants(label):
            if candidate in seen:
                continue
            seen.add(candidate)
            meta = meta_map.get((candidate, title, meeting_key))
            if meta is None and allow_any_meeting:
                meta = meta_map.get((candidate, title, ""))
            if isinstance(meta, MinutesSourceMeta):
                return meta
    return None


# 公開する題名。取得側と同じ判定を借りる。リンク文言が会議を名乗れないときだけ
# 本文先頭の会議名に置き換える。読めなければ保存名のまま。
def display_minutes_title(title: str, text: str) -> str:
    try:
        from tools.gijiroku import minutes_kind
    except Exception:
        return title
    try:
        display = str(minutes_kind.minutes_display_title(title, text) or "").strip()
    except Exception as exc:
        print(f"[WARN] display title failed title={title!r}: {exc}", file=sys.stderr)
        return title
    return display or title


# 取得側と同じ修復を索引でも通す。既に保存された文字化けは取り直すまで直らない。
def repair_saved_mojibake(text: str) -> str:
    try:
        from tools.gijiroku import minutes_kind
    except Exception:
        return text
    try:
        return minutes_kind.repair_cp932_mojibake(text)
    except Exception as exc:
        print(f"[WARN] mojibake repair failed: {exc}", file=sys.stderr)
        return text


# 元号の切り替わりの日。新しい順に並べる。
ERA_START_DATES = (
    ("令和", date(2019, 5, 1)),
    ("平成", date(1989, 1, 8)),
    ("昭和", date(1926, 12, 25)),
    ("大正", date(1912, 7, 30)),
    ("明治", date(1868, 1, 25)),
)


# 会議録検索の発言表示の画面（dbsr の Template=document）を、本文だけでなく画面ごと保存した
# ファイルがある（広島県・桑名市・島根県など 14 自治体、27,207 件、2026-12-24）。取得側は直したが、
# 保存済みの分は読むときに落とす。前に発言者の一覧、後ろに画面の案内が付き、発言ごとに番号の行が挟まる。
_VIEWER_HEAD = "発言者の表示切り替え"
_VIEWER_BODY_START_RE = re.compile(r"^[^\n（]*（全\s*[0-9]+\s*ヒット）[ \t]*\n", re.M)
_VIEWER_TAIL = "発言が指定されていません。"
_VIEWER_FOOTER_RE = re.compile(r"^[ \t]*↑[^\n]*先頭へ[ \t]*$", re.M)
_VIEWER_NUMBER_RE = re.compile(r"[ \t]*([0-9]+)[ \t]*[:：]?[ \t]*")


def strip_viewer_chrome(text: str) -> str:
    """発言表示の画面ごと保存した本文から、画面の文字と発言の番号を落とす。

    境目の 2 つの目印（発言者の一覧の見出しと、本文の直前の「（全 0 ヒット）」）が
    そろわないものは触らない。1 つのファイルに同じ日の会議が何本も続くことがある
    （島根県の委員会）ので、画面 1 枚ずつ落とす。
    """
    parts: list[str] = []
    position = 0
    while True:
        head = text.find(_VIEWER_HEAD, position)
        start = _VIEWER_BODY_START_RE.search(text, head) if head >= 0 else None
        if start is None:
            break
        tail = text.find(_VIEWER_TAIL, start.end())
        end = tail if tail >= 0 else len(text)
        parts.append(text[position:head].strip())
        parts.append(_drop_voice_numbers(text[start.end() : end]))
        footer = _VIEWER_FOOTER_RE.search(text, end)
        position = footer.end() if footer else end + (len(_VIEWER_TAIL) if tail >= 0 else 0)
    if not parts:
        return text
    parts.append(text[position:].strip())
    return "\n\n".join(part for part in parts if part)


def _drop_voice_numbers(body: str) -> str:
    """発言の番号の行を落とす。1 から順に並ぶものだけなので、議案の番号や表の数字は残る。"""
    lines: list[str] = []
    expected = 1
    after_number = False
    for line in body.split("\n"):
        number = _VIEWER_NUMBER_RE.fullmatch(line)
        if number is not None and int(number.group(1)) == expected:
            expected += 1
            after_number = True
            continue
        # 番号の次の行だけ、画面の字下げ（半角の空白）が付いている。
        lines.append(line.lstrip(" \t") if after_number else line)
        after_number = False
    return "\n".join(lines).strip()


# フレームの枠だけを本文として保存したファイル。取得側は直したが、取り直すまで残る。
_FRAME_ONLY_MARKER = "フレーム表示ができるブラウザが必要です"
_FRAME_ONLY_MAX_CHARS = 1000


def is_frame_only(text: str) -> bool:
    """中身がフレームの案内だけで、会議の本文が無いか。"""
    return len(text) < _FRAME_ONLY_MAX_CHARS and _FRAME_ONLY_MARKER in text


try:
    from tools import kanji_forms
    from tools.gijiroku import document_stamp, saved_text, second_sources
except ImportError:  # この階層だけを sys.path に入れて読むとき
    sys.path.append(str(Path(__file__).resolve().parents[2]))
    from tools import kanji_forms
    from tools.gijiroku import document_stamp, saved_text, second_sources


# 題名と違う会議の本文を保存したファイル。検索に出さない。
OTHER_MEETING_KIND = "other_meeting"
_HEADER_DATE_RE = re.compile(r"(?m)^開催日[：:]\s*(\S.*)$")
_HEADER_WESTERN_DATE_RE = re.compile(r"(\d{4})(?:年|-)(\d{1,2})(?:月|-)(\d{1,2})")
_LIST_URL_RE = re.compile(r"(?m)^List URL:\s*(\S+)")


@dataclass(frozen=True)
class NumberedDocument:
    """文書番号で開く会議録（dbsr）の、保存ファイルの頭から読めること。"""

    # 取得元が本文の頭に書いた開催日。無ければ、取得したときの一覧の開催日。
    held_on: str
    # 本文が、題名と違う日の会議か。
    other_meeting: bool
    # 本文の頭の年が、一覧の開催日の年と違うか。
    other_year: bool
    # その日の会議録が並ぶ一覧の URL。
    day_list_url: str


_NAME_SUFFIX_RE = re.compile(r"-[0-9a-f]{8}(?=\.txt(?:\.gz)?$)")


def repeats_a_plain_name(file_path: Path) -> bool:
    """`…－本文-862eff4d` で、記号の付かない `…－本文` も保存してあるか。"""
    plain_name = _NAME_SUFFIX_RE.sub("", file_path.name)
    return plain_name != file_path.name and file_path.with_name(plain_name).is_file()


def read_numbered_document(content: str, title: str, source_url: str) -> NumberedDocument | None:
    """文書番号が付け替わる取得元の会議録なら、開催日と原典の開き方を読む。

    番号が付け替わると、保存した本文が別の会議のものだったり（題名は一覧の会議）、
    保存した URL が今は別の会議を開いたりする。どちらも形は正しいので、本文の頭に
    取得元が書いた日付で確かめる。本文のよその日付を開催日にした約 300 件も、これで直る。
    """
    if not document_stamp.document_number(source_url):
        return None
    header, separator, sections = str(content or "").partition("\n\n")
    if not separator:
        return None
    stamp = document_stamp.stamped_date(sections)
    listed = ""
    label = _HEADER_DATE_RE.search(header)
    if label:
        western = _HEADER_WESTERN_DATE_RE.match(label.group(1))
        era = MINUTES_DATE_PATTERN.match(label.group(1))
        if western:
            listed = "{:04d}-{:02d}-{:02d}".format(*(int(part) for part in western.groups()))
        elif era and (year := era_to_gregorian(era.group(1), era.group(2))) is not None:
            listed = f"{year:04d}-{int(to_ascii_digits(era.group(4))):02d}-{int(to_ascii_digits(era.group(5))):02d}"
    named_day = listed
    match = FILE_DATE_PATTERN.search(title)
    if not named_day and match and stamp:
        # 見出しに開催日が無いときは、題名の月日だけで比べる。
        month, day = (int(to_ascii_digits(part)) for part in match.groups())
        named_day = f"{stamp[:4]}-{month:02d}-{day:02d}"
    held_on = stamp or listed
    list_url = _LIST_URL_RE.search(header)
    return NumberedDocument(
        held_on=held_on,
        other_meeting=document_stamp.is_other_day(stamp, named_day, source_url),
        other_year=bool(stamp and named_day and stamp[:4] != named_day[:4]),
        day_list_url=document_stamp.day_list_url(
            list_url.group(1) if list_url else source_url, held_on
        ),
    )


def year_label_from_held_on(held_on: str | None) -> str:
    """開催日（`2022-06-07`）から年ラベル（`令和4年`）を作る。読めなければ空。"""
    try:
        day = date.fromisoformat(str(held_on or "").strip())
    except ValueError:
        return ""
    for era, start in ERA_START_DATES:
        if day >= start:
            year = day.year - start.year + 1
            return f"{era}{'元' if year == 1 else year}年"
    return ""


def label_has_year(year_label: str) -> bool:
    """年ラベルに年（`令和4年`・`平成31年・令和元年`・`2022年`）が入っているか。"""
    text = to_ascii_digits(normalize_space(year_label))
    return bool(YEAR_LABEL_PATTERN.search(text) or re.search(r"(?:18|19|20)\d{2}\s*年", text))


def resolved_year_label(year_label: str, held_on: str | None) -> str:
    """年の入っていない年ラベルを、開催日の年で置き換える。

    年ラベルは一覧行の年をそのまま使うので、一覧で年が読めないと「不明」に
    なり、会期名や委員会名（`第１回定例会`・`議会運営委員会`・`全ての`）が
    入ることもある。開催日は本文や原典 URL から取れていることが多い（検索で
    「不明」34,542 件のうち 27,348 件、年の入らないもの 38,498 件のうち
    38,483 件）。保存先は動かさないので、移し替えは要らない（第75）。
    """
    if label_has_year(year_label):
        return year_label
    return year_label_from_held_on(held_on) or year_label


# 本文のこの行までに会議の日が書かれていれば、保存時の `Held-On:` より本文を採る。
_TRUSTED_DAY_LINE = 15
# 取得時に一覧や本文から書いた開催日の行。
_SAVED_DAY_RE = re.compile(r"(?m)^(?:Held-On|開催日)[:：]")


def _month_day(held_on: str) -> tuple[int, int]:
    return int(held_on[5:7]), int(held_on[8:10])


def settled_held_on(
    found: MeetingDay | None,
    held_on: str | None,
    title: str,
    content: str,
    *,
    source_url: str = "",
    rel_path: str = "",
) -> str | None:
    """既に読めている開催日と、本文から読んだ会議の日のどちらを採るか。

    保存ファイルの `Held-On:` は、取得時に招集日・会期の初日・PDF を載せた日を書いていることが
    ある（藤崎町・大町町・江田島市など 54 自治体、2026-12-25）。開議の時刻や号と並んだ日付が
    本文の頭にあり、曜日か年の裏付けもあるときだけ、そちらに直す。
    """
    if held_on is None:
        return found.held_on if found else None
    day = date.fromisoformat(held_on)
    named = re.search(rf"(?<!\d)0?{day.month}月0?{day.day}日", squeeze(title))
    if (
        found is not None
        and found.held_on != held_on
        and found.certain
        and (found.rule == "asked_on" or 0 <= found.line <= _TRUSTED_DAY_LINE)
        and not named
    ):
        return found.held_on
    # 題名の月日を本文も会議の日と書いている（滝川市「第2回（5月29日）」に起案日の 2023-07-11 が付いていた）。
    if found is not None and not named and found.rule.startswith("body") and title_day(title) == _month_day(found.held_on):
        return found.held_on
    # 本文では施行日・閉会日・決裁の日としてしか出てこない日付は、開催日ではない。会議録検索システムの
    # 一覧から保存した日は、話の中に同じ日付があっても疑わない。
    listed = is_minutes_system(source_url) and _SAVED_DAY_RE.search(content[:1500])
    if not named and not listed and not (found is not None and found.held_on == held_on):
        if is_another_day(held_on, content, title=title, source=f"{rel_path} {url_path(source_url)}"):
            return found.held_on if found else None
    # 見出しの「令和3年美浜町議会第４回定例会」と 2 年以上違い、本文にも出てこない日は、PDF の名前や
    # 載せた日を読んだもの（安芸市の 令和7年 の会議が 1952-05-03）。間違った日付は空より悪い。
    heading_year = label_year(session_heading_label(content, title))
    if heading_year is not None and abs(heading_year - day.year) >= YEAR_LABEL_GAP:
        body = re.sub(r"(?m)^(?:Held-On|開催日)[:：].*$", "", content[:4000])
        if not re.search(rf"(?<!\d)0?{day.month}月0?{day.day}日", squeeze(body)):
            return None
    return held_on


def settled_year_label(
    year_label: str,
    held_on: str | None,
    title: str,
    content: str,
    source_url: str,
    *,
    confirmed: bool = False,
) -> str:
    """年ラベルを決める。一覧に年が無いか、会議録の見出しの年と 2 年以上違うときだけ、見出しの年にする。

    `confirmed` は、開催日を本文の開議の行などから確かに読めたとき。米沢市は 令和3年4月15日 の臨時会を
    「平成24年」の下に並べている。
    """
    if label_has_year(year_label):
        if confirmed and held_on:
            listed = label_year(year_label)
            if listed and abs(listed - int(held_on[:4])) >= YEAR_LABEL_GAP:
                return year_label_from_held_on(held_on) or year_label
        # 和木町・三宅町の一覧は「平成29年」の下に 平成24年 の会議録を並べる。
        heading = session_heading_label(content, title)
        listed, written = label_year(year_label), label_year(heading)
        if listed and written and abs(listed - written) >= YEAR_LABEL_GAP:
            if held_on is None or abs(int(held_on[:4]) - written) < YEAR_LABEL_GAP:
                return heading
        return year_label
    if held_on:
        return resolved_year_label(year_label, held_on)
    return meeting_year_label(content, title=title, source_url=source_url) or year_label


def build_minutes_record(
    file_path: Path,
    downloads_dir: Path,
    meta_map: dict[tuple[str, str, str], MinutesSourceMeta],
    indexed_at: str,
) -> MinuteRecord | None:
    ext = logical_suffix(file_path)
    title = normalize_title(file_path)
    try:
        raw_text = read_text_auto(file_path)
    except Exception:
        return None
    content = html_to_text(raw_text) if ext in {".html", ".htm"} else raw_text.strip()
    # 「令和5年6⽉1⽇」のように部首の字で書かれた PDF は、言葉でも日付でも読めない。
    title, content = kanji_forms.plain_kanji(title), kanji_forms.plain_kanji(content)
    # フォントの中の番号のまま保存された PDF（中間市・寒河江市など）を日本語へ戻す。
    # 数字の抜けや並びの乱れが 3% ほど残るので、開催日は裏付けのある書き方だけで読む。
    raw_content = content
    content = decode_identity_cid(content)
    shaky_digits = content != raw_content
    # 保存済みの本文が文字化けしていることがある。PDF から取り出した Shift_JIS を
    # 1 バイト 1 文字として保存していたためで、日本語では二度と検索に当たらない。
    # 取得側は直したが、既に保存された分は取り直すまで直らないので、ここでも読み直す。
    content = repair_saved_mojibake(content)
    # 日付の行も画面の文字と一緒に落ちるので、落とす前に読む。
    numbered = read_numbered_document(content, title, extract_source_url_from_text(content))
    content = strip_viewer_chrome(content)
    # 縦書きの PDF（五條市・草津町・養老町）は 1 文字ごとに改行されていて、どの言葉でも当たらない。
    content = saved_text.join_one_char_lines(content).strip()
    if content == "":
        return None
    fallback_year_label = fallback_year_label_from_path(file_path, downloads_dir)
    extracted_year_label = extract_year_label(content, fallback=fallback_year_label) or fallback_year_label or "不明"
    # OCR の繰り返し（`平成28282828年`）は年ラベルとして使えない。1 回へ畳む。
    extracted_year_label = collapse_repeated_year_label(extracted_year_label)
    meeting_name = extract_meeting_name(content)
    # 本文冒頭の年は「会期名の年」であって開催年ではない。令和3年2月の会議が
    # 「令和2年第2回定例会」と書かれていることがあり、そのまま照合すると
    # 一覧行に当たらず原典 URL も開催日も落ちる。実データで 917 件がこの形だった。
    # 保存先の年ラベルは計画時に一覧行から決めた値なので、そちらでも照合する。
    year_labels = (extracted_year_label, fallback_year_label)
    # まず本文の会議名でぴったり引く。
    meta = lookup_minutes_source_meta(
        meta_map, title, meeting_name, year_labels, allow_any_meeting=False
    )
    if meta is None:
        # 会議名で引けないときに会議名なしの鍵へ落とすと、同じ年・同じ題名の
        # 行が複数あれば最初の 1 件へ固定される。飯塚市では 75 文書が同じ PDF を
        # 原典として指していた。先に保存先の会議ディレクトリで選び直す。
        meta = pick_meta_by_meeting_dir(
            meta_map,
            title,
            year_labels,
            meeting_dir_from_path(file_path, downloads_dir),
        )
    if meta is None:
        meta = lookup_minutes_source_meta(meta_map, title, meeting_name, year_labels)
    # 本文の `出典:` は、その文書を落としたときに書いた 1 件ぶんの URL である。
    # 一覧行との照合は題名と会議名の当てもので、同じ日の分科会や委員会が
    # 同じ題名だと 1 件の URL を全部へ配ってしまう（北海道の FINO=9077 が
    # 5 会議、滋賀県の FINO=3434 が 6 会議、飯塚市の 1 PDF が 75 文書）。
    # 文書ごとに書いてある方を正とし、無いときだけ一覧行に頼る。
    body_source_url = extract_source_url_from_text(content)
    catalog_source_url = clean_source_url(meta.source_url if meta else "")
    source_url = body_source_url or catalog_source_url
    source_year = meta.source_year if meta else None
    source_fino = meta.source_fino if meta else None
    if body_source_url and catalog_source_url and body_source_url != catalog_source_url:
        # 一覧行から引き継いだ番号は、別の会議のものである。捨てて URL から読む。
        source_year = None
        source_fino = None
    if source_url:
        url_source_year, url_source_fino = minutes_source_numbers_from_url(source_url)
        source_year = source_year or url_source_year
        source_fino = source_fino or url_source_fino
    held_on, gregorian_year, month, day = extract_held_on(
        # 番号のままだった本文の日付は、`find_meeting_day` に裏付けを見させる。
        raw_content if shaky_digits else content,
        title,
        source_year,
        # 原典 URL にも開催日が入っている（`fileName=R070220A` は 2025-02-20）。
        # 保存パスだけを渡していたので、kensakusystem の 16,312 件が
        # 開催日を持てなかった。取れているのに使っていなかった。
        source_hint=" ".join(
            part
            for part in (file_path.relative_to(downloads_dir).as_posix(), source_url)
            if part
        ),
        year_label=meta.year_label if meta else (fallback_year_label or ""),
    )
    other_meeting = False
    if numbered is not None:
        # 年が 1 つ違うだけなら、普通は年度の見出しから組み立てた開催日のずれである。
        # ただし同じ名前の会議録がもう 1 つあるなら、番号がずれて前の年の同じ日の会議を
        # 掴んだもの（大野城市の「令和5年 09月13日」に 2022-09-13 の本文）。
        other_meeting = numbered.other_meeting or (
            numbered.other_year
            and document_stamp.is_session_numbered(body_source_url)
            and repeats_a_plain_name(file_path)
        )
        try:
            stamped = date.fromisoformat(numbered.held_on)
        except ValueError:
            stamped = None
        if stamped is not None and stamped <= date.today():
            held_on = stamped.isoformat()
            gregorian_year, month, day = stamped.year, stamped.month, stamped.day
        # 番号が付け替わる取得元では、保存した番号も今の一覧の番号もそのうち別の会議を
        # 開く。その日の会議録が並ぶ一覧を原典として示す（45 自治体、15,388 件）。
        saved_number = document_stamp.document_number(body_source_url)
        listed_number = document_stamp.document_number(catalog_source_url)
        renumbered = document_stamp.is_session_numbered(body_source_url) or (
            listed_number != "" and listed_number != saved_number
        )
        if renumbered and numbered.day_list_url:
            source_url = numbered.day_list_url
    # 本文の無い会議録と会議録ではない文書を、会議録として検索に出さない。
    doc_type = (
        OTHER_MEETING_KIND
        if other_meeting
        else "aux"
        if is_frame_only(content)
        else classify_doc_type(
            title,
            content,
            ext=ext,
            from_minutes_system=numbered is not None,
            source_url=source_url,
            restored=shaky_digits,
        )
    )
    listed_label = meta.year_label if meta else extracted_year_label
    confirmed = False
    if numbered is None and doc_type == "minutes":
        found = find_meeting_day(
            content,
            title=title,
            meeting_name=meeting_name or "",
            labels=[label for label in (listed_label, fallback_year_label) if label],
            source_url=source_url,
            shaky_digits=shaky_digits,
        )
        settled = settled_held_on(
            found,
            held_on,
            title,
            content,
            source_url=source_url,
            rel_path=file_path.relative_to(downloads_dir).as_posix(),
        )
        confirmed = found is not None and found.certain and found.held_on == settled
        if settled != held_on:
            held_on = settled
            meeting_day = date.fromisoformat(settled) if settled else None
            gregorian_year = meeting_day.year if meeting_day else None
            month = meeting_day.month if meeting_day else None
            day = meeting_day.day if meeting_day else None
    year_label = settled_year_label(
        listed_label, held_on, title, content, source_url, confirmed=confirmed
    )
    # 照合に使う会議名は今までどおりにして、公開する会議名だけを補う。年ラベルだけの行
    # （新潟市の「令和4年」）や「03月03日」「全ての」（神戸市）が会議名になっていた。
    meeting_name = fill_meeting_name(
        meeting_name,
        title=title,
        text=content,
        hint=meta.meeting_name_hint if meta else None,
        meeting_dir=meeting_dir_from_path(file_path, downloads_dir),
    )
    shown_title = display_minutes_title(title, content)
    return MinuteRecord(
        rel_path=file_path.relative_to(downloads_dir).as_posix(),
        # 一覧行との照合には保存名（`title`）を使うが、公開する題名は会議の名前に
        # したい。リンク文言が「開議」「61」「18日」だけだと、検索結果に会議名が
        # 出ず、会議名で探せない（本番で題名「開議」が 23 件あった）。
        title=readable_title(
            title_of_spoken_record(shown_title) if doc_type == "minutes" else shown_title,
            meeting_name=meeting_name, text=content, saved_title=title, held_on=held_on,
        ),
        meeting_name=meeting_name,
        year_label=year_label,
        held_on=held_on,
        gregorian_year=gregorian_year,
        month=month,
        day=day,
        doc_type=doc_type,
        ext=ext,
        source_fino=source_fino,
        source_year=source_year if source_year is not None else gregorian_year,
        source_url=source_url or None,
        content=content,
        title_terms=terms_text(title),
        meeting_name_terms=terms_text(meeting_name or ""),
        content_terms=terms_text(content),
        indexed_at=indexed_at,
    )


def reiki_logical_key_from_path(path: Path, root: Path) -> str:
    return logical_path(path).relative_to(root).with_suffix("").as_posix()


def reiki_logical_key_from_string(value: str) -> str:
    return logical_path(Path(str(value).replace("\\", "/"))).with_suffix("").as_posix()


def collect_reiki_preferred_files(root: Path, suffixes: set[str]) -> dict[str, Path]:
    preferred: dict[str, Path] = {}
    if not root.exists():
        return preferred
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        logical = logical_path(path)
        if logical.suffix.lower() not in suffixes:
            continue
        key = reiki_logical_key_from_path(path, root)
        current = preferred.get(key)
        if current is None or (current.suffix.lower() == ".gz" and path.suffix.lower() != ".gz"):
            preferred[key] = path
    return preferred


def load_reiki_manifest_index(
    path: Path, *, strict: bool = False
) -> dict[str, dict[str, Any]]:
    rows = load_json(path, [], strict=strict)
    if not isinstance(rows, list):
        if strict:
            raise ValueError(f"reiki source manifest must be a list: {path}")
        return {}
    index: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        source_file = str(row.get("source_file") or row.get("stored_source_file") or "").strip()
        if source_file == "":
            continue
        key = reiki_logical_key_from_string(source_file)
        if key:
            index[key] = row
            index.setdefault(Path(key).name, row)
    return index


def build_alias_map(files: dict[str, Path]) -> dict[str, Path]:
    alias: dict[str, Path] = {}
    for key, path in files.items():
        alias[key] = path
        alias.setdefault(Path(key).name, path)
    return alias


def decode_html_text(value: object) -> str:
    return html.unescape(str(value or "")).strip()


def extract_title_from_html(html_content: str, fallback: str) -> str:
    match = REIKI_TITLE_PATTERN.search(html_content)
    return decode_html_text(match.group(1)) if match else fallback


def extract_number_from_html(html_content: str) -> str:
    match = REIKI_NUMBER_PATTERN.search(html_content)
    return decode_html_text(match.group(1)) if match else ""


# 古い例規は law-date に西暦が併記されず、和暦しか無い。西暦だけを見ると
# 公布日が読めず、日付の欄が空になる（そこへ取得日を入れると、昭和の条例が
# 今日の日付で最新に見えていた）。和暦からも読む。
WAREKI_ERA_BASE = {"明治": 1867, "大正": 1911, "昭和": 1925, "平成": 1988, "令和": 2018}
WAREKI_DATE_PATTERN = re.compile(
    r"(明治|大正|昭和|平成|令和)\s*([0-9]{1,2})年\s*([0-9]{1,2})月\s*([0-9]{1,2})日"
)
REIKI_DATE_TEXT_PATTERN = re.compile(
    r'<div class="law-date">(.*?)</div>', re.IGNORECASE | re.DOTALL
)


# 古い例規は「昭和三一年九月二九日」と漢数字で書かれる。算用数字しか
# 見ていなかったので公布日が読めず、本番で 37,325 件が空だった
# （東京都 2,418・千葉県 1,989・埼玉県 1,702）。
_KANJI_DIGITS = {"〇": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
                 "六": 6, "七": 7, "八": 8, "九": 9}
_KANJI_NUMBER_RE = re.compile(r"[〇零一二三四五六七八九十百]+")


def kanji_number_to_int(text: str) -> int | None:
    """「三一」「三十一」「十」いずれの書き方でも読む。"""
    raw = str(text or "").strip()
    if raw == "":
        return None
    if all(ch in _KANJI_DIGITS for ch in raw):
        # 「三一」のように桁を並べただけの書き方。
        value = 0
        for ch in raw:
            value = value * 10 + _KANJI_DIGITS[ch]
        return value
    # 「三十一」「十」「百二十」のような位取りの書き方。
    total = 0
    current = 0
    for ch in raw:
        if ch in _KANJI_DIGITS:
            current = _KANJI_DIGITS[ch]
        elif ch == "十":
            total += (current or 1) * 10
            current = 0
        elif ch == "百":
            total += (current or 1) * 100
            current = 0
        else:
            return None
    return total + current


def kanji_digits_to_ascii(text: str) -> str:
    """日付として読めるよう、漢数字の並びを算用数字へ直す。"""
    def replace(match: "re.Match[str]") -> str:
        value = kanji_number_to_int(match.group(0))
        return str(value) if value is not None else match.group(0)

    return _KANJI_NUMBER_RE.sub(replace, str(text or ""))


_WESTERN_AFTER_ERA_YEAR_RE = re.compile(r"年[ 　]*[(（][ 　]*(?:19|20|１９|２０)[0-9０-９]{2}[ 　]*年?[ 　]*[)）]")


def wareki_to_iso(text: str) -> str:
    """和暦を YYYY-MM-DD へ。日まで揃っていなければ空文字。"""
    if not text:
        return ""
    # 真庭市は「令和元年(2019年)6月24日」と西暦を挟む。挟まれたままだと年の次の月が読めない。
    text = _WESTERN_AFTER_ERA_YEAR_RE.sub("年", text)
    normalized = text.replace("元年", "1年").translate(
        str.maketrans("０１２３４５６７８９", "0123456789")
    )
    if not WAREKI_DATE_PATTERN.search(normalized):
        normalized = kanji_digits_to_ascii(normalized)
    match = WAREKI_DATE_PATTERN.search(normalized)
    if not match:
        return ""
    era, year, month, day = match.groups()
    try:
        return f"{WAREKI_ERA_BASE[era] + int(year):04d}-{int(month):02d}-{int(day):02d}"
    except (KeyError, ValueError):
        return ""


def extract_date_from_html(html_content: str) -> str:
    match = REIKI_DATE_PATTERN.search(html_content)
    if match and is_real_calendar_date(match.group(1)):
        # 取得元が `(0000-00-00)` を併記することがある（千葉県 1,989 件・
        # 埼玉県 1,702 件）。そのまま返すと、同じ行にある和暦を読まない。
        return match.group(1)
    text_match = REIKI_DATE_TEXT_PATTERN.search(html_content)
    if text_match:
        iso = wareki_to_iso(TAG_PATTERN.sub("", text_match.group(1)))
        if iso:
            return iso
    # `law-date` を持たない取得元がある。条例は題名のすぐあとに公布日と
    # 番号を並べる形なので、本文の頭からも探す。読めないより、そこから読む。
    return first_wareki_date_in_head(TAG_PATTERN.sub("\n", html_content))


# `0000-00-00` のような、暦に無い日付を弾く。
def is_real_calendar_date(value: str) -> bool:
    text = str(value or "").strip()
    if len(text) != 10:
        return False
    try:
        year, month, day = (int(part) for part in text.split("-"))
        date(year, month, day)
    except (TypeError, ValueError):
        return False
    return year >= 1868


# 公布日ではない日付を示す語。これが同じ行にあるなら公布日として採らない。
# 「昭和四〇年四月一日から施行する」「最終改正 平成二〇年三月三一日」を
# 公布日として拾っていた。
NOT_PROMULGATION_WORDS = (
    "施行",
    "最終改正",
    "適用",
    "失効",
    "廃止",
    "効力",
    "から起算",
    "までに",
    # 「委員の任期は令和一〇年三月三一日までとする」を公布日にしていた。
    # 本番で唯一の未来の公布日がこれだった。
    "までとする",
    "任期",
    "有効期間",
    "期限",
)
# 「改正」が独立した行として置かれ、その下に改正の履歴が並ぶ取得元がある。
# 行ごとに見ていたので、履歴の先頭（いちばん新しい改正日）を公布日にしていた。
# 出雲市の行政不服審査会設置条例は制定 2016 年なのに 2025-03-18 になっていた。
AMENDMENT_BLOCK_HEADS = ("改正", "改正経過", "沿革", "改正履歴")
# 題名に「一部を改正する条例」が入るのは普通のことなので、その行の日付は捨てない。
TITLE_AMENDMENT_WORDS = ("一部を改正する", "の一部改正")


# 本文の頭にある最初の和暦日付。条例は題名のすぐあとに公布日と番号を並べる。
# 要綱は西暦で書かれることがある（中野区の 802 件が `1993年3月12日`）。
# 和暦しか見ていなかったので公布日が空になっていた。
WESTERN_PROMULGATION_RE = re.compile(
    r"(?<![0-9])((?:18|19|20)\d{2})\s*年\s*([0-9]{1,2})\s*月\s*([0-9]{1,2})\s*日"
)


def western_date_to_iso(text: str) -> str:
    match = WESTERN_PROMULGATION_RE.search(to_ascii_digits(str(text or "")))
    if not match:
        return ""
    try:
        value = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return ""
    return value.isoformat()


def promulgation_date_in_line(line: str) -> str:
    """1 行から公布日を読む。和暦でも西暦でもよい。"""
    return wareki_to_iso(line) or western_date_to_iso(line)


def first_wareki_date_in_head(text: str, *, limit: int = 1200) -> str:
    """本文の頭から公布日を読む。条例は題名のすぐあとに公布日と番号を並べる。

    公布日でない日付が周りに散らばっているので、次の三つを除ける。

    - 同じ行に施行・改正・任期などの語がある
    - 次の行にその語がある（タグを改行にすると語が別の行へ移る）
    - 手前の行が「(この要綱の失効)」のような、日付を持たない見出しである
    - `改正` の下に並ぶ改正履歴（制定日はそこには無い）

    本則が始まったらそこで打ち切る。公布日は題名と本則の間にしか無い。
    先まで読むと、条文の基準日や附則の改正日を制定日にしてしまう。出雲市の
    要綱は制定表記が年だけなので、頭では日が読めず、そのまま読み進めて
    第3条の「令和8年4月1日(以下「基準日」)」を拾っていた。2012 年の要綱が
    2026 年制定として日付順の先頭に並ぶ。空より悪い。
    """
    lines = [normalize_space(line) for line in str(text or "")[:limit].splitlines()]
    lines = [line for line in lines if line]
    in_amendment_block = False
    for position, line in enumerate(lines):
        if _BODY_START_RE.match(line):
            return ""
        if line in AMENDMENT_BLOCK_HEADS:
            in_amendment_block = True
            continue
        if in_amendment_block:
            if promulgation_date_in_line(line):
                continue
            # 改正履歴が終わったら、その先は本文である。制定表記は必ず
            # `改正` より上にあるので、ここまで見つからなければ無い。
            # 出雲市の告示は条を使わず `1` `2` で項を書くので、本則の
            # 打ち切りが効かず、`令和7年6月20日から令和10年6月19日まで` を
            # 平成19年告示の公布日にしていた。
            return ""
        iso = promulgation_date_in_line(line)
        if not iso:
            continue
        if _line_disqualifies_promulgation(line):
            continue
        following = lines[position + 1] if position + 1 < len(lines) else ""
        # 次の行は、それ自身が日付を持たないときだけ見る。持っているなら
        # 別の日付の説明であって、この行のものではない（改正履歴の並びなど）。
        # 次の行が `改正` の見出しなら、この行が制定日である（履歴はその下）。
        if (
            following not in AMENDMENT_BLOCK_HEADS
            and _line_disqualifies_promulgation(following)
            and not promulgation_date_in_line(following)
        ):
            continue
        # 手前の行は「(この要綱の失効)」のような**見出しのときだけ**見る。
        # 「限り効力を失う」のように文の続きなら、その前の日付の説明であって、
        # この行の説明ではない。括弧で囲まれた短い行を見出しとみなす。
        #
        # 見出しと日付の間には項番号だけの行（`2`）が挟まる。飛ばして遡る。
        if _preceding_heading_disqualifies(lines, position):
            continue
        return iso
    return ""


# 本則の始まり。ここから先に公布日は無い。
# `附 則` `目次` `第1条` `第一条`。`附則` は改正附則の日付を連れているので、
# 読み進めると改正日を制定日にする。
_BODY_START_RE = re.compile(
    r"^(?:"
    r"附[\s　]*則"
    r"|目[\s　]*次"
    r"|本[\s　]*則"
    r"|第[0-9０-９一二三四五六七八九十百]+条"
    r")"
)


# 項番号だけの行。見出しと本文の間に挟まる。表記は自治体ごとにばらつく。
# `2` `２` `2.` `(2)` `②` `二` `第2項` を同じものとして飛ばす。
# 飛ばすのは 3 行までで、その先が括弧の見出しでなければ何もしない。
_ITEM_NUMBER_RE = re.compile(
    r"^(?:"
    r"第?[0-9０-９一二三四五六七八九十]{1,3}[項号]?"
    r"|[（(][0-9０-９一二三四五六七八九十]{1,3}[）)]"
    r"|[①-⑳㈠-㈩]"
    r")[.．、,，]?$"
)


def _preceding_heading_disqualifies(lines: list[str], position: int) -> bool:
    """手前をさかのぼって、最初に見つけた見出しが公布日を否定するかを返す。"""
    index = position - 1
    steps = 0
    while index >= 0 and steps < 3:
        previous = lines[index]
        if _ITEM_NUMBER_RE.match(previous):
            index -= 1
            steps += 1
            continue
        if not _looks_like_heading(previous):
            return False
        return _line_disqualifies_promulgation(previous)
    return False


# 「(この要綱の失効)」のように、括弧で囲まれた短い行は条文の見出しである。
_HEADING_RE = re.compile(r"^[（(][^）)]{1,20}[）)]$")


def _looks_like_heading(line: str) -> bool:
    return bool(_HEADING_RE.match(line.strip()))


# 公布文そのもの。「…をここに公布する。」の行は、手前の日付が公布日である
# 証拠であって、除外の理由ではない。三重県の条例は題名に「施行に伴う」が
# 入るので、公布文が除外語に当たって本物の公布日を捨てていた。
PROMULGATION_CLAUSE_WORDS = ("公布する", "公布された")


def _line_disqualifies_promulgation(line: str) -> bool:
    if line == "":
        return False
    # 「令和7年6月20日から令和10年6月19日まで」は期間の指定であって公布日ではない。
    if "から" in line and "まで" in line:
        return True
    if any(word in line for word in PROMULGATION_CLAUSE_WORDS):
        return False
    if any(word in line for word in NOT_PROMULGATION_WORDS):
        # 施行・適用・失効などが先。題名に「一部を改正する条例」が入っていても
        # 施行期日の行は公布日ではない。出雲市の「施行期日を定める規則」は
        # 題名の免除が先に効いてしまい、`令和6年11月7日とする` を制定日に
        # していた（令和6年規則第51号なのに公布日 2024-11-07）。
        return True
    if "改正" in line:
        # 題名に「一部を改正する条例」が入るのは普通のこと。改正履歴とは違う。
        return not any(word in line for word in TITLE_AMENDMENT_WORDS)
    return False


def join_strings(value: object) -> str:
    if isinstance(value, list):
        return ",".join(normalize_space(decode_html_text(item)) for item in value if normalize_space(decode_html_text(item)))
    return normalize_space(decode_html_text(value))


def normalize_kana(value: str, prefixes: list[str]) -> str:
    normalized = value.strip()
    for prefix in prefixes:
        if prefix and normalized.startswith(prefix):
            return normalized[len(prefix):].strip()
    return normalized


def detect_document_type(title: str, number: str) -> str:
    for candidate in (number, title):
        if "条例" in candidate:
            return "条例"
        if "規則" in candidate:
            return "規則"
        if "規程" in candidate or "訓令" in candidate:
            return "規程"
        if "要綱" in candidate:
            return "要綱"
    return "その他"


def record_updated_at(*paths: Path | None) -> str:
    mtimes = [path.stat().st_mtime for path in paths if path is not None and path.exists()]
    if not mtimes:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    return datetime.fromtimestamp(max(mtimes), timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def reiki_sortable_prefixes(target: dict[str, Any]) -> list[str]:
    name_kana = normalize_space(str(target.get("name_kana", "")).strip()).replace(" ", "")
    return [name_kana] if name_kana else []


def normalize_source_file_value(value: object) -> str:
    normalized = str(value or "").replace("\\", "/").strip("/")
    if normalized.lower().endswith(".gz"):
        normalized = normalized[:-3]
    return normalized


def reiki_source_file_from_key(key: str) -> str:
    normalized = normalize_source_file_value(key)
    if normalized == "":
        return ""
    if normalized.lower().endswith((".html", ".htm")):
        return normalized
    return normalized + ".html"


def reiki_source_file_name(source_file: str) -> str:
    normalized = normalize_source_file_value(source_file)
    return normalized.rsplit("/", 1)[-1]


def reiki_source_file_stem(source_file: str) -> str:
    name = reiki_source_file_name(source_file)
    lower = name.lower()
    for suffix in (".html", ".htm"):
        if lower.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return name[:-2] if name.endswith("_j") else name


def reiki_honbun_filename(source_file: str) -> str:
    stem = reiki_source_file_stem(source_file)
    return f"{stem}.html" if stem else ""


def derive_reiki_honbun_source_url(source_url: str, source_file: str) -> str:
    filename = reiki_honbun_filename(source_file)
    source_url = clean_source_url(source_url)
    if source_url == "" or filename == "":
        return ""
    parts = urlsplit(source_url)
    path = parts.path or "/"
    lower_path = path.lower()
    if "/reiki_honbun/" in lower_path:
        base_path = path[: lower_path.find("/reiki_honbun/") + 1]
    elif "/reiki_taikei/" in lower_path:
        base_path = path[: lower_path.find("/reiki_taikei/") + 1]
    elif lower_path.endswith(("/reiki_menu.html", "/reiki_menu.htm", "/index.html", "/index.htm")):
        base_path = path.rsplit("/", 1)[0] + "/"
    elif path.endswith("/"):
        base_path = path
    else:
        base_path = path.rsplit("/", 1)[0] + "/"
    return clean_source_url(urlunsplit((parts.scheme or "https", parts.netloc, base_path + "reiki_honbun/" + filename, "", "")))


def d1_law_base_url(source_url: str) -> str:
    source_url = clean_source_url(source_url)
    if source_url == "":
        return ""
    parts = urlsplit(source_url)
    path = parts.path or "/"
    lower_path = path.lower()
    marker = "/d1w_reiki/"
    marker_index = lower_path.find(marker)
    if marker_index >= 0:
        base_path = path[: marker_index + len(marker)]
    elif D1_OPENSEARCH_INIT_PATH_RE.search(path or "") is not None:
        return ""
    elif lower_path.endswith(("/reiki.html", "/reiki.htm", "/reiki_menu.html", "/reiki_menu.htm", "/index.html", "/index.htm")):
        base_path = path.rsplit("/", 1)[0] + "/"
    else:
        return ""
    return clean_source_url(urlunsplit((parts.scheme or "https", parts.netloc, base_path, "", "")))


def derive_d1_law_source_url(source_url: str, source_file: str) -> str:
    base_url = d1_law_base_url(source_url)
    code = reiki_source_file_stem(source_file)
    filename = reiki_source_file_name(source_file)
    if base_url == "" or code == "":
        return ""
    if filename == "" or not filename.lower().endswith((".html", ".htm")):
        filename = f"{code}_j.html"
    return clean_source_url(base_url.rstrip("/") + f"/{code}/{filename}")


def derive_reiki_source_url(target: dict[str, Any] | None, source_file: str) -> str:
    target = target if isinstance(target, dict) else {}
    source_file = str(source_file or "").strip()
    if source_file == "":
        return ""
    system_type = normalize_space(str(target.get("system_type", "")).strip())
    target_source_url = clean_source_url(target.get("source_url")) or clean_source_url(target.get("entry_url"))
    if target_source_url == "":
        return ""
    if system_type in TAIKEI_LIKE_SYSTEMS:
        return derive_reiki_honbun_source_url(target_source_url, source_file)
    if system_type == "d1-law":
        return derive_d1_law_source_url(target_source_url, source_file)
    return ""


def build_reiki_record(
    key: str,
    html_path: Path,
    markdown_path: Path | None,
    manifest: dict[str, Any] | None,
    prefixes: list[str],
    target: dict[str, Any] | None = None,
    *,
    strict: bool = False,
) -> dict[str, Any] | None:
    html_content = read_text_auto(html_path)
    content_text = html_to_text(html_content)
    if content_text == "" and markdown_path is not None and markdown_path.exists():
        content_text = markdown_to_text(read_text_auto(markdown_path))
    if content_text == "":
        return None
    manifest = manifest if isinstance(manifest, dict) else {}
    fallback_title = normalize_space(str(manifest.get("title", "")).strip()) or Path(key).name
    title = normalize_space(extract_title_from_html(html_content, fallback_title))
    if title == "":
        title = Path(key).name
    number = normalize_space(
        extract_number_from_html(html_content)
        or decode_html_text(manifest.get("number", ""))
    )
    document_type = detect_document_type(title, number)
    taxonomy_path = normalize_space(str(manifest.get("taxonomy_path", "")).strip())
    source_file = normalize_source_file_value(manifest.get("source_file") or manifest.get("stored_source_file") or "")
    if source_file == "":
        source_file = reiki_source_file_from_key(key)
    source_url = (
        clean_source_url(manifest.get("detail_url"))
        or clean_source_url(manifest.get("source_url"))
        or derive_reiki_source_url(target, source_file)
    )
    return {
        "filename": key,
        "title": title,
        "number": number,
        "sortable_kana": normalize_kana(title, prefixes),
        "document_type": document_type,
        "enactment_date": normalize_space(extract_date_from_html(html_content) or str(manifest.get("enactment_date", "")).strip()),
        "updated_at": record_updated_at(html_path, markdown_path),
        "source_url": source_url,
        "source_file": source_file,
        "taxonomy_path": taxonomy_path,
        "taxonomy_paths": join_strings(manifest.get("taxonomy_paths", [])),
        "content_text": content_text,
        "content_length": len(content_text),
        "title_terms": terms_text(title),
        "content_terms": terms_text(content_text),
        "taxonomy_terms": terms_text(taxonomy_path),
    }
