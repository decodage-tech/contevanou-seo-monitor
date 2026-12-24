import base64
import hashlib
import json
import re
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urldefrag, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from protego import Protego


ROOTS = ("https://www.contevanou.com", "https://en.contevanou.com")
SITEMAPS = (*[root + "/sitemap.xml" for root in ROOTS],
            "https://sitemaps.contevanou.com/sitemap-supplement.xml", "https://contevanou.com/sitemap.xml")
OWN_HOSTS = frozenset(urlsplit(url).hostname for url in (*ROOTS, *SITEMAPS))
AGENT = "ContevanouMonitor/1.0 (+https://www.contevanou.com/)"
MAX_BYTES = 5 * 1024 * 1024
_host_mutex = threading.Lock()
_host_next = {}


def safe_url(url, hosts):
    try:
        value = urlsplit(url)
        return (value.scheme == "https" and value.hostname in hosts and value.port in (None, 443)
                and not value.username and not value.password)
    except ValueError:
        return False


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


@dataclass
class Reply:
    status: int
    url: str
    body: bytes = b""
    headers: dict | None = None
    reason: str = ""

    def meta(self):
        return {"status": self.status, "final_url": self.url, "reason": self.reason}


def delay_until(headers):
    value = headers.get("retry-after", "")
    try:
        if not value:
            return 900
        if value.isdigit():
            return max(60, int(value))
        return max(60, int((parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return 900


class Crawler:
    def __init__(self, store, hosts=OWN_HOSTS, spacing=1.5):
        self.store, self.hosts, self.spacing = store, hosts, spacing
        self.opener = build_opener(NoRedirect())
        self.robots_rules = {}

    def get(self, url, *, robots=True, previous=None, cache_age=0):
        source = url
        cached = self.store.get("cache", source) if cache_age else None
        if cached and time.time() - cached["at"] < cache_age:
            return Reply(200, cached["url"], base64.b64decode(cached["body"]), cached["headers"])
        for hop in range(6):
            if not safe_url(url, self.hosts):
                return Reply(0, url, reason="url_not_allowed")
            if robots and not self.allowed(url):
                return Reply(0, url, reason="robots_blocked_or_unavailable")
            headers = {"User-Agent": AGENT, "Accept": "text/html, application/xml, application/json, text/plain, */*;q=0.1"}
            stable = cached or previous or {}
            if stable.get("url", stable.get("final_url")) == url:
                for name, request_name in (("etag", "If-None-Match"), ("last-modified", "If-Modified-Since")):
                    if stable.get("headers", {}).get(name):
                        headers[request_name] = stable["headers"][name]
            reply = self.request(url, headers)
            if reply.status in (301, 302, 303, 307, 308) and reply.headers.get("location"):
                url = urldefrag(urljoin(url, reply.headers["location"])).url
                continue
            if reply.status == 304 and cached:
                cached["at"] = time.time()
                self.store.put("cache", source, cached)
                return Reply(200, cached["url"], base64.b64decode(cached["body"]), cached["headers"])
            if reply.status == 200 and cache_age:
                self.store.put("cache", source, {"at": time.time(), "url": reply.url,
                                                "headers": reply.headers,
                                                "body": base64.b64encode(reply.body).decode()})
            return reply
        return Reply(0, url, reason="redirect_limit")

    def request(self, url, headers):
        host = urlsplit(url).hostname
        cooldown = self.store.get("cooldown", host) or {}
        if cooldown.get("until", 0) > time.time():
            return Reply(0, url, reason="retry_after")
        with _host_mutex:
            now = time.monotonic()
            start = max(now, _host_next.get(host, now))
            _host_next[host] = start + self.spacing
        time.sleep(max(0, start - time.monotonic()))
        if (self.store.get("cooldown", host) or {}).get("until", 0) > time.time():
            return Reply(0, url, reason="retry_after")
        try:
            with self.opener.open(Request(url, headers=headers), timeout=12) as r:
                selected = {k.lower(): r.headers[k] for k in
                            ("Content-Type", "ETag", "Last-Modified", "X-Robots-Tag") if k in r.headers}
                body = r.read(MAX_BYTES + 1)
                return (Reply(r.status, url, body, selected) if len(body) <= MAX_BYTES
                        else Reply(r.status, url, headers=selected, reason="response_too_large"))
        except HTTPError as e:
            with e:
                selected = {k.lower(): e.headers[k] for k in ("Location", "Retry-After") if k in e.headers}
                if e.code == 429 or e.code == 503 and "retry-after" in selected:
                    self.store.put("cooldown", host, {"until": int(time.time()) + delay_until(selected)})
                return Reply(e.code, url, headers=selected)
        except (OSError, URLError, ValueError) as e:
            return Reply(0, url, reason=type(e).__name__)

    def allowed(self, url):
        parts = urlsplit(url)
        origin = f"https://{parts.netloc}"
        if origin not in self.robots_rules:
            public = self.get(origin + "/robots.txt", robots=False, cache_age=3600)
            if public.status == 200 and public.body and b"<html" not in public.body[:1500].lower():
                self.robots_rules[origin] = Protego.parse(public.body.decode("utf-8-sig", errors="replace"))
            else:
                self.robots_rules[origin] = public.status in (404, 410)
            self.store.put("robots", origin, {**public.meta(), "available": bool(self.robots_rules[origin])})
        rules = self.robots_rules[origin]
        return rules if isinstance(rules, bool) else rules.can_fetch(url, AGENT)


def xml_locations(body):
    if b"<!DOCTYPE" in body.upper() or b"<!ENTITY" in body.upper():
        raise ValueError("XML entities are disabled")
    root = ET.fromstring(body)
    name = root.tag.rsplit("}", 1)[-1]
    if name not in ("urlset", "sitemapindex"):
        raise ValueError("Unexpected sitemap root")
    return name, [child.text.strip() for child in root.findall("./*/{*}loc") if child.text]


def schemas(value):
    if isinstance(value, list):
        for item in value:
            yield from schemas(item)
    elif isinstance(value, dict):
        if "@type" in value:
            yield value
        for item in value.values():
            yield from schemas(item)


def schema_type(item, name):
    types = item.get("@type")
    return any(str(t).rstrip("/").rsplit("/", 1)[-1] == name for t in (types if isinstance(types, list) else [types]))


def valid_gtin(value):
    return (bool(re.fullmatch(r"[0-9]{8}|[0-9]{12,14}", value))
            and sum(int(digit) * (1 if index % 2 == 0 else 3)
                    for index, digit in enumerate(reversed(value))) % 10 == 0)


class Page(HTMLParser):
    def __init__(self, url):
        super().__init__(convert_charrefs=True)
        self.url = url
        self.title = ""
        self.description = ""
        self.lang = ""
        self.canonical = []
        self.alternates = {}
        self.robots = []
        self.images = 0
        self.missing_alt = []
        self.links = set()
        self.image_urls = set()
        self.jsonld = []
        self.body_text = []
        self._in_title = False
        self._body = False
        self._ignored = ""
        self._ld = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "html":
            self.lang = attrs.get("lang") or ""
        elif tag == "body":
            self._body = True
        elif tag == "title":
            self._in_title = True
        elif tag in ("script", "style", "noscript", "template"):
            self._ignored = tag
            if tag == "script" and (attrs.get("type") or "").lower().split(";")[0] == "application/ld+json":
                self._ld = []
        elif tag == "link" and attrs.get("href"):
            rel = (attrs.get("rel") or "").lower().split()
            href = urldefrag(urljoin(self.url, attrs["href"])).url
            if "canonical" in rel:
                self.canonical.append(href)
            if "alternate" in rel and attrs.get("hreflang"):
                lang = attrs["hreflang"].lower()
                self.alternates.setdefault(lang, []).append(href)
        elif tag == "meta":
            name = (attrs.get("name") or "").lower()
            if name == "description":
                self.description = (attrs.get("content") or "").strip()
            elif name in ("robots", "googlebot"):
                self.robots.append(attrs.get("content") or "")
        elif tag == "img":
            self.images += 1
            src = attrs.get("src") or attrs.get("data-src")
            if src and urljoin(self.url, src).startswith("https://"):
                self.image_urls.add(urljoin(self.url, src))
            if "alt" not in attrs and len(self.missing_alt) < 25:
                self.missing_alt.append((src or "画像URLなし")[:500])
        elif tag == "a" and attrs.get("href"):
            link = urldefrag(urljoin(self.url, attrs["href"])).url
            if safe_url(link, OWN_HOSTS) and not urlsplit(link).query:
                self.links.add(link)

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "body":
            self._body = False
        elif tag == self._ignored:
            self._ignored = ""
            if self._ld is not None:
                self.jsonld.append("".join(self._ld))
                self._ld = None

    def handle_data(self, data):
        if self._ld is not None:
            self._ld.append(data)
        if self._in_title:
            self.title += data
        if self._body and not self._ignored and data.strip():
            self.body_text.append(" ".join(data.split()))


def inspect_page(reply):
    data = {**reply.meta(), "headers": reply.headers or {}, "issues": []}
    issues = data["issues"]
    if reply.reason or reply.status != 200:
        issues.append(reply.reason or f"http_{reply.status}")
        return data
    if "html" not in data["headers"].get("content-type", "").lower():
        issues.append("unexpected_content_type")
        return data
    page = Page(reply.url)
    page.feed(reply.body.decode("utf-8-sig", errors="replace"))
    nodes = []
    for block in page.jsonld:
        try:
            nodes.extend(schemas(json.loads(block)))
        except (ValueError, RecursionError):
            issues.append("json_ld_invalid")
    if not page.title.strip():
        issues.append("missing_title")
    if not page.description:
        issues.append("missing_description")
    if len(page.canonical) != 1:
        issues.append("canonical_count")
    elif not safe_url(page.canonical[0], OWN_HOSTS):
        issues.append("canonical_offsite")
    elif page.canonical[0].rstrip("/") != reply.url.rstrip("/"):
        issues.append("non_self_canonical")
    if page.missing_alt:
        issues.append("image_alt_missing")
    for lang, urls in page.alternates.items():
        if len(set(urls)) != 1 or not all(safe_url(url, OWN_HOSTS) for url in urls):
            issues.append(f"hreflang_invalid_{lang}")
    if urlsplit(reply.url).hostname in OWN_HOSTS and not any(k.startswith("ja") for k in page.alternates):
        issues.append("hreflang_ja_missing")
    if not any(k.startswith("en") for k in page.alternates):
        issues.append("hreflang_en_missing")
    robots = " ".join([*page.robots, data["headers"].get("x-robots-tag", "")]).lower()
    if re.search(r"\b(noindex|none)\b", robots):
        issues.append("noindex")
    expected = "en" if urlsplit(reply.url).hostname == "en.contevanou.com" else "ja"
    if not page.lang.lower().startswith(expected):
        issues.append("html_lang_mismatch")
    products = [item for item in nodes if schema_type(item, "Product")]
    videos = [item for item in nodes if schema_type(item, "VideoObject")]
    faqs = [item for item in nodes if schema_type(item, "FAQPage")]
    if "/products/" in urlsplit(reply.url).path and not products:
        issues.append("product_schema_missing")
    found = set()
    product_data = []
    for item in products:
        gtins = sorted({str(item[k]).strip() for k in ("gtin", "gtin8", "gtin12", "gtin13", "gtin14") if item.get(k)})
        if any(not valid_gtin(gtin) for gtin in gtins):
            issues.append("gtin_invalid")
        sku, mpn = str(item.get("sku") or "").strip(), str(item.get("mpn") or "").strip()
        marker = (str(item.get("@id") or ""), sku, mpn, tuple(gtins))
        if marker in found:
            issues.append("product_schema_possible_duplicate")
        found.add(marker)
        offers = item.get("offers")
        offer_list = offers if isinstance(offers, list) else [offers]
        product_data.append({"sku": sku, "mpn": mpn, "gtins": gtins,
                             "offers": [{key: str(offer.get(key) or "")
                                         for key in ("price", "priceCurrency", "availability", "sku")}
                                        for offer in offer_list if isinstance(offer, dict)]})
    for video in videos:
        if any(not video.get(key) for key in ("name", "thumbnailUrl", "uploadDate")):
            issues.append("video_required_fields_missing")
        if not video.get("contentUrl") and not video.get("embedUrl"):
            issues.append("video_url_missing")
    faq_count = sum(len(item.get("mainEntity", [])) for item in faqs if isinstance(item.get("mainEntity"), list))
    data.update({"issues": sorted(set(issues)), "title": page.title.strip()[:512], "description": page.description[:1024],
                 "lang": page.lang, "canonical": page.canonical, "hreflang": page.alternates,
                 "image_count": page.images, "missing_alt": page.missing_alt, "images": sorted(page.image_urls)[:150],
                 "links": sorted(page.links)[:350], "products": product_data[:50], "video_count": len(videos),
                 "faq_count": faq_count, "text_hash": hashlib.sha256(" ".join(page.body_text).encode()).hexdigest()})
    return data
