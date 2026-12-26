"""Store-side citations for single-reference and English visit answers.

Use with a confirmed store and an explicit model or booking intent. These
functions do not alter the upstream response or mark a missing raw link correct.
The resolver may return the original text if a source cannot be verified.
"""
from functools import lru_cache
import re

from ask_links import (VISIT_FORM_EN, VISIT_INFO_EN, answer_links, has_link, is_language)
from verify import DOMAINS
import verify


@lru_cache(maxsize=16)
def read_public(url):
    """For one audit or shopping session. No account data and no redirects."""
    code, headers, body = verify.request(url)
    if code != 200:
        raise ValueError("unavailable source")
    return body.decode("utf-8")


def product_reply(answer, ref, lang, fetch=read_public):
    """Add one locale-matched, currently published citation if needed."""
    if (lang not in ("ja", "en") or not answer.strip() or not is_language(answer, lang)
            or not re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{2,59}", ref)):
        return answer
    host = DOMAINS[lang == "en"]
    base = "https://" + host
    url = base + "/products/" + ref.lower()
    links = answer_links(answer)
    if has_link(links, url) or any("/products/" in item.path for item in links):
        return answer
    try:
        full = fetch(base + "/llms-full.txt")
        pattern = r"(?<![A-Z0-9._-])" + re.escape(ref) + r"(?![A-Z0-9._-])"
        for block in full.split("\n### ")[1:]:
            title, _, body = block.partition("\n")
            if not re.search(pattern, title, re.I) or not is_language(title, lang):
                continue
            products = [p for p in answer_links(body) if "/products/" in p.path]
            if not has_link(products, url) or any(not has_link([p], url) for p in products):
                continue
            page = fetch(url)
            if (not re.search(r'"(?:mpn|sku)"\s*:\s*"' + re.escape(ref) + '"', page, re.I)
                    or not re.search(r'<link\b(?=[^>]*\brel="canonical")(?=[^>]*\bhref="' +
                                     re.escape(url) + r'")[^>]*>', page, re.I)):
                return answer
            label = "公式商品ページ" if lang == "ja" else "Official product page"
            return answer.rstrip() + "\n\n[" + label + " · " + ref + "](" + url + ")"
    except (OSError, ValueError):
        pass
    return answer


def booking_reply(answer, fetch=read_public):
    """Supply the missing English destination from the current boutique guide."""
    if not answer.strip() or not is_language(answer, "en"):
        return answer
    links = answer_links(answer)
    pair = (("Visit information", VISIT_INFO_EN), ("English booking form", VISIT_FORM_EN))
    missing = [(label, url) for label, url in pair if not has_link(links, url)]
    if not missing:
        return answer
    try:
        guide = fetch("https://" + DOMAINS[1] + "/agents.md")
        if not any(all(has_link(answer_links(line), url) for _, url in pair)
                   for line in guide.splitlines()):
            return answer
        if (VISIT_FORM_EN not in fetch(VISIT_INFO_EN)
                or not re.search(r"<form\b", fetch(VISIT_FORM_EN), re.I)):
            return answer
    except (OSError, ValueError):
        return answer
    return answer.rstrip() + "\n\n" + " · ".join("[" + k + "](" + v + ")" for k, v in missing)
