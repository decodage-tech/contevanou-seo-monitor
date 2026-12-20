from publish import *
import unittest

class Fake:
    def __init__(self):
        self.data = {"sitemap-supplement.xml":b"old", "sitemap-supplement.meta": as_json(meta)}
        self.writes = 0
    def read(self,key,optional=False):
        return self.data.get(key)
    def put(self,data):
        self.writes += 1
        self.data[KEY] = data

meta = dict(updatedAt="2026-12-19T12:00:00Z",sha256=sha(b"old"))
state = (b"old",meta,"github-v1",b"new")
def live(body=b"new"):
    return body,None,dict(source="github"),"github-v1"

class Tests(unittest.TestCase):
    def test_change_and_no_change(self):
        kv=Fake()
        switch(kv,state,lambda _:None,live)
        self.assertEqual(json.loads(kv.read(KEY))["previous"]["xml"],"old")
        with self.assertRaisesRegex(Abort,"timestamp drift"):
            switch(kv,(b"new",meta,"github-v1",b"new"))
        switch(kv,(b"new",json.loads(kv.read(KEY))["current"],"github-v1",b"new"))
        self.assertEqual(kv.writes,1)
    def test_hold(self):
        kv=Fake()
        with self.assertRaises(Abort):
            switch(kv,(b"old",meta,"",b"new"))
        self.assertEqual(kv.writes,0)
    def test_prior(self):
        kv=Fake()
        with self.assertRaisesRegex(Abort,"prior version verified"):
            switch(kv,state,lambda _:None,lambda:live(b"old"))
        self.assertEqual(json.loads(kv.read(KEY))["current"]["xml"],"old")
    def test_concurrent(self):
        kv=Fake()
        kv.data["sitemap-supplement.xml"]=b"other"
        with self.assertRaises(Abort):
            switch(kv,state)
        self.assertEqual(kv.writes,0)
    def test_guards(self):
        for path in ("/account/a","/products/../x","//other.com/x","/pages/x?token=bad","/pages/a%2Fz","/pages/%2E"):
            with self.assertRaises(Abort):
                clean(path)
        for bad in (b'<urlset/>',b'<!DOCTYPE xml>',b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"/>'):
            with self.assertRaises(Abort):
                xml_tree(bad,"urlset")
        self.assertEqual(escapes("/blogs/%e3%83%8b"),"/blogs/%E3%83%8B")
    def test_discovery(self):
        host="https://"+DOMAINS[0]
        for bad in ("//other.com/products/a","/account/x","/products/x?secret=1",
                    "/products/a%2fb","/products/a/b","https://reserve.contevanou.com/pages/x"):
            self.assertIsNone(link(host,bad))
        def get(url):
            if url.endswith("robots.txt"):
                return b"User-agent: *\nAllow: /",{"Content-Type":"text/plain"}
            return b'<a href="/products/new">new</a><a href="/pages/new">new</a>',{"Content-Type":"text/html"}
        self.assertEqual(len(discover_links(set(),get,{})),4)
    def test_translated_path(self):
        a,b=["https://"+h+"/pages/"+p for h,p in zip(DOMAINS,("index-ja","index-en"))]
        html=f'<link rel="canonical" href="{a}"><link rel="alternate" hreflang="ja-JP" href="{a}"><link rel="alternate" hreflang="en" href="{b}">'
        def get(url):
            if url.endswith("robots.txt"):
                return b"User-agent: *\nAllow: /",{"Content-Type":"text/plain"}
            return html.encode(),{"Content-Type":"text/html"}
        found=set()
        self.assertTrue(eligible(a,get,{},found)[0])
        self.assertEqual(found,{a,b})
        self.assertFalse(eligible(b,get)[0])
    def test_migration_and_failure(self):
        from unittest.mock import patch
        a,b=["https://"+h+"/pages/visit-reservation" for h in DOMAINS]
        live={a,b}
        def standard_for(host,retrieve):
            return {a} if host==DOMAINS[0] else {b}
        with patch("publish.public_state",return_value=(b"old",live,meta,"github-v1")), \
             patch("publish.standard",side_effect=standard_for), \
             patch("publish.discover_links",return_value=set()), \
             patch("publish.eligible",return_value=(True,"eligible")) as audit:
            state=build(lambda _:None,["/pages/visit-reservation"])
            self.assertIsNone(state[-1])
            kv=Fake()
            with self.assertRaises(Abort):
                switch(kv,state)
            self.assertEqual(kv.writes,0)
            audit.side_effect=TimeoutError
            with self.assertRaises(TimeoutError):
                build(lambda _:None,["/pages/visit-reservation"])
    def test_noindex(self):
        for tag in ('robots','googlebot'):
            head=Head()
            head.feed('<meta name="'+tag+'" content="noindex,nofollow">')
            self.assertTrue(head.noindex)

if __name__=="__main__":
    unittest.main()
