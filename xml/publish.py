"""Generate only indexable public paths absent from both Shopify sitemap trees."""
import json, re, sys, time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ai_sync"))
from verify import request, sha, DOMAINS
from cloud import Abort, check, Cloud, as_json, log_deployment
from discovery import SUPPLEMENT, StoreRobots

NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
EDGE = "https://sitemaps.contevanou.com"
PUBLIC = SUPPLEMENT
KEY = "xml:github:v1"
INPUT = Path(__file__).with_name("candidates.json")
KINDS = {"agentic_discovery","products","collections","articles","blogs","pages"}
START = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'


def fetch(url):
    for n in range(3):
        try:
            c,h,b = request(url, limit=50_000_000)
            if c == 200:
                return b,h
            if c not in (429,500,502,503,504):
                break
        except OSError:
            pass
        time.sleep(1+n)
    raise Abort("direct HTTP 200 required")


def xml_tree(data, tag):
    check(b"<!DOCTYPE" not in data and b"<!ENTITY" not in data, "unsafe XML")
    root = ET.fromstring(data.decode("utf-8"))
    check(root.tag == NS+tag and 0 < len(root) <= 50000, "incomplete XML")
    return root


def clean(path):
    check(isinstance(path,str) and re.fullmatch(r"/(?:pages|blogs|collections|products|policies)/[A-Za-z0-9._%~/-]{1,1000}",path), "path")
    check(not re.search(r"%(?:2f|5c|25|00|3f|23)|//",path,re.I), "path encoding")
    check(not any(i in (".","..") for i in unquote(path).split("/")), "dot path")
    check(quote(unquote(path, errors="strict"),safe="/~")==path, "noncanonical URL")
    return path


def standard(host, retrieve):
    prefix = "https://"+host
    data,h = retrieve(prefix+"/sitemap.xml")
    check("xml" in h.get("Content-Type",""),"index MIME")
    roots = xml_tree(data,"sitemapindex")
    files, kinds, urls = set(), set(), set()
    for entry in roots:
        loc = entry.findtext(NS+"loc","")
        p = urlsplit(loc)
        m = re.fullmatch(r"/sitemap_([a-z_]+?)(?:_\d+)?\.xml",p.path)
        check(entry.tag==NS+"sitemap" and p.scheme=="https" and p.netloc==host and not p.fragment and m and loc not in files, "child origin or duplicate")
        kinds.add(m.group(1))
        files.add(loc)
        content,h = retrieve(loc)
        check("xml" in h.get("Content-Type",""),"child MIME")
        for row in xml_tree(content,"urlset"):
            u = row.findtext(NS+"loc","")
            a = urlsplit(u)
            check(row.tag==NS+"url" and a.scheme=="https" and a.netloc==host and not a.fragment and not a.query, "child loc")
            normalized = prefix + quote(unquote(a.path,errors="strict"),safe="/~")
            check(normalized not in urls, "duplicate standard URL")
            urls.add(normalized)
    check(KINDS.issubset(kinds) and len(urls)>=550, "standard tree incomplete")
    print("STANDARD",host,"children",len(files),"unique",len(urls),"locSHA",sha("\n".join(sorted(urls)).encode()))
    return urls


def escapes(u):
    return re.sub(r"%[0-9a-fA-F]{2}",lambda m:m.group().upper(),u or "")


class Head(HTMLParser):
    def __init__(self): super().__init__(); self.canon=[]; self.noindex=False; self.locales=set()
    def handle_starttag(self, tag, attrs):
        a=dict(attrs)
        if tag=='link' and 'alternate' in (a.get('rel') or '').split() and a.get('hreflang'): self.locales.add((a['hreflang'].lower().split('-')[0],escapes(a.get('href'))))
        if tag=='link' and 'canonical' in (a.get('rel') or '').lower().split(): self.canon.append(escapes(a.get('href')))
        if tag=='meta' and (a.get('name') or '').lower() in ('robots','googlebot'):
            if re.search(r'\b(noindex|none)\b', (a.get('content') or '').lower()): self.noindex=True

def index_allowed(headers):
    tags = (headers.get_all('X-Robots-Tag', []) if hasattr(headers, 'get_all')
            else [headers.get('X-Robots-Tag', '')])
    return not re.search(r'\b(noindex|none)\b', ','.join(tags), re.I)


def eligible(url, retrieve=fetch, robots_cache=None):
    robots_cache = {} if robots_cache is None else robots_cache
    host=urlsplit(url).netloc
    if host not in robots_cache:
        data,_=retrieve(f'https://{host}/robots.txt')
        robots_cache[host]=StoreRobots(data.decode('utf-8'))
    if not robots_cache[host].can_fetch('Googlebot',url): return False,'robots denied'
    body,headers=retrieve(url)
    if 'text/html' not in headers.get('Content-Type','').lower(): return False,'non-HTML'
    if not index_allowed(headers): return False,'X-Robots-Tag'
    p=Head(); p.feed(body.decode('utf-8',errors='strict'))
    if p.noindex or p.canon!=[url]: return False,'noindex or canonical mismatch'
    for locale, domain in zip(("ja","en"),DOMAINS):
        if (locale,"https://"+domain+urlsplit(url).path) not in p.locales: return False,'alternate mismatch'
    return True,'eligible'


def public_state(retrieve=fetch):
    body,h = retrieve(PUBLIC)
    status = json.loads(retrieve(EDGE+"/status")[0])
    locs = []
    for entry in xml_tree(body,"urlset"):
        check(entry.tag == NS+"url" and len(entry.findall(NS+"loc")) == 1, "invalid sitemap entry")
        url = entry.findtext(NS+"loc","")
        parts = urlsplit(url)
        check(parts.netloc in DOMAINS and url == "https://"+parts.netloc+clean(parts.path), "noncanonical loc")
        locs.append(url)
    mime = h.get("Content-Type","").split(";")[0].strip().lower()
    check(status.get("ok") is True and status.get("url")==PUBLIC and index_allowed(h) and
          mime in ("application/xml","text/xml") and status.get("bytes")==len(body) and
          status["sha256"] == sha(body) == h.get("ETag","").strip('"') and
          status["urlCount"] == len(set(locs)) == len(locs) and not status["duplicateCount"],"public status mismatch")
    return body, set(locs), status, h.get("X-XML-Receiver","")


def build(retrieve=fetch, paths=None):
    if paths is None:
        paths = json.loads(INPUT.read_text())
    check(type(paths) is list and 0<len(paths)<=500 and len(set(paths))==len(paths),"candidate set")
    before, live, status, receiver = public_state(retrieve)
    with ThreadPoolExecutor(2) as pool:
        a,b = pool.map(lambda h: standard(h,retrieve),DOMAINS)
    check(not a.intersection(b),"mixed domains")
    standard_set = a | b
    urls = {"https://"+h+clean(p) for h in DOMAINS for p in paths}
    check(live <= (urls | standard_set), "unexpected loss of live URL")
    chosen, robots = set(), {}
    for host in DOMAINS:
        data,h = retrieve("https://"+host+"/robots.txt")
        check(h.get("Content-Type","").split(";")[0].strip().lower()=="text/plain", "robots MIME")
        robots[host]=StoreRobots(data.decode("utf-8"))
        check("*" in robots[host].groups, "missing storefront rules")
    def audit(url):
        return url,eligible(url,retrieve,robots)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(audit,sorted(urls - standard_set)))
    for url,(ok,why) in results:
        if not ok:
            check(url not in live, "live URL failed eligibility")
            print("EXCLUDED",url,why)
            continue
        chosen.add(url)
    print("VERIFIED direct 200, HTML, canonical, hreflang, Googlebot and index permission",len(chosen))
    check(all(any(u.startswith("https://"+h+"/") for u in chosen) for h in DOMAINS),"empty locale")
    check(not chosen.intersection(standard_set) and (live - chosen) <= standard_set, "unexpected removal")
    xml = (START+"".join("  <url>\n    <loc>"+u+"</loc>\n  </url>\n" for u in sorted(chosen))+"</urlset>").encode()
    check(len(xml)<900000 and len(xml_tree(xml,"urlset"))==len(chosen),"result")
    print("CANDIDATE",len(chosen),"standard overlaps removed",len(live & standard_set),"SHA",sha(xml))
    for url in sorted(chosen):
        print("LOC",url)
    return before,status,receiver,xml



class Sitemap:
    call = Cloud.call
    read = Cloud.read

    def __init__(self):
        import os
        self.token = os.environ.get("CF_AI","").strip()
        check(self.token and self.call("verify","/user/tokens/verify")["status"]=="active","auth")
        zones = self.call("zone","/zones?name=contevanou.com")
        check(len(zones)==1 and zones[0]["name"]=="contevanou.com" and zones[0]["status"]=="active","zone")
        account = zones[0]["account"]["id"]
        check(re.fullmatch("[0-9a-f]{32}",account),"account")
        root = "/accounts/"+account
        script=root+"/workers/scripts/sitemap-supplement"
        config=self.call("sitemap settings",script+"/settings")
        log_deployment(self,script)
        ns=[b["namespace_id"] for b in config["bindings"] if b["type"]=="kv_namespace" and b["name"]=="SITEMAP_KV"]
        check(len(ns)==1 and re.fullmatch("[0-9a-f]{32}",ns[0]),"bound namespace")
        self.namespace=root+"/storage/kv/namespaces/"+ns[0]

    def put(self,data):
        check(0<len(data)<1900000,"bundle limit")
        self.call("sitemap save",self.namespace+"/values/"+quote(KEY,safe=""),data,"PUT")


def switch(cloud, state, delay=time.sleep, public=public_state):
    before,meta,receiver,xml = state
    check(receiver=="github-v1","receiver not active")
    legacy = cloud.read("sitemap-supplement.xml")
    source = json.loads(cloud.read("sitemap-supplement.meta"))
    check(sha(legacy)==source["sha256"] and source["updatedAt"], "legacy state")
    prior = cloud.read(KEY,True)
    if prior is None:
        check(before==legacy and meta["updatedAt"]==source["updatedAt"],"unexpected public version")
    else:
        old = json.loads(prior)
        check(old["base"]==sha(legacy) and old["baseUpdatedAt"]==source["updatedAt"] and
              old["current"]["xml"].encode()==before and old["current"]["sha256"]==sha(before),"concurrent or manual change")
    if xml==before:
        print("UNCHANGED verified KV writes 0",sha(xml))
        return
    previous={"xml":before.decode(),"sha256":sha(before),"updatedAt":meta["updatedAt"]}
    current={"xml":xml.decode(),"sha256":sha(xml),"updatedAt":datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00","Z")}
    common={"version":1,"base":sha(legacy),"baseUpdatedAt":source["updatedAt"]}
    data = as_json(dict(common,current=current,previous=previous))
    check(cloud.read(KEY,True)==prior and cloud.read("sitemap-supplement.xml")==legacy and
          json.loads(cloud.read("sitemap-supplement.meta"))==source,"concurrent edit")
    cloud.put(data)
    try:
        for wait in (3,10,20,35,55,80,105,55):
            delay(wait)
            if cloud.read(KEY,True)!=data:
                continue
            try:
                result = public()
                if result[0]==xml and result[2]["source"]=="github" and result[3]=="github-v1":
                    print("PUBLISHED external GET status ETag and KV verified",sha(xml))
                    return
            except (ValueError,Abort,OSError,KeyError,ET.ParseError):
                pass
        raise Abort("propagation failed")
    except Exception:
        if cloud.read(KEY,True)==data and cloud.read("sitemap-supplement.xml")==legacy:
            restored = prior or as_json(dict(common,current=previous,previous=previous))
            cloud.put(restored)
            for wait in (5,30,60,90,130):
                delay(wait)
                if cloud.read(KEY,True)==restored and public()[0]==before:
                    raise Abort("publication failed and prior version verified")
        raise Abort("verify live generation before further writes")


if __name__=="__main__":
    try:
        check(sys.argv[1:] in (["preview"],["publish"]),"mode")
        release = build()
        if sys.argv[1]=="publish":
            switch(Sitemap(),release)
    except Abort as exc:
        raise SystemExit("STOP "+str(exc))
    except Exception as exc:
        raise SystemExit("STOP "+type(exc).__name__)
