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
        switch(kv,(b"new",meta,"github-v1",b"new"))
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
    def test_noindex(self):
        for tag in ('robots','googlebot'):
            head=Head()
            head.feed('<meta name="'+tag+'" content="noindex,nofollow">')
            self.assertTrue(head.noindex)
    def test_public_sitemap_identity(self):
        def state(loc, mime="application/xml; charset=UTF-8", status_url=PUBLIC, tag="all"):
            data=(START+"  <url><loc>"+loc+"</loc></url>\n</urlset>").encode()
            status=as_json(dict(ok=True,url=status_url,sha256=sha(data),bytes=len(data),
                                urlCount=1,duplicateCount=0))
            headers={"Content-Type":mime,"ETag":'"'+sha(data)+'"',"X-Robots-Tag":tag}
            return public_state(lambda u:(data,headers) if u==PUBLIC else (status,{}))
        url="https://en.contevanou.com/policies/privacy-policy"
        self.assertEqual(state(url)[1],{url})
        for kwargs in (dict(tag="googlebot: noindex"),dict(mime="text/html+xml"),
                       dict(status_url="https://www.contevanou.com/sitemap-supplement.xml")):
            with self.subTest(kwargs=kwargs),self.assertRaises(Abort):
                state(url,**kwargs)
        for invalid in (url+"?view=xml",url+"#fragment",url.replace("en.","other.")):
            with self.assertRaises(Abort):
                state(invalid)
    def test_effective_robots_and_header(self):
        url="https://www.contevanou.com/policies/privacy-policy"
        rules=b"User-agent: *\nAllow: /\nUser-agent: *\nDisallow: /policies/"
        self.assertEqual(eligible(url,lambda u:(rules,{})), (False,"robots denied"))
        headers={"Content-Type":"text/html","X-Robots-Tag":"none"}
        self.assertEqual(eligible(url,lambda u:(b"User-agent: *\nAllow: /",headers)),(False,"X-Robots-Tag"))

if __name__=="__main__":
    unittest.main()
