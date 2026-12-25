#!/usr/bin/env python3
"""会議録・例規集で共有するスクレイピング優先度計算。

どちらのバッチも、未完了を先に再開し、総数不明を実行対象に残し、
直近で成功した完了済みはスキップし、古くなった完了済みを再確認する。
分野ごとの差分は task 名、表示用 count field、追加の進捗取得元だけなので、
計算本体はこの 1 ファイルに集約する。
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import freshness_metadata
import shrink_confirmation
from tools.tasks import input_fingerprint as input_generation
from tools.tasks import status as batch_status

# 走査記録の読み方は 1 箇所に置く。ここで書き写すと、公開画面・監査・キューで
# 別々の答えを出すことになる（実際にそうなっていた）。
_GIJIROKU_TOOLS = Path(__file__).resolve().parents[1] / "gijiroku"
if str(_GIJIROKU_TOOLS) not in sys.path:
    sys.path.append(str(_GIJIROKU_TOOLS))
_REIKI_TOOLS = Path(__file__).resolve().parents[1] / "reiki"
if str(_REIKI_TOOLS) not in sys.path:
    sys.path.append(str(_REIKI_TOOLS))
try:
    from reiki_io import rate_limit_deferral as reiki_rate_limit_record
except Exception:
    def reiki_rate_limit_record(payload: Any) -> dict[str, Any] | None:
        # reiki_io.rate_limit_deferral と同じ規則。
        if not isinstance(payload, dict):
            return None
        record = payload.get("rate_limit")
        if not isinstance(record, dict) or record.get("deferred") is not True:
            return None
        started = str(payload.get("walk_started_at") or "")
        observed = str(payload.get("observed_at") or "")
        return None if started and started > observed else record

try:
    from reiki_io import effective_coverage_complete as reiki_coverage_complete
except Exception:
    def reiki_coverage_complete(payload: Any) -> bool:
        if not isinstance(payload, dict) or not payload.get("complete"):
            return False
        try:
            if int(payload.get("version") or 0) < 2:
                return False
        except (TypeError, ValueError):
            return False
        started = str(payload.get("walk_started_at") or "")
        observed = str(payload.get("observed_at") or "")
        return not (started and started > observed)

try:
    from gijiroku_storage import effective_walk_state
except Exception:  # 会議録の道具が無い環境でも優先度計算は動かす
    # 手抜きの代替を置くと、判定が二種類になって食い違う。
    # gijiroku_storage.effective_walk_state と同じ規則をそのまま書く。
    def effective_walk_state(payload: Any) -> str:
        if not isinstance(payload, dict) or not payload:
            return "unknown"
        try:
            if int(payload.get("rule_version") or 0) < 2:
                return "stale_rule"
        except (TypeError, ValueError):
            return "stale_rule"
        state = str(payload.get("state") or "").strip() or "unknown"
        started = str(payload.get("walk_started_at") or "")
        updated = str(payload.get("updated_at") or "")
        if state == "complete" and started and started > updated:
            return "rewalking"
        return state


# priority_score が大きいほど先に実行し、0 は今回のキューに載せない。
STOP_RETURN_CODES = {-15, -2, 130, 143}

# 取得漏れがごく一部だけの失敗は、通常巡回から永久に外す previous_failed ではなく
# incomplete として扱い、次回サイクルで残りを取りに行く。
# 1 文書の取得失敗で自治体全体が巡回対象から消えるのを避けるための許容量。
# 表示側は failed のままなので、部分収録であることは隠さない。
RESIDUAL_FAILURE_MAX_COUNT = 5
RESIDUAL_FAILURE_MAX_RATIO = 0.01
_TASK_STATUS_CACHE: dict[str, dict[str, Any]] = {}
ProgressReader = Callable[[dict[str, Any]], tuple[int, int]]
# (直近の走査を取得元の取りすぎの制限で止めたか, まだ待つならその理由)
DeferralReader = Callable[[dict[str, Any]], tuple[bool, str]]


# background_tasks JSON を読み、同じプロセス内ではキャッシュして使い回す。
def task_status(task_name: str) -> dict[str, Any]:
    if task_name in _TASK_STATUS_CACHE:
        return _TASK_STATUS_CACHE[task_name]
    # status.py と別の保存先を組み立てると、復旧ツールやテストが切り替えた正本を
    # 読まず、古い失敗を永久に保持し得る。同じ resolver を必ず使う。
    path = batch_status.status_path(task_name)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    _TASK_STATUS_CACHE[task_name] = payload
    return payload


# task state から自治体 1 件の item を取り出す。
def task_item(task_name: str, slug: str) -> dict[str, Any]:
    payload = task_status(task_name)
    item = payload.get("items", {}).get(slug)
    return item if isinstance(item, dict) else {}


# item の progress_current / progress_total を整数タプルにする。
def item_progress(item: dict[str, Any]) -> tuple[int, int]:
    try:
        current = max(0, int(item.get("progress_current")))
        total = max(0, int(item.get("progress_total")))
    except Exception:
        return 0, 0
    return current, total


# 取得済みが大半で、残りがごく一部だけの失敗かを判定する。
def residual_failure_only(item: dict[str, Any]) -> bool:
    current, total = item_progress(item)
    if total <= 0 or current <= 0 or current >= total:
        return False
    missing = total - current
    allowance = max(RESIDUAL_FAILURE_MAX_COUNT, int(total * RESIDUAL_FAILURE_MAX_RATIO))
    return missing <= allowance


# 前回結果が、停止ではなく実エラーで失敗した自治体かを判定する。
def previous_item_failed_with_error(task_name: str, slug: str) -> bool:
    item = task_item(task_name, slug)
    message = str(item.get("message", "")).strip()
    if message.startswith("停止"):
        return False
    if str(item.get("index_status") or "").strip() == "failed":
        return True
    if str(item.get("status", "")).strip() != "failed":
        return False
    if residual_failure_only(item):
        # 残り数件だけの取得漏れは incomplete として次回サイクルで拾う。
        return False
    try:
        returncode = int(item.get("returncode"))
    except Exception:
        return True
    return returncode not in STOP_RETURN_CODES


# 正常終了した item だけから、再取得スキップ判定に使える成功時刻を取り出す。
def successful_item_finished_at(item: dict[str, Any]) -> str:
    status = str(item.get("status") or "").strip()
    if status not in {"done", "ok", "snapshot"}:
        return ""
    try:
        returncode = int(item.get("returncode"))
    except Exception:
        return ""
    if returncode != 0:
        return ""
    if status == "snapshot":
        # snapshot は既存成果物から復元した state なので finished_at は空になる。
        # 実際の最終確認時刻である last_checked_at を優先し、古い成果物を
        # snapshot 作成時刻だけで「新しい」と誤判定しないようにする。
        return str(item.get("last_checked_at") or item.get("finished_at") or "").strip()
    return str(item.get("finished_at") or item.get("last_checked_at") or "").strip()


# 取り切れていない自治体を、前回と同じところで止まったまま何度も
# やり直さない。取り切れなかった区間（legal-square の上限に張り付いた葉、
# 前回より減った一覧）は、10 分後にやり直しても同じ結果になる。白浜町は
# 20 分かかる取得を 30 分おきに繰り返し、上富田町も同じだった。
# 進んだ（取れた件数が増えた）ならすぐ続ける。進まなかったなら 1 日置く。
INCOMPLETE_RETRY_SECONDS = 24 * 60 * 60


def _latest_finished_item(task_name: str, slug: str) -> dict[str, Any]:
    """前回の実行結果。実行中の state と成功 snapshot のうち新しい方。"""
    best: dict[str, Any] = {}
    best_at = ""
    for name in (task_name, f"{task_name}_snapshot"):
        item = task_item(name, slug)
        if str(item.get("status") or "") not in {"failed", "ok", "done", "snapshot"}:
            continue
        at = str(item.get("finished_at") or item.get("last_checked_at") or item.get("updated_at") or "")
        if at and at >= best_at:
            best, best_at = item, at
    return best


# 「前回の実行で進んだか」を、同じ物差しで比べるための控え。
#
# 以前は、いまの進捗（実行中 state・成功 snapshot・一覧ファイルの件数のうち
# 最大のもの）と、前回の実行記録の進捗（本文を取れた件数）を比べていた。
# 物差しが違うので、何も進んでいないのに毎回「進んだ」と判定され、同じ
# 自治体を 1 時間おきにやり直していた（2026-09-30 の本番で 14 自治体。
# 松崎町は 6 月の snapshot の 1,633 件と前回の 931 件を比べ、1 時間ごとに
# 1,634 件の PDF を取りに行っていた。各務原市は一覧の 3,228 件と本文の
# 1,620 件を比べていた）。
#
# 実行が終わったあと最初に判断したときの件数を控え、次の実行が終わったら
# その件数と比べる。どちらも同じ関数で数えた値なので、物差しは揃う。
INCOMPLETE_BASIS_SUFFIX = "_incomplete_basis"


def _incomplete_basis_path(task_name: str) -> Path:
    return batch_status.status_path(f"{task_name}{INCOMPLETE_BASIS_SUFFIX}")


def _load_incomplete_basis(task_name: str) -> dict[str, Any]:
    try:
        payload = json.loads(_incomplete_basis_path(task_name).read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _save_incomplete_basis(task_name: str, payload: dict[str, Any]) -> None:
    path = _incomplete_basis_path(task_name)
    # 名前を分けないと、同じ記録を書く別のプロセスと一時ファイルを取り合う（status.py と同じ）。
    temp_path = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        temp_path.replace(path)
    except Exception:
        # 控えが書けなくても、判断は従来の比べ方に戻るだけで止まりはしない。
        try:
            temp_path.unlink(missing_ok=True)
        except Exception:
            pass


def _progressed_since_previous_run(
    task_name: str, slug: str, finished_at: str, current_count: int
) -> bool | None:
    """直近の実行で件数が増えたか。前の控えが無ければ None。"""
    basis = _load_incomplete_basis(task_name)
    entry = basis.get(slug)
    if isinstance(entry, dict) and str(entry.get("finished_at") or "") == finished_at:
        # この実行については判断済み。同じ実行を自分自身と比べ直さない。
        verdict = entry.get("progressed")
        return verdict if isinstance(verdict, bool) else None
    previous_count = None
    if isinstance(entry, dict):
        try:
            previous_count = int(entry.get("count"))
        except (TypeError, ValueError):
            previous_count = None
    verdict = None if previous_count is None else int(current_count) > previous_count
    basis[slug] = {"finished_at": finished_at, "count": int(current_count), "progressed": verdict}
    _save_incomplete_basis(task_name, basis)
    return verdict


def incomplete_wait_reason(
    task_name: str, slug: str, current_count: int, target: dict[str, Any] | None = None
) -> str:
    """取り切れていないが、いまやり直しても進まないなら、その理由を返す。"""
    item = _latest_finished_item(task_name, slug)
    if not item:
        return ""
    if target is not None and not input_generation.fingerprint_matches_observed_input(task_name, target, item):
        # 失敗の待ちと同じく、台帳を直す前の入力での結果は持ち越さない。飯島町は
        # 古い入口で 0 件が続いたあと入口を差し替えたが、新しい入口を 1 日試せなかった。
        return ""
    if input_generation.scraper_code_changed(item, WORKSPACE_ROOT):
        return ""
    if str(item.get("message") or "").strip().startswith("停止"):
        return ""
    try:
        if int(item.get("returncode")) in STOP_RETURN_CODES:
            # 止められた実行は試行ではない。すぐ続ける。
            return ""
    except (TypeError, ValueError):
        pass
    finished_at = str(item.get("finished_at") or item.get("last_checked_at") or "")
    finished = freshness_metadata.parse_datetime_text(finished_at)
    if finished is None:
        return ""
    age = freshness_metadata.now_tokyo() - finished
    if age >= timedelta(seconds=INCOMPLETE_RETRY_SECONDS):
        return ""
    progressed = _progressed_since_previous_run(task_name, slug, finished_at, current_count)
    if progressed is None:
        # 控えが無い（初めて見る実行）。従来の比べ方で判断する。
        try:
            previous = int(item.get("progress_current") or 0)
        except (TypeError, ValueError):
            previous = 0
        progressed = int(current_count) > previous
    if progressed:
        # 前回より取れている。続きがあるのだから続ける。
        return ""
    return f"前回（{finished_at}）から進んでいないため待機"


# 失敗した自治体を自動で再試行するまでの待ち時間。
# すぐにやり直すと壊れた取得元を叩き続けるので間を置く。とはいえ間を置かないと
# 一度の失敗で永久に再取得されなくなる（実際に会議録 45・例規 6 自治体が
# 3 か月以上、巡回対象から外れたままだった）。
FAILED_RETRY_DAYS = 7
# 起動直後に落ちた失敗は、取得元を叩いていない（DNS・入口ページ・一時的な
# 応答なし）ことが多い。7 日待つと、能代市のように 2 秒で落ちた自治体が
# 一週間まるごと止まる。短い失敗は 1 日で試し直す。壊れた取得元でも
# 1 日 1 回の入口確認に留まる。
FAILED_QUICK_RETRY_DAYS = 1
FAILED_QUICK_RUN_SECONDS = 120

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]

# 前の巡回が時間の区切りで終わり、順番が回らなかった自治体の印（batch.defer_targets）。
CYCLE_DEFERRED_KEY = "cycle_deferred_at"
# 先に回す自治体に足す点。priority_score の group の差（10 億）より大きくする。
# 登録簿か取得器を直した自治体は、直しが効くかを早く知りたいので 1 番先に試す。
FIXED_INPUT_BOOST = 20_000_000_000
CYCLE_DEFERRED_BOOST = 10_000_000_000


def failure_is_retryable(finished_at: str, started_at: str = "") -> bool:
    """失敗から十分に時間が経っていれば、自動で 1 度やり直してよい。"""
    finished = freshness_metadata.parse_datetime_text(finished_at)
    if finished is None:
        # 呼び出し側が durable な観測時刻すら確定できなかった場合に、永久な
        # score=0 へ戻す方が危険なので fail-open にする。
        return True
    wait_days = FAILED_RETRY_DAYS
    started = freshness_metadata.parse_datetime_text(started_at)
    if started is not None and 0 <= (finished - started).total_seconds() <= FAILED_QUICK_RUN_SECONDS:
        wait_days = FAILED_QUICK_RETRY_DAYS
    return (freshness_metadata.now_tokyo() - finished) >= timedelta(days=wait_days)


def shrink_confirmation_pending(target: dict[str, Any], failed_at: str = "") -> bool:
    """縮みの確定を待っていて、次の観測を数えられる時刻になったか。

    縮みのガードで止まった実行は失敗になるが、確定には日をまたいだ観測が
    3 回要る。失敗の待ち（7 日）に乗せると、確定まで 2 週間かかる
    （2026-10-09 に村上市・幸田町・高浜市などが 1/3 回目で 7 日待ちになっていた）。
    観測が途中の自治体は、観測の最短間隔がたてばやり直す。

    数えられる時刻になってから試して（failed_at）、それでも観測が増えていなければ、
    その失敗は縮みの観測にならない形（0 件で返って一覧を書かない等）だった。
    待つ観測は来ないので、ふつうの失敗の待ちに戻す。飯島町は入口が 404 になって
    0 件が続き、観測が 10-18 の 1 回目のまま、4 日間 11 分おきにやり直していた。
    """
    index_json = str(target.get("index_json_path") or "").strip()
    if not index_json:
        return False
    payload = shrink_confirmation.load_observation(shrink_confirmation.observation_path(Path(index_json)))
    try:
        seen = int(payload.get("seen") or 0)
    except (TypeError, ValueError):
        return False
    if seen <= 0 or seen >= shrink_confirmation.DEFAULT_REQUIRED_RUNS:
        return False
    last_seen = shrink_confirmation.parse_time(str(payload.get("last_seen") or ""))
    if last_seen is None:
        return False
    countable_from = last_seen + timedelta(hours=shrink_confirmation.DEFAULT_MIN_INTERVAL_HOURS)
    failed = freshness_metadata.parse_datetime_text(failed_at)
    if failed is not None and failed >= countable_from:
        return False
    return freshness_metadata.now_tokyo() >= countable_from


def _valid_failure_time(value: object) -> str:
    """待ち時間の基準にできる、現在以前の時刻だけを返す。"""
    text = str(value or "").strip()
    parsed = freshness_metadata.parse_datetime_text(text)
    if parsed is None or parsed > freshness_metadata.now_tokyo():
        # 未来時刻を採用すると、時計ずれや壊れた移行値ひとつで永久待ちになる。
        return ""
    return text


def _persist_failure_observation(
    task_name: str,
    slug: str,
    item: dict[str, Any],
    observed_at: str,
    basis: str,
) -> bool:
    """初回に採った代替時刻を、以後動かない item field として固定する。"""
    state = batch_status.read_state(task_name)
    items = state.get("items") if isinstance(state, dict) else None
    stored = items.get(slug) if isinstance(items, dict) else None
    if not isinstance(stored, dict):
        return False

    existing = _valid_failure_time(stored.get("failure_observed_at"))
    if existing:
        item["failure_observed_at"] = existing
        item["failure_observed_basis"] = str(stored.get("failure_observed_basis") or "first_observed")
        return True

    stored["failure_observed_at"] = observed_at
    stored["failure_observed_basis"] = basis
    item["failure_observed_at"] = observed_at
    item["failure_observed_basis"] = basis
    batch_status.write_state(task_name, state)

    # write_state は運用継続のため例外を握る。読み戻して確認できなければ、
    # 次回も now を採り直して永久待ちになるので呼び出し側を fail-open にする。
    persisted = batch_status.read_state(task_name)
    persisted_items = persisted.get("items") if isinstance(persisted, dict) else None
    persisted_item = persisted_items.get(slug) if isinstance(persisted_items, dict) else None
    if not isinstance(persisted_item, dict):
        return False
    if _valid_failure_time(persisted_item.get("failure_observed_at")) != observed_at:
        return False
    _TASK_STATUS_CACHE[task_name] = persisted
    return True


def failure_reference_time(task_name: str, slug: str, item: dict[str, Any]) -> str:
    """欠けた finished_at に代わる、durable な失敗観測時刻を返す。"""
    for key in ("finished_at", "updated_at", "last_checked_at", "failure_observed_at"):
        candidate = _valid_failure_time(item.get(key))
        if candidate:
            return candidate

    path = batch_status.status_path(task_name)
    try:
        observed_at = batch_status.format_timestamp_text(path.stat().st_mtime)
        basis = "state_mtime"
    except OSError:
        observed_at = batch_status.now_text()
        basis = "first_observed"
    if not _valid_failure_time(observed_at):
        observed_at = batch_status.now_text()
        basis = "first_observed"

    if _persist_failure_observation(task_name, slug, item, observed_at, basis):
        return observed_at
    return ""


# 取得完了かつ 30 日以内に成功していれば、今回の scrape 対象から外せるか判定する。
def recently_completed_successfully(
    task_name: str,
    slug: str,
    current_count: int,
    total_count: int,
    target: dict[str, Any],
) -> tuple[bool, str]:
    if total_count <= 0 or current_count != total_count:
        return False, ""

    fallback_finished_at = ""
    for candidate_task_name in [task_name, f"{task_name}_snapshot"]:
        candidate_item = task_item(candidate_task_name, slug)
        candidate_current, candidate_total = item_progress(candidate_item)
        if (candidate_current, candidate_total) != (current_count, total_count):
            # 以前の件数上限付き実行（例: 25/25）の成功時刻を、後から判明した
            # 全件数（例: 1675/1675）の成功時刻として流用しない。
            continue
        if not input_generation.fingerprint_matches_published(task_name, target, candidate_item):
            # 件数と時刻が同じでも、URLや取得方式を直した後の成功証明にはならない。
            continue
        finished_at = successful_item_finished_at(candidate_item)
        if finished_at and not fallback_finished_at:
            fallback_finished_at = finished_at
        finished = freshness_metadata.parse_datetime_text(finished_at)
        if finished is None:
            continue

        age = freshness_metadata.now_tokyo() - finished
        if age < timedelta(days=freshness_metadata.FRESHNESS_SKIP_DAYS):
            return True, finished_at

    return False, fallback_finished_at


# 優先度グループと進捗から、priority queue 用の数値スコアを作る。
def priority_score(
    *,
    priority_group: int,
    progress_ratio: float,
    current_count: int,
    freshness_date,
    last_checked_at: str,
) -> int:
    # group 1: 取得未完了、group 2: 総数不明、group 3: 完了済みだが再確認対象。
    # group 4 は 30 日以内に正常完了しているため、score=0 でスキップする。
    if priority_group >= 4:
        return 0

    base_by_group = {
        1: 3_000_000_000,
        2: 2_000_000_000,
        3: 1_000_000_000,
    }
    score = base_by_group.get(priority_group, 0)

    if priority_group == 1:
        score += int(progress_ratio * 1_000_000)
        score += min(current_count, 999_999)
    elif priority_group == 3:
        today = freshness_metadata.today_tokyo()
        if freshness_date is not None:
            score += max(0, min((today - freshness_date).days, 99_999))
        if not last_checked_at:
            score += 10_000

    return score


# 会議録の scrape_state.json など、task state 以外の進捗候補を読むための標準 reader。
def scrape_state_progress(target: dict[str, Any]) -> tuple[int, int]:
    work_dir = Path(target.get("work_dir", ""))
    state_path = work_dir / "scrape_state.json"
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    validation = payload.get("validation")
    if isinstance(validation, dict) and str(validation.get("mode") or "") == "classified_scrape_result":
        current_count, total_count = item_progress(validation)
    else:
        current_count, total_count = item_progress(payload)

    # 走査の記録は source_coverage.json を見る。scrape_state.json は実行の頭で
    # 消されるので、殺された実行のあとはここが空になり、再投入の判断ができない。
    source_coverage = payload.get("source_coverage")
    try:
        durable = json.loads((work_dir / "source_coverage.json").read_text(encoding="utf-8"))
    except Exception:
        durable = None
    if isinstance(durable, dict) and durable:
        if not isinstance(source_coverage, dict) or str(
            source_coverage.get("updated_at") or ""
        ) <= str(durable.get("updated_at") or ""):
            source_coverage = durable
    walk_state = effective_walk_state(source_coverage)
    if (
        isinstance(source_coverage, dict)
        and str(source_coverage.get("mode") or "") == "source_discovery_coverage"
        and walk_state
        in {
            "partial_planned",
            "partial_limit",
            "partial_error",
            "partial_recent_only",
            # 一覧が長すぎて制限時間で降りた。続きから歩けるので、
            # 30 日の間隔を待たずに次のサイクルへ戻す。
            "partial_time",
            # 歩き直しの途中で死んだ、古い規則で書かれた、のどちらも
            # 取り切れた証拠にはならない。
            "rewalking",
            "stale_rule",
        }
    ):
        # 件数上限や一覧ページの失敗がある実行を「25/25 完了」のように扱わない。
        # 進捗が読めなくても、走査が未完了なら再投入したい。
        # 直近分の一覧しか出ない取得元（partial_recent_only）も同じ扱いにする。
        # 既存 snapshot よりこの incomplete 候補が優先され、次回バッチへ再投入される。
        return current_count, max(total_count, current_count + 1)

    system_family = str(target.get("system_family") or target.get("system_type") or "").strip()
    has_explicit_coverage = (
        isinstance(source_coverage, dict)
        and str(source_coverage.get("mode") or "") == "source_discovery_coverage"
        and walk_state == "complete"
    )
    # 走査記録を書く系統。書くようにした分だけここに足す。書かない系統を
    # 入れると、記録が無いまま永久に未完了として再投入し続けることになる。
    RECORDS_WALK = {
        "dbsr",
        "db-search",
        "kaigiroku-indexphp",
        "kaigiroku.net",
        "gijiroku.com",
        "voices",
        "kensakusystem",
        "独自",
        "static-kaigiroku-dir",
        "kami-city-pdf",
        "site-gikai-pdf",
        "amivoice",
        "msearch",
        "shizuoka-notes",
        "chuo-kugikai",
        "nakano-kugikai",
        "echizen-search",
        "yoshinogawa-asp",
        "izumi-cake",
        "oumu-dbpocket",
        "kin-jsp",
        "voicetechno",
        "iwate-kengikai",
        "tonami-kaigiroku",
        "yawatahama-gikai",
        "kochi-gijiroku",
        "frame-kaigiroku",
        "zenbun-kaigiroku",
    }
    if system_family in RECORDS_WALK and not has_explicit_coverage:
        # 走査の記録を書く系統なのに complete が無いなら、まだ歩き切れていない。
        # 保存件数と検索件数が一致していても、取得元の全一覧を走査した記録が
        # なければ meetings_index の件数を使って未完了候補にし、上限なしの
        # 再走査で complete/partial_error を確定させる。
        # kaigiroku.net と gijiroku.com も記録を書くようになったので、
        # 殺された再走査がキューに戻らないまま完了扱いになるのを防ぐ。
        try:
            index_payload = json.loads(Path(str(target.get("index_json_path") or "")).read_text(encoding="utf-8"))
            if isinstance(index_payload, list):
                current_count = max(current_count, len(index_payload))
        except Exception:
            pass
        if current_count > 0:
            return current_count, max(total_count, current_count + 1)
    return current_count, total_count


def reiki_coverage_progress(target: dict[str, Any]) -> tuple[int, int]:
    """例規の走査記録から、取り切れたかどうかを進捗として返す。

    例規のスクレイパは取り切れなくても `n/n` で正常終了する。進捗だけを
    見ていると、取り切れなかった区間が残っていてもキューは完了と読む。
    会議録で塞いだのと同じ穴が、例規側に残っていた。
    """
    # 例規の target は work_dir ではなく work_root を持つ。
    # 間違えると常に (0, 0) を返し、この判定は何もしないことになる。
    work_root = Path(str(target.get("work_root") or target.get("work_dir") or ""))
    try:
        payload = json.loads((work_root / "source_coverage.json").read_text(encoding="utf-8"))
    except Exception:
        return 0, 0
    if not isinstance(payload, dict) or not payload:
        return 0, 0
    if not payload.get("declares", True):
        # 取得元に母数の概念が無い（目録型）。ここでは判断しない。
        return 0, 0
    try:
        collected = max(0, int(payload.get("collected") or 0))
    except (TypeError, ValueError):
        collected = 0
    # 判定は helper に任せる。ここで書き写すと、版や歩き直しの規則が
    # 増えたときに片方だけ古くなる。
    if reiki_coverage_complete(payload):
        return collected, collected
    # 取り切れていない。完了より必ず小さい母数にして、次回へ回す。
    return collected, collected + 1


def reiki_rate_limit_deferral(target: dict[str, Any], *, now: float | None = None) -> tuple[bool, str]:
    """例規の直近の走査を、取得元の取りすぎの制限（HTTP 429）かメンテナンスで途中で止めたか。

    止めた走査は失敗ではなく「後で取り直す」（legal_square.py）。取得元が
    求めた待ち（記録の retry_at、epoch 秒）までは待たせ、過ぎたら取り切れて
    いない自治体として、ふつうの 24 時間の待ち（incomplete_wait_reason）を
    かけずに取り直す。止めた走査は件数が前回より減って見えるので、その待ちに
    かかると 1 日遅れる。
    """
    work_root = Path(str(target.get("work_root") or target.get("work_dir") or ""))
    try:
        payload = json.loads((work_root / "source_coverage.json").read_text(encoding="utf-8"))
    except Exception:
        return False, ""
    record = reiki_rate_limit_record(payload)
    if record is None:
        return False, ""
    try:
        retry_at = int(record.get("retry_at") or 0)
    except (TypeError, ValueError):
        retry_at = 0
    current = time.time() if now is None else now
    if retry_at > current:
        until = str(record.get("retry_at_text") or "").strip() or str(retry_at)
        why = "メンテナンス" if record.get("cause") == "maintenance" else "取りすぎの制限（HTTP 429）"
        return True, f"取得元の{why}で止めたため {until} まで待機"
    return True, ""


class PriorityCalculator:
    """分野ごとの差分だけを受け取り、共通の優先度計算 API を提供する。"""

    def __init__(
        self,
        task_name: str,
        *,
        count_field: str,
        extra_progress_reader: ProgressReader | None = None,
        deferral_reader: DeferralReader | None = None,
    ) -> None:
        self.task_name = str(task_name).strip()
        self.snapshot_task_name = f"{self.task_name}_snapshot"
        self.reflect_task_name = f"{self.task_name}_reflect"
        self.count_field = str(count_field).strip()
        self.extra_progress_reader = extra_progress_reader
        # 取得元の取りすぎの制限で止めた走査の待ち（例規だけ）。
        self.deferral_reader = deferral_reader
        # 同一プロセス内では slug ごとに 1 回だけ計算する。
        # バッチ起動時は選定・ソート・キュー投入の 3 箇所から呼ばれるが、
        # 実行順は起動時点の状態で固定する仕様なのでキャッシュしてよい。
        self._info_cache: dict[str, dict[str, Any]] = {}

    # 優先度計算に使う進捗を、実行中 state・成功 snapshot・任意の補助 state から選ぶ。
    def priority_progress(self, slug: str, target: dict[str, Any] | None = None) -> tuple[int, int]:
        # もっとも「未完了を見逃しにくい」進捗を採用する。
        candidates = [
            item_progress(task_item(self.task_name, slug)),
            item_progress(task_item(self.snapshot_task_name, slug)),
        ]
        if target is not None and self.extra_progress_reader is not None:
            candidates.append(self.extra_progress_reader(target))
        return max(candidates, key=lambda value: (value[1] > 0, value[0] < value[1], value[0], value[1]))

    # target に対して、優先度ラベル・スコア・進捗・鮮度情報をまとめる。
    def target_priority_info(self, target: dict[str, Any]) -> dict[str, Any]:
        slug = str(target.get("slug", "")).strip()
        cached = self._info_cache.get(slug)
        if cached is not None:
            return cached
        info = self._compute_priority_info(slug, target)
        if slug:
            self._info_cache[slug] = info
        return info

    def _compute_priority_info(self, slug: str, target: dict[str, Any]) -> dict[str, Any]:
        # 自治体 1 件を、優先度グループ・数値スコア・表示用ラベルへ変換する。
        current_count, total_count = self.priority_progress(slug, target)
        ratio = (current_count / total_count) if total_count > 0 else 0.0

        # 実エラーで失敗した自治体は、すぐには自動再実行せず手動の対処を待つ。
        failed_task_name = ""
        if previous_item_failed_with_error(self.task_name, slug):
            failed_task_name = self.task_name
        elif previous_item_failed_with_error(self.reflect_task_name, slug):
            failed_task_name = self.reflect_task_name

        fixed_since_failure = False
        if failed_task_name:
            failed_item = task_item(failed_task_name, slug)
            if not input_generation.fingerprint_matches_observed_input(
                self.task_name,
                target,
                failed_item,
            ):
                # registryを直した後まで旧URLの失敗待ちを引き継ぐと、修正した入力を
                # 最大7日試せない。入力世代が変わった失敗は現在世代を止めない。
                failed_task_name = ""
                fixed_since_failure = True

        freshness = freshness_metadata.item_freshness(self.task_name, target)
        retry_after_failure = False
        if failed_task_name:
            failed_item = task_item(failed_task_name, slug)
            failed_at = failure_reference_time(failed_task_name, slug, failed_item)
            # 取得器の側を直したあとも同じ。直す前の失敗では待たせない。
            fixed_since_failure = input_generation.scraper_code_changed(failed_item, WORKSPACE_ROOT)
            if (
                not fixed_since_failure
                and not failure_is_retryable(failed_at, str(failed_item.get("started_at") or ""))
                and not shrink_confirmation_pending(target, failed_at)
            ):
                return {
                    "priority_group": 5,
                    "priority_score": 0,
                    "priority_label": "previous_failed",
                    "progress_ratio": ratio,
                    "current_count": current_count,
                    "total_count": total_count,
                    self.count_field: current_count,
                    "finished_at": failed_at,
                    "previously_failed": True,
                    **freshness,
                }
            # 十分に時間が経ったので、通常の対象として 1 度やり直す。
            retry_after_failure = True

        freshness_date = freshness_metadata.parse_date(freshness.get("freshness_date"))
        is_fresh = (
            freshness_date is not None
            and freshness_date >= freshness_metadata.today_tokyo() - timedelta(days=freshness_metadata.FRESHNESS_SKIP_DAYS)
        )
        recently_complete, finished_at = recently_completed_successfully(
            self.task_name,
            slug,
            current_count,
            total_count,
            target,
        )
        if retry_after_failure:
            # 失敗の待機上限を7日にしても、30日 freshness をもう一度通すと
            # index失敗などが最大30日眠る。待ち終えた失敗は今回の対象に戻す。
            recently_complete = False

        deferred, deferral_wait = (
            self.deferral_reader(target) if self.deferral_reader is not None else (False, "")
        )
        if deferral_wait:
            # 取得元が求めた待ちのあいだは、ほかの待ちより先にこれで止める。
            return {
                "priority_group": 5,
                "priority_score": 0,
                "priority_label": "rate_limited_wait",
                "progress_ratio": ratio,
                "current_count": current_count,
                "total_count": total_count,
                self.count_field: current_count,
                "finished_at": finished_at,
                "previously_failed": False,
                "wait_reason": deferral_wait,
                **freshness,
            }

        if total_count > 0 and current_count < total_count:
            priority_group = 1
            priority_label = "incomplete"
            wait_reason = "" if retry_after_failure or deferred else incomplete_wait_reason(
                self.task_name, slug, current_count, target
            )
            if wait_reason:
                return {
                    "priority_group": 5,
                    "priority_score": 0,
                    "priority_label": "incomplete_wait",
                    "progress_ratio": ratio,
                    "current_count": current_count,
                    "total_count": total_count,
                    self.count_field: current_count,
                    "finished_at": finished_at,
                    "previously_failed": False,
                    "wait_reason": wait_reason,
                    **freshness,
                }
        elif total_count <= 0:
            priority_group = 2
            priority_label = "unknown_total"
        elif recently_complete:
            priority_group = 4
            priority_label = "recent_complete"
        else:
            priority_group = 3
            priority_label = "fresh_but_due" if is_fresh else "stale_complete"

        score = priority_score(
            priority_group=priority_group,
            progress_ratio=ratio,
            current_count=current_count,
            freshness_date=freshness_date,
            last_checked_at=str(freshness.get("last_checked_at") or ""),
        )
        if score > 0:
            if fixed_since_failure:
                score += FIXED_INPUT_BOOST
            elif task_item(self.task_name, slug).get(CYCLE_DEFERRED_KEY):
                score += CYCLE_DEFERRED_BOOST

        return {
            "priority_group": priority_group,
            "priority_score": score,
            # 失敗から時間を置いてやり直す対象は、通常の対象と区別して見せる。
            "priority_label": "failed_retry" if retry_after_failure else priority_label,
            "progress_ratio": ratio,
            "current_count": current_count,
            "total_count": total_count,
            self.count_field: current_count,
            "finished_at": finished_at,
            "previously_failed": retry_after_failure,
            **freshness,
        }

    # sort/PriorityTargetQueue が使う安定した並び順キーを返す。
    def priority_sort_key(self, target: dict[str, Any]) -> tuple[Any, ...]:
        # PriorityTargetQueue は小さい key から取り出すため、score は符号を反転する。
        info = self.target_priority_info(target)
        freshness_date = str(info.get("freshness_date") or "")
        last_checked_at = str(info.get("last_checked_at") or "")
        return (
            -int(info["priority_score"]),
            freshness_date if int(info["priority_group"]) == 3 else "",
            last_checked_at if int(info["priority_group"]) == 3 else "",
            -float(info["progress_ratio"]),
            -int(info["current_count"]),
            str(target.get("name", "")),
            str(target.get("slug", "")),
        )

    # target 一覧を優先度順に並べて返す。
    def sort_targets_by_priority(self, targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(targets, key=self.priority_sort_key)

    # PriorityTargetQueue へ渡すための key 関数。
    def priority_queue_key(self, target: dict[str, Any]) -> tuple[Any, ...]:
        return self.priority_sort_key(target)

    # 鮮度確認を省略する理由があれば表示用文言として返す。
    def update_check_skip_reason(self, target: dict[str, Any]) -> str:
        return freshness_metadata.update_check_skip_reason(self.task_name, target)
