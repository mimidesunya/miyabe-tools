"""会議録・例規集で共有する一括スクレイピングの実行ループ。

両バッチは「優先度順に子スクレイパを並列起動し、完了した自治体から
OpenSearch 増分更新を行い、background task state と CSV に結果を残す」
という同じ構造を持つ。分野ごとの差分は BatchSpec に集約し、
制御ループ本体はこの 1 ファイルだけで保守する。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path

import freshness_metadata
from tools.gijiroku import build_locks
from tools.tasks import backfill as task_backfill
from tools.tasks import index_outbox
from tools.tasks import input_fingerprint as input_generation
from tools.tasks import priority as scraping_priority
from tools.tasks import status as batch_status
from tools.tasks.runner import (
    PriorityTargetQueue,
    close_worker_streams,
    count_active_by_host,
    extract_warning_lines,
    extract_worker_progress_from_log,
    extract_worker_progress_from_state,
    install_stop_signal_handlers,
    now_ts,
    process_group_popen_kwargs,
    scrape_state_warning_lines,
    summarize_worker,
    tail_text_lines,
    target_host,
    target_matches,
    terminate_process_group,
)


# 子スクレイパ標準出力の [PROGRESS] 行だけを拾い、自治体単位の current/total へ反映する。
PROGRESS_RE = re.compile(
    r"^\[PROGRESS\]\s+unit=(?P<unit>[a-z_]+)\s+current=(?P<current>\d+)\s+total=(?P<total>\d+)\s*$"
)
INDEX_BULK_RE = re.compile(r"^\[BULK\]\s+.*\btotal=(?P<total>\d+)\b")
INDEX_DONE_RE = re.compile(r"^\[DONE\]\s+.*\bcount=(?P<count>\d+)\b")

# index 更新の build lock をこの秒数まで待ち、取れなければスキップして次回に回す。
INDEX_LOCK_WAIT_SECONDS = 600.0

# 1 回の巡回で、新しい自治体を起動し続ける時間の上限（秒）。
#
# 対象と順番は巡回の頭で 1 度だけ決まる。g-reiki.net のように 1 つのサーバーに
# 何十自治体もあると、1 件ずつしか回せないので巡回が何日も続き、その間に直した
# 取得元や取得器は順番に入れない（2026-12-24、例規の巡回が 69 自治体で 50 時間
# かかる見込みになり、朝に直した 16 自治体が待ったままだった）。ここで区切れば、
# 次の巡回が登録簿とコードを読み直して選び直す。起動済みの自治体は最後まで走る。
MAX_CYCLE_SECONDS = 6 * 60 * 60
MAX_CYCLE_SECONDS_ENV = "SCRAPER_MAX_CYCLE_SECONDS"
CYCLE_DEFERRED_MESSAGE = "巡回の時間の区切りで次の回へ"


def default_max_cycle_seconds() -> int:
    try:
        return max(0, int(str(os.getenv(MAX_CYCLE_SECONDS_ENV, "")).strip()))
    except ValueError:
        return MAX_CYCLE_SECONDS


@dataclass(frozen=True)
class BatchSpec:
    """分野ごとの差分だけを束ね、run_batch へ渡す設定。"""

    task_name: str  # background task 名 ("gijiroku" / "reiki")
    progress_unit: str  # 進捗表示の単位 ("meeting" / "ordinance")
    index_doc_type: str  # build_opensearch_index.py の --doc-type
    batch_dir: Path  # 集計 CSV・子プロセスログの置き場所
    project_root: Path  # 子プロセスの作業ディレクトリ
    priority: scraping_priority.PriorityCalculator
    # 自治体 1 件を取得する子スクレイパ起動コマンドを作る。
    build_child_command: Callable[[argparse.Namespace, dict], list[str]]
    # 子スクレイパが進捗を書く scrape_state.json のパスを返す。
    scrape_state_path: Callable[[dict], Path]
    # 保存済み成果物を数え、終了判定に使う実取得件数 (current, total) を返す。
    actual_scrape_progress: Callable[[dict], tuple[int, int]]
    # returncode=0 でも完了とみなせない場合のエラーメッセージを返す（空文字は完了）。
    scrape_completion_error: Callable[[dict, dict | None], str]
    # スクレイプ成功後の鮮度メタデータを成果物から推定する。
    target_freshness: Callable[[dict], dict[str, str]]
    # この実行でスクレイプ後の index 更新を行うか（--no-build-index 等の判定）。
    index_enabled: Callable[[argparse.Namespace], bool] = field(
        default=lambda args: not args.no_build_index
    )
    # 実行の直前に登録簿を引き直す。
    #
    # **対象一覧は実行の始めに一度だけ作る。** 全国一巡は数日かかるので、
    # その間に登録簿(TSV)が変わる。取得をやめた自治体を数日後に起動して
    # しまい、子スクレイパ側の方針判定で落ちて「取得失敗」に数えられていた
    # (実測 2026-09-05: 除外済み4件・system_type が変わった3件)。
    # 起動の直前にもう一度引き、いまの姿で走らせる。
    #
    # 戻り値は (対象, 見送りの理由)。対象が None なら今回は起動しない。
    # 取得をやめた自治体を起動しないだけなので、失敗ではなく skipped にする。
    refresh_target: Callable[[dict], tuple[dict | None, str]] | None = None

    @property
    def lock_owner(self) -> str:
        return f"scrape_all_{self.task_name}"


# 両バッチで共通の CLI オプションを parser に追加する。
def add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--max-targets",
        type=int,
        default=0,
        help="処理する自治体数の上限（0 は無制限）",
    )
    parser.add_argument(
        "--parallel",
        type=int,
        default=6,
        help="同時に走らせる自治体数",
    )
    parser.add_argument(
        "--index-parallel",
        type=int,
        default=1,
        help="同時に走らせる OpenSearch 自治体別増分更新数",
    )
    parser.add_argument(
        "--per-host-parallel",
        type=int,
        default=1,
        help="同一ホストに対して同時に走らせる自治体数",
    )
    parser.add_argument(
        "--per-host-start-interval",
        type=float,
        default=2.0,
        help="同一ホストで次の自治体を起動するまでの最小待機秒数",
    )
    parser.add_argument(
        "--target-stall-seconds",
        type=int,
        default=7200,
        # 正常でも無出力が続くことはある。福岡県の会議一覧は 1 ページの確認に
        # 9 分ほどかかった。誤って打ち切らないよう、実測より十分に長く取る。
        help="子プロセスがこの秒数まったく出力しなければ打ち切る（0 は無制限）",
    )
    parser.add_argument(
        "--max-cycle-seconds",
        type=int,
        default=default_max_cycle_seconds(),
        help="この秒数を過ぎたら新しい自治体を起動せず、残りを次の巡回へ回す"
        f"（0 は無制限。既定は {MAX_CYCLE_SECONDS_ENV} か {MAX_CYCLE_SECONDS}。--filter のときは効かない）",
    )
    parser.add_argument(
        "--refresh-seconds",
        type=float,
        default=5.0,
        help="進捗表示の更新間隔（秒）",
    )
    parser.add_argument(
        "--filter",
        default="",
        help="slug / code / name / full_name に部分一致する自治体だけを対象にする",
    )
    parser.add_argument(
        "--python-command",
        default=sys.executable,
        help="Python 系子プロセス起動に使うコマンド",
    )
    parser.add_argument(
        "--no-build-index",
        action="store_true",
        help="スクレイプ完了後の OpenSearch 自治体別増分更新を行わない",
    )
    parser.add_argument(
        "--index-dispatch",
        choices=["inline", "celery"],
        default="inline",
        help="OpenSearch 増分更新の実行方法。remote では celery でスクレイピングと分離する。",
    )
    parser.add_argument(
        "--list-targets",
        action="store_true",
        help="対象自治体一覧だけ表示して終了する",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="前回の実エラーで自動除外された対象を、この実行に限って再試行する",
    )
    parser.add_argument(
        # 例規の一括取得の --force（保存済みがあっても取り直す）とは別の印。
        "--ignore-wait",
        action="store_true",
        # 本文が空の自治体の取り直し（sweep_empty_body）はこれで積む。件数が
        # 揃っていると優先度は「最近取り切った」で 0 点になり、本番の取り直しは
        # 毎回 1 秒で「対象自治体がありません」に終わっていた（第75）。
        help="--filter で絞った自治体を、優先度の待ちに関わらずこの実行に限って取る",
    )


# 共通 CLI オプションの値を検証し、問題があればエラーメッセージを返す。
def validate_common_args(args: argparse.Namespace) -> str:
    if args.parallel < 1:
        return "--parallel は 1 以上を指定してください。"
    if args.index_parallel < 1:
        return "--index-parallel は 1 以上を指定してください。"
    if args.per_host_parallel < 1:
        return "--per-host-parallel は 1 以上を指定してください。"
    if getattr(args, "ignore_wait", False) and not str(args.filter or "").strip():
        return "--ignore-wait は --filter と一緒に指定してください。"
    return ""


def cycle_time_is_up(args: argparse.Namespace, started_at: float) -> bool:
    """巡回の時間の区切りに来たか。自治体を絞った回は区切らない。"""
    limit = int(getattr(args, "max_cycle_seconds", 0) or 0)
    if limit <= 0 or str(getattr(args, "filter", "") or "").strip():
        return False
    return time.monotonic() - started_at >= limit


# 完了済みの自治体は 30 日おきに確かめ直す。順番待ちを見込んでも、これを過ぎたら止まっている。
UNCONFIRMED_DAYS = 35


def write_unconfirmed(spec: BatchSpec, targets: list[dict]) -> list[dict]:
    """取得対象なのに `UNCONFIRMED_DAYS` 日以上取れていない自治体を書き出す（状況の頁に件数を出す）。

    「取得失敗」の数は毎日入れ替わるので、同じ自治体が何か月も失敗し続けても目立たない。
    寝屋川市・大田市・みやき町の例規集は 10 月から取れていなかったが、誰も気づかなかった。
    """
    now = freshness_metadata.now_tokyo()
    rows: list[dict] = []
    for target in targets:
        slug = str(target["slug"])
        items = [scraping_priority.task_item(name, slug) for name in (spec.task_name, f"{spec.task_name}_snapshot")]
        checked = max((str(item.get("last_checked_at") or "") for item in items), default="")
        parsed = freshness_metadata.parse_datetime_text(checked)
        days = (now - parsed).days if parsed is not None else None
        if days is not None and days < UNCONFIRMED_DAYS:
            continue
        rows.append({
            "slug": slug,
            "name": str(target.get("full_name") or target.get("name") or ""),
            "system_type": str(target.get("system_type") or ""),
            "last_checked_at": checked,
            "days": days,
            "message": str(items[0].get("message") or "")[:200],
        })
    rows.sort(key=lambda row: (row["days"] is not None, -(row["days"] or 0), row["slug"]))
    path = batch_status.status_path(f"{spec.task_name}_unconfirmed")
    payload = {"generated_at": batch_status.now_text(), "days": UNCONFIRMED_DAYS, "count": len(rows), "items": rows}
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        temporary.replace(path)
    except OSError as exc:  # 見張りの控えが書けなくても取得は続ける
        print(f"[WARN] 長く取れていない自治体の控えを書けませんでした: {exc}", flush=True)
    return rows


def defer_targets(status_state: dict, targets: list[dict]) -> None:
    """起動しなかった自治体に「次の回へ」の印を付ける。

    次の回は、この印の付いた自治体を先に回す（`priority.CYCLE_DEFERRED_KEY`）。先に
    回さないと、取りかけの自治体が毎回先頭に来て、後ろの自治体に順番が回らない。
    """
    deferred_at = batch_status.now_text()
    for target in targets:
        batch_status.update_item(
            status_state,
            str(target["slug"]),
            status="pending",
            message=CYCLE_DEFERRED_MESSAGE,
            extra_fields={scraping_priority.CYCLE_DEFERRED_KEY: deferred_at},
        )


# --filter の部分一致で対象自治体を絞り込む。
def filter_targets(targets: list[dict], keyword: str) -> list[dict]:
    keyword = str(keyword or "").strip().lower()
    if not keyword:
        return targets
    return [target for target in targets if target_matches(target, keyword, extra_fields=("system_type",))]


# 画面表示用に、state 優先・ログ補助で worker の進捗を取り出す。
def extract_worker_progress_for_display(spec: BatchSpec, worker: dict) -> dict[str, object] | None:
    progress = extract_worker_progress_from_state(worker["state_path"], default_unit=spec.progress_unit)
    if progress is not None:
        return progress
    return extract_worker_progress_from_log(worker["stdout_path"], PROGRESS_RE)


def remove_stale_scrape_state(state_path: Path) -> None:
    """前回実行の scrape_state.json が今回の進捗として読まれないようにする。"""
    try:
        state_path.unlink(missing_ok=True)
    except Exception:
        pass


def preserve_previous_failed_items(
    status_state: dict, task_name: str, excluded_slugs: Collection[str] = ()
) -> None:
    """今回の実行対象から外した失敗済み item を main state に残す。

    台帳で取得対象外にした自治体の失敗は残さない。もう取りに行かないのに
    「直近失敗」と出し続ける（大鹿村は 9/19 の失敗が 10/09 まで残っていた）。
    """
    items = status_state.setdefault("items", {})
    if not isinstance(items, dict):
        return
    excluded = set(excluded_slugs)
    for slug, item in task_backfill.previous_failed_items(task_name).items():
        if slug not in items and slug not in excluded:
            items[slug] = item
    batch_status.refresh_counts(status_state)


# index 更新の進捗母数として、直前のスクレイピング総件数を返す。
def index_worker_total(spec: BatchSpec, index_worker: dict) -> int:
    # 実ファイル数の計測は queue_index_worker で 1 回だけ行い、ここではその値を使う。
    # ハートビートのたびにダウンロードディレクトリを全走査しないため。
    cached_total = int(index_worker.get("scrape_total") or 0)
    if cached_total > 0:
        return cached_total
    scrape_worker = index_worker.get("scrape_worker")
    if not isinstance(scrape_worker, dict):
        return 0
    progress = extract_worker_progress_for_display(spec, scrape_worker)
    if not isinstance(progress, dict):
        return 0
    return max(0, int(progress.get("progress_total") or progress.get("progress_current") or 0))


# OpenSearch 更新ログから、document 追加済み件数を表示用進捗に変換する。
def extract_index_progress_for_display(spec: BatchSpec, index_worker: dict) -> dict[str, object] | None:
    current: int | None = None
    for line in reversed(tail_text_lines(index_worker["stdout_path"], max_bytes=16_384)):
        stripped = line.strip()
        done_match = INDEX_DONE_RE.match(stripped)
        if done_match:
            current = int(done_match.group("count"))
            break
        bulk_match = INDEX_BULK_RE.match(stripped)
        if bulk_match:
            current = int(bulk_match.group("total"))
            break

    total = index_worker_total(spec, index_worker)
    if current is None and total <= 0:
        return None
    current = max(0, int(current or 0))
    if total <= 0:
        total = current
    return {
        "progress_current": min(current, total) if total > 0 else current,
        "progress_total": total,
        "progress_unit": "document",
    }


# index worker のログから、画面に出す短い作業メッセージを作る。
def summarize_index_worker(spec: BatchSpec, index_worker: dict) -> str:
    stderr_path = index_worker["stderr_path"]
    if stderr_path.exists() and stderr_path.stat().st_size > 0:
        return f"エラー出力あり {stderr_path.stat().st_size}バイト"

    progress = extract_index_progress_for_display(spec, index_worker)
    if progress is not None:
        current = int(progress["progress_current"])
        total = int(progress["progress_total"])
        if total > 0 and current >= total:
            return "検索可能状態へ反映中"
        return "インデックスへ追加中"

    for line in reversed(tail_text_lines(index_worker["stdout_path"], max_bytes=16_384)):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("[DELETE] "):
            return "既存インデックスを整理中"
        if stripped.startswith("[PUBLISH] "):
            return "検索可能状態へ反映中"
        if stripped.startswith("[DONE] "):
            return "インデックス更新完了"
        if stripped.startswith("[BULK] "):
            return "インデックスへ追加中"
        if stripped.startswith("[INFO] "):
            return stripped[7:].strip() or "インデックス更新中"
        return "インデックス更新中"
    return "インデックス更新を起動中"


# 自治体 1 件のスクレイピング子プロセスを起動し、worker 辞書を返す。
def launch_worker(
    spec: BatchSpec,
    target: dict,
    *,
    args: argparse.Namespace,
    run_logs_dir: Path,
) -> dict:
    slug = str(target["slug"])
    stdout_path = run_logs_dir / f"{slug}.log"
    stderr_path = run_logs_dir / f"{slug}.err.log"
    state_path = spec.scrape_state_path(target)
    remove_stale_scrape_state(state_path)
    command = spec.build_child_command(args, target)
    # 結果と一緒に、どの版の取得器で走らせたかを残す（失敗の待ちを、直したあとまで持ち越さない）。
    target["scraper_code"] = input_generation.scraper_code(command, spec.project_root)

    stdout_handle = stdout_path.open("w", encoding="utf-8", newline="")
    stderr_handle = None
    try:
        stderr_handle = stderr_path.open("w", encoding="utf-8", newline="")
        process = subprocess.Popen(
            command,
            cwd=str(spec.project_root),
            stdout=stdout_handle,
            stderr=stderr_handle,
            **process_group_popen_kwargs(),
        )
    except Exception:
        # 起動に失敗したらログハンドルを残さない。結果記録は呼び出し側が行う。
        for handle in (stdout_handle, stderr_handle):
            try:
                if handle is not None:
                    handle.close()
            except Exception:
                pass
        raise

    return {
        "target": target,
        "host": target_host(target),
        "process": process,
        "stdout_path": stdout_path,
        "stderr_path": stderr_path,
        "stdout_handle": stdout_handle,
        "stderr_handle": stderr_handle,
        "started_at": batch_status.now_text(),
        "state_path": state_path,
        # 出力が伸びなくなった子を打ち切るための目印。
        "output_size": 0,
        "output_seen_at": time.monotonic(),
    }


# 自治体 1 件分の OpenSearch index 更新コマンドを作る。
def build_index_command(spec: BatchSpec, args: argparse.Namespace, target: dict) -> list[str]:
    cmd = shlex.split(str(args.python_command))
    cmd.extend(
        [
            str(Path("tools") / "search" / "build_opensearch_index.py"),
            "--mode",
            "update",
            "--doc-type",
            spec.index_doc_type,
            "--slug",
            str(target["slug"]),
        ]
    )
    return cmd


# Celery の index キューへ自治体別更新タスクを投入する。
def enqueue_index_update_task(spec: BatchSpec, target: dict) -> str:
    from deploy.scraper_runtime.celery import app as celery_app
    from deploy.scraper_runtime.celery import index_enqueue

    queue = getattr(celery_app, f"{spec.task_name.upper()}_INDEX_QUEUE")
    # 同じ自治体が既に索引キューで待っているなら積まない。印は実行が
    # 終わると消えるので、その実行は今回の取得分も読む（保存済みファイルから
    # 作るので、積んだ時点ではなく走った時点の中身が載る）。
    return index_enqueue.send_index_update(
        celery_app.app,
        f"deploy.scraper_runtime.celery.tasks.run_{spec.task_name}_index_update",
        queue,
        str(target["slug"]),
    )


# inline index 更新待ちにするため、完了済み scrape worker を index キュー項目へ包む。
def queue_index_worker(spec: BatchSpec, scrape_worker: dict, scrape_returncode: int) -> dict:
    # 進捗表示の母数になる実取得総数は、ここで一度だけ数えて以後使い回す。
    try:
        _, scrape_total = spec.actual_scrape_progress(scrape_worker["target"])
    except Exception:
        scrape_total = 0
    return {
        "target": scrape_worker["target"],
        "host": str(scrape_worker["host"]),
        "scrape_worker": scrape_worker,
        "scrape_returncode": int(scrape_returncode),
        "scrape_total": max(0, int(scrape_total)),
        "queued_at": batch_status.now_text(),
        "deadline_at": time.time() + INDEX_LOCK_WAIT_SECONDS,
    }


# inline 実行用の index worker を起動する。ロック取得できなければ None を返す。
def launch_index_worker(
    spec: BatchSpec,
    queued_worker: dict,
    *,
    args: argparse.Namespace,
    run_logs_dir: Path,
) -> dict | None:
    target = queued_worker["target"]
    slug = str(target["slug"])
    stdout_path = run_logs_dir / f"{slug}.index.log"
    stderr_path = run_logs_dir / f"{slug}.index.err.log"
    lock_path = build_locks.acquire_build_lock(
        slug,
        owner=spec.lock_owner,
        wait_seconds=0.0,
    )
    if lock_path is None:
        return None

    stdout_handle = None
    stderr_handle = None
    try:
        stdout_handle = stdout_path.open("w", encoding="utf-8", newline="")
        stderr_handle = stderr_path.open("w", encoding="utf-8", newline="")
        process = subprocess.Popen(
            build_index_command(spec, args, target),
            cwd=str(spec.project_root),
            stdout=stdout_handle,
            stderr=stderr_handle,
            **process_group_popen_kwargs(),
        )
        return {
            "target": target,
            "host": str(queued_worker["host"]),
            "scrape_worker": queued_worker["scrape_worker"],
            "scrape_returncode": int(queued_worker["scrape_returncode"]),
            "scrape_total": int(queued_worker.get("scrape_total") or 0),
            "process": process,
            "stdout_path": stdout_path,
            "stderr_path": stderr_path,
            "stdout_handle": stdout_handle,
            "stderr_handle": stderr_handle,
            "started_at": batch_status.now_text(),
            "lock_path": lock_path,
        }
    except Exception:
        for handle in (stdout_handle, stderr_handle):
            try:
                if handle is not None:
                    handle.close()
            except Exception:
                pass
        build_locks.release_build_lock(lock_path)
        raise


# index worker のログを閉じ、取得していた build lock を解放する。
def close_index_worker(index_worker: dict) -> None:
    close_worker_streams(index_worker)
    lock_path = index_worker.get("lock_path")
    if isinstance(lock_path, Path):
        build_locks.release_build_lock(lock_path)
        index_worker["lock_path"] = None


# 自治体 1 件の最終結果を CSV と task state に書き込む。
# 自治体ごとの成否。record_target_result を通る枝が 7 つあり、個別に
# 数えると必ずどこかで漏れる（実際に 6 箇所のうち 2 箇所しか数えて
# いなかった）。結果を書く場所で一度だけ数える。
TARGET_OUTCOMES = {"succeeded": 0, "failed": 0}


def record_target_result(
    spec: BatchSpec,
    writer,
    handle,
    *,
    status_state: dict,
    target: dict,
    host: str,
    overall_status: str,
    overall_returncode: int,
    scrape_returncode: int,
    index_status: str,
    index_returncode: int | str,
    started_at: str,
    finished_at: str,
    stdout_log: str,
    stderr_log: str,
    index_stdout_log: str,
    index_stderr_log: str,
    message: str,
    progress: dict[str, object] | None = None,
    counted: bool = True,
) -> None:
    # 自治体ごとの成否をここで数える。枝ごとに数えると必ず漏れる。
    # **見送り(skipped)は数えない。** 走らせていないものを成功に数えると、
    # 「1件も成功しなかった」の見張りが効かなくなる。
    if counted:
        if int(overall_returncode) == 0:
            TARGET_OUTCOMES["succeeded"] += 1
        else:
            TARGET_OUTCOMES["failed"] += 1
    # 1 自治体の終了結果を CSV と background_tasks JSON の両方へ反映する。
    # ここで警告・取得件数・鮮度メタデータをまとめ、画面表示の元データを確定する。
    writer.writerow(
        {
            "slug": str(target["slug"]),
            "code": str(target["code"]),
            "name": str(target["name"]),
            "system_type": str(target["system_type"]),
            "host": host,
            "source_url": str(target["source_url"]),
            "status": overall_status,
            "returncode": overall_returncode,
            "scrape_returncode": scrape_returncode,
            "index_status": index_status,
            "index_returncode": index_returncode,
            "started_at": started_at,
            "finished_at": finished_at,
            "stdout_log": stdout_log,
            "stderr_log": stderr_log,
            "index_stdout_log": index_stdout_log,
            "index_stderr_log": index_stderr_log,
        }
    )
    handle.flush()
    update_kwargs: dict[str, object] = {
        "status": overall_status,
        "message": message,
        "finished_at": finished_at,
        "returncode": int(overall_returncode),
    }
    if started_at:
        update_kwargs["started_at"] = started_at
    if progress is not None:
        update_kwargs.update(progress)
    warning_lines = extract_warning_lines(
        Path(stderr_log),
        Path(index_stderr_log),
        Path(stdout_log),
        Path(index_stdout_log),
    )
    for line in scrape_state_warning_lines(spec.scrape_state_path(target)):
        if line not in warning_lines:
            warning_lines.append(line)
    latest_freshness = (
        spec.target_freshness(target)
        if overall_status == "ok"
        else {
            "freshness_date": str(target.get("freshness_date", "") or ""),
            "freshness_basis": str(target.get("freshness_basis", "") or ""),
        }
    )
    extra_fields: dict[str, object] = {
        "stdout_log": stdout_log,
        "stderr_log": stderr_log,
        "index_stdout_log": index_stdout_log,
        "index_stderr_log": index_stderr_log,
        "scrape_returncode": int(scrape_returncode),
        "index_status": str(index_status),
        "index_returncode": index_returncode,
        "warning_count": len(warning_lines),
        "warning_lines": warning_lines,
        "freshness_date": latest_freshness["freshness_date"],
        "freshness_basis": latest_freshness["freshness_basis"],
        # どの入力（URL・取得方式・スクレイパ世代）で取った結果かを残す。
        # これが無いと、登録 URL を直しても「30 日以内に成功済み」で落ちて
        # 修正が取得へ伝わらない。
        "scrape_input_fingerprint": input_generation.input_fingerprint(
            spec.index_doc_type, target
        ),
        **(target.get("scraper_code") or {}),
    }
    if overall_status == "ok":
        extra_fields["last_checked_at"] = finished_at
    update_kwargs["extra_fields"] = extra_fields
    batch_status.update_item(
        status_state,
        str(target["slug"]),
        **update_kwargs,
    )
    batch_status.write_state(spec.task_name, status_state)
    if overall_status == "ok" and progress is not None:
        sync_success_snapshot(
            spec,
            target=target,
            host=host,
            finished_at=finished_at,
            message=message,
            progress=progress,
            extra_fields=extra_fields,
        )


# 成功結果を snapshot state に保存し、次回の優先度計算で参照できるようにする。
def sync_success_snapshot(
    spec: BatchSpec,
    *,
    target: dict,
    host: str,
    finished_at: str,
    message: str,
    progress: dict[str, object],
    extra_fields: dict[str, object],
) -> None:
    # 成功した自治体だけを snapshot に残す。
    # 次回バッチが途中で止まっても、前回成功した取得件数を優先度計算に使えるようにする。
    snapshot_task = f"{spec.task_name}_snapshot"
    snapshot_state = batch_status.read_state(snapshot_task)
    if not isinstance(snapshot_state.get("items"), dict):
        snapshot_state = batch_status.build_state(
            snapshot_task,
            run_id=f"incremental_{now_ts()}",
            total_count=0,
            summary_path=Path(""),
            log_dir=Path(""),
        )
        snapshot_state["running"] = False
        snapshot_state["started_at"] = ""
        snapshot_state["finished_at"] = ""
        snapshot_state["last_finished_at"] = ""

    slug = str(target["slug"])
    if slug not in snapshot_state.setdefault("items", {}):
        batch_status.register_target(snapshot_state, target, host)

    batch_status.update_item(
        snapshot_state,
        slug,
        status="snapshot",
        message="前回成功結果",
        finished_at=finished_at,
        returncode=0,
        progress_current=progress.get("progress_current"),
        progress_total=progress.get("progress_total"),
        progress_unit=str(progress.get("progress_unit") or spec.progress_unit),
        extra_fields=extra_fields,
    )
    snapshot_state["running"] = False
    snapshot_state["active_count"] = 0
    snapshot_state["finished_at"] = finished_at
    snapshot_state["last_finished_at"] = finished_at
    batch_status.write_state(snapshot_task, snapshot_state)


# 他プロセスが index 更新中でスキップした場合も、scrape 成功として結果に記録する。
def record_busy_index_result(
    spec: BatchSpec,
    writer,
    handle,
    *,
    status_state: dict,
    queued_worker: dict,
    run_logs_dir: Path,
) -> None:
    target = queued_worker["target"]
    scrape_worker = queued_worker["scrape_worker"]
    progress = extract_worker_progress_for_display(spec, scrape_worker)
    stdout_path = run_logs_dir / f"{target['slug']}.index.log"
    stderr_path = run_logs_dir / f"{target['slug']}.index.err.log"
    skip_note = "別プロセスが検索インデックスを更新中のため、このバッチからのインデックス更新はスキップしました"
    stdout_path.write_text(skip_note + "。\n", encoding="utf-8")
    stderr_path.write_text("", encoding="utf-8")
    summary = (
        f"{summarize_worker(scrape_worker['stdout_path'], scrape_worker['stderr_path'])} / {skip_note}"
    )
    finished_at = batch_status.now_text()
    record_target_result(
        spec,
        writer,
        handle,
        status_state=status_state,
        target=target,
        host=str(queued_worker["host"]),
        overall_status="ok",
        overall_returncode=int(queued_worker["scrape_returncode"]),
        scrape_returncode=int(queued_worker["scrape_returncode"]),
        index_status="busy",
        index_returncode=0,
        started_at=str(scrape_worker["started_at"]),
        finished_at=finished_at,
        stdout_log=str(scrape_worker["stdout_path"]),
        stderr_log=str(scrape_worker["stderr_path"]),
        index_stdout_log=str(stdout_path),
        index_stderr_log=str(stderr_path),
        message=summary,
        progress=progress,
    )
    batch_status.invalidate_runtime_caches()


# コンソール向けに、現在稼働中の scrape/index worker 一覧を出力する。
def print_status(
    active_workers: list[dict],
    active_index_workers: list[dict],
    queued_index_count: int,
    completed_count: int,
    total_count: int,
) -> None:
    stamp = time.strftime("%H:%M:%S")
    print(
        f"[STATUS {stamp}] completed {completed_count}/{total_count}, "
        f"scrape_active {len(active_workers)}, index_active {len(active_index_workers)}, "
        f"index_queued {queued_index_count}",
        flush=True,
    )
    for label, workers in (("scrape", active_workers), ("index", active_index_workers)):
        for worker in workers:
            target = worker["target"]
            summary = summarize_worker(worker["stdout_path"], worker["stderr_path"])
            print(
                f"  - [{label}] {target['slug']} [{target['system_type']}] {worker['host']} "
                f"pid={worker['process'].pid}: {summary}",
                flush=True,
            )


def worker_output_size(worker: dict) -> int:
    """子プロセスがこれまでに吐いた量。進んでいるかの判断に使う。"""
    total = 0
    for key in ("stdout_path", "stderr_path"):
        path = worker.get(key)
        if not path:
            continue
        try:
            total += Path(str(path)).stat().st_size
        except OSError:
            continue
    return total


def stalled_workers(active_workers: list[dict], stall_seconds: int) -> list[dict]:
    """一定時間まったく出力しなくなった子プロセスを返す。

    子には実行期限が無く、heartbeat は進捗と関係なく更新される。そのため
    1 件が固まると task が「実行中」のまま残り、以後の周期取得が投入されなく
    なる（巡回全体が止まる）。出力が止まった子だけをここで見つけて打ち切る。
    正常でも長い自治体があるので、経過時間ではなく無出力の長さで判断する。
    """
    if stall_seconds <= 0:
        return []
    now = time.monotonic()
    stalled: list[dict] = []
    for worker in active_workers:
        size = worker_output_size(worker)
        if size != worker.get("output_size"):
            worker["output_size"] = size
            worker["output_seen_at"] = now
            continue
        if now - float(worker.get("output_seen_at") or now) >= stall_seconds:
            stalled.append(worker)
    return stalled


# 見張りが打ち切った子の終了コード。SIGTERM の -15 のままだと「止められた実行」
# （priority.STOP_RETURN_CODES）と区別できず、失敗の待ち日数が効かない。
# 伊東・調布・大和は 2 時間黙って打ち切られ、すぐまた起動されるのを 1 週間に
# 35 回ずつ繰り返していた。timeout(1) と同じ 124 を失敗として残す。
STALLED_RETURNCODE = 124


def scrape_worker_returncode(worker: dict, returncode: int) -> int:
    """子の終了コードを、結果として記録する値に直す。"""
    if worker.get("stalled"):
        return STALLED_RETURNCODE
    return int(returncode)


# 稼働中 worker の進捗を state に反映し、heartbeat を更新する。
def refresh_active_worker_heartbeats(
    spec: BatchSpec,
    status_state: dict,
    active_workers: list[dict],
    active_index_workers: list[dict],
    pending_index_workers: list[dict],
    *,
    args: argparse.Namespace,
) -> None:
    if not active_workers and not active_index_workers:
        return
    for worker in active_workers:
        update_kwargs: dict[str, object] = {
            "message": summarize_worker(worker["stdout_path"], worker["stderr_path"]),
        }
        progress = extract_worker_progress_for_display(spec, worker)
        if progress is not None:
            update_kwargs.update(progress)
        batch_status.update_item(status_state, str(worker["target"]["slug"]), **update_kwargs)
    for worker in active_index_workers:
        update_kwargs = {
            "message": summarize_index_worker(spec, worker),
        }
        progress = extract_index_progress_for_display(spec, worker)
        if progress is not None:
            update_kwargs.update(progress)
        batch_status.update_item(status_state, str(worker["target"]["slug"]), **update_kwargs)
    batch_status.update_runtime_metrics(
        status_state,
        running_label="スクレイピング中",
        worker_capacity=args.parallel,
        worker_active_count=len(active_workers),
        index_capacity=args.index_parallel,
        index_active_count=len(active_index_workers),
        index_queue_count=len(pending_index_workers),
        per_host_capacity=args.per_host_parallel,
    )
    batch_status.write_state(spec.task_name, status_state)


# 実行せず、対象自治体と優先度情報だけを標準出力へ一覧表示する。
def list_targets(spec: BatchSpec, targets: list[dict]) -> None:
    print(f"[INFO] 対象自治体数: {len(targets)}")
    for target in targets:
        priority = spec.priority.target_priority_info(target)
        print(
            f"{target['slug']}\t{target['code']}\tscore={priority['priority_score']}\t{priority['priority_label']}\t"
            f"{priority['current_count']}/{priority['total_count']}\t{target['system_type']}\t"
            f"fresh={priority.get('freshness_date', '') or '-'}\tchecked={priority.get('last_checked_at', '') or '-'}\t"
            f"{target_host(target)}\t{target['name']}\t{target['source_url']}"
        )


# score が 0 より大きい自治体だけを抽出し、優先度順に並べる。
def select_runnable_targets(
    spec: BatchSpec,
    targets: list[dict],
    *,
    retry_failed: bool = False,
    ignore_wait: bool = False,
) -> list[dict]:
    skipped_zero_score = 0
    label_counts: dict[str, int] = {}
    runnable_targets: list[dict] = []
    for target in targets:
        try:
            priority = spec.priority.target_priority_info(target)
        except Exception:
            priority = {"priority_score": 2_000_000_000, "priority_label": "unknown_total"}
        label = str(priority.get("priority_label") or "unknown")
        label_counts[label] = label_counts.get(label, 0) + 1
        # --retry-failed は「前回失敗した対象を今回だけ拾う」ためのもの。
        # 失敗から時間が経って自動再試行の対象になったもの（failed_retry）も
        # 拾えないと、手動の復旧経路が使えない。
        retry_previous_failure = retry_failed and label in {"previous_failed", "failed_retry"}
        # 0 点は「最近取り切った」「前回失敗」「取り切れていないので待つ」の待ちだけ。
        # --ignore-wait は保存済みが壊れているときの取り直しなので、どの待ちも飛ばす。
        if int(priority.get("priority_score") or 0) <= 0 and not retry_previous_failure and not ignore_wait:
            skipped_zero_score += 1
            continue
        runnable_targets.append(target)

    priority_summary = " ".join(f"{label}={count}" for label, count in sorted(label_counts.items()))
    print(
        "[INFO] 実行対象を priority queue で選定しました: "
        f"{priority_summary} skip_score_zero={skipped_zero_score}",
        flush=True,
    )
    return spec.priority.sort_targets_by_priority(runnable_targets)


# CSV の列構成。run_batch と record_target_result で共有する。
SUMMARY_FIELDNAMES = [
    "slug",
    "code",
    "name",
    "system_type",
    "host",
    "source_url",
    "status",
    "returncode",
    "scrape_returncode",
    "index_status",
    "index_returncode",
    "started_at",
    "finished_at",
    "stdout_log",
    "stderr_log",
    "index_stdout_log",
    "index_stderr_log",
]


# 「全部失敗した」を系統的な故障と読むのに要る最小の対象数。
ALL_FAILED_MIN_TARGETS = 5


# 一括スクレイピング全体の制御ループ。優先度選定〜結果記録までを共通で行う。
def run_batch(
    spec: BatchSpec,
    args: argparse.Namespace,
    targets: list[dict],
    *,
    excluded_slugs: Collection[str] = (),
) -> int:
    stop_controller = install_stop_signal_handlers()
    # 1 件も成功しなかった実行を成功として終えないための数え。
    TARGET_OUTCOMES["succeeded"] = 0
    TARGET_OUTCOMES["failed"] = 0

    targets = filter_targets(targets, args.filter)
    if targets and not args.list_targets and not str(args.filter or "").strip():
        unconfirmed = write_unconfirmed(spec, targets)
        print(f"[INFO] {UNCONFIRMED_DAYS}日以上取れていない自治体: {len(unconfirmed)}", flush=True)
    targets = select_runnable_targets(
        spec,
        targets,
        retry_failed=bool(getattr(args, "retry_failed", False)),
        ignore_wait=bool(getattr(args, "ignore_wait", False)),
    )
    if args.max_targets > 0:
        targets = targets[: args.max_targets]

    if not targets:
        print("[INFO] 対象自治体がありません。", flush=True)
        return 0

    if args.list_targets:
        list_targets(spec, targets)
        return 0

    run_id = now_ts()
    summary_path = spec.batch_dir / f"run_{run_id}.csv"
    run_logs_dir = spec.batch_dir / f"logs_{run_id}"
    spec.batch_dir.mkdir(parents=True, exist_ok=True)
    run_logs_dir.mkdir(parents=True, exist_ok=True)

    index_enabled = spec.index_enabled(args)
    print(f"[INFO] 対象自治体数: {len(targets)}", flush=True)
    print(f"[INFO] 並列数: {args.parallel}", flush=True)
    print(
        f"[INFO] OpenSearch 自治体別増分更新: {'有効' if index_enabled else '無効'} "
        f"(並列数 {args.index_parallel})",
        flush=True,
    )
    print(f"[INFO] ホストごとの並列数: {args.per_host_parallel}", flush=True)
    print(f"[INFO] サマリーCSV: {summary_path}", flush=True)
    print(f"[INFO] ログディレクトリ: {run_logs_dir}", flush=True)

    status_state = batch_status.build_state(spec.task_name, run_id, len(targets), summary_path, run_logs_dir)
    for target in targets:
        batch_status.register_target(status_state, target, target_host(target))
    preserve_previous_failed_items(status_state, spec.task_name, excluded_slugs)

    with summary_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_FIELDNAMES)
        writer.writeheader()

        # 実行順はここで一度だけ priority queue に載せ、以後は先頭から取り出す。
        pending_targets = PriorityTargetQueue(targets, spec.priority.priority_queue_key)
        active_workers: list[dict] = []
        pending_index_workers: list[dict] = []
        active_index_workers: list[dict] = []
        completed_count = 0
        launched_count = 0
        last_status_at = 0.0
        host_last_start_at: dict[str, float] = {}
        shutdown_started = False
        cycle_started_at = time.monotonic()

        # スクレイピング枠と index 枠を分けて state に書き、画面でも別々に見せる。
        def write_status_state() -> None:
            batch_status.update_runtime_metrics(
                status_state,
                running_label="スクレイピング中",
                worker_capacity=args.parallel,
                worker_active_count=len(active_workers),
                index_capacity=args.index_parallel,
                index_active_count=len(active_index_workers),
                index_queue_count=len(pending_index_workers),
                per_host_capacity=args.per_host_parallel,
            )
            batch_status.write_state(spec.task_name, status_state)

        # 完了した scrape worker の結果を判定し、index 更新へ回すか結果を確定する。
        def handle_completed_scrape_worker(worker: dict, returncode: int) -> None:
            nonlocal completed_count
            target = worker["target"]
            summary = summarize_worker(worker["stdout_path"], worker["stderr_path"])
            if worker.get("stalled"):
                summary = f"出力が {args.target_stall_seconds} 秒止まったため打ち切り / {summary}"
            progress = extract_worker_progress_for_display(spec, worker)
            validation_error = spec.scrape_completion_error(target, progress) if returncode == 0 else ""
            scrape_ok = returncode == 0 and validation_error == ""
            overall_status = "ok" if scrape_ok else "failed"
            overall_returncode = int(returncode if validation_error == "" else -1)
            if validation_error:
                summary = f"{summary} / {validation_error}"

            if scrape_ok and index_enabled and args.index_dispatch == "celery":
                finished_at = batch_status.now_text()
                try:
                    index_task_id = enqueue_index_update_task(spec, target)
                    index_status = "queued"
                    index_message = f"{summary} / インデックス更新を別キューへ投入"
                    index_returncode: int | str = ""
                    # 投げただけでは公開へ載っていない。索引が成功したと
                    # 確認できるまで待ち行列へ残す。落ちても掃き取りが拾い直す。
                    index_outbox.record_pending(
                        spec.index_doc_type, str(target["slug"]), task_id=index_task_id
                    )
                except Exception as exc:
                    index_task_id = ""
                    index_status = "failed"
                    index_message = f"{summary} / インデックス更新投入失敗: {exc}"
                    index_returncode = -1
                    # 投入そのものに失敗した分も待ち行列へ残す。ここで捨てると、
                    # 取得は成功しているのに公開へ載らないまま 30 日忘れられる。
                    index_outbox.record_pending(
                        spec.index_doc_type, str(target["slug"]), error=str(exc)
                    )
                record_target_result(
                    spec,
                    writer,
                    handle,
                    status_state=status_state,
                    target=target,
                    host=str(worker["host"]),
                    overall_status=overall_status,
                    overall_returncode=overall_returncode,
                    scrape_returncode=int(returncode),
                    index_status=index_status,
                    index_returncode=index_returncode,
                    started_at=str(worker["started_at"]),
                    finished_at=finished_at,
                    stdout_log=str(worker["stdout_path"]),
                    stderr_log=str(worker["stderr_path"]),
                    index_stdout_log="",
                    index_stderr_log="",
                    message=index_message,
                    progress=progress,
                )
                batch_status.invalidate_runtime_caches()
                completed_count += 1
                print(
                    f"[DONE {completed_count}/{len(targets)}] {target['slug']} "
                    f"[{target['system_type']}] returncode={overall_returncode} {summary} "
                    f"/ index_task={index_task_id or index_status}",
                    flush=True,
                )
                return

            if scrape_ok and index_enabled:
                pending_index_workers.append(queue_index_worker(spec, worker, returncode))
                batch_status.update_item(
                    status_state,
                    str(target["slug"]),
                    status="running",
                    message="インデックス待機中",
                    # 取得件数はここで打ち止めなので、index build 中は
                    # 「100% のまま固まった」表示を避ける。
                    progress_current=None,
                    progress_total=None,
                    progress_unit="",
                )
                write_status_state()
                print(f"[INDEX-QUEUE] {target['slug']} 検索インデックス更新を待機キューへ追加", flush=True)
                return

            finished_at = batch_status.now_text()
            record_target_result(
                spec,
                writer,
                handle,
                status_state=status_state,
                target=target,
                host=str(worker["host"]),
                overall_status=overall_status,
                overall_returncode=overall_returncode,
                scrape_returncode=int(returncode),
                index_status="skipped",
                index_returncode="",
                started_at=str(worker["started_at"]),
                finished_at=finished_at,
                stdout_log=str(worker["stdout_path"]),
                stderr_log=str(worker["stderr_path"]),
                index_stdout_log="",
                index_stderr_log="",
                message=summary,
                progress=progress,
            )
            if overall_returncode == 0:
                batch_status.invalidate_runtime_caches()
            completed_count += 1
            print(
                f"[DONE {completed_count}/{len(targets)}] {target['slug']} "
                f"[{target['system_type']}] returncode={overall_returncode} {summary}",
                flush=True,
            )
            if overall_returncode != 0:
                print(f"[WARN] {target['slug']} は returncode={overall_returncode} で終了しました。", flush=True)

        # 完了した index worker の結果を集約し、自治体の最終結果を確定する。
        def handle_completed_index_worker(index_worker: dict, returncode: int) -> None:
            nonlocal completed_count
            target = index_worker["target"]
            scrape_worker = index_worker["scrape_worker"]
            scrape_summary = summarize_worker(scrape_worker["stdout_path"], scrape_worker["stderr_path"])
            index_summary = summarize_worker(index_worker["stdout_path"], index_worker["stderr_path"])
            overall_status = "ok" if returncode == 0 else "failed"
            overall_returncode = int(index_worker["scrape_returncode"] if returncode == 0 else returncode)
            progress = extract_worker_progress_for_display(spec, scrape_worker)
            finished_at = batch_status.now_text()
            status_state["index_finished_at"] = finished_at
            # 同じプロセスで索引まで走らせた場合も、成否は待ち行列で確定させる。
            if returncode == 0:
                index_outbox.mark_done(spec.index_doc_type, str(target["slug"]))
            else:
                index_outbox.mark_failed(
                    spec.index_doc_type, str(target["slug"]), index_summary
                )
            record_target_result(
                spec,
                writer,
                handle,
                status_state=status_state,
                target=target,
                host=str(index_worker["host"]),
                overall_status=overall_status,
                overall_returncode=overall_returncode,
                scrape_returncode=int(index_worker["scrape_returncode"]),
                index_status="ok" if returncode == 0 else "failed",
                index_returncode=int(returncode),
                started_at=str(scrape_worker["started_at"]),
                finished_at=finished_at,
                stdout_log=str(scrape_worker["stdout_path"]),
                stderr_log=str(scrape_worker["stderr_path"]),
                index_stdout_log=str(index_worker["stdout_path"]),
                index_stderr_log=str(index_worker["stderr_path"]),
                message=f"{scrape_summary} / {index_summary}",
                progress=progress,
            )
            if returncode == 0:
                batch_status.invalidate_runtime_caches()
            completed_count += 1
            print(
                f"[DONE {completed_count}/{len(targets)}] {target['slug']} "
                f"[{target['system_type']}] returncode={overall_returncode} {scrape_summary} / {index_summary}",
                flush=True,
            )
            if returncode != 0:
                print(f"[WARN] {target['slug']} のインデックス更新は returncode={returncode} で終了しました。", flush=True)

        write_status_state()

        while pending_targets or active_workers or pending_index_workers or active_index_workers:
            now = time.time()
            made_progress = False

            if stop_controller.should_stop() and not shutdown_started:
                shutdown_started = True
                print("[STOP] 停止シグナルを受信しました。新規起動を止め、実行中の子プロセスを終了します。", flush=True)
                finished_at = batch_status.now_text()
                for target in pending_targets.remaining_targets():
                    batch_status.update_item(
                        status_state,
                        str(target["slug"]),
                        status="failed",
                        message="停止により未実行",
                        finished_at=finished_at,
                        returncode=stop_controller.returncode(),
                    )
                pending_targets.clear()
                for queued_worker in pending_index_workers:
                    batch_status.update_item(
                        status_state,
                        str(queued_worker["target"]["slug"]),
                        status="failed",
                        message="停止によりインデックス更新を中断",
                        finished_at=finished_at,
                        returncode=stop_controller.returncode(),
                    )
                pending_index_workers.clear()
                write_status_state()
                for worker in active_index_workers:
                    terminate_process_group(worker["process"])
                for worker in active_workers:
                    terminate_process_group(worker["process"])
                made_progress = True

            # 出力が止まった子は打ち切る。放っておくと task が「実行中」の
            # まま残り、以後の周期取得が投入されなくなる。
            for worker in stalled_workers(active_workers, args.target_stall_seconds):
                slug = str(worker["target"]["slug"])
                print(
                    f"[WARN] {slug}: {args.target_stall_seconds}秒 出力が無いので打ち切ります",
                    flush=True,
                )
                worker["stalled"] = True
                terminate_process_group(worker["process"])
                made_progress = True

            # 完了済み子プロセスを回収する。
            completed_workers: list[tuple[dict, int]] = []
            still_running: list[dict] = []
            for worker in active_workers:
                returncode = worker["process"].poll()
                if returncode is None:
                    still_running.append(worker)
                    continue
                close_worker_streams(worker)
                completed_workers.append((worker, scrape_worker_returncode(worker, returncode)))
            active_workers = still_running

            completed_index_workers: list[tuple[dict, int]] = []
            still_index_running: list[dict] = []
            for worker in active_index_workers:
                returncode = worker["process"].poll()
                if returncode is None:
                    still_index_running.append(worker)
                    continue
                close_index_worker(worker)
                completed_index_workers.append((worker, int(returncode)))
            active_index_workers = still_index_running

            if completed_workers or completed_index_workers:
                made_progress = True
            for worker, returncode in completed_workers:
                handle_completed_scrape_worker(worker, returncode)
            for index_worker, returncode in completed_index_workers:
                handle_completed_index_worker(index_worker, returncode)

            if pending_targets and not shutdown_started and cycle_time_is_up(args, cycle_started_at):
                deferred = pending_targets.remaining_targets()
                pending_targets.clear()
                defer_targets(status_state, deferred)
                write_status_state()
                made_progress = True
                print(
                    f"[INFO] 巡回を始めて {args.max_cycle_seconds} 秒たったので、残り {len(deferred)} 自治体を次の回へ回します",
                    flush=True,
                )

            # 空いた枠に、優先度順で起動可能な自治体を割り当てる。
            host_active_counts = count_active_by_host(active_workers)
            while pending_targets and len(active_workers) < args.parallel and not shutdown_started:
                # 同一ホストへの同時接続数と起動間隔だけを実行直前に判定する。
                # 優先度そのものはキュー内で維持される。
                def can_launch_target(target: dict) -> bool:
                    host = target_host(target)
                    if host_active_counts.get(host, 0) >= args.per_host_parallel:
                        return False
                    last_started_at = host_last_start_at.get(host, 0.0)
                    if last_started_at and now - last_started_at < args.per_host_start_interval:
                        return False
                    return True

                target = pending_targets.pop_runnable(can_launch_target)
                if target is None:
                    break

                # 数日走る一巡の途中で登録簿が変わる。起動の直前に引き直す。
                if spec.refresh_target is not None:
                    try:
                        refreshed, skip_reason = spec.refresh_target(target)
                    except Exception as exc:  # 引き直せないなら、そのまま走らせる
                        refreshed, skip_reason = target, ""
                        print(
                            f"[WARN] {target['slug']} の登録簿を引き直せませんでした: {exc}",
                            flush=True,
                        )
                    if refreshed is None:
                        finished_at = batch_status.now_text()
                        record_target_result(
                            spec,
                            writer,
                            handle,
                            status_state=status_state,
                            target=target,
                            host=target_host(target),
                            overall_status="skipped",
                            overall_returncode=0,
                            scrape_returncode=0,
                            index_status="skipped",
                            index_returncode="",
                            started_at="",
                            finished_at=finished_at,
                            stdout_log="",
                            stderr_log="",
                            index_stdout_log="",
                            index_stderr_log="",
                            message=skip_reason or "登録簿から外れました",
                            counted=False,
                        )
                        completed_count += 1
                        made_progress = True
                        print(
                            f"[INFO] {target['slug']} は今回の対象から外れました: "
                            f"{skip_reason or '登録簿から外れました'}",
                            flush=True,
                        )
                        now = time.time()
                        continue
                    target = refreshed

                host = target_host(target)
                launched_count += 1
                try:
                    worker = launch_worker(spec, target, args=args, run_logs_dir=run_logs_dir)
                except Exception as exc:
                    finished_at = batch_status.now_text()
                    stdout_path = run_logs_dir / f"{target['slug']}.log"
                    stderr_path = run_logs_dir / f"{target['slug']}.err.log"
                    error_message = f"起動失敗: {exc}"
                    try:
                        stderr_path.write_text(error_message + "\n", encoding="utf-8")
                    except Exception:
                        pass
                    record_target_result(
                        spec,
                        writer,
                        handle,
                        status_state=status_state,
                        target=target,
                        host=host,
                        overall_status="failed",
                        overall_returncode=-1,
                        scrape_returncode=-1,
                        index_status="skipped",
                        index_returncode="",
                        started_at="",
                        finished_at=finished_at,
                        stdout_log=str(stdout_path),
                        stderr_log=str(stderr_path),
                        index_stdout_log="",
                        index_stderr_log="",
                        message=error_message,
                    )
                    completed_count += 1
                    made_progress = True
                    print(f"[WARN] {target['slug']} の子プロセス起動に失敗しました: {exc}", flush=True)
                    now = time.time()
                    continue

                active_workers.append(worker)
                host_active_counts[host] = host_active_counts.get(host, 0) + 1
                host_last_start_at[host] = time.time()
                made_progress = True
                batch_status.update_item(
                    status_state,
                    str(target["slug"]),
                    status="running",
                    message="起動中",
                    started_at=str(worker["started_at"]),
                    pid=int(worker["process"].pid),
                )
                write_status_state()
                print(
                    f"[START {launched_count}/{len(targets)}] {target['name']} "
                    f"({target['slug']}, {target['system_type']}, {host}) pid={worker['process'].pid}",
                    flush=True,
                )
                now = time.time()

            # 待機中の index 更新を、build lock が取れたものから起動する。
            while pending_index_workers and len(active_index_workers) < args.index_parallel and not shutdown_started:
                launched_worker: dict | None = None
                for index, queued_worker in enumerate(pending_index_workers):
                    try:
                        candidate = launch_index_worker(spec, queued_worker, args=args, run_logs_dir=run_logs_dir)
                    except Exception as exc:
                        target = queued_worker["target"]
                        scrape_worker = queued_worker["scrape_worker"]
                        progress = extract_worker_progress_for_display(spec, scrape_worker)
                        finished_at = batch_status.now_text()
                        record_target_result(
                            spec,
                            writer,
                            handle,
                            status_state=status_state,
                            target=target,
                            host=str(queued_worker["host"]),
                            overall_status="failed",
                            overall_returncode=-1,
                            scrape_returncode=int(queued_worker["scrape_returncode"]),
                            index_status="failed",
                            index_returncode=-1,
                            started_at=str(scrape_worker["started_at"]),
                            finished_at=finished_at,
                            stdout_log=str(scrape_worker["stdout_path"]),
                            stderr_log=str(scrape_worker["stderr_path"]),
                            index_stdout_log="",
                            index_stderr_log="",
                            message=(
                                f"{summarize_worker(scrape_worker['stdout_path'], scrape_worker['stderr_path'])} / "
                                f"インデックス更新起動失敗: {exc}"
                            ),
                            progress=progress,
                        )
                        pending_index_workers.pop(index)
                        completed_count += 1
                        made_progress = True
                        print(f"[WARN] {target['slug']} のインデックス更新起動に失敗しました: {exc}", flush=True)
                        break

                    if candidate is None:
                        if time.time() >= float(queued_worker["deadline_at"]):
                            record_busy_index_result(
                                spec,
                                writer,
                                handle,
                                status_state=status_state,
                                queued_worker=queued_worker,
                                run_logs_dir=run_logs_dir,
                            )
                            pending_index_workers.pop(index)
                            completed_count += 1
                            made_progress = True
                            print(
                                f"[WARN] {queued_worker['target']['slug']} のインデックス更新はロック待ちのためスキップしました。",
                                flush=True,
                            )
                            break
                        continue

                    pending_index_workers.pop(index)
                    launched_worker = candidate
                    break

                if launched_worker is None:
                    break

                active_index_workers.append(launched_worker)
                made_progress = True
                status_state["index_started_at"] = batch_status.now_text()
                batch_status.update_item(
                    status_state,
                    str(launched_worker["target"]["slug"]),
                    status="running",
                    message=summarize_index_worker(spec, launched_worker),
                    pid=int(launched_worker["process"].pid),
                    **(extract_index_progress_for_display(spec, launched_worker) or {
                        "progress_current": 0,
                        "progress_total": index_worker_total(spec, launched_worker) or None,
                        "progress_unit": "document",
                    }),
                )
                write_status_state()
                print(
                    f"[INDEX-START] {launched_worker['target']['slug']} "
                    f"検索インデックスを更新中 pid={launched_worker['process'].pid}",
                    flush=True,
                )

            now = time.time()
            if (active_workers or active_index_workers) and (
                last_status_at == 0.0 or now - last_status_at >= args.refresh_seconds
            ):
                refresh_active_worker_heartbeats(
                    spec,
                    status_state,
                    active_workers,
                    active_index_workers,
                    pending_index_workers,
                    args=args,
                )
                print_status(
                    active_workers,
                    active_index_workers,
                    len(pending_index_workers),
                    completed_count,
                    len(targets),
                )
                last_status_at = now

            if pending_targets or active_workers or pending_index_workers or active_index_workers:
                if not made_progress:
                    time.sleep(1.0)

        for worker in active_workers:
            close_worker_streams(worker)
        for worker in active_index_workers:
            close_index_worker(worker)

    batch_status.finish_batch(status_state)
    batch_status.update_runtime_metrics(
        status_state,
        running_label="スクレイピング中",
        worker_capacity=args.parallel,
        worker_active_count=0,
        index_capacity=args.index_parallel,
        index_active_count=0,
        index_queue_count=0,
        per_host_capacity=args.per_host_parallel,
    )
    batch_status.write_state(spec.task_name, status_state)
    print(f"[DONE] {summary_path}", flush=True)
    if stop_controller.should_stop():
        return 143
    # 1 件も成功しなかった実行を 0 で終えると、周期そのものが成功に見える。
    # 取得元がまとめて落ちている、設定を壊した、といった形が隠れる。
    total_counted = TARGET_OUTCOMES["succeeded"] + TARGET_OUTCOMES["failed"]
    if targets and total_counted == 0:
        # 1 件も終端まで来ていない。子プロセスの起動が全部こけた形。
        print(
            f"[ERROR] {len(targets)}件のうち 1 件も実行できませんでした。",
            file=sys.stderr,
            flush=True,
        )
        return 1
    # 2〜3 件しか対象が無い実行で全部失敗しても、取得元がまとめて落ちた
    # 証拠にはならない。取り切れない区間を抱えた自治体だけが並ぶ日がある。
    # そこで 1 を返すと 15 分後に同じ実行が繰り返され、同じ取得元を叩き続ける。
    if (
        TARGET_OUTCOMES["failed"] >= ALL_FAILED_MIN_TARGETS
        and TARGET_OUTCOMES["succeeded"] == 0
    ):
        print(
            f"[ERROR] {TARGET_OUTCOMES['failed']}件すべてが失敗しました。"
            "取得元がまとめて落ちているか、設定が壊れている可能性があります。",
            file=sys.stderr,
            flush=True,
        )
        return 1
    return 0
