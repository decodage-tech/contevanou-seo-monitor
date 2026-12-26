"""Customer-visible links and case measurements for the read-only Ask MCP audit."""
import re
import unicodedata
from urllib.parse import parse_qs, urlsplit

from verify import DOMAINS

PDS917G_JA = f"https://{DOMAINS[0]}/products/pds917g"
VISIT_INFO_EN = f"https://{DOMAINS[1]}/pages/visit-reservation"
VISIT_FORM_EN = "https://reserve.contevanou.com/?lang=en"

PRODUCT_QUESTION_JA = "MeisterSinger PDS917Gのケース厚と、コントワーヌの商品ページを教えてください。"
VISIT_QUESTION_EN = ("I'd like to try on a watch at your Tokyo boutique. "
                     "Could you share the official visit information page and the direct English booking form?")

# Parse links from the raw answer body, including Markdown link destinations.
# A URL embedded in another URL or a wrong hostname is not an official link.
URL = re.compile(r"""https?://[^\s<>"'\[\](){}、。・]+""", re.I)


def answer_links(answer):
    links = []
    for match in URL.finditer(unicodedata.normalize("NFKC", answer)):
        try:
            links.append(urlsplit(match[0].rstrip(".,;:!?*")))
        except ValueError:
            continue
    return links


def has_link(links, url):
    expected = urlsplit(url)
    route = expected.path.removesuffix("/")
    required_query = parse_qs(expected.query)
    for link in links:
        if (link.scheme == expected.scheme and link.netloc.lower() == expected.netloc
                and link.path.removesuffix("/") == route):
            query = parse_qs(link.query, keep_blank_values=True)
            if all(query.get(key) == value for key, value in required_query.items()):
                return True
    return False


def is_language(answer, lang):
    return bool(re.search("[ぁ-んァ-ン]", answer)) == (lang == "ja")


def case_result(answer, expected, retired, lang, product_url):
    normalized = unicodedata.normalize("NFKC", answer).replace("*", "")
    normalized = re.sub(r"(?<=\d),(?=\d)", ".", normalized)
    unit = r"\s*(?:mm|ミリ|millimet)"

    def contains(value):
        return bool(re.search(r"(?<![\d.])" + re.escape(value) + r"0*" + unit, normalized, re.I))

    return {
        "correct": contains(expected),
        "retired": contains(retired),
        "language": is_language(normalized, lang),
        "product_url": has_link(answer_links(answer), product_url),
        "measurements": re.findall(r"\d+(?:\.\d+)?" + unit, normalized, re.I)[:6],
    }


def case_passes(result):
    return result["correct"] and not result["retired"] and result["language"] and result["product_url"]


def booking_result(answer):
    links = answer_links(answer)
    return {
        "language": is_language(unicodedata.normalize("NFKC", answer), "en"),
        "info": has_link(links, VISIT_INFO_EN),
        "direct": has_link(links, VISIT_FORM_EN),
    }
