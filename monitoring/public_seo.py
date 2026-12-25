"""Run the existing storefront crawler on separate Japanese and English workers."""

import argparse
import base64
import gzip
import io
import json
import os
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from engine.crawl import Crawler, SITEMAPS, safe_url
from engine.storage import Store
from engine.tasks import check_page, reconcile_pages, sitemap, sitemap_membership


HOSTS = {
    "ja": frozenset(("www.contevanou.com", "contevanou.com")),
    "en": frozenset(("en.contevanou.com",)),
}
SAMPLE_COUNT = 8
MAX_OUTPUT_BYTES = 90_000
MAX_DECODED_BYTES = 4 * 1024 * 1024


def write_workflow_file(env_name, text):
    if name := os.getenv(env_name):
        with open(name, "a", encoding="utf-8") as output:
            output.write(text + "\n")


def discover():
    with Store(":memory:") as store:
        result = sitemap(store)
        membership = sitemap_membership(store)
    if not result["ok"]:
        raise SystemExit(f"Sitemap fetch incomplete ({result['complete_sources']}/{len(SITEMAPS)} sources).")

    pages = {locale: {} for locale in HOSTS}
    for url, sources in sorted(membership.items()):
        for locale, hosts in HOSTS.items():
            if safe_url(url, hosts):
                pages[locale][url] = sorted(sources)
                break
        else:
            raise SystemExit("A sitemap entry falls outside the two storefronts.")
    if any(not urls for urls in pages.values()):
        raise SystemExit("The sitemap inventory is missing one storefront.")
    inventory = base64.b64encode(gzip.compress(json.dumps(pages, separators=(",", ":")).encode(), mtime=0))
    if len(inventory) > MAX_OUTPUT_BYTES:
        raise SystemExit("The sitemap inventory exceeds the runner transfer limit.")
    counts = {locale: len(urls) for locale, urls in pages.items()}
    write_workflow_file("GITHUB_OUTPUT", "inventory=" + inventory.decode("ascii"))
    write_workflow_file(
        "GITHUB_STEP_SUMMARY",
        f"### サイトマップ\n\n4本から重複を除いた{sum(counts.values())} URLを取得しました。\n"
        f"日本語 {counts['ja']}件、英語 {counts['en']}件。\n",
    )
    print(json.dumps({"sitemaps": result["complete_sources"], **counts}))


def membership_for(locale):
    value = os.environ.get("CONTEVANOU_INVENTORY", "")
    if not value or len(value) > MAX_OUTPUT_BYTES:
        raise SystemExit("The sitemap inventory is missing or too large.")
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(base64.b64decode(value, validate=True))) as inventory:
            raw = inventory.read(MAX_DECODED_BYTES + 1)
        if len(raw) > MAX_DECODED_BYTES:
            raise ValueError("Inventory decompression limit")
        pages = json.loads(raw)[locale]
        if not isinstance(pages, dict) or not pages:
            raise ValueError("Missing storefront")
        for url, sources in pages.items():
            if not safe_url(url, HOSTS[locale]) or not isinstance(sources, list) or not sources:
                raise ValueError("Invalid sitemap entry")
            if not all(isinstance(source, str) and source in SITEMAPS for source in sources):
                raise ValueError("Unknown sitemap source")
    except (EOFError, KeyError, OSError, TypeError, ValueError) as error:
        raise SystemExit("The storefront inventory is invalid.") from error
    return pages


def inspect(locale, mode, output):
    membership = membership_for(locale)
    urls = sorted(membership)
    if mode == "smoke" and len(urls) > SAMPLE_COUNT:
        urls = [urls[index * len(urls) // SAMPLE_COUNT] for index in range(SAMPLE_COUNT)]

    deadline = time.monotonic() + 32 * 60
    with Store(":memory:") as store:
        crawler = Crawler(store, hosts=HOSTS[locale])
        deferred = 0
        for url in urls:
            if time.monotonic() >= deadline:
                break
            if check_page(store, crawler, url, membership) == "deferred":
                deferred += 1
        reconcile_pages(store, membership)
        consistency = store.get("summary", "seo_consistency") or {}
        pages = [{"url": url, **result} for url, result, _ in store.rows("pages", limit=len(urls))]

    status_counts = Counter(str(page["status"]) for page in pages)
    findings = sum(bool(page.get("issues")) for page in pages)
    missed = len(urls) - len(pages) - deferred
    summary = {
        "locale": locale, "mode": mode, "sitemap_urls": len(membership),
        "targeted": len(urls), "inspected": len(pages), "deferred": deferred, "missed": missed,
        "http_statuses": dict(status_counts), "pages_with_findings": findings,
        "consistency_findings": consistency.get("count", 0),
    }
    # Every field here is derived from a fetched public page; the workflow encrypts it before upload.
    detail = {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "summary": summary,
        "pages": [{key: page[key] for key in (
            "url", "final_url", "status", "reason", "issues", "title", "description",
            "canonical", "hreflang", "image_count", "missing_alt", "products",
            "video_count", "faq_count", "sitemaps", "text_hash",
        ) if key in page} for page in pages],
        "consistency": consistency,
    }
    output.write_text(json.dumps(detail, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # Workflow logs use counts only. The per-URL report is encrypted separately.
    name = {"ja": "日本語", "en": "英語"}[locale]
    write_workflow_file(
        "GITHUB_STEP_SUMMARY",
        f"### {name}の公開ページ\n\n"
        f"対象 {len(urls)}件、取得 {len(pages)}件、保留 {deferred}件、時間上限 {missed}件。\n"
        f"HTTP 200 {status_counts['200']}件、個別の検知項目あり {findings}件。\n",
    )
    print(json.dumps(summary, sort_keys=True))
    return int(bool(deferred or missed or not status_counts["200"]))


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("discover")
    shard = commands.add_parser("inspect")
    shard.add_argument("--locale", choices=HOSTS, required=True)
    shard.add_argument("--mode", choices=("smoke", "full"), required=True)
    shard.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "discover":
        discover()
        return 0
    return inspect(args.locale, args.mode, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
