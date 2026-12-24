import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

from . import market, services, tasks
from .storage import Store


TOKYO = ZoneInfo("Asia/Tokyo")
FUNCTIONS = {
    "health": tasks.health, "sitemap": tasks.sitemap,
    "http": lambda store: tasks.audit(store, http_only=True), "audit": tasks.audit,
    "ai": tasks.ai_health, "ask": tasks.ask_audit, "ai_crawlers": tasks.crawler_access,
    "shopify": services.shopify, "translations": services.translations,
    "gsc": services.gsc, "merchant": services.merchant, "dns": services.cloudflare,
    "market": market.capture, "supplier": lambda store: market.capture(store, only_supplier=True),
    "host": tasks.host_metrics,
}
INTERVALS = {"health": 5, "sitemap": 60, "http": 60, "ai": 15, "shopify": 60,
             "dns": 60, "supplier": 60, "host": 5}
DAILY = {"audit": (2, 0), "gsc": (5, 0), "merchant": (5, 30), "translations": (6, 0),
         "ai_crawlers": (6, 15), "ask": (6, 30), "market": (7, 0)}


def run(task, slot, sqlite=None, limit=None):
    with Store(sqlite) as store:
        if not store.claim(task, slot):
            return "duplicate", {}
        try:
            result = tasks.audit(store, limit=limit) if task == "audit" and limit is not None else FUNCTIONS[task](store)
            state = ("waiting" if result.get("configured") is False else "error" if result.get("ok") is False else "ok")
        except Exception as exc:
            # Provider error bodies and tracebacks can contain credentials or private product data.
            state, result = "error", {"error": str(exc) if isinstance(exc, services.ApiUnavailable) else type(exc).__name__}
        store.finish(task, slot, state, result)
        print(f"{datetime.now(TOKYO).isoformat()} {task} {state}", flush=True)
        return state, result


def due(now, intervals=INTERVALS, daily=DAILY):
    for task, minutes in intervals.items():
        seconds = int(now.timestamp())
        at = datetime.fromtimestamp(seconds - seconds % (minutes * 60), TOKYO)
        yield task, at.isoformat(timespec="minutes")
    for task, (hour, minute) in daily.items():
        if (now.hour, now.minute) >= (hour, minute):
            yield task, now.replace(hour=hour, minute=minute, second=0, microsecond=0).isoformat(timespec="minutes")


def scheduler(sqlite=None, once=False, enable=None):
    last, running = {}, {}
    enabled = set(enable.split(",")) if enable else set(FUNCTIONS)
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="health") as health_pool, \
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="crawl") as crawl_pool, \
            ThreadPoolExecutor(max_workers=2, thread_name_prefix="service") as service_pool:
        while True:
            now = datetime.now(TOKYO)
            queue = list(due(now))
            if "shopify" in enabled and services.shop_host() and os.getenv("SHOPIFY_WEBHOOK_ENABLED") == "1":
                with Store(sqlite) as store:
                    event = store.rows("shopify_events", 1)
                    latest = (store.get("summary", "shopify") or {}).get("checked_at", 0)
                if event and event[0][2] > latest:
                    at = now.replace(minute=(now.minute // 5) * 5, second=0, microsecond=0)
                    queue = [(name, slot) for name, slot in queue if name != "shopify"]
                    queue.append(("shopify", at.isoformat(timespec="minutes")))
            for task, slot in queue:
                if task in running and running[task].done():
                    try:
                        running.pop(task).result()
                    except Exception as exc:
                        last.pop(task, None)
                        print(f"{task} storage {type(exc).__name__}", file=sys.stderr, flush=True)
                if task not in enabled or task in running or last.get(task) == slot:
                    continue
                pool = (health_pool if task in {"health", "ai", "host"}
                        else crawl_pool if task in {"audit", "http", "sitemap"} else service_pool)
                running[task] = pool.submit(run, task, slot, sqlite)
                last[task] = slot
            if once:
                return
            time.sleep(20)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sqlite", help="Isolated test database path")
    commands = parser.add_subparsers(dest="command", required=True)
    worker = commands.add_parser("schedule")
    worker.add_argument("--once", action="store_true")
    worker.add_argument("--tasks", default=os.getenv("ENGINE_TASKS"))
    task = commands.add_parser("run")
    task.add_argument("task", choices=sorted(FUNCTIONS))
    task.add_argument("--limit", type=int)
    commands.add_parser("status")
    commands.add_parser("serve")
    args = parser.parse_args()
    if args.command == "schedule":
        scheduler(args.sqlite, args.once, args.tasks)
    elif args.command == "run":
        state, result = run(args.task, "manual/" + datetime.now(TOKYO).isoformat(), args.sqlite, args.limit)
        print(json.dumps(result, ensure_ascii=False))
        return 1 if state == "error" else 0
    elif args.command == "status":
        with Store(args.sqlite) as store:
            print(json.dumps(store.latest_runs(), ensure_ascii=False, indent=2))
    else:
        from waitress import serve

        from .web import app

        serve(app(args.sqlite), host="0.0.0.0", port=8080, max_request_body_size=1024 * 1024, threads=4)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
