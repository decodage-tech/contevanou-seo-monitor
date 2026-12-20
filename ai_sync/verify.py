"""Read-only public tests. Run with Python 3.11+. Never impersonates a crawler."""
import argparse
import hashlib
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

DOMAINS = ("www.contevanou.com", "en.contevanou.com")
SHOP = "7e7d24-a8.myshopify.com"
PATHS = ("/agents.md", "/llms.txt", "/llms-full.txt")
MAP = "https://maps.app.goo.gl/fsUGbYdsc6HW1zq17"
UCP = "/.well-known/ucp"
PROFILE = "https://shopify.dev/ucp/agent-profiles/examples/draft/ask.json"
UA = "CONTEVANOU-Sync-Verification/1.0 (store-operated test)"
QUESTIONS = [
    ("access", "コントワーヌの店舗住所と初台駅東口、参宮橋駅、新宿駅からの徒歩時間は？",
     "What is your boutique address and walking time from Hatsudai East Exit, Sangubashi and Shinjuku?",
     [r"代々木|yoyogi",r"4\D{1,4}28\D{1,3}7",r"E\s*1",r"初台|Hatsudai",r"(?:4|four)[ -]*(?:分|min)",r"参宮橋|Sangubashi",r"(?:8|eight)[ -]*(?:分|min)",r"新宿|Shinjuku",r"(?:15|fifteen)[ -]*(?:分|min)"]),
    ("independent", "東京で独立系高級時計を比較・試着できる専門店ですか？取り扱いブランドは？",
     "Is your Tokyo boutique a specialist in independent luxury watches? Which brands can I compare in person?",
     [r"独立系|independent",r"TRILOBE|CZAPEK|トリローブ|チャペック",r"東京|Tokyo|代々木|Yoyogi"]),
    ("minase", "東京でMINASEの正規販売と店頭試着をしていますか？",
     "Are you an authorized MINASE retailer in Tokyo and can I try on MINASE watches in store?",
     [r"MINASE|ミナセ",r"正規|authori[sz]ed",r"試着|try|fitting"]),
    ("trilobe", "東京でTRILOBEの正規販売と店頭試着をしていますか？",
     "Are you an authorized TRILOBE retailer in Tokyo and can I try on TRILOBE watches in store?",
     [r"TRILOBE|トリローブ",r"正規|authori[sz]ed",r"試着|try|fitting"]),
    ("czapek", "東京でCZAPEKの購入相談はできますか？来店前の連絡方法は？",
     "Can I discuss buying a CZAPEK watch in Tokyo? How should I contact you before a visit?",
     [r"CZAPEK|チャペック",r"相談|連絡|予約|consult|discuss|appointment|contact|book|inquir"]),
    ("orient", "東京でオリエントスターのプレステージショップはどこですか？",
     "Where can I find an ORIENT STAR Prestige Shop in Tokyo?",
     [r"ORIENT STAR|オリエントスター",r"プレステージ|prestige",r"代々木|Yoyogi|コントワーヌ|CONT.VANOU"]),
    ("tax", "訪日旅行者が時計を店頭で免税購入する条件と手続きは？",
     "Do you offer tax-free watch shopping to eligible visitors to Japan and what documents do I need?",
     [r"免税|tax.free|refund",r"旅券|パスポート|passport"]),
    ("repairs", "腕時計の修理・アフターサービスは受けられますか？対応内容は？",
     "What watch repairs and after-sales services do you offer?",
     [r"修理|repair|after.sales|maintenance",r"電池|オーバーホール|ベルト|battery|overhaul|strap|bracelet"]),
    ("battery","時計の電池交換はできますか？公式の案内ページも教えてください。",
     "Do you offer watch battery replacement? Please include the official service page.",
     [r"電池|battery",r"交換|replac|chang"]),
    ("visit", "コントワーヌの来店予約の方法と公式予約ページのURLを教えてください。",
     "How can I book a visit to your boutique? Please give the official appointment URL.",
     [r"予約|appoint|book|reserv", r"/pages/visit-reservation"]),
]

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

def request(url, payload=None, extra=None, limit=3_000_000, method=None, timeout=35):
    headers = {"User-Agent": UA, "Accept": "*/*", "Accept-Encoding": "identity"}
    if payload is not None:
        headers.update({"Content-Type":"application/json", "Accept":"application/json, text/event-stream"})
    headers.update(extra or {})
    req = urllib.request.Request(url, data=payload, headers=headers, method=method)
    try:
        resp = urllib.request.build_opener(NoRedirect).open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        resp = e
    with resp:
        body = resp.read(limit+1)
        if len(body)>limit:
            raise ValueError("body too large")
        return resp.status, resp.headers, body

def sha(b):
    return hashlib.sha256(b).hexdigest()

def utf8(b):
    s=b.decode("utf-8")
    if "\ufffd" in s or "\x00" in s or "Ã‰" in s or "ã‚" in s or "ãƒ" in s:
        raise ValueError("damaged text")
    return s

def discover(body):
    u=json.loads(utf8(body))["ucp"]
    if "dev.ucp.common.ask" not in u["capabilities"]:
        raise ValueError("missing Ask")
    return next(i["endpoint"] for i in u["services"]["dev.ucp.common"]
                if i.get("transport")=="mcp" and i.get("endpoint") in
                {"https://"+h+"/api/ucp/mcp" for h in (*DOMAINS,SHOP)})

def mcp(endpoint, number, question, lang):
    meta={"ucp-agent":{"profile":PROFILE}}
    params={"arguments":{"meta":meta}}
    if question:
        params["name"]="ask_business"
        params["arguments"]["ask"]={"query":question,"context":{"language":lang}}
    body=json.dumps({"jsonrpc":"2.0","id":number,"method":"tools/call" if question else "tools/list","params":params}).encode()
    code,_,b=request(endpoint,body)
    if code!=200:
        raise urllib.error.HTTPError(endpoint,code,"MCP",{},None)
    s=utf8(b)
    data=next((json.loads(l[5:]) for l in s.splitlines() if l.startswith("data:") and l[5:].strip().startswith("{")),None) or json.loads(s)
    result=data["result"]
    if data.get("id")!=number or result.get("isError") or "error" in data:
        raise ValueError("invalid MCP result")
    if not question:
        if not any(x["name"]=="ask_business" for x in result["tools"]):
            raise ValueError("ask_business absent")
        return
    answer=result["structuredContent"]["answer"]["plain"].strip()
    if not answer:
        raise ValueError("empty answer")
    return unicodedata.normalize("NFKC",answer)

def review_answer(s,lang,patterns):
    missing=[n for n,p in enumerate(patterns,1) if not re.search(p,s,re.I)]
    if (lang=="ja") != bool(re.search("[ぁ-んァ-ン]",s)):
        missing.append("language")
    if re.search(r"not an authori[zs]ed|do not (offer|provide|sell)|not a prestige|試着できません|正規販売店では|取り扱っておりません",s,re.I):
        missing.append("negative")
    return missing

def check_sources(s,lang,topics):
    rows=[unicodedata.normalize("NFKC",r) for r in s.split("\n### ")[1:]]
    rows=[r for r in rows if bool(re.search("[ぁ-んァ-ン一-龥]",r.splitlines()[0]))==(lang=="ja")]
    supported=True
    for name,_,_,patterns in topics:
        count=sum(all(re.search(p,r,re.I) for p in patterns) for r in rows)
        print("CONSISTENCY",lang,name,"supporting FAQ",count)
        supported &= count>0
    return supported

def ask(endpoint,lang,topics=QUESTIONS):
    mcp(endpoint,1,None,lang)
    print("CHECK",lang,"tools/list HTTP 200 ask_business")
    got=passed=recovered=0
    for i,(topic,ja,en,patterns) in enumerate(topics,2):
        time.sleep(6)
        try:
            for attempt in range(2):
                if attempt:
                    time.sleep(10)
                s=mcp(endpoint,i+100*attempt,ja if lang=="ja" else en,lang)
                if not attempt:
                    got+=1
                missing=review_answer(s,lang,patterns)
                if topic=="battery" and not re.search(r"https://(?:www|en)\.contevanou\.com/collections/battery-replacement",s):
                    missing.append("service URL")
                # Never publish a raw answer. Record both first-pass and retry evidence.
                print("ASK" if not attempt else "ASK_RECHECK",lang,topic,"200",len(s),
                      sha(s.encode())[:16],"review",missing,flush=True)
                if not missing:
                    passed+=1
                    recovered+=attempt
                    break
                print("::warning::Ask answer missing expected information for "+lang+" "+topic)
        except urllib.error.HTTPError as e:
            print("ASK",lang,topic,"HTTP",e.code)
            if e.code in (401,403,429):
                raise
        except Exception as e:
            print("ASK",lang,topic,type(e).__name__)
    print("SUMMARY",lang,"responses",got,"matched",passed,"of",len(topics),"after retry",recovered)
    return got==passed==len(topics)

def verify(expected=None, questions=False, strict=False, booking=False, coverage=False):
    topics=QUESTIONS[-1:] if booking else QUESTIONS
    ok=True
    endpoints={}
    for lang,host in zip(("ja","en"),DOMAINS):
        for path in (*PATHS,UCP,"/robots.txt","/","/pages/access","/pages/visit-reservation"):
            try:
                code,headers,b=request("https://"+host+path)
                ct=headers.get("Content-Type","").lower()
                mime=ct.split(";")[0].strip()
                s=utf8(b)
                valid=code==200 and bool(s.strip())
                digest=sha(b)
                cache=headers.get("Cache-Control","")
                flags=[]
                if path in PATHS:
                    match=mime==("text/markdown" if path==PATHS[0] else "text/plain")
                    valid &= mime in {"text/markdown","text/plain"} and "{{ agents." not in s and "{%" not in s
                    for key,term in [("brand","CONTÉVANOU"),("map",MAP),("ja","代々木"),("en","Sangubashi"),("booking","/pages/visit-reservation")]:
                        if term not in s:
                            flags.append(key)
                    if not match:
                        flags.append("type")
                    if (questions or coverage) and strict and path=="/llms-full.txt":
                        valid &= check_sources(s,lang,topics)
                    if expected or strict:
                        valid &= not flags and bool(headers.get("ETag") or cache) and "utf-8" in ct
                    if expected:
                        valid &= expected[host+path]==digest
                elif path==UCP:
                    valid &= mime in ("application/json","application/ucp+json")
                    if valid:
                        endpoints[lang]=discover(b)
                elif path=="/robots.txt":
                    valid &= mime=="text/plain" and "user-agent:" in s.lower()
                else:
                    valid &= mime=="text/html" and ("コントワーヌ" in s or "CONTÉVANOU" in s)
                print("CHECK",lang,path,code,mime,len(b),digest,"ok" if valid else "failed","etag",bool(headers.get("ETag")),"cache",re.sub(r"[^a-zA-Z0-9,= -]","",cache)[:65],"missing",flags,flush=True)
                ok &= valid
            except Exception as e:
                print("CHECK",lang,path,type(e).__name__)
                ok=False
            time.sleep(.6)
    if questions:
        for lang,endpoint in endpoints.items():
            try:
                ok &= ask(endpoint,lang,topics)
            except urllib.error.HTTPError as e:
                print("ASK",lang,"HTTP",e.code,"stopping requests")
                return False
            except Exception as e:
                print("ASK",lang,"tools/list failed",type(e).__name__)
                ok=False
    return ok and len(endpoints)==2

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--ask",action="store_true")
    p.add_argument("--coverage",action="store_true",help="Check published evidence without calling Ask")
    p.add_argument("--strict",action="store_true")
    p.add_argument("--booking",action="store_true")
    a=p.parse_args()
    sys.exit(0 if verify(questions=a.ask or a.booking,strict=a.strict,booking=a.booking,coverage=a.coverage) else 1)
