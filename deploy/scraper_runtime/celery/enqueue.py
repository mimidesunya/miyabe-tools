#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[3]))

from deploy.scraper_runtime.celery.app import app, GIJIROKU_INDEX_QUEUE, NEWS_QUEUE, REIKI_INDEX_QUEUE
from deploy.scraper_runtime.celery import index_enqueue
from deploy.scraper_runtime.celery import runtime as celery_runtime


TASK_CHOICES = {
    "gijiroku-cycle": ("deploy.scraper_runtime.celery.tasks.run_gijiroku_cycle", "gijiroku"),
    "gijiroku-rebuild": ("deploy.scraper_runtime.celery.tasks.run_gijiroku_rebuild", "gijiroku"),
    "gijiroku-index": ("deploy.scraper_runtime.celery.tasks.run_gijiroku_index_update", GIJIROKU_INDEX_QUEUE),
    "reiki-cycle": ("deploy.scraper_runtime.celery.tasks.run_reiki_cycle", "reiki"),
    "reiki-rebuild": ("deploy.scraper_runtime.celery.tasks.run_reiki_rebuild", "reiki"),
    "reiki-index": ("deploy.scraper_runtime.celery.tasks.run_reiki_index_update", REIKI_INDEX_QUEUE),
    "news-fetch": ("deploy.scraper_runtime.celery.tasks.run_news_fetch", NEWS_QUEUE),
}


# 前回失敗分の再試行と自治体絞り込みを受け付ける周期タスク。
CYCLE_TASKS = {"gijiroku-cycle", "reiki-cycle"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Celery queue にスクレイパ task を投入します。")
    parser.add_argument(
        "task",
        choices=sorted(TASK_CHOICES.keys()),
        help="投入する task 名",
    )
    parser.add_argument(
        "--filter",
        default="",
        help="gijiroku-cycle / reiki-cycle の自治体絞り込み",
    )
    parser.add_argument(
        "--slug",
        default="",
        help="*-index task で更新する自治体 slug",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="周期タスクで前回失敗対象を一度だけ再試行する",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    task_name, queue_name = TASK_CHOICES[args.task]
    kwargs = {}
    if args.task in CYCLE_TASKS and args.filter.strip():
        kwargs["name_filter"] = args.filter.strip()
    if args.retry_failed:
        if args.task not in CYCLE_TASKS:
            print("--retry-failed is only valid for " + " / ".join(sorted(CYCLE_TASKS)), file=sys.stderr)
            return 2
        kwargs["retry_failed"] = True
    if args.task.endswith("-index"):
        slug = args.slug.strip()
        if slug == "":
            print("--slug is required for index tasks", file=sys.stderr)
            return 2
        kwargs["slug"] = slug
        # 同じ自治体を二重に積まない。索引キューに 2,820 件溜まっていたとき、
        # 中身は 450 自治体でしかなかった。
        if not index_enqueue.claim(app, task_name, slug):
            print(
                json.dumps(
                    {
                        "task": args.task,
                        "queue": queue_name,
                        "task_name": task_name,
                        "task_id": "",
                        "slug": slug,
                        "skipped": "already_queued",
                    },
                    ensure_ascii=False,
                )
            )
            return 0
    result = app.send_task(task_name, kwargs=kwargs, queue=queue_name)
    if args.task in CYCLE_TASKS and not kwargs.get("name_filter"):
        # 毎分の判定が、worker が受け取る前にもう 1 回積まないように。
        celery_runtime.mark_full_cycle(args.task.removesuffix("-cycle"), "dispatched")
    print(
        json.dumps(
            {
                "task": args.task,
                "queue": queue_name,
                "task_name": task_name,
                "task_id": result.id,
                "filter": kwargs.get("name_filter", ""),
                "slug": kwargs.get("slug", ""),
                "retry_failed": bool(kwargs.get("retry_failed", False)),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
