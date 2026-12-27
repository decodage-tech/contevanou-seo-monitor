"""Offline regression tests for Ask transport throttling."""
import unittest
from datetime import datetime, timezone, timedelta
from email.utils import format_datetime
from unittest.mock import patch
import urllib.error

import verify
from shipping import SHIPPING_TERMS

def error(code=429, headers=None):
    return urllib.error.HTTPError("https://example.invalid/mcp",code,"test",headers or {},None)

class AskRateLimitTests(unittest.TestCase):
    def test_headers_preserved(self):
        with patch.object(verify,"request",return_value=(429,{"Retry-After":"75"},b"")):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                verify.mcp("https://example.invalid/mcp",1,None,"en")
            self.assertEqual(ctx.exception.headers["Retry-After"],"75")

    def test_retry_after_numeric_and_date(self):
        self.assertEqual(verify.retry_delay({"Retry-After":"75"},0),75)
        self.assertEqual(verify.retry_delay({"Retry-After":"1"},1),60)
        self.assertEqual(verify.retry_delay({"Retry-After":"invalid"},2),120)
        date=format_datetime(datetime.now(timezone.utc)+timedelta(seconds=100),usegmt=True)
        self.assertGreater(verify.retry_delay({"Retry-After":date},0),90)

    def test_recovers_same_question(self):
        with patch.object(verify,"mcp",side_effect=[error(headers={"Retry-After":"75"}),"valid"]) as mcp, patch.object(verify.time,"sleep") as sleep:
            result=verify.mcp_with_rate_retry("endpoint",4,"question","en","battery")
            self.assertEqual(result,"valid")
            self.assertEqual(mcp.call_count,2)
            self.assertEqual(mcp.call_args_list[0],mcp.call_args_list[1])
            sleep.assert_called_once_with(75)

    def test_recovers_after_long_server_cooldown(self):
        for delay in (213, 240, 300, 360, 882, 1800):
            with self.subTest(delay=delay), patch.object(verify,"mcp",side_effect=[error(headers={"Retry-After":str(delay)}),"valid"]) as mcp, patch.object(verify.time,"sleep") as sleep:
                self.assertEqual(verify.mcp_with_rate_retry("endpoint",4,"question","en","battery"),"valid")
                self.assertEqual(mcp.call_count,2)
                self.assertEqual(mcp.call_args_list[0],mcp.call_args_list[1])
                sleep.assert_called_once_with(delay)

    def test_bounded_retry_and_auth(self):
        with patch.object(verify,"mcp",side_effect=error()) as mcp, patch.object(verify.time,"sleep") as sleep:
            with self.assertRaises(urllib.error.HTTPError):
                verify.mcp_with_rate_retry("endpoint",4,"question","en","battery")
            self.assertEqual(mcp.call_count,4)
            self.assertEqual([c.args[0] for c in sleep.call_args_list],[30,60,120])
        for e in (error(401),error(403),error(headers={"Retry-After":"1801"})):
            with patch.object(verify,"mcp",side_effect=e) as mcp, patch.object(verify.time,"sleep") as sleep:
                with self.assertRaises(urllib.error.HTTPError):
                    verify.mcp_with_rate_retry("endpoint",4,"question","en","battery")
                self.assertEqual(mcp.call_count,1)
                sleep.assert_not_called()

    def test_audit_continues_after_recovery(self):
        topics=[("battery","ja","battery",[r"battery"]),next(q for q in verify.QUESTIONS if q[0]=="shipping")]
        with patch.object(verify,"mcp",side_effect=[None,error(),"battery",SHIPPING_TERMS["en"]]) as mcp, patch.object(verify.time,"sleep"):
            self.assertTrue(verify.ask("endpoint","en",topics))
            self.assertEqual(mcp.call_count,4)

    def test_exhaustion_does_not_pass(self):
        topics=[("battery","ja","battery",[r"battery"]),next(q for q in verify.QUESTIONS if q[0]=="shipping")]
        with patch.object(verify,"mcp",side_effect=[None,error(),error(),error(),error()]) as mcp, patch.object(verify.time,"sleep"):
            self.assertFalse(verify.ask("endpoint","en",topics))
            self.assertEqual(mcp.call_count,5)

    def test_one_hour_retry_after(self):
        with patch.object(verify,"ASK_MAX_RETRY_WAIT",3900), patch.object(verify,"mcp",side_effect=[error(headers={"Retry-After":"3600"}),"valid"]) as mcp, patch.object(verify.time,"sleep") as sleep:
            self.assertEqual(verify.mcp_with_rate_retry("endpoint",4,"question","en","repairs"),"valid")
            self.assertEqual(mcp.call_count,2)
            sleep.assert_called_once_with(3600)

    def test_throttle_propagates_to_bilingual_audit(self):
        topics=[("battery","ja","battery",[r"battery"]),next(q for q in verify.QUESTIONS if q[0]=="shipping")]
        with patch.object(verify,"mcp",side_effect=[None,error(headers={"Retry-After":"7200"})]) as mcp, patch.object(verify.time,"sleep"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                verify.ask("endpoint","en",topics,raise_on_throttle=True)
            self.assertEqual(ctx.exception.code,429)
            self.assertEqual(mcp.call_count,2)

    def test_content_recheck_respects_pacing(self):
        topics=[("battery","ja","battery",[r"battery",r"1,?100"])]
        with patch.object(verify,"ASK_INTERVAL",240), patch.object(verify,"mcp",side_effect=[None,"battery","battery 1100"]), patch.object(verify.time,"sleep") as sleep:
            self.assertTrue(verify.ask("endpoint","en",topics))
            self.assertEqual([c.args[0] for c in sleep.call_args_list],[240,240])

    def test_answer_validation_stays_strict(self):
        topics=[("battery","ja","battery",[r"battery",r"1,?100"])]
        with patch.object(verify,"mcp",side_effect=[None,"battery","battery"]), patch.object(verify.time,"sleep"):
            self.assertFalse(verify.ask("endpoint","en",topics))

if __name__=="__main__":
    unittest.main()
