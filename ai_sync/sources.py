"""Validate canonical storefront links and retrieve public bot network lists."""
import ipaddress
from html.parser import HTMLParser
import unicodedata
import json
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from verify import DOMAINS, MAP, PATHS, UCP, discover, request, sha
from discovery import check_robots
from shipping import SHIPPING_SOURCE_PATHS, shipping_conflicts, shipping_policy_gaps

NETWORKS={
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

POLICY_SOURCES={f"https://{host}/policies/{path}" for host in DOMAINS for path in ("refund-policy","legal-notice")}
# The two official appointment links are published in Shopify's bilingual
# booking FAQs. Preserve the exact locale and check each form directly.
POLICY_SOURCES |= {"https://reserve.contevanou.com/?lang=ja",
                   "https://reserve.contevanou.com/?lang=en"}
BRAND_SOURCES={"https://www.czapek.com/sxh1","https://www.czapek.com/czapek-watchmaking"}

def storefront(url):
    if url in POLICY_SOURCES:
        return True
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
    return {l.text for l in root.findall("./*/{*}loc") if l.text}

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
    if not storefront(u) and u not in BRAND_SOURCES:
        raise ValueError("unexpected reference")
    time.sleep(1.2)
    code,h,b=request(u)
    if code in (401,403,429,503):
        raise ValueError("reference checks suspended HTTP "+str(code))
    return code==200 and h.get_content_type()=="text/html" and bool(b)

def validate_links(urls):
    listed=catalog()
    required=sorted(urls-listed)
    # Shopify can omit reachable product pages from the sitemap. The paced
    # direct checks still have time to validate up to 100 URLs in the release job.
    if len(required)>100:
        print("REFS direct checks needed",len(required),"limit",100,flush=True)
        raise ValueError("missing sitemap coverage")
    missing=[u for u in required if not direct(u)]
    print("REFS",len(urls),"checked,",len(required),"direct,",len(missing),"failed")
    if missing:
        raise ValueError("broken official reference")

def origin_info():
    info={}
    for h in DOMAINS:
        code,headers,b=request("https://"+h+"/robots.txt")
        if code!=200 or headers.get_content_type()!="text/plain":
            raise ValueError("robots unavailable")
        check_robots(b.decode("utf-8"),h,(*PATHS,UCP,"/sitemap.xml","/pages/visit-reservation"))
        code,headers,b=request("https://"+h+UCP)
        if code!=200 or headers.get_content_type() not in ("application/json","application/ucp+json"):
            raise ValueError("discovery failed")
        endpoint=discover(b)
        version=json.loads(b)["ucp"]["version"]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",version):
            raise ValueError("invalid UCP version")
        info[h]=[endpoint,version]
    return info

def check_map():
    code,h,_=request(MAP)
    url=urllib.parse.urlsplit(h.get("Location",""))
    print("REFS Google Maps",code,url.hostname)
    if not (code in (301,302,303,307,308) and url.scheme=="https" and
            url.hostname in ("www.google.com","maps.google.com","www.google.co.jp","maps.google.co.jp") and
            url.path.startswith("/maps")):
        raise ValueError("map destination not verified")



# The live access pages describe nearby paid car parks and on-site bicycle
# parking separately. Confirm both and the offer of help before publishing.
# Reject a conflicting promise of private car parking, including in a FAQ.
ACCESS_PARKING = {
    "ja": (r"\A(?!.*専用(?:の)?駐車場(?:・駐輪場)?(?:をご?用意|が(?:ござい|あり)))"
           r".*店舗の近くに\s*コインパーキングが数か所ございますので、そちらをご利用ください。"
           r"\s*自転車でお越しのお客様には、\s*駐輪場をご用意しております。"
           r"\s*場所がご不明な際は、どうぞ\s*お気軽にお問い合わせください"),
    "en": (r"\A(?!.*(?:dedicated|private) (?:car and bicycle |car )?parking is available)"
           r".*you[’']ll find several paid parking lots near our boutique\."
           r"\s*Bicycle parking is available on site\."
           r"\s*If you need directions, please feel free to\s*contact us\b"),
}

# Check current first-party source text before publishing core summaries.
# These are targeted assertions, not a claim that every FAQ was fact-checked.
CORE_SOURCE_PATTERNS={
    "ja":{
        "collections/battery-replacement":(r"1,?100",r"1,?650",r"税込",r"他店",r"防水検査"),
        "pages/refund-returns":(r"到着日.{0,20}3日以内",r"初期不良",r"破損"),
        "pages/shipping":(r"日本国内は全国送料無料",r"1営業日以内",r"海外配送",
                          r"海外販売対象の腕時計",r"UPSで配送",
                          r"CITES.{0,70}海外配送の対象外",r"配送条件はDAP",
                          r"\A(?!.*(?:日本国内(?:のみ|に限|に限定)|全世界へ(?:発送|配送)))"),
        "pages/access":(r"4-28-7|4丁目28-7",r"11:00",r"19:30",r"水曜",ACCESS_PARKING["ja"]),
    },
    "en":{
        "collections/battery-replacement":(r"1,?100",r"1,?650",r"(?:include tax|tax.inclusive)",r"other retailers",r"water.resistance"),
        "pages/refund-returns":(r"three calendar days|3 calendar days",r"delivery date as day (?:one|1)",r"defective",r"damaged"),
        "pages/shipping":(r"free (?:shipping|delivery) throughout Japan", r"within (?:one|1) business day",
                          r"Domestic shipping in Japan",r"International shipping",r"We ship eligible wristwatches",
                          r"ship via UPS",r"do not ship straps.{0,80}CITES",r"Delivery is DAP",
                          r"\A(?!.*(?:Japan only|only (?:within|to addresses in) Japan|limited to Japan|"
                          r"do not ship internationally|ship worldwide))"),
        "pages/access":(r"4-28-7",r"11:00",r"7:30|19:30",r"Wednesday",ACCESS_PARKING["en"]),
        "pages/japan-tax-free-watch-jewelry-dealer":(r"November 1, 2026",r"90 days",r"customs confirmation",r"tax.inclusive",r"passport"),
    },
}

class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]
        self.hidden=0
        self.descriptions=[]

    def handle_starttag(self,tag,attrs):
        if tag in ("script","style","template"):
            self.hidden+=1
        if tag=="meta":
            values=dict(attrs)
            if values.get("name")=="description" and values.get("content"):
                self.descriptions.append(values["content"])

    def handle_endtag(self,tag):
        if tag in ("script","style","template"):
            self.hidden=max(0,self.hidden-1)

    def handle_data(self,data):
        if not self.hidden:
            self.parts.append(data)

def core_source_matches(body,patterns):
    parser=VisibleText()
    parser.feed(body.decode("utf-8"))
    content=unicodedata.normalize("NFKC"," ".join(parser.parts))
    content=re.sub(r"\s+"," ",content)
    return [pattern for pattern in patterns if not re.search(pattern,content,re.I)]

def shipping_source_gaps(body,lang):
    parser=VisibleText()
    parser.feed(body.decode("utf-8"))
    text=re.sub(r"\s+", " ", unicodedata.normalize("NFKC", " ".join(parser.parts)))
    issues=shipping_conflicts(text)+shipping_policy_gaps(text,lang)
    if any(shipping_conflicts(description) for description in parser.descriptions):
        issues.append("conflicting shipping metadata")
    if lang=="ja":
        fees=(r"10万円未満[^。]{0,25}35,000円",r"10万円以上[^。]{0,25}18,900円")
    else:
        fees=(r"35,000[^.!?;]{0,90}below[^.!?;]{0,18}100,000",r"18,900[^.!?;]{0,50}100,000[^.!?;]{0,22}or more")
    if not all(re.search(fee,text,re.I) for fee in fees):
        issues.append("UPS shipping fee tiers")
    if not re.search(r"(?<![a-z])DAP(?![a-z])",text,re.I):
        issues.append("DAP import charges")
    return issues

def validate_core_fact_sources():
    for lang,host in zip(("ja","en"),DOMAINS):
        sources={**CORE_SOURCE_PATTERNS[lang], "policies/shipping-policy": ()}
        for path,patterns in sources.items():
            url="https://"+host+"/"+path
            time.sleep(1.2)
            code,headers,body=request(url)
            if code!=200 or headers.get_content_type()!="text/html":
                raise ValueError("core fact source unavailable "+url)
            missing=core_source_matches(body,patterns)
            if "/"+path in SHIPPING_SOURCE_PATHS:
                missing.extend(shipping_source_gaps(body,lang))
            print("FACT_SOURCE",lang,path,"checks",len(patterns),"missing",len(missing),flush=True)
            if missing:
                raise ValueError("core fact source changed "+url)
