import unittest

from ask_links import (PDS917G_JA, VISIT_FORM_EN, VISIT_INFO_EN, booking_result)
from official_sources import product_reply, booking_reply


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.text = "ケース厚は11.7mmです。"
        self.article = "\n### PDS917G の厚さは？\n\n" + PDS917G_JA
        self.page = '<link href="' + PDS917G_JA + '" rel="canonical">"mpn": "PDS917G"'

    def get(self, url):
        if url.endswith("/llms-full.txt"):
            return self.article
        if url == PDS917G_JA:
            return self.page
        if url.endswith("/agents.md"):
            return VISIT_INFO_EN + " · " + VISIT_FORM_EN
        if url == VISIT_INFO_EN:
            return VISIT_FORM_EN
        if url == VISIT_FORM_EN:
            return '<form method="post">'
        raise ValueError("unavailable")

    def test_product(self):
        extra = product_reply(self.text, "PDS917G", "ja", self.get)
        self.assertIn(PDS917G_JA, extra)
        self.assertTrue(extra.startswith(self.text))
        self.assertEqual(product_reply(extra, "PDS917G", "ja", self.get), extra)
        self.assertEqual(product_reply(self.text, "PDS917", "ja", self.get), self.text)
        self.assertEqual(product_reply(self.text, "PDS917G", "en", self.get), self.text)
        self.assertEqual(product_reply(self.text, "PDS917G", "ja", lambda u: ""), self.text)
        self.page = self.page.replace('PDS917G', 'PDS901B')
        self.assertEqual(product_reply(self.text, "PDS917G", "ja", self.get), self.text)

    def test_conflicting_or_unrelated_product(self):
        other = PDS917G_JA.replace("917g", "901b")
        for article in (self.article + " " + other, self.article.replace("917G", "917G2"),
                        self.article.replace("www.", "en.")):
            self.assertEqual(product_reply(self.text, "PDS917G", "ja",
                             lambda u: article if u.endswith(".txt") else self.page), self.text)
        self.assertEqual(product_reply(self.text + other, "PDS917G", "ja", self.get), self.text + other)

    def test_booking(self):
        for raw in ("Ask us about a fitting.", "Guide " + VISIT_INFO_EN,
                    "Book " + VISIT_FORM_EN, VISIT_INFO_EN + " " + VISIT_FORM_EN):
            out = booking_reply(raw, self.get)
            self.assertTrue(out.startswith(raw))
            self.assertTrue(all(booking_result(out).values()))
            self.assertEqual(booking_reply(out, self.get), out)
            self.assertEqual(out.count(VISIT_FORM_EN), 1)
            self.assertEqual(out.count(VISIT_INFO_EN), 1)
        self.assertEqual(booking_reply(self.text, self.get), self.text)
        self.assertEqual(booking_reply("Book", lambda u: VISIT_INFO_EN), "Book")
        def broken(u):
            raise ValueError("no public data")
        self.assertEqual(booking_reply("Book", broken), "Book")
