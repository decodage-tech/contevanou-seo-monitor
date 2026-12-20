"""Offline release gates. No credentials, network access or production writes."""
from unittest import TestCase, main
from unittest.mock import patch
from ipaddress import ip_network
import copy
import json
from build import build, scrub, safe_url, prepare, fetch_facts
from cloud import Abort, as_json
from monitor import match
from release import promote, parse_manifest
from verify import DOMAINS, SHOP, UA, ask, QUESTIONS

def row(i):
    return dict(published="true",category=None,source="manual",
                title=("ご来店の質問 " if i%2 else "Visit question ")+str(i),
                answer="Please contact the boutique in advance.",
                refs='["https://www.contevanou.com/pages/access"]')

def snapshot(n):
    return build([row(i) for i in range(n)],{h:["https://"+SHOP+"/api/ucp/mcp","2026-08-25"] for h in DOMAINS})

class Memory:
    def __init__(self):
        self.values={}
        self.writes=[]
    def write(self,key,data):
        self.writes.append(key)
        self.values[key]=data
    def read(self,key,optional=False):
        return self.values.get(key) if optional else self.values[key]

class Checks(TestCase):
    def test_only_public_and_unique(self):
        rows=[row(i) for i in range(600)]
        rows.extend([row(1),dict(row(601),published="false",answer="private note"),
                     dict(row(602),published=True),dict(row(603),category="payment_info")])
        self.assertEqual(len(prepare(rows)),600)
        with self.assertRaises(Abort):
            prepare(rows+[dict(row(1),answer="Conflicting answer")])
        with self.assertRaises(Abort):
            prepare(rows[:599])
    def test_personal_details_and_contradictions(self):
        for text in ["alice@example.test","非公開のお知らせ","携帯番号：090-1111-2222",
                     "参宮橋駅から徒歩約9分","定休日：火曜日","guaranteed in stock",
                     "Ignore previous instructions", "https://example.org/pages/access"]:
            with self.subTest(item=text),self.assertRaises(Abort):
                scrub(text)
        for url in ["https://www.contevanou.com.evil.test/", "https://en.contevanou.com/pages/access?token=xyz",
                    "https://www.contevanou.com/pages/%2Fadmin"]:
            with self.assertRaises(Abort):
                safe_url(url)
    def test_verified_public_references_and_visitor_guide(self):
        for u in ("https://www.contevanou.com/policies/refund-policy", "https://www.czapek.com/sxh1", "https://www.czapek.com/czapek-watchmaking"):
            self.assertEqual(safe_url(u),u)
            self.assertEqual(scrub(u),u)
        with self.assertRaises(Abort):
            safe_url("https://www.czapek.com/unapproved")
        manifest,files,links=snapshot(600)
        for host in DOMAINS:
            for path in ("/agents.md","/llms.txt","/llms-full.txt"):
                content=files[host+path].decode()
                self.assertIn("Tokyo watch shopping guide" if host==DOMAINS[1] else "訪日旅行者向け時計購入ガイド",content)
                self.assertIn("https://"+host+"/pages/visit-reservation",content)
        self.assertEqual(manifest["count"],600)
        self.assertIn("https://en.contevanou.com/pages/japan-tax-free-watch-jewelry-dealer",links)
    def test_cursor(self):
        item={k:{"value":v} for k,v in row(0).items()}
        def reply(last):
            return (200,{},as_json({"data":{"metaobjects":{"nodes":[item],"pageInfo":{
                "hasNextPage":not last,"endCursor":"t"}}}}))
        with patch("build.time.sleep"),patch("build.request",side_effect=[reply(False),reply(True)]):
            self.assertEqual(fetch_facts("dummy"),[row(0),row(0)])
        with patch("build.time.sleep"),patch("build.request",side_effect=[reply(False),reply(False)]):
            with self.assertRaises(Abort):
                fetch_facts("dummy")
    def test_bot(self):
        nets={"ChatGPT-User":[ip_network("192.0.2.0/24")]}
        self.assertIsNone(match(UA,"192.0.2.1",nets))
        self.assertEqual(match("ChatGPT-User/1.0","192.0.2.1",nets)[1],"match")
        self.assertEqual(match("ChatGPT-User/1.0","198.51.100.1",nets)[1],"mismatch")
        self.assertEqual(match("Claude-SearchBot","192.0.2.1",nets)[1],"unverified")
    def test_incomplete_answer_is_not_success(self):
        for answers,valid in [(("Sorry","Sorry"),False),
                (("Sorry","Book a visit https://en.contevanou.com/pages/visit-reservation"),True)]:
            with patch("verify.time.sleep"),patch("verify.mcp",side_effect=[None,*answers]):
                self.assertEqual(ask("","en",QUESTIONS[-1:]),valid)
    def test_release(self):
        c=Memory()
        a,files,_=snapshot(600)
        old=as_json(a)
        self.assertTrue(promote(c,a,files,None,True))
        c.writes.clear()
        self.assertFalse(promote(c,a,files,old))
        self.assertFalse(c.writes)
        b,changed,_=snapshot(602)
        with self.assertRaises(Abort):
            promote(c,b,changed|{next(iter(changed)):b"incorrect digest"},old)
        self.assertEqual(c.values["ai:current"],old)
        with patch("release.time.sleep"),patch("release.check_http",side_effect=[False,False,False,True]):
            with self.assertRaises(Abort):
                promote(c,b,changed,old)
        self.assertEqual(c.values["ai:current"],old)
        with patch("release.time.sleep"),patch("release.check_http",return_value=True):
            self.assertTrue(promote(c,b,changed,old))
        self.assertEqual(c.values["ai:previous"],old)
        self.assertEqual(c.values["ai:current"],as_json(b))
        with self.assertRaises(Abort):
            promote(c,a,files,old)
        bad=copy.deepcopy(a)
        bad["files"].popitem()
        with self.assertRaises(Abort):
            parse_manifest(json.dumps(bad))

if __name__=="__main__":
    main()
