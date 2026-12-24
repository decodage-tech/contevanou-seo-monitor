import csv
import hashlib
import io
import json
import os
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .crawl import Crawler, safe_url


ECB = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
TOKYO = ZoneInfo("Asia/Tokyo")
CONDITIONS = {"new", "unworn", "used"}
MARKETS = {"japan", "chrono24", "supplier", "manufacturer"}


def sources():
    path = os.getenv("MARKET_SOURCES_FILE", "")
    if not path:
        return []
    value = json.loads(Path(path).read_text())
    if not isinstance(value, list) or len(value) > 75:
        raise ValueError("Expected up to 75 authorized feed records")
    for entry in value:
        url = entry.get("url", "")
        hosts = frozenset(entry.get("hosts", []))
        if (entry.get("market") not in MARKETS or entry.get("format") not in {"json", "csv"}
                or not safe_url(url, hosts) or not entry.get("permission_reference")):
            raise ValueError("Each feed needs a documented permission, format, and HTTPS hosts")
    return value


def decimal(value):
    parsed = Decimal(str(value))
    if not parsed.is_finite() or parsed < 0 or parsed > 1_000_000_000_000:
        raise InvalidOperation
    return parsed


def rates(store):
    reply = Crawler(store, {urlsplit(ECB).hostname}, spacing=2).get(ECB, cache_age=4 * 3600)
    if reply.status == 200 and reply.body:
        try:
            root = ET.fromstring(reply.body)
            for row in root.iter():
                if not row.get("time"):
                    continue
                reference = {x.get("currency"): x.get("rate") for x in row if x.get("currency") and x.get("rate")}
                store.put("summary", "fx", {"date": row.get("time"), "rates": {**reference, "EUR": "1"}, "url": ECB})
                break
        except ET.ParseError:
            pass
    known = store.get("summary", "fx") or {}
    if known.get("date") and (datetime.now(TOKYO).date() - date.fromisoformat(known["date"])).days <= 5:
        return {key: decimal(value) for key, value in known["rates"].items()}
    return {}


def money_jpy(price, currency, benchmark):
    if currency == "JPY":
        return price.quantize(Decimal("1"))
    if benchmark.get(currency) and benchmark.get("JPY"):
        return (price * benchmark["JPY"] / benchmark[currency]).quantize(Decimal("1"))
    return None


def get_records(source, reply):
    text = reply.body.decode("utf-8-sig")
    if source["format"] == "csv":
        return list(csv.DictReader(io.StringIO(text)))
    items = json.loads(text)
    return items if isinstance(items, list) else items.get("items", [])


def capture(store, only_supplier=False):
    configured = [f for f in sources() if not only_supplier or f["market"] == "supplier"]
    if not configured:
        return {"configured": False, "requires": "許可範囲が確認できる時計価格・メーカー・在庫フィード"}
    benchmark = rates(store)
    current = datetime.now(TOKYO)
    observed = 0
    statuses = []
    for source in configured:
        feed = source["url"]
        hosts = frozenset(source["hosts"])
        # Keep the host and permission guard identical for feeds and redirects.
        reply = Crawler(store, hosts, spacing=3).get(feed, cache_age=600)
        status = {"feed": source.get("name", urlsplit(feed).hostname), "status": reply.status, "accepted": 0}
        statuses.append(status)
        if reply.status != 200 or reply.reason:
            status["reason"] = reply.reason or "feed_unavailable"
            continue
        try:
            records = get_records(source, reply)
            if not isinstance(records, list) or len(records) > 15000:
                raise ValueError("bad feed count")
        except (ValueError, AttributeError):
            status["reason"] = "unsupported_feed_data"
            continue
        for row in records:
            if not isinstance(row, dict):
                continue
            try:
                model, reference, brand = [str(row.get(k) or "").strip()[:250] for k in ("model", "reference", "brand")]
                condition = str(row.get("condition") or "").strip()
                currency = str(row.get("currency") or "").upper()
                if not all((model, reference, brand)) or condition not in CONDITIONS:
                    continue
                price = decimal(row["price"]) if str(row.get("price", "")).strip() else None
                if price is not None and (len(currency) != 3 or not currency.isascii() or not currency.isalpha()):
                    continue
                raw_date = str(row.get("release_date") or "").strip()
                release = date.fromisoformat(raw_date) if raw_date else None
                list_price = decimal(row["list_price_jpy"]) if str(row.get("list_price_jpy", "")).strip() else None
            except (InvalidOperation, ValueError):
                continue
            listing = str(row.get("url") or feed)
            if not safe_url(listing, hosts):
                continue
            key = hashlib.sha256(f"{feed}\n{row.get('id') or listing}\n{reference}\n{condition}".encode()).hexdigest()
            jpy = money_jpy(price, currency, benchmark) if price is not None else None
            item = {"brand": brand, "model": model, "reference": reference, "condition": condition,
                    "price": str(price) if price is not None else None, "currency": currency,
                    "price_jpy": str(jpy) if jpy is not None else None, "stock": str(row.get("stock") or "")[:120],
                    "release_date": release.isoformat() if release else None,
                    "japan_limited": str(row.get("japan_limited", "")).lower() in {"true", "1", "yes"},
                    "limited_count": str(row.get("limited_count") or "")[:80],
                    "list_price_jpy": str(list_price) if list_price is not None else None,
                    "image_url": str(row.get("image_url") or "")[:1500],
                    "manufacturer_url": str(row.get("manufacturer_url") or "")[:1500],
                    "url": listing, "source": feed, "market": source["market"], "fetched_at": current.isoformat()}
            prior = store.get("market_quotes", key)
            if prior and source["market"] == "supplier" and any(prior[k] != item[k] for k in ("price", "stock", "currency")):
                store.put("supplier_changes", key, {"previous": prior, "current": item})
            store.put("market_quotes", key, item)
            observed += 1
            status["accepted"] += 1
    store.cleanup("market_quotes", 14 * 86400)
    store.cleanup("supplier_changes", 30 * 86400)
    if not only_supplier:
        report(store, current, statuses)
    return {"ok": observed > 0 and all(status["status"] == 200 and not status.get("reason") for status in statuses),
            "quotes": observed, "sources": statuses}


def report(store, current, statuses):
    matched = defaultdict(lambda: defaultdict(list))
    releases, above_list = [], []
    cutoff = time.time() - 36 * 3600
    for _, quote, touched in store.rows("market_quotes", 50000):
        if touched < cutoff:
            continue
        reference = "".join(c for c in quote["reference"].upper() if c.isalnum())
        if quote["price_jpy"] is not None:
            matched[quote["brand"].casefold(), reference, quote["condition"]][quote["market"]].append(quote)
        if (quote["market"] == "manufacturer" and quote["release_date"]
                and current.date() - timedelta(days=7) <= date.fromisoformat(quote["release_date"]) <= current.date()):
            releases.append(quote)
        if (quote["price_jpy"] and quote["list_price_jpy"]
                and Decimal(quote["price_jpy"]) >= Decimal(quote["list_price_jpy"]) * Decimal("1.20")):
            above_list.append(quote)
    differences = []
    for markets in matched.values():
        if not markets["japan"] or not markets["chrono24"]:
            continue
        local = min(markets["japan"], key=lambda q: Decimal(q["price_jpy"]))
        overseas = min(markets["chrono24"], key=lambda q: Decimal(q["price_jpy"]))
        difference = Decimal(overseas["price_jpy"]) - Decimal(local["price_jpy"])
        if difference:
            differences.append({"japan": local, "chrono24": overseas, "difference_jpy": int(difference)})
    differences.sort(key=lambda item: abs(item["difference_jpy"]), reverse=True)
    store.put("market_reports", current.date().isoformat(), {"as_of": current.isoformat(), "sources": statuses,
              "differences": differences[:150], "above_list": above_list[:150],
              "japan_limited": [q for q in releases if q["japan_limited"]][:150], "new_releases": releases[:150]})
    store.cleanup("market_reports", 90 * 86400)
