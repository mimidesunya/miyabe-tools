"""会議録の置き場が 2 か所に分かれている自治体の、2 つ目の置き場。

会議録検索を入れたあとも、それより前の会議録（常陸太田市・古殿町・大木町）や委員会の記録
（米子市）は自治体のサイトに残していることがある。登録簿（`assembly_minutes_system_urls.tsv`）は
1 自治体に 1 つの入口しか持てないので、片方しか集められていなかった。

2 つ目の入口は `assembly_minutes_second_sources.tsv` に書く。取得器はそのまま使い、環境変数
`MIYABE_MINUTES_SECOND_SOURCE=1` のときだけ、入口と保存先が入れ替わる。

- 記録（一覧・PDF・走査の状態）は `work/gijiroku/<自治体>/second_source/` に分ける。
  混ぜると、片方の一覧に無い会議録を「見失った」と数えて、縮みの見張りが止める。
- 本文は `downloads/_second/<年>/` に置く。索引は `downloads` の下を全部読むので、そのまま検索に出る。
"""

from __future__ import annotations

import csv
import os
from pathlib import Path

ENVIRONMENT = "MIYABE_MINUTES_SECOND_SOURCE"
SHELF = "_second"
WORK_NAME = "second_source"
REGISTRY = Path(__file__).resolve().parents[2] / "data" / "municipalities" / "assembly_minutes_second_sources.tsv"


def on_shelf(rel_path: str) -> bool:
    """`downloads` から見た置き場所が、2 つ目の置き場の棚の中か。"""
    return str(rel_path or "").split("/")[0] == SHELF


def is_enabled() -> bool:
    return os.environ.get(ENVIRONMENT, "").strip() == "1"


def load_rows(path: Path = REGISTRY) -> dict[str, dict[str, str]]:
    """自治体コードごとの 2 つ目の入口。会議録の一覧が何枚かに分かれていれば、`url` に空白で区切って並べる。"""
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle, delimiter="\t"))
    except FileNotFoundError:
        return {}
    return {str(row["jis_code"]).strip(): row for row in rows if str(row.get("url") or "").strip()}


def entry_urls(code: str) -> list[str]:
    return str(load_rows().get(code, {}).get("url") or "").split()


def second_target(target: dict, rows: dict[str, dict[str, str]] | None = None) -> dict | None:
    """1 つ目の置き場の対象から、2 つ目の置き場の対象を作る。登録が無ければ None。"""
    row = (load_rows() if rows is None else rows).get(str(target.get("code") or "").strip())
    if row is None:
        return None
    work_dir = Path(target["work_dir"]) / WORK_NAME
    url = str(row["url"]).split()[0]
    system_type = str(row.get("system_type") or "").strip()
    return {
        **target,
        "source_url": url,
        "base_url": "/".join(url.split("/")[:3]),
        "system_type": system_type,
        "system_family": system_type,
        "work_dir": work_dir,
        "downloads_dir": Path(target["downloads_dir"]) / SHELF,
        "index_json_path": work_dir / "meetings_index.json",
    }
