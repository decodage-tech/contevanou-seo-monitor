import json
import subprocess
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from monitoring import gemini_queue


TOKEN = "test-only-queue-token"
DAY = "2026-12-30"
CAPTURED_AT = "2026-12-30T17:23:00.000Z"


def product(handle):
    return {"handle": handle}


def capture(verified, failed):
    return {
        "handles": verified,
        "evidence": [product(handle) for handle in verified],
        "capturedAt": CAPTURED_AT,
        "failed": failed,
    }


class QueueDailyTest(unittest.TestCase):
    def test_a_five_product_sample_can_reach_every_handle(self):
        candidates = [f"watch-{i:02}" for i in range(20)]
        day = date.fromisoformat(DAY)
        selected = {
            handle
            for offset in range(len(candidates))
            for handle in gemini_queue.sample(candidates, day + timedelta(days=offset), set(), 5)
        }
        self.assertEqual(selected, set(candidates))

    def run_queue(self, selection, eligible, capture_evidence):
        requests = []

        def contact(token, route, expected_status, payload=None):
            self.assertEqual(token, TOKEN)
            requests.append((route, expected_status, payload))
            if route == "/selection":
                return selection
            if route == "/refresh":
                return {"held": len(payload["handles"])}
            if route == "/queue":
                return {"queued": payload["handles"]}
            self.fail(f"Unexpected route {route}")

        with patch.object(gemini_queue, "contact_worker", side_effect=contact), patch.object(
            gemini_queue, "public_evidence", side_effect=capture_evidence
        ) as public_evidence:
            gemini_queue.queue_daily(TOKEN, eligible)
        return requests, public_evidence

    def test_ten_stale_pairs_leave_five_slots_for_healthy_products(self):
        stale = [f"stale-{i}" for i in range(10)]
        fresh = [f"fresh-{i}" for i in range(5)]
        eligible = sorted([*stale, *fresh])
        selection = {
            "day": DAY,
            "jobs": [{"batch": "older", "handle": handle} for handle in stale],
            "excluded": stale,
        }

        def capture_evidence(handles):
            self.assertEqual(len(handles), 10)
            self.assertEqual(set(handles), set(stale[:5] + fresh))
            return capture([handle for handle in handles if handle in fresh], stale[:5])

        requests, public_evidence = self.run_queue(selection, eligible, capture_evidence)
        public_evidence.assert_called_once()
        self.assertEqual(requests[0], ("/selection", 200, {}))
        self.assertEqual([route for route, _, _ in requests], ["/selection", "/refresh", "/queue"])
        failures = [payload for route, status, payload in requests if route == "/refresh" and status == 200]
        self.assertEqual(len(failures), 1)
        self.assertCountEqual(failures[0]["handles"], stale[:5])
        queued = [payload for route, status, payload in requests if route == "/queue" and status == 202]
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["batch"], f"monitor-{DAY}")
        self.assertFalse(queued[0]["refreshOnly"])
        self.assertCountEqual(queued[0]["handles"], fresh)

    def test_existing_daily_reservation_skips_capture_and_writes(self):
        requests, public_evidence = self.run_queue(
            {"day": DAY, "alreadySelected": True}, ["new-watch"],
            lambda _: self.fail("Capture ran after daily selection was reserved"),
        )
        self.assertEqual(requests, [("/selection", 200, {})])
        public_evidence.assert_not_called()

    def test_excluded_handles_stay_out_of_the_next_daily_sample(self):
        paused = ["on-cooldown", "already-queued"]
        fresh = [f"fresh-{i}" for i in range(10)]
        next_day = "2026-12-31"
        requests, public_evidence = self.run_queue(
            {"day": next_day, "jobs": [], "excluded": paused}, sorted(paused + fresh),
            lambda handles: capture(handles, []),
        )
        public_evidence.assert_called_once()
        self.assertCountEqual(public_evidence.call_args.args[0], fresh)
        self.assertEqual([route for route, _, _ in requests], ["/selection", "/queue"])
        self.assertEqual(requests[1][2]["batch"], f"monitor-{next_day}")

    def test_records_confirmed_failures_and_renews_the_original_batch(self):
        selection = {
            "day": DAY,
            "jobs": [
                {"batch": "original", "handle": "still-valid"},
                {"batch": "original", "handle": "noindex"},
                {"batch": "original", "handle": "missing-from-sitemaps"},
                {"batch": "original", "handle": "parser-unknown"},
            ],
            "excluded": ["still-valid", "noindex", "parser-unknown"],
        }

        def capture_evidence(handles):
            self.assertCountEqual(handles, ["still-valid", "noindex", "parser-unknown", "new-watch"])
            return capture(["still-valid", "new-watch"], ["noindex"])

        requests, _ = self.run_queue(
            selection, ["new-watch", "noindex", "parser-unknown", "still-valid"], capture_evidence,
        )
        failures = [payload for route, _, payload in requests if route == "/refresh"]
        self.assertEqual(len(failures), 1)
        self.assertCountEqual(failures[0]["handles"], ["noindex", "missing-from-sitemaps"])
        queued = {payload["batch"]: payload for route, _, payload in requests if route == "/queue"}
        self.assertEqual(set(queued), {"original", f"monitor-{DAY}"})
        self.assertTrue(queued["original"]["refreshOnly"])
        self.assertEqual(queued["original"]["handles"], ["still-valid"])
        self.assertEqual(queued[f"monitor-{DAY}"]["handles"], ["new-watch"])

    def test_completed_capture_with_zero_verified_pairs_still_records_failures(self):
        selection = {
            "day": DAY,
            "jobs": [{"batch": "older", "handle": "old-watch"}],
            "excluded": ["old-watch"],
        }
        requests, public_evidence = self.run_queue(
            selection, ["old-watch"], lambda _: capture([], ["old-watch"]),
        )
        public_evidence.assert_called_once_with(["old-watch"])
        self.assertEqual(requests, [("/selection", 200, {}), ("/refresh", 200, {"handles": ["old-watch"]})])

    def test_capture_runtime_failure_does_not_result_in_a_failed_renewal_write(self):
        selection = {
            "day": DAY,
            "jobs": [{"batch": "older", "handle": "old-watch"}],
            "excluded": ["old-watch"],
        }
        with patch.object(gemini_queue, "contact_worker", return_value=selection) as contact, patch.object(
            gemini_queue, "public_evidence", side_effect=SystemExit("Public storefront evidence collection failed.")
        ):
            with self.assertRaises(SystemExit):
                gemini_queue.queue_daily(TOKEN, ["old-watch", "new-watch"])
        contact.assert_called_once_with(TOKEN, "/selection", 200, {})


class PublicEvidenceTest(unittest.TestCase):
    def test_empty_verified_pairs_are_valid_when_the_subprocess_completed(self):
        completed = subprocess.CompletedProcess([], 0, stdout=json.dumps({
            "capturedAt": CAPTURED_AT,
            "evidence": [],
            "failed": ["noindex"],
        }))
        with patch.dict("os.environ", {"CONTEVANOU_GEMINI_MINIFLARE": "fixture"}), patch.object(
            gemini_queue.subprocess, "run", return_value=completed
        ):
            self.assertEqual(gemini_queue.public_evidence(["noindex"]), capture([], ["noindex"]))

    def test_contradictory_capture_cannot_mark_a_verified_pair_as_failed(self):
        completed = subprocess.CompletedProcess([], 0, stdout=json.dumps({
            "capturedAt": CAPTURED_AT,
            "evidence": [product("watch-one")],
            "failed": ["watch-one"],
        }))
        with patch.dict("os.environ", {"CONTEVANOU_GEMINI_MINIFLARE": "fixture"}), patch.object(
            gemini_queue.subprocess, "run", return_value=completed
        ):
            with self.assertRaisesRegex(SystemExit, "Public storefront evidence collection failed"):
                gemini_queue.public_evidence(["watch-one"])


if __name__ == "__main__":
    unittest.main()
