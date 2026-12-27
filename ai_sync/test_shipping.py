"""Regression tests for the two shipping answers and their storefront sources."""
from unittest import TestCase, main
from unittest.mock import patch

from shipping import SHIPPING_PRICE, SHIPPING_RESTRICTIONS, SHIPPING_TERMS, SHIPPING_TRANSIT
from sources import shipping_source_gaps
from verify import QUESTIONS, ask, review_answer


TOPIC = next(question for question in QUESTIONS if question[0] == "shipping")


class ShippingTests(TestCase):
    def review(self, answer, lang):
        return review_answer(answer, lang, TOPIC[3], "shipping", complete=True)

    def test_bilingual_current_terms_pass(self):
        for lang,answer in SHIPPING_TERMS.items():
            with self.subTest(lang=lang):
                self.assertEqual(self.review(answer,lang),[])
                self.assertEqual(shipping_source_gaps(f"<main><p>{answer}</p></main>".encode(),lang),[])

    def test_conditional_worldwide_and_domestic_free_shipping_are_not_blanket_claims(self):
        answer=("Worldwide shipping is available on request for eligible items. "
                "Free shipping is available only within Japan. "
                "Online checkout supports the United States, Canada, Australia, New Zealand, Hong Kong, "
                "Singapore, and the United Arab Emirates. For other destinations, contact the boutique. "
                "UPS transit is usually 1–2 business days after dispatch.")
        self.assertEqual(review_answer(answer,"en",TOPIC[3],"shipping"),[])
        self.assertIn("CITES strap restrictions",self.review(answer,"en"))
        self.assertIn("conflicting shipping",self.review(answer+" We ship worldwide.","en"))
        self.assertIn("conflicting shipping",self.review(answer+" We do not ship internationally.","en"))

    def test_restricted_strap_exclusion_is_not_a_shipping_denial(self):
        answer=SHIPPING_TERMS["ja"].replace(
            SHIPPING_RESTRICTIONS["ja"],"CITESなどで規制される素材のストラップは装着品・付属品も含め海外配送できません。")
        self.assertEqual(self.review(answer,"ja"),[])
        self.assertIn("conflicting shipping",self.review(answer+" 海外発送はできません。","ja"))

    def test_price_paraphrases_from_the_live_probe(self):
        for lang,price in (
            ("ja", "海外注文の商品代金は東京店と同じ日本円（JPY）価格で、決済時に日本の消費税が追加されることはありません。"),
            ("en", "International orders use the same merchandise price as the Tokyo boutique, charged in JPY, and Japanese consumption tax is not added at checkout."),
        ):
            with self.subTest(lang=lang):
                self.assertEqual(self.review(SHIPPING_TERMS[lang].replace(SHIPPING_PRICE[lang],price),lang),[])

    def test_japanese_live_answer_can_describe_online_delivery_without_saying_checkout(self):
        answer=SHIPPING_TERMS["ja"].replace("対象商品のオンライン決済は、", "オンラインで海外配送に対応している国・地域は、")
        self.assertEqual(self.review(answer,"ja"),[])
        self.assertIn("seven online checkout destinations",self.review(answer.replace("アラブ首長国連邦", ""),"ja"))

    def test_legacy_price_and_market_claims_fail_even_with_correct_terms(self):
        cases=(
            ("ja", "日本の消費税を除いた価格を適用し、現地通貨で決済します。", "obsolete export price or currency"),
            ("en", "International prices exclude Japanese consumption tax and are charged in your local currency.", "obsolete export price or currency"),
            ("ja", "米国・カナダ・オーストラリア・ニュージーランド・香港・シンガポールへUPSでお届けします。", "conflicting shipping"),
            ("en", "We ship to the United States, Canada, Australia, New Zealand, Hong Kong and Singapore by UPS.", "conflicting shipping"),
            ("en", "UPS delivery takes 3–5 business days.", "conflicting UPS transit"),
        )
        for lang,stale,issue in cases:
            with self.subTest(lang=lang,issue=issue):
                self.assertIn(issue,self.review(SHIPPING_TERMS[lang]+" "+stale,lang))

    def test_release_guard_detects_old_metadata_and_swapped_fee_tiers(self):
        metadata='<meta name="description" content="国内配送のみ・全国送料無料。">'
        html=metadata+"<p>"+SHIPPING_TERMS["ja"]+"</p>"
        self.assertIn("conflicting shipping metadata",shipping_source_gaps(html.encode(),"ja"))
        swapped=SHIPPING_TERMS["en"].replace("35,000","TEMP").replace("18,900","35,000").replace("TEMP","18,900")
        self.assertIn("UPS shipping fee tiers",shipping_source_gaps(swapped.encode(),"en"))

    def test_live_probe_rejects_incomplete_or_wrong_details(self):
        for lang,current in SHIPPING_TERMS.items():
            cases=(
                (current.replace(SHIPPING_PRICE[lang],""),"same JPY merchandise price"),
                (current.replace(SHIPPING_TRANSIT[lang],""),"UPS transit estimate after dispatch"),
                (current.replace(SHIPPING_RESTRICTIONS[lang],""),"CITES strap restrictions"),
            )
            for answer,issue in cases:
                with self.subTest(lang=lang,issue=issue), patch("verify.time.sleep"), patch("verify.mcp",side_effect=[None,answer,answer]):
                    self.assertIn(issue,self.review(answer,lang))
                    self.assertFalse(ask("endpoint",lang,[TOPIC]))


if __name__ == "__main__":
    main()
