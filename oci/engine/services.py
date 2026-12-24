import json
import os
import re
import time
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from urllib.parse import quote, urlsplit

import requests

from .crawl import OWN_HOSTS, safe_url
from .storage import secret
from .tasks import sitemap_membership


SHOP_VERSION = "2026-10"
VARIANTS = """query MonitorVariants($after: String) {
  productVariants(first: 75, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes {
      id sku barcodes(first: 4) { nodes { value } } price inventoryQuantity inventoryPolicy updatedAt inventoryItem { tracked }
      media(first: 3) { nodes { ... on MediaImage { image { url altText } } } }
      product { id title handle status updatedAt vendor featuredMedia { ... on MediaImage { image { url altText } } } }
    }
  }
}"""
TRANSLATIONS = """query MonitorTranslations($after: String) {
  translatableResources(resourceType: PRODUCT, first: 60, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { resourceId translations(locale: \"en\") { key value outdated } }
  }
}"""
LOCATION = """query MonitorLocation($after: String, $location: ID!) {
  location(id: $location) {
    inventoryLevels(first: 100, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes { item { tracked variant { id } } quantities(names: [\"available\"]) { name quantity } }
    }
  }
}"""


class ApiUnavailable(RuntimeError):
    pass


def request_json(session, method, url, **kwargs):
    try:
        with session.request(method, url, allow_redirects=False, timeout=25, **kwargs) as response:
            if not 200 <= response.status_code < 300:
                raise ApiUnavailable(f"HTTP_{response.status_code}")
            return response.json()
    except (requests.RequestException, ValueError) as exc:
        raise ApiUnavailable(type(exc).__name__) from None


def shop_host():
    host = os.getenv("SHOPIFY_SHOP", "").lower().strip()
    if re.fullmatch(r"[a-z0-9][a-z0-9-]*\.myshopify\.com", host):
        return host
    return ""


def shopify_nodes(session, host, query, keys, variables=None):
    cursor = None
    for _ in range(70):
        raw = request_json(session, "POST", f"https://{host}/admin/api/{SHOP_VERSION}/graphql.json",
                           json={"query": query, "variables": {**(variables or {}), "after": cursor}})
        if raw.get("errors"):
            codes = sorted({str(error.get("extensions", {}).get("code") or "GRAPHQL_ERROR")
                            for error in raw["errors"]})
            raise ApiUnavailable("/".join(codes))
        data = raw.get("data")
        for key in keys:
            data = (data or {}).get(key)
        if not data:
            raise ApiUnavailable("GRAPHQL_DATA_MISSING")
        yield from data["nodes"]
        item = data["pageInfo"]
        if not item["hasNextPage"]:
            return
        cursor = item["endCursor"]
        quota = raw.get("extensions", {}).get("cost", {}).get("throttleStatus", {})
        restored = quota.get("restoreRate", 0)
        if restored:
            time.sleep(max(0.3, (120 - quota.get("currentlyAvailable", 120)) / restored))
        else:
            time.sleep(1)
    raise ApiUnavailable("GRAPHQL_PAGE_LIMIT")


def shopify(store):
    host, token = shop_host(), secret("SHOPIFY_ADMIN_TOKEN")
    if not host or not token:
        return {"configured": False, "requires": "Shopify Admin APIの読み取り権限"}
    previous = {key: item for key, item, _ in store.rows("shopify_variants", 20000)}
    with requests.Session() as session:
        session.headers["X-Shopify-Access-Token"] = token
        variants = {p["id"].rsplit("/", 1)[1]: p for p in shopify_nodes(session, host, VARIANTS, ("productVariants",))}
        location = os.getenv("SHOPIFY_LOCATION_ID", "")
        levels = {}
        if re.fullmatch(r"gid://shopify/Location/[0-9]+", location):
            for row in shopify_nodes(session, host, LOCATION, ("location", "inventoryLevels"), {"location": location}):
                variant = row["item"].get("variant")
                if variant and row["item"].get("tracked"):
                    levels[variant["id"].rsplit("/", 1)[1]] = next((q["quantity"] for q in row["quantities"] if q["name"] == "available"), None)
        for key, variant in variants.items():
            variant["barcodes"] = [barcode["value"] for barcode in variant["barcodes"]["nodes"] if barcode.get("value")]
            variant["images"] = [media["image"] for media in variant.pop("media")["nodes"] if media.get("image")]
            if not variant.get("inventoryItem", {}).get("tracked"):
                variant["inventoryQuantity"] = None
            if location:
                variant["locationAvailable"] = levels.get(key)
            old = previous.get(key, {})
            if old:
                changed = {field: {"previous": old.get(field), "current": variant.get(field)}
                           for field in ("price", "inventoryQuantity", "locationAvailable", "sku", "barcodes", "images")
                           if old.get(field) != variant.get(field)}
                if changed:
                    store.put("shopify_changes", key, changed)
            else:
                store.put("shopify_changes", key, {"new": variant["product"]["status"]})
            store.put("shopify_variants", key, variant)
        for key in previous.keys() - variants.keys():
            store.sql("DELETE FROM documents WHERE kind=? AND key=?", ("shopify_variants", key))
            store.put("shopify_changes", key, {"missing_from_catalog": True})
        result = {"ok": True, "variants": len(variants), "location_variants": len(levels),
                  "removed": len(previous.keys() - variants.keys())}
        store.put("summary", "shopify", {**result, "checked_at": int(time.time())})
        return result


def translations(store):
    host, token = shop_host(), secret("SHOPIFY_ADMIN_TOKEN")
    if not host or not token:
        return {"configured": False, "requires": "Shopify read_translations"}
    variants = {v["product"]["id"]: v["product"] for _, v, _ in store.rows("shopify_variants", 20000)}
    count, findings = 0, []
    with requests.Session() as session:
        session.headers["X-Shopify-Access-Token"] = token
        for row in shopify_nodes(session, host, TRANSLATIONS, ("translatableResources",)):
            product = variants.get(row["resourceId"])
            if not product or product["status"] != "ACTIVE":
                continue
            count += 1
            active = {t["key"]: t for t in row["translations"] if t.get("value")}
            missing = sorted({"title", "body_html"} - active.keys())
            outdated = sorted(k for k, v in active.items() if v.get("outdated"))
            if missing or outdated:
                findings.append({"handle": product["handle"], "missing": missing, "outdated": outdated})
    result = {"ok": True, "products": count, "findings": len(findings)}
    store.put("summary", "shopify_translations", {**result, "samples": findings[:250]})
    return result


def google_session(scope):
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2.service_account import Credentials

    path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "")
    if not path:
        return None
    return AuthorizedSession(Credentials.from_service_account_file(path, scopes=[scope]))


def gsc(store):
    property_url = os.getenv("GSC_PROPERTY", "").strip()
    if not property_url or not os.getenv("GOOGLE_APPLICATION_CREDENTIALS"):
        return {"configured": False, "requires": "Search Consoleのプロパティへの読み取り権限"}
    if property_url == "sc-domain:contevanou.com":
        eligible = set(sitemap_membership(store))
    elif safe_url(property_url, OWN_HOSTS) and property_url.endswith("/"):
        eligible = {url for url in sitemap_membership(store) if url.startswith(property_url)}
    else:
        raise ApiUnavailable("GSC_PROPERTY_NOT_ALLOWED")
    checked = {url: at for url, _, at in store.rows("gsc", 50000)}
    changes = {url: at for url, _, at in store.rows("page_changes", 50000)}
    urls = sorted(eligible, key=lambda u: (changes.get(u, 0) <= checked.get(u, 0), checked.get(u, 0), u))
    limit = min(150, max(1, int(os.getenv("GSC_INSPECTIONS_PER_RUN", "80"))))
    counts = Counter()
    with google_session("https://www.googleapis.com/auth/webmasters.readonly") as session:
        for url in urls[:limit]:
            raw = request_json(session, "POST", "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect",
                               json={"inspectionUrl": url, "siteUrl": property_url, "languageCode": "ja-JP"})
            result = raw.get("inspectionResult", {}).get("indexStatusResult", {})
            value = {k: result.get(k) for k in ("verdict", "coverageState", "indexingState", "robotsTxtState",
                                               "pageFetchState", "lastCrawlTime", "googleCanonical", "userCanonical")}
            store.put("gsc", url, value)
            counts[value.get("verdict") or "UNKNOWN"] += 1
            time.sleep(0.65)
    return {"ok": bool(counts), "inspected": sum(counts.values()), "verdicts": dict(counts)}


def micros(price):
    try:
        return Decimal(price["amountMicros"]) / 1_000_000
    except (KeyError, InvalidOperation, TypeError):
        return None


def merchant(store):
    account = os.getenv("MERCHANT_ACCOUNT_ID", "").strip()
    if not account or not os.getenv("GOOGLE_APPLICATION_CREDENTIALS"):
        return {"configured": False, "requires": "Merchant API v1開発登録とアカウントへのアクセス"}
    if not re.fullmatch(r"[0-9]+", account):
        raise ApiUnavailable("MERCHANT_ACCOUNT_INVALID")
    variants = {key: p for key, p, _ in store.rows("shopify_variants", 20000)}
    by_sku = defaultdict(list)
    for key, p in variants.items():
        if p.get("sku"):
            by_sku[p["sku"].casefold()].append(key)
    counts, findings, token = Counter(), [], ""
    with google_session("https://www.googleapis.com/auth/content") as session:
        for _ in range(80):
            raw = request_json(session, "GET", f"https://merchantapi.googleapis.com/products/v1/accounts/{account}/products",
                               params={"pageSize": 250, **({"pageToken": token} if token else {})})
            for product in raw.get("products", []):
                counts["products"] += 1
                offer = product.get("offerId", "")
                attributes = product.get("productAttributes", {})
                match = re.fullmatch(r"shopify_[A-Z]{2}_([0-9]+)_([0-9]+)", offer, re.I)
                if match:
                    key = match[2]
                    candidate = variants.get(key)
                    shop = candidate if candidate and candidate["product"]["id"].endswith("/" + match[1]) else None
                else:
                    keys = by_sku.get(offer.casefold(), [])
                    shop = variants[keys[0]] if len(keys) == 1 else None
                issues = [item.get("code", "item_issue") for item in product.get("productStatus", {}).get("itemLevelIssues", [])]
                if not shop:
                    counts["unmatched"] += 1
                else:
                    counts["matched"] += 1
                    price = attributes.get("price", {})
                    if price.get("currencyCode") == "JPY" and micros(price) is not None:
                        if Decimal(shop["price"]) != micros(price):
                            issues.append("price_difference")
                    link = attributes.get("link", "")
                    page = (store.get("pages", link) or {}) if link else {}
                    canonical = (page.get("canonical") or [link])[0]
                    if link and (not safe_url(link, OWN_HOSTS) or not safe_url(canonical, OWN_HOSTS)
                                 or urlsplit(canonical).path.rstrip("/").split("/")[-1] != shop["product"]["handle"]):
                        issues.append("product_link_review")
                    availability = str(attributes.get("availability", "")).replace("_", "").lower()
                    qty = shop.get("inventoryQuantity")
                    if isinstance(qty, int) and shop.get("inventoryPolicy") == "DENY":
                        if qty > 0 and availability == "outofstock" or qty <= 0 and availability == "instock":
                            issues.append("online_stock_review")
                if issues:
                    counts["with_issues"] += 1
                    if len(findings) < 1000:
                        findings.append({"offer_id": offer, "language": product.get("contentLanguage"),
                                         "feed": product.get("feedLabel"), "issues": sorted(set(issues))})
            token = raw.get("nextPageToken")
            if not token:
                break
            time.sleep(0.4)
        else:
            raise ApiUnavailable("MERCHANT_PAGE_LIMIT")
    store.put("summary", "merchant", {**counts, "findings": findings})
    return {**counts, "ok": True}


def cloudflare(store):
    token, zone = secret("CF_READ_TOKEN"), os.getenv("CF_ZONE_ID", "").strip()
    if not token or not re.fullmatch(r"[0-9a-f]{32}", zone):
        return {"configured": False, "requires": "Cloudflare DNS ReadのトークンとゾーンID"}
    observed = {}
    with requests.Session() as session:
        session.headers["Authorization"] = f"Bearer {token}"
        for host in (*sorted(OWN_HOSTS), "monitor.contevanou.com"):
            raw = request_json(session, "GET", f"https://api.cloudflare.com/client/v4/zones/{zone}/dns_records",
                               params={"name": host, "per_page": 100})
            if not raw.get("success"):
                raise ApiUnavailable("CLOUDFLARE_DNS_QUERY_FAILED")
            observed[host] = sorted((record["type"], record["content"], record.get("proxied"))
                                    for record in raw["result"])
            time.sleep(0.2)
    previous = (store.get("summary", "cloudflare_dns") or {}).get("records", {})
    normalized = json.loads(json.dumps(observed))
    changed = [host for host in normalized if previous and normalized[host] != previous.get(host)]
    store.put("summary", "cloudflare_dns", {"records": normalized, "changed": changed})
    return {"ok": True, "hosts": len(observed), "changed": changed}
