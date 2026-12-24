"""会議録・例規集バッチで共有する鮮度メタデータ処理。

バッチスケジューラは、直近で正常取得できた自治体をしばらくスキップできるか
判断するためにこの情報を使う。鮮度日は保存済み成果物から推定し、判定だけの
ためにリモートページを取りに行かないことで、対象選定を軽く静かに保つ。
"""

from __future__ import annotations

import gzip
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any


TOKYO = timezone(timedelta(hours=9))
FRESHNESS_SKIP_DAYS = 30
CHECK_INTERVAL_HOURS = 24

ERA_BASE_YEAR = {
    "明治": 1867,
    "大正": 1911,
    "昭和": 1925,
    "平成": 1988,
    "令和": 2018,
}

_ZENKAKU_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")
_ISO_DATE_RE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_WAREKI_DATE_RE = re.compile(r"(明治|大正|昭和|平成|令和)\s*([0-9０-９元]+)年\s*([0-9０-９]+)月\s*([0-9０-９]+)日")
_STATUS_CACHE: dict[str, dict[str, Any]] = {}


def now_tokyo() -> datetime:
    return datetime.now(TOKYO)


def today_tokyo() -> date:
    return now_tokyo().date()


def _ascii_digits(value: str) -> str:
    return str(value).translate(_ZENKAKU_DIGITS)


def _japanese_year(value: str) -> int | None:
    raw = _ascii_digits(value).strip()
    if raw == "元":
        return 1
    if raw.isdigit():
        return int(raw)
    return None


def normalize_date_text(value: Any) -> str:
    text = _ascii_digits(str(value or "")).strip()
    if text == "":
        return ""

    iso = _ISO_DATE_RE.search(text)
    if iso:
        year = int(iso.group(1))
        month = max(1, int(iso.group(2)))
        day = max(1, int(iso.group(3)))
        if month > 12 or day > 31:
            return ""
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return ""

    wareki = _WAREKI_DATE_RE.search(text)
    if wareki:
        year = _japanese_year(wareki.group(2))
        if year is None:
            return ""
        base = ERA_BASE_YEAR.get(wareki.group(1))
        if base is None:
            return ""
        try:
            return date(base + year, int(_ascii_digits(wareki.group(3))), int(_ascii_digits(wareki.group(4)))).isoformat()
        except ValueError:
            return ""

    return ""


def parse_date(value: Any) -> date | None:
    normalized = normalize_date_text(value)
    if normalized == "":
        return None
    try:
        return date.fromisoformat(normalized)
    except ValueError:
        return None


def parse_datetime_text(value: Any) -> datetime | None:
    text = _ascii_digits(str(value or "")).strip()
    if text == "":
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S"):
        try:
            parsed = datetime.strptime(text, fmt)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=TOKYO)
            return parsed.astimezone(TOKYO)
        except ValueError:
            continue
    return None


def read_json_maybe_gzip(path: Path) -> Any:
    candidates = [path]
    if path.suffix.lower() == ".gz":
        candidates.append(path.with_suffix(""))
    else:
        candidates.append(path.with_name(path.name + ".gz"))
    for candidate in candidates:
        try:
            raw = candidate.read_bytes()
            if candidate.suffix.lower() == ".gz":
                raw = gzip.decompress(raw)
            return json.loads(raw.decode("utf-8"))
        except Exception:
            continue
    return None


def max_normalized_date(values: list[Any], *, not_after: date | None = None) -> str:
    dates = [parsed for parsed in (parse_date(value) for value in values) if parsed is not None]
    if not_after is not None:
        dates = [parsed for parsed in dates if parsed <= not_after]
    return max(dates).isoformat() if dates else ""


def status_item(task_name: str, slug: str) -> dict[str, Any]:
    path = Path(__file__).resolve().parents[1] / "data" / "background_tasks" / f"{task_name}.json"
    if task_name in _STATUS_CACHE:
        payload = _STATUS_CACHE[task_name]
    else:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        _STATUS_CACHE[task_name] = payload
    item = payload.get("items", {}).get(slug) if isinstance(payload, dict) else None
    return item if isinstance(item, dict) else {}


def existing_last_checked_at(task_name: str, slug: str) -> str:
    # 成功 snapshot より実行中 state を優先する。
    # 失敗で終わった試行でも、最後に相手へ接続した時刻としては live state の方が新しい。
    for candidate_task in (task_name, f"{task_name}_snapshot"):
        item = status_item(candidate_task, slug)
        value = str(item.get("last_checked_at") or "").strip()
        if value:
            return value
        if str(item.get("status") or "").strip() in {"done", "ok", "snapshot"}:
            value = str(item.get("finished_at") or item.get("updated_at") or "").strip()
            if value:
                return value
    return ""


def recorded_freshness_date(task_name: str, slug: str) -> str:
    """前に記録した「持っている中でいちばん新しい文書の日付」。"""
    if slug == "":
        return ""
    values = [
        str(status_item(candidate_task, slug).get("freshness_date") or "").strip()
        for candidate_task in (task_name, f"{task_name}_snapshot")
    ]
    return max_normalized_date([value for value in values if value])


def gijiroku_target_freshness(target: dict[str, Any]) -> dict[str, str]:
    state_path = Path(str(target.get("work_dir") or "")) / "scrape_state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        state = {}
    # 前に記録した日付。これより古い日付は出さない。
    # plan_summary は**その実行が計画した分**の最大日でしかない。途中で
    # エラーになって古い年しか計画しなかった実行があると、持っている
    # いちばん新しい文書より古い日付に置き換わる（仙台市が 2026-02-17 の
    # 文書を検索できるのに 1991-01-14 と表示されていた）。
    candidates: list[Any] = [recorded_freshness_date("gijiroku", str(target.get("slug") or "").strip())]
    # まだ開かれていない会議の会議録は無い。題名の「令和９年度重要事業要望書」などから読んだ
    # 先の日付（にかほ市は 5018 年）を最新日付にすると、以後ずっと直らない。
    today = today_tokyo()

    summary = state.get("plan_summary") if isinstance(state, dict) else None
    if isinstance(summary, dict):
        candidates.append(normalize_date_text(summary.get("date_max")))

    if not max_normalized_date(candidates, not_after=today):
        # 計画にも記録にも無いときだけ、索引を読み直す（重い）。
        rows = read_json_maybe_gzip(Path(str(target.get("index_json_path") or "")))
        if isinstance(rows, list):
            try:
                import gijiroku_planning
            except Exception:
                gijiroku_planning = None
            for row in rows:
                if not isinstance(row, dict):
                    continue
                candidates.append(row.get("held_on"))
                candidates.append(row.get("sort_date"))
                if gijiroku_planning is not None:
                    try:
                        candidates.append(gijiroku_planning.infer_sort_date(row))
                    except Exception:
                        pass

    date_max = max_normalized_date(candidates, not_after=today)
    if date_max:
        return {"freshness_date": date_max, "freshness_basis": "latest_document"}

    return {"freshness_date": "", "freshness_basis": ""}


def reiki_target_freshness(target: dict[str, Any]) -> dict[str, str]:
    manifest_path = Path(str(target.get("work_root") or "")) / "source_manifest.json"
    records = read_json_maybe_gzip(manifest_path)
    if not isinstance(records, list):
        return {"freshness_date": "", "freshness_basis": ""}

    catalog_values: list[Any] = []
    document_values: list[Any] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        catalog_values.append(record.get("catalog_content_current"))
        document_values.extend([
            record.get("enactment_date"),
            record.get("promulgated_on"),
            record.get("date"),
            record.get("updated_at"),
        ])

    catalog_date = max_normalized_date(catalog_values)
    if catalog_date:
        return {"freshness_date": catalog_date, "freshness_basis": "content_current"}

    document_date = max_normalized_date(document_values)
    if document_date:
        return {"freshness_date": document_date, "freshness_basis": "latest_document"}

    return {"freshness_date": "", "freshness_basis": ""}


def target_freshness(task_name: str, target: dict[str, Any]) -> dict[str, str]:
    slug = str(target.get("slug") or "").strip()
    for candidate_task in (task_name, f"{task_name}_snapshot"):
        item = status_item(candidate_task, slug)
        cached_date = str(item.get("freshness_date") or "").strip()
        if cached_date:
            return {
                "freshness_date": cached_date,
                "freshness_basis": str(item.get("freshness_basis") or "").strip(),
                "last_checked_at": existing_last_checked_at(task_name, slug),
            }

    if task_name == "gijiroku":
        info = gijiroku_target_freshness(target)
    elif task_name == "reiki":
        info = reiki_target_freshness(target)
    else:
        info = {"freshness_date": "", "freshness_basis": ""}
    info["last_checked_at"] = existing_last_checked_at(task_name, slug)
    return info


def attach_target_freshness(task_name: str, target: dict[str, Any]) -> dict[str, Any]:
    target.update(target_freshness(task_name, target))
    return target


def item_freshness(task_name: str, target: dict[str, Any]) -> dict[str, str]:
    slug = str(target.get("slug") or "").strip()
    item = status_item(task_name, slug)
    snapshot = status_item(f"{task_name}_snapshot", slug)
    return {
        "freshness_date": str(target.get("freshness_date") or item.get("freshness_date") or snapshot.get("freshness_date") or "").strip(),
        "freshness_basis": str(target.get("freshness_basis") or item.get("freshness_basis") or snapshot.get("freshness_basis") or "").strip(),
        "last_checked_at": str(target.get("last_checked_at") or item.get("last_checked_at") or snapshot.get("last_checked_at") or "").strip(),
    }


def update_check_skip_reason(task_name: str, target: dict[str, Any]) -> str:
    info = item_freshness(task_name, target)
    freshness = parse_date(info.get("freshness_date"))
    if freshness is not None and freshness >= today_tokyo() - timedelta(days=FRESHNESS_SKIP_DAYS):
        return "fresh"

    checked_at = parse_datetime_text(info.get("last_checked_at"))
    if checked_at is not None and now_tokyo() - checked_at < timedelta(hours=CHECK_INTERVAL_HOURS):
        return "recently_checked"

    return ""
