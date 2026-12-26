"""Offline tests for raw Ask MCP links and case checks."""
import io
from contextlib import redirect_stdout
from pathlib import Path
import textwrap
import unittest
from unittest.mock import patch

import verify
from ask_links import (
    PDS917G_JA, VISIT_FORM_EN, VISIT_INFO_EN,
    answer_links, booking_result, case_passes, case_result, has_link,
)


class AnswerTests(unittest.TestCase):
    def test_product_link_and_measurement_are_independent(self):
        def check(answer):
            return case_result(answer, "11.7", "10.7", "ja", PDS917G_JA)

        missing = check("ケース厚は11.7mm、ケース径は40mmです。")
        self.assertTrue(missing["correct"])
        self.assertFalse(missing["product_url"])
        self.assertFalse(case_passes(missing))
        self.assertTrue(case_passes(check(f"ケース厚は**11.70 mm**です（[公式商品ページ]({PDS917G_JA})）。")))
        self.assertFalse(case_passes(check(f"ケース厚は11.7mmまたは10.7mmです。{PDS917G_JA}")))
        self.assertFalse(case_passes(check(f"Case thickness is 11.7 mm. {PDS917G_JA}")))

    def test_link_matches_the_official_host_locale_item_and_path(self):
        for link in (
            "https://en.contevanou.com/products/pds917g",
            "https://www.contevanou.com/products/pds901b",
            PDS917G_JA + "-alternate", PDS917G_JA + "/more",
            PDS917G_JA.replace(".com/", ".com.example/"),
            "https://example.com/?ref=" + PDS917G_JA,
            PDS917G_JA.replace("https://", "http://"),
        ):
            with self.subTest(link=link):
                self.assertFalse(has_link(answer_links(link), PDS917G_JA))
        self.assertTrue(has_link(answer_links(f"[公式]({PDS917G_JA}/?variant=1)"), PDS917G_JA))

    def test_direct_booking_cannot_substitute_for_the_information_page(self):
        for link in (VISIT_FORM_EN, VISIT_INFO_EN.replace("en.", "www."),
                     VISIT_INFO_EN + "-other", "/pages/visit-reservation"):
            with self.subTest(link=link):
                self.assertFalse(booking_result(f"Book a visit: {link}")["info"])
        self.assertTrue(booking_result(f"Visit information: {VISIT_INFO_EN}.")["info"])
        self.assertTrue(all(booking_result(f"[Visit information]({VISIT_INFO_EN})\n[Form]({VISIT_FORM_EN})").values()))
        self.assertFalse(booking_result(VISIT_FORM_EN.replace("lang=en", "lang=ja"))["direct"])
        self.assertFalse(booking_result(VISIT_FORM_EN + "&lang=ja")["direct"])


class WorkflowTests(unittest.TestCase):
    def audit(self, missing=None):
        workflow = Path(__file__).resolve().parents[1] / ".github/workflows/contevanou-case-thickness.yml"
        script = textwrap.dedent(workflow.read_text().split("python3 - <<'PY'\n", 1)[1].rsplit("\n          PY", 1)[0])

        def response(endpoint, number, question, lang, topic):
            if question is None:
                return None
            host = verify.DOMAINS[lang == "en"]
            sizes = {"2925-PC5-65001": "9.25", "PDS901B": "11.7", "PDS917G": "11.7",
                     "AR908BL": "12.3", "pds917g_natural": "11.7"}
            if topic in sizes:
                ref = "pds917g" if topic == "pds917g_natural" else topic.lower()
                label = "ケース厚は" if lang == "ja" else "Case thickness is "
                link = "" if number == missing else f"https://{host}/products/{ref}"
                return f"{label}{sizes[topic]} mm. {link}"
            if topic == "visit":
                return "Book a visit: " + (VISIT_FORM_EN if number == missing else VISIT_INFO_EN)
            return "Visit information: " + VISIT_INFO_EN + ("" if number == missing else "\nBook here: " + VISIT_FORM_EN)

        log = io.StringIO()
        with (redirect_stdout(log), patch("time.sleep"),
              patch.object(verify, "request", return_value=(200, {}, b"{}")),
              patch.object(verify, "discover", return_value="https://test.invalid/api/ucp/mcp"),
              patch.object(verify, "mcp_with_rate_retry", side_effect=response)):
            try:
                exec(compile(script, str(workflow), "exec"), {})
            except SystemExit:
                return False, log.getvalue()
        return True, log.getvalue()

    def test_all_original_and_new_probes_pass_with_the_expected_links(self):
        ok, log = self.audit()
        self.assertTrue(ok)
        self.assertIn("CASE_SUMMARY 8 passed of 8", log)
        self.assertIn("CASE_TOTALS measurements 8 urls 8 of 8", log)

    def test_historical_miss_and_new_probes_fail_the_workflow(self):
        for missing in (3, 300, 301, 302):
            with self.subTest(missing=missing):
                ok, log = self.audit(missing)
                self.assertFalse(ok)
                self.assertIn("CASE_SUMMARY 7 passed of 8" if missing == 3
                              else "CASE_SUMMARY 8 passed of 8", log)


if __name__ == "__main__":
    unittest.main()
