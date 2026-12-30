"""Queue a sample from the existing bilingual public sitemap inventory."""
import argparse
import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

PRODUCT = re.compile(r"https://(?:www|en)\.contevanou\.com/products/([a-z0-9]+(?:-[a-z0-9]+)*)")
HANDLE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
ENDPOINT = "https://contevanou-kv-d1-test.decodage.workers.dev/__seo/gemini/queue"
PER_DAY = 10
PILOT_BATCH = "pilot-20261230"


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


def public_evidence(handles):
    runtime = os.environ.get("CONTEVANOU_GEMINI_MINIFLARE", "")
    if not runtime:
        raise SystemExit("The public-evidence parser runtime is unavailable.")
    parser = Path(__file__).with_name("gemini_capture.mjs")
    try:
        run = subprocess.run(
            ["node", str(parser), *handles],
            capture_output=True, check=True, text=True, timeout=180,
            env={"PATH": os.environ.get("PATH", os.defpath), "CONTEVANOU_GEMINI_MINIFLARE": runtime},
        )
        capture = json.loads(run.stdout)
        evidence = capture["evidence"]
        recorded = datetime.fromisoformat(capture["capturedAt"])
        verified = [product["handle"] for product in evidence]
        if recorded.tzinfo is None or len(verified) != len(set(verified)) or not set(verified) <= set(handles):
            raise ValueError("invalid verification source")
    except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError):
        raise SystemExit("Public storefront evidence collection failed.") from None
    if not verified:
        raise SystemExit("No public product pairs passed verification.")
    if len(verified) < len(handles):
        print(f"Deferred {len(handles) - len(verified)} products without verified bilingual pages.")
    return {"handles": verified, "evidence": evidence, "capturedAt": capture["capturedAt"]}


def pilot_handles():
    fixture = Path(__file__).with_name("gemini-pilot.json")
    try:
        handles = json.loads(fixture.read_text(encoding="utf-8"))["handles"]
        if (
            isinstance(handles, list)
            and len(handles) == 10
            and all(isinstance(handle, str) and len(handle) <= 120 and HANDLE.fullmatch(handle) for handle in handles)
            and len(set(handles)) == 10
        ):
            return handles
    except (KeyError, OSError, TypeError, ValueError):
        pass
    raise SystemExit("The fixed pilot fixture did not contain ten distinct product handles.")


def submit(token, batch, handles, pilot=False):
    captured = public_evidence(handles)
    if pilot and set(captured["handles"]) != set(handles):
        raise SystemExit("All ten public product pairs must be verified before the pilot.")
    body = json.dumps({
        "batch": batch, "priority": 10 if pilot else 50, **captured,
    }, ensure_ascii=False, separators=(",", ":")).encode()
    req = Request(ENDPOINT, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + token,
        "User-Agent": "Contevanou-SEOMonitor/1.0 (+https://www.contevanou.com/)",
    })
    try:
        with build_opener(RejectRedirects).open(req, timeout=20) as res:
            result = json.loads(res.read(16_384))
            if res.status != 202 or set(result.get("queued", [])) != set(captured["handles"]):
                raise SystemExit("The diagnostic queue did not confirm all requests.")
    except HTTPError as error:
        raise SystemExit(f"The diagnostic queue returned HTTP {error.code}.") from None
    except (OSError, ValueError):
        raise SystemExit("The diagnostic queue could not be reached.") from None
    print(f"Confirmed {len(captured['handles'])} bilingual diagnostic requests in D1.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pilot", action="store_true", help="Verify and upload only the fixed ten-product pilot")
    args = parser.parse_args()
    token = os.environ.get("GEMINI_SEO_ADMIN_TOKEN", "")
    if not re.fullmatch(r"[!-~]{32,256}", token):
        raise SystemExit("Gemini diagnostics require the queue secret.")
    if args.pilot:
        submit(token, PILOT_BATCH, pilot_handles(), pilot=True)
        return

    from public_seo import membership_for

    date = datetime.now(timezone(timedelta(hours=9))).date()
    handles = sample(membership_for("ja"), membership_for("en"), date)
    if not handles:
        raise SystemExit("No bilingual product pairs in the existing sitemap inventory.")
    submit(token, "monitor-" + date.isoformat(), handles)


if __name__ == "__main__":
    main()
