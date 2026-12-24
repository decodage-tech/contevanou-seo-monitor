import base64
import hmac
import io
import os
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal
from unittest.mock import patch

from engine.__main__ import TOKYO, due
from engine.crawl import Crawler, Reply, inspect_page, valid_gtin, xml_locations
from engine.market import money_jpy
from engine.storage import Store
from engine.web import app


class EngineTest(unittest.TestCase):
    def test_market_slot(self):
        before = datetime(2026, 12, 25, 6, 59, tzinfo=TOKYO)
        at = datetime(2026, 12, 25, 7, 0, tzinfo=TOKYO)
        self.assertNotIn("market", dict(due(before)))
        self.assertEqual(dict(due(at))["market"], "2026-12-25T07:00+09:00")
        self.assertEqual(money_jpy(Decimal(100), "USD", {"USD": Decimal(1), "JPY": Decimal(150)}), 15000)
        self.assertIsNone(money_jpy(Decimal(100), "USD", {}))

    def test_crawl_scope_and_robots(self):
        with Store(":memory:") as store:
            client = Crawler(store)
            robot = Reply(200, "https://www.contevanou.com/robots.txt", b"User-agent: *\nDisallow: /private/*\n", {})
            redirect = Reply(301, "https://www.contevanou.com/ok", headers={"location": "https://example.com/"})
            with patch.object(client, "request", side_effect=[robot, redirect]) as request:
                forbidden = client.get("https://www.contevanou.com/private/x")
                self.assertEqual(forbidden.reason, "robots_blocked_or_unavailable")
                ignored = client.get("https://www.contevanou.com/ok")
                self.assertEqual(ignored.reason, "url_not_allowed")
                self.assertEqual(request.call_count, 2)

    def test_xml_and_product_signals(self):
        self.assertEqual(xml_locations(b"<urlset xmlns='http://www.sitemaps.org/schemas/sitemap/0.9'><url><loc>https://www.contevanou.com/</loc></url></urlset>")[0], "urlset")
        with self.assertRaises(ValueError):
            xml_locations(b"<!DOCTYPE x [<!ENTITY x SYSTEM 'file:///example'>]><urlset/>")
        self.assertTrue(valid_gtin("4006381333931"))
        self.assertFalse(valid_gtin("4006381333939"))
        reply = Reply(200, "https://www.contevanou.com/products/test", b"""<html lang='ja'><head>
        <title>Sample</title><script type="application/ld+json">{"@type":"Product","gtin13":"123"}</script>
        <meta name='robots' content='nofollow, noindex'></head><body><img src='/a.jpg'><img alt='' src='/d.jpg'></body></html>""",
                      {"content-type": "text/html"})
        item = inspect_page(reply)
        self.assertEqual(item["missing_alt"], ["/a.jpg"])
        self.assertTrue({"gtin_invalid", "noindex"} <= set(item["issues"]))

    def test_dashboard_and_signed_webhook(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {
                "DASHBOARD_PASSWORD": "test-only", "SHOPIFY_SHOP": "example.myshopify.com",
                "SHOPIFY_WEBHOOK_SECRET": "webhook-test-only", "SHOPIFY_WEBHOOK_ENABLED": "1"}):
            db = root + "/test.sqlite3"
            site = app(db)

            def call(path, **environ):
                captured = []
                body = site({"PATH_INFO": path, "REQUEST_METHOD": "GET", **environ}, lambda status, _: captured.append(status))
                return captured[0].split()[0], b"".join(body)

            self.assertEqual(call("/")[0], "401")
            auth = "Basic " + base64.b64encode(b"contevanou:test-only").decode()
            self.assertEqual(call("/", HTTP_AUTHORIZATION=auth)[0], "200")
            payload = b'{"id":1}'
            signature = base64.b64encode(hmac.digest(b"webhook-test-only", payload, "sha256")).decode()
            headers = {"REQUEST_METHOD": "POST", "CONTENT_LENGTH": str(len(payload)),
                       "HTTP_X_SHOPIFY_WEBHOOK_ID": "webhook-id-0001", "HTTP_X_SHOPIFY_TOPIC": "inventory_levels/update",
                       "HTTP_X_SHOPIFY_SHOP_DOMAIN": "example.myshopify.com"}
            self.assertEqual(call("/webhooks/shopify", **headers, **{"wsgi.input": io.BytesIO(payload)})[0], "401")
            for _ in range(2):
                self.assertEqual(call("/webhooks/shopify", **headers, HTTP_X_SHOPIFY_HMAC_SHA256=signature,
                                      **{"wsgi.input": io.BytesIO(payload)})[0], "200")
            with Store(db) as state:
                self.assertEqual(len(state.rows("shopify_events")), 1)


if __name__ == "__main__":
    unittest.main()
