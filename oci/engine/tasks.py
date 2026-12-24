import json
import hashlib
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict, deque
from pathlib import Path
from urllib.parse import urlsplit

from .crawl import (Crawler, OWN_HOSTS, ROOTS, SITEMAPS, inspect_page, safe_url,
                    valid_gtin, xml_locations)
from .storage import secret


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
REPO = PACKAGE_ROOT if (PACKAGE_ROOT / "ai_sync").is_dir() else PACKAGE_ROOT.parent
DATA = Path(os.getenv("ENGINE_DATA", "/var/lib/contevanou"))


def health(store):
    crawler = Crawler(store)
    endpoints = [*ROOTS, "https://sitemaps.contevanou.com/sitemap-supplement.xml"]
    endpoints.extend(url for url in os.getenv("ENGINE_PUBLIC_PROBES", "").split() if safe_url(url, OWN_HOSTS))
    statuses = {}
    for url in dict.fromkeys(endpoints):
        reply = crawler.get(url)
        store.put("health", url, reply.meta())
        statuses[url] = reply.status
    return {"statuses": statuses, "ok": all(status == 200 for status in statuses.values())}


def sitemap(store):
    crawler = Crawler(store)
    results = {}
    complete = 0
    expanded = {}
    for root in SITEMAPS:
        pending = deque([root])
        visited, locations = set(), set()
        errors = []
        while pending and len(visited) < 150:
            url = pending.popleft()
            if url in visited:
                continue
            visited.add(url)
            if not safe_url(url, OWN_HOSTS):
                errors.append({"reason": "unexpected_sitemap_host", "url": url})
                continue
            if url not in expanded:
                reply = crawler.get(url, cache_age=900)
                if reply.status != 200 or reply.reason:
                    expanded[url] = reply.meta()
                else:
                    try:
                        expanded[url] = xml_locations(reply.body)
                    except (ValueError, ET.ParseError):
                        expanded[url] = {"reason": "invalid_xml", "url": url}
            info = expanded[url]
            if isinstance(info, dict):
                errors.append(info)
                continue
            name, children = info
            if name == "sitemapindex":
                pending.extend(child for child in children if child not in visited)
            else:
                locations.update(child for child in children if safe_url(child, OWN_HOSTS))
        if pending:
            errors.append({"reason": "sitemap_file_limit"})
        if not locations:
            errors.append({"reason": "empty_sitemap"})
        store.put("sitemaps", root, {"status": "partial" if errors else "ok",
                                    "files": len(visited), "found": len(locations), "errors": errors[:20]})
        if not errors:
            store.put("sitemap_urls", root, {"urls": sorted(locations)})
            complete += 1
        results[root] = len(locations)
    return {"sources": results, "complete_sources": complete, "ok": complete == len(SITEMAPS),
            "unique_urls": len(sitemap_membership(store))}


def sitemap_membership(store):
    membership = defaultdict(set)
    for source, data, _ in store.rows("sitemap_urls"):
        for url in data["urls"]:
            membership[url].add(source)
    return membership


def check_page(store, crawler, url, membership):
    previous = store.get("pages", url) or {}
    reply = crawler.get(url, previous=previous)
    if reply.status == 304 and previous:
        current = previous
    else:
        current = inspect_page(reply)
    current["sitemaps"] = sorted(membership.get(url, set()))
    if reply.reason == "retry_after":
        return "deferred"
    if previous.get("text_hash") and current.get("text_hash") and previous["text_hash"] != current["text_hash"]:
        store.put("page_changes", url, {"before": previous["text_hash"], "after": current["text_hash"],
                                        "before_title": previous.get("title"), "after_title": current.get("title")})
    if reply.status not in (200, 304) and previous.get("text_hash"):
        current["last_good_hash"] = previous["text_hash"]
    store.put("pages", url, current)
    return "checked"


def audit(store, limit=None, http_only=False):
    membership = sitemap_membership(store)
    if not membership:
        sitemap(store)
        membership = sitemap_membership(store)
    if not membership:
        return {"ok": False, "reason": "no_verified_sitemaps", "checked": 0}
    crawler = Crawler(store)
    old = {url: timestamp for url, _, timestamp in store.rows("pages", limit=50000)}
    urls = sorted(membership, key=lambda url: (old.get(url, 0), url))
    if limit is not None:
        urls = urls[:limit]
    elif http_only:
        urls = urls[: min(100, int(os.getenv("ENGINE_HOURLY_PAGES", "35")))]
    done = Counter()
    for url in urls:
        done[check_page(store, crawler, url, membership)] += 1
    if not http_only:
        reconcile_pages(store, membership)
        check_links(store, crawler, membership, limit=10 if limit else 75)
    store.cleanup("page_changes", 30 * 86400)
    return {"eligible": len(membership), **done, "ok": bool(done["checked"]) and not done["deferred"]}


def reconcile_pages(store, membership):
    rows = {url: data for url, data, _ in store.rows("pages", 50000) if data.get("status") == 200}
    issues = []
    by_gtin = defaultdict(set)
    by_sku = defaultdict(set)
    for url, row in rows.items():
        if url not in membership:
            issues.append({"url": url, "issue": "sitemap_missing"})
        canon = (row.get("canonical") or [url])[0]
        path = urlsplit(canon).path.rstrip("/")
        for product in row.get("products", []):
            for gtin in product["gtins"]:
                if valid_gtin(gtin) and product["sku"]:
                    by_gtin[gtin].add((path, product["sku"].casefold()))
            if product["sku"] and product["mpn"]:
                by_sku[product["sku"].casefold()].add(product["mpn"].casefold())
        for language, links in row.get("hreflang", {}).items():
            if not language.startswith(("ja", "en")):
                continue
            for target in links:
                counterpart = rows.get(target)
                if target == url or not counterpart:
                    continue
                if url not in {value for targets in counterpart.get("hreflang", {}).values() for value in targets}:
                    issues.append({"url": url, "target": target, "issue": "hreflang_return_missing"})
                if row.get("products") and counterpart.get("products"):
                    def ids(item):
                        return {(p["sku"], p["mpn"], tuple(p["gtins"])) for p in item["products"]
                                if any([p["sku"], p["mpn"], p["gtins"]])}
                    if ids(row) != ids(counterpart):
                        issues.append({"url": url, "target": target, "issue": "translated_product_ids_differ"})
                if row.get("faq_count", 0) != counterpart.get("faq_count", 0):
                    issues.append({"url": url, "target": target, "issue": "translated_faq_count_differs"})
    for key, observed in by_gtin.items():
        if len({sku for _, sku in observed}) > 1:
            issues.append({"value": key, "issue": "gtin_has_multiple_skus", "count": len(observed)})
    for key, observed in by_sku.items():
        if len(observed) > 1:
            issues.append({"value": key, "issue": "sku_has_multiple_mpns", "count": len(observed)})
    store.put("summary", "seo_consistency", {"count": len(issues), "findings": issues[:1000]})


def check_links(store, crawler, membership, limit):
    found = defaultdict(set)
    pages = {url: data for url, data, _ in store.rows("pages", 50000)}
    for source, page in pages.items():
        for url in page.get("links", []):
            if urlsplit(url).path.startswith(("/cart", "/account", "/search", "/checkout")):
                continue
            found[url].add(source)
    seen = {url: at for url, _, at in store.rows("links", 50000)}
    candidates = [url for url in found if url not in membership and url not in pages]
    for url in sorted(candidates, key=lambda link: (seen.get(link, 0), link))[:limit]:
        reply = crawler.get(url)
        if reply.reason != "retry_after":
            store.put("links", url, {**reply.meta(), "sources": sorted(found[url])[:10]})
    for url in found.keys() & pages.keys():
        page = pages[url]
        if page.get("status", 0) >= 400:
            store.put("links", url, {"status": page["status"], "sources": sorted(found[url])[:10]})
        elif url in seen and page.get("status") == 200:
            store.put("links", url, {"status": 200, "sources": sorted(found[url])[:10]})
    store.cleanup("links", 14 * 86400)


def ai_health(store):
    crawler = Crawler(store)
    checks, descriptors = {}, []
    for root in ROOTS:
        for path in ("/llms.txt", "/llms-full.txt", "/agents.md", "/.well-known/ucp"):
            url = root + path
            reply = crawler.get(url, cache_age=180)
            item = {**reply.meta(), "valid": False}
            if reply.status == 200 and reply.body and not reply.reason:
                if path.endswith("/ucp"):
                    try:
                        data = json.loads(reply.body)
                        item["version"] = data["ucp"]["version"]
                        item["valid"] = bool(item["version"])
                        descriptors.append(item["version"])
                    except (ValueError, KeyError, TypeError):
                        pass
                else:
                    text = reply.body.decode("utf-8-sig", errors="replace")
                    item["valid"] = "<html" not in text[:300].lower() and bool(text.strip())
                    item["digest"] = hashlib.sha256(reply.body).hexdigest()
                    previous = store.get("ai", url) or {}
                    if previous.get("digest") and item["digest"] != previous["digest"]:
                        store.put("ai_changes", url, {"previous": previous["digest"], "current": item["digest"]})
            store.put("ai", url, item)
            checks[url] = item["valid"]
    return {"valid": sum(checks.values()), "total": len(checks), "ucp_versions": descriptors,
            "ok": all(checks.values()) and len(set(descriptors)) == 1}


def repo_check(script, env=None, args=(), timeout=1800):
    result = subprocess.run([sys.executable, str(REPO / "ai_sync" / script), *args], check=False,
                            capture_output=True, text=True, timeout=timeout, env=env)
    # Only record the allowlisted summary lines; callers can inspect the rest at the source.
    public = [line[:320] for line in result.stdout.splitlines()
              if re.match(r"^(CHECK|ASK|BOT count|BOT firewall visibility)(?: |$|_)", line)]
    return {"ok": result.returncode == 0, "exit_status": result.returncode, "result": public[-100:]}


def ask_audit(store):
    if os.getenv("ENGINE_ASK_AUDIT", "0") != "1":
        return {"configured": False, "requires": "既存のAsk監視と実行枠を照合後に有効化"}
    result = repo_check("verify.py", args=("--booking",), timeout=1200)
    store.put("summary", "ask_mcp", result)
    return {"ok": result["ok"], "lines": len(result["result"])}


def crawler_access(store):
    token = secret("CF_READ_TOKEN")
    if not token:
        return {"configured": False, "requires": "Cloudflareの読み取りトークン"}
    env = os.environ | {"CF_AI": token}
    result = repo_check("monitor.py", env=env, timeout=180)
    store.put("summary", "ai_crawlers", result)
    return {"ok": result["ok"], "lines": len(result["result"])}


def host_metrics(store):
    path = DATA / "host.json"
    if not path.is_file():
        return {"configured": False, "requires": "OCIホストからの計測ファイル"}
    data = json.loads(path.read_text())
    stale = time.time() - data.get("measured", 0) > 900
    data["stale"] = stale
    store.put("summary", "host", data)
    quota = DATA / "oci-limits.json"
    if quota.is_file():
        data = json.loads(quota.read_text())
        data["stale"] = time.time() - data.get("measured", 0) > 36 * 3600
        store.put("summary", "oci_limits", data)
    return {"ok": not stale, "limits_configured": quota.is_file()}
