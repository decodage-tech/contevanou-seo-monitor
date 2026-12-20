"""Validate canonical storefront links and retrieve public bot network lists."""
import ipaddress
import json
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from verify import DOMAINS, MAP, UCP, discover, request, sha

NETWORKS={
    "GPTBot":"https://openai.com/gptbot.json",
    "OAI-SearchBot":"https://openai.com/searchbot.json",
    "ChatGPT-User":"https://openai.com/chatgpt-user.json",
    "Googlebot":"https://developers.google.com/static/crawling/ipranges/common-crawlers.json",
    "bingbot":"https://www.bing.com/toolbox/bingbot.json",
    "PerplexityBot":"https://www.perplexity.ai/perplexitybot.json",
}

def ranges(name):
    code,_,body=request(NETWORKS[name])
    if code!=200:
        raise ValueError("IP range HTTP "+str(code))
    items=json.loads(body)["prefixes"]
    nets=sorted({str(ipaddress.ip_network(list(v.values())[0])) for v in items
                 if len(v)==1 and set(v).intersection({"ipv4Prefix","ipv6Prefix"})})
    if not nets or any(ipaddress.ip_network(v).prefixlen<8 for v in nets):
        raise ValueError("invalid network list")
    return nets

def storefront(url):
    return bool(re.fullmatch(r"https://(?:www|en)\.contevanou\.com/(?:(?:pages|products|collections)/[a-zA-Z0-9_%-][a-zA-Z0-9_.%-]*)?",url)
                and not re.search(r"%2[fe]|%5c|%25",url,re.I))

def xml(url):
    time.sleep(1.2)
    code,h,b=request(url,limit=14_000_000)
    if code!=200 or b"<!DOCTYPE" in b or b"<!ENTITY" in b:
        raise ValueError("sitemap unavailable HTTP "+str(code))
    root=ET.fromstring(b)
    if root.tag.split('}')[-1] not in ("sitemapindex","urlset"):
        raise ValueError("not a sitemap")
    locations=[l.text for l in root.findall("./*/{*}loc") if l.text]
    if len(locations)!=len(root) or len(set(locations))!=len(locations):
        raise ValueError("duplicate or incomplete XML")
    return set(locations)

def catalog():
    urls=set()
    for h in DOMAINS:
        base="https://"+h
        indexes=xml(base+"/sitemap.xml")
        children=[s for s in indexes if re.fullmatch(re.escape(base)+r"/sitemap_(products|pages|collections)_\d+\.xml(?:\?[a-zA-Z0-9=&_-]+)?",s)]
        if not 3<=len(children)<=25:
            raise ValueError("incomplete index "+h)
        for s in sorted(children):
            urls.update(u for u in xml(s) if u.startswith(base+"/"))
        print("REFS",h,"sitemaps",len(children),"urls",sum(u.startswith(base+"/") for u in urls),flush=True)
    return urls

def direct(u):
    if not storefront(u):
        raise ValueError("unexpected reference")
    time.sleep(1.2)
    code,h,b=request(u)
    if code in (401,403,429,503):
        raise ValueError("reference checks suspended HTTP "+str(code))
    return code==200 and h.get_content_type()=="text/html" and bool(b)

def validate_links(urls):
    listed=catalog()
    required=sorted(urls-listed)
    if len(required)>60:
        raise ValueError("missing sitemap coverage")
    missing=[u for u in required if not direct(u)]
    print("REFS",len(urls),"checked,",len(required),"direct,",len(missing),"failed")
    if missing:
        raise ValueError("broken official reference")

def public_index(host):
    base="https://"+host
    indexes=xml(base+"/sitemap.xml")
    refs=set()
    for kind in ("blogs","articles","products","collections","pages"):
        children=[u for u in indexes if re.fullmatch(re.escape(base+"/sitemap_"+kind)+r"_\d+\.xml(?:\?[a-zA-Z0-9=&_-]+)?",u)]
        if not 1<=len(children)<=25:
            raise ValueError("incomplete official catalog")
        entries=set()
        for child in sorted(children):
            chunk=xml(child)
            if not chunk or entries.intersection(chunk):
                raise ValueError("empty or overlapping catalog")
            entries.update(chunk)
        if not entries or len(entries)>50000:
            raise ValueError("invalid catalog size")
        for u in entries:
            if not u.startswith(base+"/"):
                raise ValueError("unexpected origin")
            if u.startswith(base+"/pages/avada-"):
                continue
            if u!=base+"/":
                refs.add(urllib.parse.quote(urllib.parse.unquote(u[len(base):],errors="strict"),safe="/~"))
    return sorted(refs)


def origin_info():
    info={}
    for h in DOMAINS:
        code,_,b=request("https://"+h+UCP)
        if code!=200:
            raise ValueError("discovery failed")
        endpoint=discover(b)
        version=json.loads(b)["ucp"]["version"]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",version):
            raise ValueError("invalid UCP version")
        info[h]=[endpoint,version,public_index(h)]
    return info

def check_map():
    code,h,_=request(MAP)
    url=urllib.parse.urlsplit(h.get("Location",""))
    print("REFS Google Maps",code,url.hostname)
    if not (code in (301,302,303,307,308) and url.scheme=="https" and
            url.hostname in ("www.google.com","maps.google.com","www.google.co.jp","maps.google.co.jp") and
            url.path.startswith("/maps")):
        raise ValueError("map destination not verified")

