import base64
import binascii
import hashlib
import hmac
import json
import os
import re
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

from .services import shop_host
from .storage import Store, secret


TOKYO = ZoneInfo("Asia/Tokyo")
MAX_PAYLOAD = 1024 * 1024
LABELS = {"health": "サイト稼働", "sitemap": "XML監視", "http": "HTTP監視", "audit": "SEO全体監査",
          "ai": "MCP・AI公開情報", "ask": "Ask MCP回答", "host": "サーバー実測", "shopify": "Shopify商品・在庫",
          "translations": "Shopify英訳", "gsc": "Search Console", "merchant": "Merchant Center",
          "dns": "Cloudflare DNS", "ai_crawlers": "AIクローラー", "market": "朝7時の時計価格", "supplier": "仕入先在庫"}
STATUS = {"ok": "完了", "error": "要確認", "running": "実行中", "waiting": "接続待ち"}
CSS = b"""*{box-sizing:border-box}body{background:#f5f4ef;color:#232727;font:15px/1.55 system-ui,sans-serif;margin:0}
main{max-width:1260px;margin:auto;padding:32px 20px 70px}header{border-bottom:1px solid #d0d4cd;margin-bottom:20px}
h1{font-size:clamp(24px,4vw,36px);margin:0 0 14px}h2{font-size:18px;margin:0 0 10px}
section{background:white;border:1px solid #dadcd5;border-radius:12px;padding:16px;margin:0 0 16px;min-width:0}
.summary{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,270px),1fr));gap:14px}.summary section{margin-bottom:0}
.wide{margin-top:16px;overflow:auto}table{width:100%;border-collapse:collapse;text-align:left;font-size:14px}
th,td{padding:8px 9px;border-bottom:1px solid #e7e9e2;vertical-align:top;overflow-wrap:anywhere}th{color:#32564d}
dt{font-weight:600}dd{margin:1px 0 6px;overflow-wrap:anywhere}.ok{color:#196845}.error{color:#9c341e}.waiting{color:#595706}
small{color:#4e5a57}details{margin:5px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere}"""


def respond(start, status, body=b"", headers=(), kind="text/plain; charset=utf-8"):
    base = [("Content-Type", kind), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
            ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", "default-src 'none'; style-src 'self'; frame-ancestors 'none'"),
            ("Content-Length", str(len(body)))]
    start(status, [*base, *headers])
    return [body]


def dashboard_authorized(header):
    password = secret("DASHBOARD_PASSWORD")
    if not password or not header.startswith("Basic "):
        return False
    wanted = f"{os.getenv('DASHBOARD_USER', 'contevanou')}:{password}".encode()
    try:
        return hmac.compare_digest(base64.b64decode(header[6:], validate=True), wanted)
    except (binascii.Error, ValueError):
        return False


def signature_matches(body, supplied, token):
    try:
        checksum = base64.b64decode(supplied, validate=True)
    except (binascii.Error, ValueError):
        return False
    return hmac.compare_digest(hmac.digest(token.encode(), body, hashlib.sha256), checksum)


def webhook(environ, start, sqlite):
    token, shop = secret("SHOPIFY_WEBHOOK_SECRET"), shop_host()
    if not token or not shop or os.getenv("SHOPIFY_WEBHOOK_ENABLED") != "1":
        return respond(start, "404 Not Found")
    if environ["REQUEST_METHOD"] != "POST":
        return respond(start, "405 Method Not Allowed", headers=[("Allow", "POST")])
    size = environ.get("CONTENT_LENGTH", "")
    if not size.isdigit() or len(size) > 7 or not 0 < int(size) <= MAX_PAYLOAD:
        return respond(start, "413 Payload Too Large")
    body = environ["wsgi.input"].read(int(size))
    if not signature_matches(body, environ.get("HTTP_X_SHOPIFY_HMAC_SHA256", ""), token):
        return respond(start, "401 Unauthorized")
    if environ.get("HTTP_X_SHOPIFY_SHOP_DOMAIN", "").lower() != shop:
        return respond(start, "403 Forbidden")
    topic = environ.get("HTTP_X_SHOPIFY_TOPIC", "")
    identity = environ.get("HTTP_X_SHOPIFY_WEBHOOK_ID", "")
    if topic not in {"products/create", "products/update", "products/delete", "inventory_levels/update"}:
        return respond(start, "400 Bad Request")
    if not re.fullmatch(r"[A-Za-z0-9-]{12,100}", identity):
        return respond(start, "400 Bad Request")
    import time

    with Store(sqlite) as store:
        store.sql("""INSERT INTO documents (kind,key,payload,touched) VALUES ('shopify_events',?,?,?)
            ON CONFLICT (kind,key) DO NOTHING""", (identity, json.dumps({"topic": topic}), int(time.time())))
        store.cleanup("shopify_events", 30 * 86400)
    return respond(start, "200 OK", b"ok")


def dashboard(store):
    def text(value):
        return escape(str(value if value is not None else "—"))

    def pretty(value):
        return text(json.dumps(value, ensure_ascii=False, indent=2))

    def section(name, data):
        return f"<section><h2>{text(name)}</h2><pre>{pretty(data)}</pre></section>" if data else f"<section><h2>{text(name)}</h2>計測待ち</section>"

    def table(headers, rows):
        return "<table><thead><tr>" + "".join(f"<th>{text(h)}</th>" for h in headers) + "</tr></thead><tbody>" + "".join(
            "<tr>" + "".join(f"<td>{text(col)}</td>" for col in row) + "</tr>" for row in rows) + "</tbody></table>"

    runs = []
    for r in store.latest_runs():
        last = datetime.fromtimestamp(r["completed"], TOKYO).strftime("%m/%d %H:%M:%S") if r["completed"] else "—"
        runs.append((LABELS.get(r["task"], r["task"]), STATUS.get(r["status"], r["status"]), last,
                     r["result"].get("error") or r["result"].get("reason") or r["result"].get("requires", "")))
    pages = [(url, data.get("status"), ", ".join(data.get("issues", [])))
             for url, data, _ in store.rows("pages", 50000) if data.get("issues")][:120]
    discovery = [(url, data.get("status"), "確認済み" if data.get("valid") else "要確認")
                 for url, data, _ in store.rows("ai")]
    live = [(url, data.get("status"), data.get("reason")) for url, data, _ in store.rows("health")]
    market = store.rows("market_reports", 1)
    latest_market = market[0][1] if market else {}
    differences = [(p["japan"]["brand"], p["japan"]["reference"], p["japan"]["condition"],
                    p["japan"]["price_jpy"], p["chrono24"]["price_jpy"], p["difference_jpy"])
                   for p in latest_market.get("differences", [])]
    releases = [(p["brand"], p["model"], p["reference"], p["release_date"])
                for p in latest_market.get("japan_limited", [])]
    broken = [(url, data.get("status"), ", ".join(data.get("sources", [])))
              for url, data, _ in store.rows("links", 300) if data.get("status", 0) >= 400]
    gsc = {}
    for _, data, _ in store.rows("gsc", 50000):
        group = data.get("coverageState") or data.get("verdict") or "未分類"
        gsc[group] = gsc.get(group, 0) + 1
    merchant = store.get("summary", "merchant") or {}
    cf = store.get("summary", "cloudflare_dns") or {}
    suppliers = [(data["current"]["brand"], data["current"]["reference"], data["previous"]["stock"], data["current"]["stock"],
                  data["previous"]["price"], data["current"]["price"], data["current"]["currency"])
                 for _, data, _ in store.rows("supplier_changes", 60)]
    return ("<!doctype html><html lang=ja><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<link rel=stylesheet href='/style.css'><title>CONTÉVANOU 運用モニター</title><main>"
            "<header><h1>CONTÉVANOU 運用モニター</h1></header><div class=summary>"
            + section("OCIサーバー実測", store.get("summary", "host"))
            + section("OCI無料枠", store.get("summary", "oci_limits"))
            + section("Search Console", gsc)
            + section("Merchant Center", {k: v for k, v in merchant.items() if k != "findings"})
            + "</div><section class=wide><h2>定期実行とエラー</h2>" + table(("タスク", "状態", "最終完了（JST）", "詳細"), runs)
            + "</section><section class=wide><h2>日英サイトと補完XML</h2>" + table(("URL", "HTTP", "詳細"), live)
            + "</section><section class=wide><h2>SEOエラー</h2>" + table(("ページ", "HTTP", "検知項目"), pages)
            + "</section><section class=wide><h2>リンクエラー</h2>" + table(("リンク先", "HTTP", "リンク元"), broken)
            + "</section><section class=wide><h2>MCP・AI検索向け情報</h2>" + table(("URL", "HTTP", "状態"), discovery)
            + "</section><section class=wide><h2>Merchant Centerの商品照合</h2>"
            + table(("商品ID", "言語", "レポート"), ((x["offer_id"], x.get("language"), ", ".join(x["issues"]))
                 for x in merchant.get("findings", [])[:100]))
            + "</section><section class=wide><h2>国内・Chrono24掲載価格（円）</h2>"
            + table(("ブランド", "品番", "状態", "国内", "Chrono24", "差額"), differences)
            + "</section><section class=wide><h2>日本限定モデル</h2>" + table(("ブランド", "モデル", "品番", "発売日"), releases)
            + "</section><section class=wide><h2>仕入先の在庫・価格変動</h2>"
            + table(("ブランド", "品番", "前回在庫", "現在庫", "前回価格", "現在価格", "通貨"), suppliers)
            + "</section><div class=summary>" + section("Cloudflare DNSの変更", cf.get("changed"))
            + section("Ask MCP検証", store.get("summary", "ask_mcp")) + "</div></main></html>").encode()


def app(sqlite=None):
    def application(env, start):
        path = env.get("PATH_INFO", "")
        if path == "/webhooks/shopify":
            return webhook(env, start, sqlite)
        if not dashboard_authorized(env.get("HTTP_AUTHORIZATION", "")):
            return respond(start, "401 Unauthorized", headers=[("WWW-Authenticate", 'Basic realm="CONTÉVANOU Monitor", charset="UTF-8"')])
        if env["REQUEST_METHOD"] != "GET":
            return respond(start, "405 Method Not Allowed", headers=[("Allow", "GET")])
        if path == "/style.css":
            return respond(start, "200 OK", CSS, kind="text/css; charset=utf-8")
        if path != "/":
            return respond(start, "404 Not Found")
        with Store(sqlite) as store:
            return respond(start, "200 OK", dashboard(store), kind="text/html; charset=utf-8")

    return application
