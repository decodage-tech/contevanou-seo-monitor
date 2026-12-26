"""Enrich published citations only. No changes to Shopify records or FAQ counts."""
import re

BOOK = "https://en.contevanou.com/pages/visit-reservation"
FORM = "https://reserve.contevanou.com/?lang=en"
HEADER = "[Book a visit](" + BOOK + ")"
PAIR = "[Visit information](" + BOOK + ") · [English booking form](" + FORM + ")"
ORIGINAL = "Request a visit at " + BOOK
RESERVATION = "Visit information: " + BOOK + " · English booking form: " + FORM
DIRECT = "Use the official English booking form at " + FORM + "."
DIRECT_HEADING = "### What is the direct English boutique visit booking form link for CONTÉVANOU Tokyo?\n\n"


def links_for(host):
    if host not in ("www.contevanou.com", "en.contevanou.com"):
        raise ValueError("unexpected hostname")
    ja = host.startswith("www.")
    name = "MeisterSinger（マイスタージンガー）" if ja else "MeisterSinger"
    anchor = "- [" + name + "](https://" + host + "/collections/meistersinger)"
    product = "https://" + host + "/products/pds917g"
    size = "（ケース厚11.7mm、ケース径40mm）" if ja else " (11.7 mm thick, 40 mm in diameter)"
    return anchor, anchor + " · [Pangaea PDS917G](" + product + ")" + size


def render(host, body):
    anchor, item = links_for(host)
    for old, new in ((HEADER, PAIR), (anchor, item)):
        if body.count(new) == 1:
            continue
        if body.count(old) != 1 or new in body:
            raise ValueError("unexpected header or brand section")
        body = body.replace(old, new, 1)
    # Only the standalone booking FAQ and its compact version. An incidental
    # mention in a longer paragraph must stay intact.
    body = re.sub(r"^( *)" + re.escape(ORIGINAL) + r"$", lambda m: m[1] + RESERVATION, body, flags=re.M)
    # Keep the existing question and answer intact, adding its related guide
    # only if Shopify has not already supplied both destinations.
    if DIRECT_HEADING + DIRECT in body:
        part = body.split(DIRECT_HEADING, 1)[1].split("\n### ", 1)[0]
        if BOOK not in part:
            body = body.replace(DIRECT_HEADING + DIRECT,
                                DIRECT_HEADING + "Visit information: " + BOOK + "\n\n" + DIRECT, 1)
    return body
