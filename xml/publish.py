"""Generate only indexable public paths absent from both Shopify sitemap trees."""
import json, re, sys, time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit, urljoin
from urllib.robotparser import RobotFileParser
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ai_sync"))
from verify import request, sha, DOMAINS
from cloud import Abort, check, Cloud, as_json

NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
EDGE = "https://sitemaps.contevanou.com"
PUBLIC = EDGE + "/sitemap-supplement.xml"
KEY = "xml:github:v1"
INPUT = Path(__file__).with_name("candidates.json")
KINDS = {"agentic_discovery","products","collections","articles","blogs","pages"}
START = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'


class Gone(Abort):
    pass


def fetch(url):
    for n in range(3):
        try:
            c,h,b = request(url, limit=50_000_000)
            if c == 200:
                return b,h
            if c in (301,308,404,410):
                raise Gone("permanent HTTP status " + str(c))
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
    check(KINDS.issubset(kinds) and 550<=len(urls)<=100000, "standard tree incomplete")
    print("STANDARD",host,"children",len(files),"unique",len(urls),"locSHA",sha("\n".join(sorted(urls)).encode()))
    return urls


def escapes(u):
    return re.sub(r"%[0-9a-fA-F]{2}",lambda m:m.group().upper(),u or "")


class Head(HTMLParser):
    def __init__(self): super().__init__(); self.canon=[]; self.noindex=False; self.locales=set(); self.links=set()
    def handle_starttag(self, tag, attrs):
        a=dict(attrs)
        if tag=="a" and a.get("href"):
            self.links.add(a["href"])
        if tag=='link' and 'alternate' in (a.get('rel') or '').split() and a.get('hreflang'): self.locales.add((a['hreflang'].lower().split('-')[0],escapes(a.get('href'))))
        if tag=='link' and 'canonical' in (a.get('rel') or '').lower().split(): self.canon.append(escapes(a.get('href')))
        if tag=='meta' and (a.get('name') or '').lower() in ('robots','googlebot'):
            if re.search(r'\b(noindex|none)\b', (a.get('content') or '').lower()): self.noindex=True

def allowed(url, retrieve, robots_cache):
    host=urlsplit(url).netloc
    check(host in DOMAINS,"unknown origin")
    if host not in robots_cache:
        data,headers=retrieve(f'https://{host}/robots.txt')
        check("text/plain" in headers.get("Content-Type","") and b"user-agent:" in data.lower(),"robots unavailable")
        rp=RobotFileParser()
        rp.parse(data.decode('utf-8').splitlines())
        robots_cache[host]=rp
    return robots_cache[host].can_fetch('Googlebot',url)


def link(base, href):
    try:
        p=urlsplit(urljoin(base,href))
        if p.scheme!="https" or p.netloc not in DOMAINS or p.query or p.fragment:
            return None
        path=clean(quote(unquote(p.path,errors="strict"),safe="/~"))
        if re.search(r"%(?:2f|5c|25|00|3f|23)",p.path,re.I):
            return None
        if path.startswith("/pages/avada-") or path.endswith("/example-t-shirt"):
            return None
        if not re.fullmatch(r"/(?:(?:pages|products|collections)/[^/]+|blogs/[^/]+(?:/[^/]+)?|policies/[a-z-]+)",path):
            return None
        return "https://"+p.netloc+path
    except (Abort,ValueError):
        return None


def discover_links(standard_set,retrieve,robots):
    seeds={"https://"+h+"/" for h in DOMAINS}
    seeds.update(u for u in standard_set if re.fullmatch(r"/blogs/[^/]+",urlsplit(u).path))
    check(len(seeds)<=40,"discovery budget")
    found=set()
    for url in sorted(seeds):
        if not allowed(url,retrieve,robots):
            continue
        if retrieve is fetch:
            time.sleep(1)
        body,headers=retrieve(url)
        check("text/html" in headers.get("Content-Type","") and len(body)<8000000,"seed unavailable")
        page=Head()
        page.feed(body.decode("utf-8"))
        check(page.links,"empty discovery page")
        found.update(u for href in page.links if (u:=link(url,href)))
        check(len(found)<=20000,"discovery overflow")
    print("DISCOVERY seeds",len(seeds),"unique",len(found),"outside standard",len(found-standard_set))
    return found


def eligible(url, retrieve=fetch, robots_cache=None, alternates=None):
    robots_cache = {} if robots_cache is None else robots_cache
    if not allowed(url,retrieve,robots_cache): return False,'robots denied'
    try:
        body,headers=retrieve(url)
    except Gone as e:
        return False,str(e)
    if 'text/html' not in headers.get('Content-Type','').lower(): return False,'non-HTML'
    if re.search(r'\b(noindex|none)\b',','.join(headers.get_all('X-Robots-Tag',[]) if hasattr(headers,'get_all') else [headers.get('X-Robots-Tag','')]).lower()): return False,'X-Robots-Tag'
    p=Head(); p.feed(body.decode('utf-8',errors='strict'))
    if p.noindex: return False,"noindex"
    if len(p.canon)!=1 or not link(url,p.canon[0]): return False,"invalid canonical"
    if p.canon!=[url]: return False,"canonical mismatch"
    for locale, domain in zip(("ja","en"),DOMAINS):
        targets={link(url,v) for lang,v in p.locales if lang==locale}
        if len(targets)!=1: return False,"alternate mismatch"
        target=targets.pop()
        if not target or urlsplit(target).netloc!=domain: return False,"alternate origin"
        if domain==urlsplit(url).netloc and target!=url: return False,"alternate self"
        if alternates is not None: alternates.add(target)
    return True,'eligible'


def public_state(retrieve=fetch):
    body,h = retrieve(PUBLIC)
    status = json.loads(retrieve(EDGE+"/status")[0])
    locs = [e.findtext(NS+"loc","") for e in xml_tree(body,"urlset")]
    check(status.get("ok") and "xml" in h.get("Content-Type","") and
          status["sha256"] == sha(body) == h.get("ETag","").strip('"') and
          status["urlCount"] == len(set(locs)) == len(locs) and not status["duplicateCount"],"public status mismatch")
    return body, set(locs), status, h.get("X-XML-Receiver","")


def build(retrieve=fetch, paths=None):
    if paths is None:
        paths = json.loads(INPUT.read_text())
    check(type(paths) is list and 0<len(paths)<=10000 and len(set(paths))==len(paths),"candidate set")
    before, live, status, receiver = public_state(retrieve)
    with ThreadPoolExecutor(2) as pool:
        a,b = pool.map(lambda h: standard(h,retrieve),DOMAINS)
    check(not a.intersection(b),"mixed domains")
    standard_set = a | b
    urls = {"https://"+h+clean(p) for h in DOMAINS for p in paths}
    for u in live:
        check(link(u,u)==u,"invalid live URL")
    chosen, robots = set(), {}
    discovered=discover_links(standard_set,retrieve,robots)
    pending=(urls | live | discovered) - standard_set
    print("AUTO additional",len(pending-urls-live),"pending",len(pending))
    checked=set()
    removed=set()
    while pending:
        check(len(checked | pending)<=300,"too many missing URLs")
        batch=sorted(pending)[:25]
        for url in batch:
            pending.remove(url)
            checked.add(url)
            alt=set()
            if retrieve is fetch:
                time.sleep(1)
            ok,why=eligible(url,retrieve,robots,alt)
            if not ok:
                if url in live:
                    check(why.startswith("permanent HTTP") or why in ("X-Robots-Tag","noindex","canonical mismatch","robots denied"),"ambiguous live change")
                    if retrieve is fetch:
                        time.sleep(3)
                    check(eligible(url,retrieve,{})==(False,why),"inconsistent removal")
                    removed.add(url)
                print("EXCLUDED",sha(url.encode())[:12],why)
                continue
            chosen.add(url)
            pending.update(alt-standard_set-checked)
    check(not chosen.intersection(standard_set) and (live-chosen)<=standard_set|removed,"unexpected removal")
    check(len(removed)<=max(2,len(live)//5),"abnormal removals")
    for h in DOMAINS:
        booking="https://"+h+"/pages/visit-reservation"
        check(booking in chosen|standard_set,"booking missing")
        if booking in standard_set:
            check(eligible(booking,retrieve,robots)[0],"booking not indexable")
        print("BOOKING",h,"standard" if booking in standard_set else "supplement")
    if not chosen:
        check(live<=standard_set,"unconfirmed empty supplement")
        print("NO_SUPPLEMENT_NEEDED all live URLs migrated; receiver v1 cannot serve empty XML")
        return before,status,receiver,None
    check(all(any(u.startswith("https://"+h+"/") for u in chosen) for h in DOMAINS),"receiver v1 requires both hosts")
    xml = (START+"".join("  <url>\n    <loc>"+u+"</loc>\n  </url>\n" for u in sorted(chosen))+"</urlset>").encode()
    check(len(xml)<900000 and len(xml_tree(xml,"urlset"))==len(chosen),"result")
    print("XML verified unique",len(standard_set)+len(chosen),"duplicates",0,"previous SHA",sha(before),"previous UTC",status.get("updatedAt"))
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
        config=self.call("sitemap settings",root+"/workers/scripts/sitemap-supplement/settings")
        ns=[b["namespace_id"] for b in config["bindings"] if b["type"]=="kv_namespace" and b["name"]=="SITEMAP_KV"]
        check(len(ns)==1 and re.fullmatch("[0-9a-f]{32}",ns[0]),"bound namespace")
        self.namespace=root+"/storage/kv/namespaces/"+ns[0]

    def put(self,data):
        check(0<len(data)<1900000,"bundle limit")
        self.call("sitemap save",self.namespace+"/values/"+quote(KEY,safe=""),data,"PUT")


def switch(cloud, state, delay=time.sleep, public=public_state):
    before,meta,receiver,xml = state
    check(xml is not None,"retire obsolete supplement via receiver upgrade before publication")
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
    if prior is not None:
        check(old["current"]["updatedAt"]==meta["updatedAt"],"timestamp drift")
    if xml==before:
        print("UNCHANGED verified KV writes 0",sha(xml))
        return
    previous={"xml":before.decode(),"sha256":sha(before),"updatedAt":meta["updatedAt"]}
    current={"xml":xml.decode(),"sha256":sha(xml),"updatedAt":datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00","Z")}
    common={"version":1,"base":sha(legacy),"baseUpdatedAt":source["updatedAt"]}
    data = as_json(dict(common,current=current,previous=previous))
    check(cloud.read(KEY,True)==prior and cloud.read("sitemap-supplement.xml")==legacy and
          json.loads(cloud.read("sitemap-supplement.meta"))==source,"concurrent edit")
    check(sha(json.loads(data)["previous"]["xml"].encode())==sha(before),"previous snapshot")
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
