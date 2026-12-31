"""Process one queued diagnosis or run the fixed Gemini pilot batch."""

import argparse
from collections import Counter
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener


BATCH = "pilot-20261230"
EXPECTED_COUNT = 10
RUN_INTERVAL_SECONDS = 13
MAX_RUN_REQUESTS = 20
PILOT_WINDOW_SECONDS = 600
MAX_RESPONSE_BYTES = 524_288
BASE_URL = "https://contevanou-kv-d1-test.decodage.workers.dev/__seo/gemini"
ROUTES = {
    "status": ("GET", f"{BASE_URL}?batch={BATCH}", 15),
    "run": ("POST", f"{BASE_URL}/run", 55),
    "scheduled_run": ("POST", f"{BASE_URL}/run?scheduled=1", 55),
}
STATES = ("pending", "running", "review", "held")
JOB_REASONS = {
    "storefront_unavailable", "public_source_ineligible", "gemini_quota",
    "gemini_unavailable", "gemini_configuration", "diagnosis_needs_review",
    "free_tier_verification_required", "free_tier_unavailable", "gemini_key_missing",
    "unexpected_provider_service_tier", "missing_public_product_page", "invalid_product_handle",
    "invalid_diagnosis_schema_or_sources", "invalid_diagnosis_sections",
    "invalid_diagnosis_citations", "invalid_diagnosis_language", "incomplete_or_blocked_diagnosis",
    "invalid_diagnosis_json", "verified_public_evidence_required", "public_evidence_renewal_failed",
}
STOREFRONT_JOB_REASONS = {f"storefront_{locale}_{failure}" for locale in ("ja", "en") for failure in (
    "network", "http_rate_limited", "http_unavailable", "http_challenge", "http_denied", "http_not_found",
    "http_redirect", "http_status", "content_type", "robots_http", "ai_input_denied", "body_missing",
    "body_too_large", "body_unavailable", "html_parser", "canonical_missing", "canonical_multiple",
    "canonical_mismatch", "robots_html", "language_mismatch", "product_schema_missing", "product_schema_mismatch",
    "title_unavailable", "brand_unavailable", "reference_unavailable",
)}
JOB_REASONS.update(STOREFRONT_JOB_REASONS, {"storefront_invalid_handle"})
RUN_OUTCOMES = {"disabled", "idle", "daily_limit", "pending", "held", "halted", "lease_expired"}
RETRYABLE_REASONS = {"gemini_quota", "gemini_unavailable", "storefront_unavailable"}


class PilotError(Exception):
    """Only static, safe status codes may be reported by the runner."""


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def checked_request(opener, token, operation):
    method, url, timeout = ROUTES[operation]
    request = Request(url, method=method, data=b"" if method == "POST" else None, headers={
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "Contevanou-SEOMonitor/1.0 (+https://www.contevanou.com/)",
    })
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if response.status != 200 or len(raw) > MAX_RESPONSE_BYTES:
                raise PilotError(f"{operation}_invalid_response")
            result = json.loads(raw)
    except HTTPError as error:
        raise PilotError(f"{operation}_http_{error.code}") from None
    except (HTTPException, OSError, ValueError):
        raise PilotError(f"{operation}_unavailable") from None
    if not isinstance(result, dict):
        raise PilotError(f"{operation}_invalid_response")
    return result


def read_handles():
    try:
        fixture = json.loads(Path(__file__).with_name("gemini-pilot.json").read_text(encoding="utf-8"))
        handles = fixture["handles"]
        handle_pattern = r"[a-z0-9]+(?:-[a-z0-9]+)*"
        if isinstance(handles, list) and len(handles) == EXPECTED_COUNT and all(
            isinstance(handle, str) and len(handle) <= 120 and re.fullmatch(handle_pattern, handle)
            for handle in handles
        ) and len(set(handles)) == EXPECTED_COUNT:
            return frozenset(handles)
    except (KeyError, OSError, TypeError, ValueError):
        pass
    raise PilotError("invalid_pilot_fixture")


def summarize_status(document, expected_handles):
    gate = document.get("gate")
    jobs = document.get("jobs")
    if document.get("batch") != BATCH or not isinstance(gate, dict) or not isinstance(jobs, list):
        raise PilotError("status_invalid_response")
    if not isinstance(gate.get("blocked_until_ms"), int):
        raise PilotError("status_invalid_response")

    counts = Counter()
    reasons = Counter()
    holds = {}
    pending_times = []
    found = set()
    for job in jobs:
        if not isinstance(job, dict) or not isinstance(job.get("handle"), str):
            raise PilotError("status_invalid_response")
        handle = job["handle"]
        state = job.get("state")
        if handle not in expected_handles or handle in found or state not in STATES:
            raise PilotError("pilot_seed_mismatch")
        found.add(handle)
        counts[state] += 1
        reason = job.get("reason")
        if reason is not None:
            reason = reason if isinstance(reason, str) and (
                reason in JOB_REASONS or re.fullmatch(r"provider_http_[1-5][0-9]{2}", reason)
            ) else "unrecognized_job_reason"
        if state == "pending":
            available = job.get("available_ms")
            if not isinstance(available, int) or available < 0:
                raise PilotError("status_invalid_response")
            if reason is not None and reason not in RETRYABLE_REASONS:
                raise PilotError("existing_pilot_holds")
            pending_times.append(available)
        if state == "held":
            reason = reason or "hold_reason_unavailable"
            holds[handle] = reason
        if reason is not None:
            reasons[reason] += 1
    if found != expected_handles:
        raise PilotError("pilot_seed_mismatch")
    retry_at = max(gate["blocked_until_ms"], min(pending_times, default=0))
    return counts, reasons, holds, bool(gate.get("halted")), retry_at


def report(outcome, runs, counts, reasons, holds=None):
    print(json.dumps({
        "outcome": outcome,
        "run_requests": runs,
        "jobs": {state: counts[state] for state in STATES},
        "reasons": dict(sorted(reasons.items())),
        "held_products": holds or {},
    }, ensure_ascii=True, sort_keys=True))


def run_pilot(request, expected_handles, sleep=time.sleep, now=time.time):
    counts = Counter()
    reasons = Counter()
    holds = {}
    runs = 0
    deadline = now() + PILOT_WINDOW_SECONDS
    try:
        counts, reasons, holds, halted, retry_at = summarize_status(request("status"), expected_handles)
        if halted:
            raise PilotError("gate_halted")
        if counts["running"]:
            raise PilotError("existing_pilot_holds")

        while counts["pending"] and runs < MAX_RUN_REQUESTS:
            resume = max(now() + (RUN_INTERVAL_SECONDS if runs else 0), retry_at / 1000)
            if resume >= deadline:
                raise PilotError("waiting_for_free_quota_or_provider")
            delay = resume - now()
            if delay > 0:
                sleep(delay)
            previous_review = counts["review"]
            previous_held = counts["held"]
            runs += 1
            run_error = None
            try:
                outcome = request("run").get("outcome")
            except PilotError as error:
                run_error = error
            counts, reasons, holds, halted, retry_at = summarize_status(request("status"), expected_handles)
            if run_error:
                raise run_error
            if outcome not in ("review", "held", "pending", "daily_limit"):
                safe_outcome = outcome if isinstance(outcome, str) and outcome in RUN_OUTCOMES else "unexpected_outcome"
                raise PilotError(safe_outcome)
            if halted or counts["running"]:
                raise PilotError("pilot_holds")
            if counts["review"] != previous_review + int(outcome == "review") or (
                counts["held"] != previous_held + int(outcome == "held")
            ):
                raise PilotError("pilot_did_not_advance")

        if counts["held"]:
            raise PilotError("held_products_need_review")
        if counts["review"] != EXPECTED_COUNT:
            raise PilotError("pilot_incomplete")
    except PilotError as error:
        report(str(error), runs, counts, reasons, holds)
        return 1
    report("review_ready", runs, counts, reasons, holds)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Run at most one queued diagnosis")
    args = parser.parse_args()
    token = os.environ.get("GEMINI_SEO_ADMIN_TOKEN", "")
    if not re.fullmatch(r"[!-~]{32,256}", token):
        if args.once:
            print("Gemini diagnostics require the existing queue secret.")
            return 1
        report("pilot_secret_unavailable", 0, Counter(), Counter())
        return 1
    opener = build_opener(RejectRedirects)
    if args.once:
        try:
            outcome = checked_request(opener, token, "scheduled_run").get("outcome")
        except PilotError as error:
            print(json.dumps({"outcome": str(error)}))
            return 1
        if not isinstance(outcome, str) or outcome not in RUN_OUTCOMES | {"review"}:
            outcome = "unexpected_outcome"
        print(json.dumps({"outcome": outcome}))
        return int(outcome in {"disabled", "halted", "lease_expired", "unexpected_outcome"})
    try:
        handles = read_handles()
    except PilotError as error:
        report(str(error), 0, Counter(), Counter())
        return 1
    return run_pilot(lambda operation: checked_request(opener, token, operation), handles)


if __name__ == "__main__":
    raise SystemExit(main())
