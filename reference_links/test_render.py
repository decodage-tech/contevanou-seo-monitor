import unittest
from render import (BOOK, FORM, PAIR, ORIGINAL, HEADER, DIRECT_HEADING, DIRECT,
                    RESERVATION, links_for, render)


class OfficialLinks(unittest.TestCase):
    def test_references(self):
        for host in ("www.contevanou.com", "en.contevanou.com"):
            anchor, _ = links_for(host)
            initial = "\n".join([HEADER, anchor, "  " + ORIGINAL, "Other prose. " + ORIGINAL,
                                 DIRECT_HEADING + DIRECT + " Keep this.", "### Another FAQ"])
            output = render(host, initial)
            self.assertEqual(render(host, output), output)
            self.assertIn("https://" + host + "/products/pds917g", output)
            self.assertIn("11.7", output)
            self.assertIn("40", output)
            self.assertIn("Other prose. " + ORIGINAL, output)
            self.assertIn("  " + RESERVATION, output)
            self.assertIn(PAIR, output)
            self.assertIn(DIRECT + " Keep this.", output)
            self.assertEqual(output.count("### "), initial.count("### "))
            self.assertEqual(output.count(FORM), 3)
            self.assertEqual(output.count(BOOK), 4)

    def test_refuse_missing_or_ambiguous_brand(self):
        host = "www.contevanou.com"
        anchor, _ = links_for(host)
        for text in [HEADER, HEADER + anchor * 2, anchor, HEADER + HEADER + anchor]:
            with self.assertRaises(ValueError):
                render(host, text)

    def test_no_duplicate_source_when_the_booking_fact_already_has_both(self):
        host = "en.contevanou.com"
        original = HEADER + "\n" + links_for(host)[0] + "\n" + DIRECT_HEADING + DIRECT + "\n" + BOOK
        self.assertEqual(render(host, original).count(BOOK), 2)


if __name__ == "__main__":
    unittest.main()
