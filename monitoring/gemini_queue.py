"""Queue a sample from the existing bilingual public sitemap inventory."""
import argparse
import json
import os
import re
import subprocess
from http.client import HTTPException
from datetime import date, datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

PRODUCT = re.compile(r"https://(?:www|en)\.contevanou\.com/products/([a-z0-9]+(?:-[a-z0-9]+)*)")
HANDLE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
BATCH = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
ENDPOINT = "https://contevanou-kv-d1-test.decodage.workers.dev/__seo/gemini"
PER_DAY = 10
MAX_RENEWALS = 5
MAX_RESPONSE_BYTES = 128 * 1024
PILOT_BATCH = "pilot-20261230"


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def eligible_handles(inventory_ja, inventory_en):
    def handles(inventory):
        return {match[1] for url in inventory if (match := PRODUCT.fullmatch(url)) and len(match[1]) <= 120}

    return sorted(handles(inventory_ja) & handles(inventory_en))


def sample(eligible, day, excluded, limit):
    eligible = [handle for handle in eligible if handle not in excluded]
    if not eligible or not limit:
        return []
    start = ((day.toordinal() - 1) * (PER_DAY - MAX_RENEWALS)) % len(eligible)
    return (eligible + eligible)[start:start + min(len(eligible), limit)]


def public_evidence(handles):
    runtime = os.environ.get("CONTEVANOU_GEMINI_MINIFLARE", "")
    if not runtime:
        raise SystemExit("The public-evidence parser runtime is unavailable.")
    parser = Path(__file__).with_name("gemini_capture.mjs")
    try:
        run = subprocess.run(
            ["node", str(parser), *handles],
            capture_output=True, check=True, text=True, timeout=180,
            env={
                "PATH": os.environ.get("PATH", os.defpath),
                "CONTEVANOU_GEMINI_MINIFLARE": runtime,
                **{key: os.environ[key] for key in (
                    "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy",
                    "SSL_CERT_FILE", "SSL_CERT_DIR",
                ) if key in os.environ},
            },
        )
        capture = json.loads(run.stdout)
        evidence = capture["evidence"]
        recorded = datetime.fromisoformat(capture["capturedAt"])
        verified = [product["handle"] for product in evidence]
        failed = capture["failed"]
        if (recorded.tzinfo is None or not isinstance(failed, list)
                or len(set(verified + failed)) != len(verified) + len(failed)
                or not set(verified + failed) <= set(handles)):
            raise ValueError("invalid verification source")
    except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError):
        raise SystemExit("Public storefront evidence collection failed.") from None
    diagnostics = capture.get("diagnostics")
    if isinstance(diagnostics, dict):
        safe = {code: count for code, count in diagnostics.items()
                if re.fullmatch(r"(?:transport|storefront)_(?:ja|en)_[a-z0-9_]{1,32}", code)
                and type(count) is int and 0 < count <= 100}
        if safe:
            print(json.dumps({"public_capture": safe}, sort_keys=True))
    if len(verified) < len(handles):
        print(f"Deferred {len(handles) - len(verified)} products without verified bilingual pages.")
    return {
        "handles": verified, "evidence": evidence, "capturedAt": capture["capturedAt"], "failed": failed,
    }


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


def contact_worker(token, route, expected_status, payload=None):
    body = None if payload is None else json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    req = Request(ENDPOINT + route, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + token,
        "User-Agent": "Contevanou-SEOMonitor/1.0 (+https://www.contevanou.com/)",
    })
    try:
        with build_opener(RejectRedirects).open(req, timeout=20) as res:
            raw = res.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise SystemExit("The diagnostic queue returned an oversized response.")
            result = json.loads(raw)
            if res.status != expected_status or not isinstance(result, dict):
                raise SystemExit("The diagnostic queue returned an unexpected response.")
            return result
    except HTTPError as error:
        raise SystemExit(f"The diagnostic queue returned HTTP {error.code}.") from None
    except (HTTPException, OSError, ValueError):
        raise SystemExit("The diagnostic queue could not be reached.") from None


def reserve_selection(token):
    selection = contact_worker(token, "/selection", 200, {})
    day_text = selection.get("day")
    try:
        day = date.fromisoformat(day_text)
        if day.isoformat() != day_text:
            raise ValueError("invalid selection day")
    except (TypeError, ValueError):
        raise SystemExit("The diagnostic queue returned an invalid selection day.") from None
    return day, selection


def refresh_targets(selection):
    jobs = selection.get("jobs")
    if not isinstance(jobs, list) or len(jobs) > PER_DAY:
        raise SystemExit("The diagnostic queue returned an invalid refresh list.")
    targets = {}
    for job in jobs:
        if not isinstance(job, dict):
            raise SystemExit("The diagnostic queue returned an invalid refresh job.")
        batch, handle = job.get("batch"), job.get("handle")
        if not (isinstance(batch, str) and BATCH.fullmatch(batch) and
                isinstance(handle, str) and len(handle) <= 120 and HANDLE.fullmatch(handle) and
                handle not in targets):
            raise SystemExit("The diagnostic queue returned an invalid refresh job.")
        targets[handle] = batch
    return dict(list(targets.items())[:MAX_RENEWALS])


def submit(token, batch, records, captured_at, *, priority=50, refresh_only=False):
    handles = [record["handle"] for record in records]
    result = contact_worker(token, "/queue", 202, {
        "batch": batch, "priority": priority, "handles": handles,
        "evidence": records, "capturedAt": captured_at, "refreshOnly": refresh_only,
    })
    if set(result.get("queued", [])) != set(handles):
        raise SystemExit("The diagnostic queue did not confirm all requests.")
    return len(handles)


def queue_daily(token, eligible):
    day, selection = reserve_selection(token)
    if selection.get("alreadySelected") is True:
        print("Today's bilingual product selection has already started.")
        return
    refresh = refresh_targets(selection)
    excluded = selection.get("excluded")
    if not isinstance(excluded, list) or not all(isinstance(handle, str) for handle in excluded):
        raise SystemExit("The diagnostic queue returned an invalid exclusion list.")

    public_handles = set(eligible)
    present = [handle for handle in refresh if handle in public_handles]
    selected = [*present, *sample(eligible, day, set(excluded) | refresh.keys(), PER_DAY - len(refresh))]
    captured = public_evidence(selected) if selected else {"evidence": [], "failed": []}
    failed = (refresh.keys() - public_handles) | (refresh.keys() & set(captured["failed"]))

    if failed:
        result = contact_worker(token, "/refresh", 200, {"handles": sorted(failed)})
        print(f"Deferred {result['held']} existing diagnostic jobs after public verification.")

    daily_batch = "monitor-" + day.isoformat()
    records_by_batch = {(daily_batch, False): []}
    for record in captured["evidence"]:
        batch = refresh.get(record["handle"])
        records_by_batch.setdefault((batch or daily_batch, batch is not None), []).append(record)
    count = sum(submit(token, batch, records, captured["capturedAt"], refresh_only=renewal)
                for (batch, renewal), records in records_by_batch.items() if records)
    print(f"Confirmed {count} bilingual diagnostic requests in D1.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pilot", action="store_true", help="Verify and upload only the fixed ten-product pilot")
    args = parser.parse_args()
    token = os.environ.get("GEMINI_SEO_ADMIN_TOKEN", "")
    if not re.fullmatch(r"[!-~]{32,256}", token):
        raise SystemExit("Gemini diagnostics require the queue secret.")
    if args.pilot:
        handles = pilot_handles()
        _, selection = reserve_selection(token)
        if selection.get("alreadySelected") is True:
            raise SystemExit("Today's bilingual product selection has already started.")
        captured = public_evidence(handles)
        if set(captured["handles"]) != set(handles):
            raise SystemExit("All ten public product pairs must be verified before the pilot.")
        count = submit(token, PILOT_BATCH, captured["evidence"], captured["capturedAt"], priority=10)
        print(f"Confirmed {count} bilingual diagnostic requests in D1.")
        return

    from public_seo import membership_for

    eligible = eligible_handles(membership_for("ja"), membership_for("en"))
    if not eligible:
        raise SystemExit("No bilingual product pairs in the existing sitemap inventory.")
    queue_daily(token, eligible)


if __name__ == "__main__":
    main()
