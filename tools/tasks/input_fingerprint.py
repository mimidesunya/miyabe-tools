"""スクレイピング入力と公開済み世代の対応を判定する。"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from tools.gijiroku import crawl_policy
from tools.reiki import reiki_targets


FINGERPRINT_VERSION = 1
LEGACY_SCRAPER_GENERATION = 1
DEFAULT_SCRAPER_GENERATIONS = {"minutes": 1, "reiki": 1}


def normalize_doc_type(doc_type: object) -> str:
    normalized = str(doc_type or "").strip().casefold()
    if normalized in {"minutes", "gijiroku"}:
        return "minutes"
    if normalized == "reiki":
        return "reiki"
    raise ValueError(f"unsupported document type: {doc_type!r}")


def configured_scraper_generation(doc_type: object) -> int:
    normalized = normalize_doc_type(doc_type)
    env_name = f"MIYABE_{normalized.upper()}_SCRAPER_GENERATION"
    try:
        generation = int(str(os.getenv(env_name, DEFAULT_SCRAPER_GENERATIONS[normalized])).strip())
    except (TypeError, ValueError):
        generation = DEFAULT_SCRAPER_GENERATIONS[normalized]
    return max(1, generation)


def _source_url(target: dict[str, Any]) -> str:
    return str(target.get("source_url") or target.get("url") or "").strip()


def _minutes_payload(target: dict[str, Any]) -> dict[str, Any]:
    source_url = _source_url(target)
    system_type = crawl_policy.canonical_system_type(
        str(target.get("system_family") or target.get("system_type") or "").strip().casefold()
    )
    policy_row = {"url": source_url, "system_type": system_type}
    return {
        "source_url": source_url,
        "system_type": system_type,
        "required_urls": crawl_policy.required_crawl_urls(policy_row),
        # 必須URLを導く規則が変わった場合も、入力世代を同じにしない。
        "crawl_policy_version": crawl_policy.POLICY_VERSION,
    }


def _reiki_entry_url(target: dict[str, Any], system_type: str, source_url: str) -> str:
    explicit = str(target.get("entry_url") or "").strip()
    if explicit:
        return explicit
    if system_type in reiki_targets.TAIKEI_LIKE_SYSTEMS:
        return reiki_targets.derive_taikei_entry_url(source_url)
    return source_url


def _reiki_payload(target: dict[str, Any]) -> dict[str, Any]:
    source_url = _source_url(target)
    system_type = str(target.get("system_type") or "").strip().casefold()
    return {
        "source_url": source_url,
        "system_type": system_type,
        "required_urls": list(
            dict.fromkeys([source_url, _reiki_entry_url(target, system_type, source_url)])
        ),
    }


def input_fingerprint(
    doc_type: object,
    target: dict[str, Any],
    *,
    scraper_generation: int | None = None,
) -> str:
    """URL・正規化した取得方式・必要URL・スクレイパ世代を一つのhashにする。"""
    normalized = normalize_doc_type(doc_type)
    payload = _minutes_payload(target) if normalized == "minutes" else _reiki_payload(target)
    payload.update(
        {
            "fingerprint_version": FINGERPRINT_VERSION,
            "doc_type": normalized,
            "scraper_generation": max(
                1,
                int(scraper_generation)
                if scraper_generation is not None
                else configured_scraper_generation(normalized),
            ),
        }
    )
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


# 直した取得器を、失敗の待ちに関わらず試すための印。
#
# 失敗した自治体は最長 7 日待つ。登録の URL を直すと待ちは消えるが、取得器の
# コードを直しても消えなかった。2026-12-24 の朝に dbsr.py を直した鳥取県・
# 国分寺市・鹿児島県は、直す前の失敗の待ちが残り、直しが効くかを年末まで
# 試せない形だった。走らせた取得器のファイルとその中身の印を結果に残し、
# 中身が変わっていれば待たない。試し直せば新しい印が付くので、繰り返さない。
SCRAPER_CODE_KEYS = ("scraper_script", "scraper_digest")
_PYTHON_IMPORT_RE = re.compile(
    r"^[ \t]*(?:from[ \t]+([\w.]+)[ \t]+import[ \t]+([\w, \t]+)|import[ \t]+([\w.]+))", re.MULTILINE
)


def _script_files(path: Path, root: Path) -> list[Path]:
    """取得器と、それが直接読む自前の部品。部品の側を直したときも分かるように数える。"""
    files = [path]
    if path.suffix == ".py":
        folders = (path.parent, path.parent.parent, root / "tools", root)
        for package, members, module in _PYTHON_IMPORT_RE.findall(path.read_text(encoding="utf-8")):
            names = [module] if module else [package, *(f"{package}.{name.split()[0]}" for name in members.split(",") if name.split())]
            for name in names:
                parts = name.replace(".", "/") + ".py"
                found = next((folder / parts for folder in folders if (folder / parts).is_file()), None)
                if found is not None and found not in files:
                    files.append(found)
    return files


def _script_digest(path: Path, root: Path) -> str:
    digest = hashlib.sha256()
    for file in _script_files(path, root):
        # 改行の違い（手元は CRLF、本番は LF）で別物にしない。
        digest.update(file.name.encode("utf-8") + b"\0" + file.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()[:16]


def scraper_code(command: list[str], root: Path) -> dict[str, str]:
    """起動するコマンドから、取得器のファイル（root からの相対）と中身の印を返す。無ければ空。"""
    for part in command[1:]:
        text = str(part)
        if text.startswith("-") or not text.endswith((".py", ".php")):
            continue
        path = Path(text) if Path(text).is_absolute() else root / text
        try:
            relative = path.resolve().relative_to(root.resolve()).as_posix()
            return dict(zip(SCRAPER_CODE_KEYS, (relative, _script_digest(path, root))))
        except (OSError, ValueError):
            return {}
    return {}


def scraper_code_changed(item: dict[str, Any], root: Path) -> bool:
    """その結果を出した取得器のコードが、いまは変わっているか。印の無い古い結果は変わっていない扱い。"""
    script, digest = (str(item.get(key) or "").strip() for key in SCRAPER_CODE_KEYS)
    if not script or not digest:
        return False
    try:
        path = (root / script).resolve()
        path.relative_to(root.resolve())
        return _script_digest(path, root) != digest
    except (OSError, ValueError):
        # 取得器のファイルが無くなった。系統が変わったなら入力の印の方で分かる。
        return False


# 索引を「まだ載っていない」と読むのはこの値のときだけ。
#
# `queued` は別キューへ投げた直後という意味で、失敗ではない。これを未公開と
# 読むと、取得が終わった自治体が毎回 30 日を待たずに選び直され、**全国が
# 毎周期やり直しになる**（本番の記録では会議録 186 件・例規 27 件が
# この値のまま残っていた）。索引が落ちたときに投げ直すのは
# `tools/tasks/index_outbox.py` の役目で、取得のやり直しではない。
UNPUBLISHED_INDEX_STATUSES = {"failed"}


def fingerprint_matches_published(
    doc_type: object,
    target: dict[str, Any],
    item: dict[str, Any],
) -> bool:
    """成功確認済みitemが、現在の入力と同じ世代を公開したかを返す。"""
    index_status = str(item.get("index_status") or "").strip().lower()
    if index_status in UNPUBLISHED_INDEX_STATUSES:
        return False

    return fingerprint_matches_observed_input(doc_type, target, item)


def fingerprint_matches_observed_input(
    doc_type: object,
    target: dict[str, Any],
    item: dict[str, Any],
) -> bool:
    """成功・失敗を問わず、その試行が使った入力世代との一致だけを返す。"""

    expected = input_fingerprint(doc_type, target)
    observed = str(item.get("scrape_input_fingerprint") or item.get("input_fingerprint") or "").strip()
    if observed:
        return observed == expected

    # fingerprint導入前の全自治体を一斉に再取得しない。旧item自身のURL/typeを
    # 世代1として再計算すれば、導入前でもregistry差分だけは検出できる。
    legacy_source = _source_url(item)
    legacy_system = str(item.get("system_type") or "").strip()
    if not legacy_source or not legacy_system:
        return False
    legacy = input_fingerprint(
        doc_type,
        item,
        scraper_generation=LEGACY_SCRAPER_GENERATION,
    )
    return legacy == expected
