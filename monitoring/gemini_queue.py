"""Queue a sample from the existing bilingual public sitemap inventory."""
import json
import os
import re
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from public_seo import membership_for


PRODUCT = re.compile(r"https://(?:www|en)\.contevanou\.com/products/([a-z0-9]+(?:-[a-z0-9]+)*)")
ENDPOINT = "https://contevanou-kv-d1-test.decodage.workers.dev/__seo/gemini/queue"
PER_DAY = 10


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def sample(inventory_ja, inventory_en, day):
    def handles(inventory):
        return {match[1] for url in inventory if (match := PRODUCT.fullmatch(url))}

    eligible = sorted(handles(inventory_ja) & handles(inventory_en))
    if not eligible:
        return []
    start = ((day.toordinal() - 1) * PER_DAY) % len(eligible)
    return (eligible + eligible)[start:start + min(len(eligible), PER_DAY)]


def main():
    token = os.environ.get("GEMINI_SEO_ADMIN_TOKEN", "")
    if len(token) < 32:
        raise SystemExit("Gemini diagnostics are enabled but the queue secret is missing.")
    date = datetime.now(timezone(timedelta(hours=9))).date()
    handles = sample(membership_for("ja"), membership_for("en"), date)
    if not handles:
        raise SystemExit("No bilingual product pairs in the existing sitemap inventory.")
    body = json.dumps({"batch": "monitor-" + date.isoformat(), "handles": handles}).encode()
    req = Request(ENDPOINT, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + token,
    })
    try:
        with build_opener(RejectRedirects).open(req, timeout=20) as res:
            result = json.loads(res.read(16_384))
            if res.status != 202 or set(result.get("queued", [])) != set(handles):
                raise SystemExit("The diagnostic queue did not confirm all requests.")
    except HTTPError as error:
        raise SystemExit(f"The diagnostic queue returned HTTP {error.code}.") from None
    except (OSError, ValueError):
        raise SystemExit("The diagnostic queue could not be reached.") from None
    print(f"Confirmed {len(handles)} bilingual diagnostic requests in D1.")


if __name__ == "__main__":
    main()
