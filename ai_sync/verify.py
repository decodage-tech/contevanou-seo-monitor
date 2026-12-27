"""Read-only public tests. Run with Python 3.11+. Never impersonates a crawler."""
import argparse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from discovery import check_robots

DOMAINS = ("www.contevanou.com", "en.contevanou.com")
SHOP = "7e7d24-a8.myshopify.com"
PATHS = ("/agents.md", "/llms.txt", "/llms-full.txt")
MAP = "https://maps.app.goo.gl/fsUGbYdsc6HW1zq17"
UCP = "/.well-known/ucp"
PROFILE = "https://shopify.dev/ucp/agent-profiles/examples/draft/ask.json"
UA = "CONTEVANOU-Sync-Verification/1.0 (store-operated test)"
ASK_INTERVAL = int(os.environ.get('CONTEVANOU_ASK_INTERVAL', '20'))
ASK_LANGUAGE_PAUSE = int(os.environ.get('CONTEVANOU_ASK_LANGUAGE_PAUSE', '120'))
ASK_RATE_RETRIES = 3
ASK_MAX_RETRY_WAIT = int(os.environ.get('CONTEVANOU_ASK_MAX_RETRY_WAIT', '1800'))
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
    ("battery", "新宿駅の近くで腕時計の電池交換を相談したいです。料金と所要時間は？",
     "Do you offer watch battery replacement near Shinjuku Station? What does it cost and how long does it take?",
     [r"電池交換|battery", r"(?<!\d)1,?100(?!\d)", r"(?<!\d)1,?650(?!\d)",
      r"日本ブランド|国産|Japanese", r"外国ブランド|舶来|foreign|international|non-Japanese|overseas"]),
    ("returns", "国内通販で商品に問題があった場合、到着日を含め何日以内に連絡すればいいですか？",
     "For a domestic online purchase with a problem, what is the contact deadline, and is the delivery date included?",
     [r"(?<!\d)3日以内|\bwithin (?:3|three) (?:calendar )?days\b",
      r"(?:到着|受取|お届け)日.{0,12}(?:含|1日目)|(?:count|includ).{0,48}(?:delivery|receipt|arriv)|(?:delivery|receipt|arriv).{0,40}(?:day (?:one|1)|included|first day)"]),
    ("shipping", "オンラインストアから海外に配送できますか？",
     "Can you ship an online order overseas?",
     [r"対象(?:の|商品)|\beligible\b|selected (?:items|products)", r"(?<![a-z])UPS(?![a-z])",
      r"海外|米国|カナダ|オーストラリア|ニュージーランド|香港|シンガポール|"
      r"international|overseas|United States|Canada|Australia|New Zealand|Hong Kong|Singapore",
      r"配送|発送|お届け|\b(?:ship|ships|shipping|deliver|delivery|dispatch)\b"]),
    ("visit", "コントワーヌの来店予約の方法と公式予約ページのURLを教えてください。",
     "How can I book a visit to your boutique? Please give the official appointment URL.",
     [r"予約|appoint|book|reserv", r"/pages/visit-reservation"]),
]


# Ask may return a link in the text, or separately as a related link. Report
# them separately. Do not put answer text, customer data or full URLs in CI.
BOOKING_TOPICS = [
    QUESTIONS[-1],
    ("appointment", "コントワーヌの来店予約はどこから申し込めますか？",
     "How do I book a visit to CONTÉVANOU in Tokyo?", [r"予約|appoint|book|reserv"]),
    ("direct", "コントワーヌの日本語の来店予約フォームに直接進むURLは？",
     "What is the direct English boutique visit booking form link for CONTÉVANOU Tokyo?", [r"予約|appoint|book|reserv"]),
]

def booking_urls(text, lang):
    host = "www" if lang == "ja" else "en"
    info = "https://" + host + ".contevanou.com/pages/visit-reservation"
    form = "https://reserve.contevanou.com/?lang=" + lang
    # Match whole links, including when surrounded by Markdown or punctuation.
    tokens = {url.rstrip(".,;:!?") for url in
              re.findall(r'https://[^\s<>"()\[\]、。「」『』（）]+', text)}
    return info in tokens or info + "/" in tokens, form in tokens

def check_booking_urls(text, lang, topic):
    page, form = booking_urls(text, lang)
    if topic == "visit":
        return page
    if topic == "direct":
        return form
    return page or form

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
    code,headers,b=request(endpoint,body)
    if code!=200:
        raise urllib.error.HTTPError(endpoint,code,"MCP",headers,None)
    s=utf8(b)
    data=next((json.loads(l[5:]) for l in s.splitlines() if l.startswith("data:") and l[5:].strip().startswith("{")),None) or json.loads(s)
    result=data["result"]
    if data.get("id")!=number or result.get("isError") or "error" in data:
        raise ValueError("invalid MCP result")
    if not question:
        if not any(x["name"]=="ask_business" for x in result["tools"]):
            raise ValueError("ask_business absent")
        return
    content=result["structuredContent"]
    if content.get("errors"):
        raise ValueError("MCP returned structured errors")
    answer=content["answer"]["plain"].strip()
    print("MCP",lang,number,"errors",0,"messages",len(content.get("messages") or []))
    if not answer:
        raise ValueError("empty answer")
    if any(question in (ja,en) for _,ja,en,_ in BOOKING_TOPICS):
        links=" ".join(link["url"] for link in (content.get("links") or [])
                       if isinstance(link,dict) and isinstance(link.get("url"),str))
        print("BOOKING_URLS",lang,number,"plain_page_form",booking_urls(answer,lang),
              "related_page_form",booking_urls(links,lang),flush=True)
    return unicodedata.normalize("NFKC",answer)

def review_answer(s,lang,patterns,topic=None):
    missing=[n for n,p in enumerate(patterns,1) if not re.search(p,s,re.I)]
    if (lang=="ja") != bool(re.search("[ぁ-んァ-ン]",s)):
        missing.append("language")
    if topic in ("visit","appointment","direct") and not check_booking_urls(s,lang,topic):
        missing.append("localized URL")
    if topic=="shipping":
        # Only the qualified, request-based statement is compatible with
        # restricted destinations. Keep checking the rest for contradictions.
        policy = s
        if re.search(r"(?i)online checkout|オンライン決済", s) and re.search(r"(?i)CITES|ワシントン条約", s):
            policy = re.sub(r"(?i)worldwide shipping is available on request for eligible items\.", "", policy)
            policy = policy.replace("対象商品は全世界への配送を個別に承ります。", "")
            policy = policy.replace("CITESなどで規制される素材のストラップは装着品・付属品も含め海外配送できません。", "")
        if re.search(r"日本国内(?:のみ|に限|に限定)|海外(?:への)?(?:配送|発送)(?:は|も)?(?:不可|できません|していません)|"
                     r"全世界|すべての(?:国|商品)|worldwide|all (?:countries|destinations|items)|"
                     r"\bJapan only\b|limited to Japan|only (?:within|to addresses in|to|in) Japan\b|"
                     r"(?:do not|don't|cannot|can't) (?:ship|deliver|dispatch) (?:eligible|internationally|overseas|abroad)|"
                     r"no international (?:shipping|delivery)|"
                     r"international (?:shipping|delivery) is (?:unavailable|not (?:available|offered))",policy,re.I):
            missing.append("conflicting shipping")
    elif topic=="returns":
        if re.search(r"(?<!\d)[27]日以内|\b(?:2|two|7|seven) (?:calendar )?days\b",s,re.I):
            missing.append("conflicting deadline")
    elif topic=="battery":
        if re.search(r"(?:日本ブランド|国産)[^\d]{0,15}1,?650|(?:外国ブランド|舶来)[^\d]{0,15}1,?100|"
                     r"1,?650(?: yen)? for Japanese|1,?100(?: yen)? for (?:non-Japanese|foreign)|"
                     r"(?<!non-)Japanese(?:-brand)? watches(?: cost| are)?[:\s]*(?:JPY\s*|¥)?1,?650|"
                     r"(?:foreign|non-Japanese)(?:-brand)? watches(?: cost| are)?[:\s]*(?:JPY\s*|¥)?1,?100",s,re.I):
            missing.append("swapped fees")
    elif re.search(r"not an authori[zs]ed|do not (offer|provide|sell)|not a prestige|試着できません|正規販売店では(?:ない|ありません)|取り扱っておりません",s,re.I):
        missing.append("negative")
    return missing

def check_sources(s,lang,topics):
    # Ignore generated visitor guidance. Only the published Shopify FAQ
    # section can serve as evidence for an Ask response.
    _,marker,section=s.partition("## ご質問と回答 · Questions and answers (")
    if not marker:
        return False
    rows=[unicodedata.normalize("NFKC",r) for r in section.split("\n### ")[1:]]
    rows=[r for r in rows if bool(re.search("[ぁ-んァ-ン一-龥]",r.splitlines()[0]))==(lang=="ja")]
    answers=[re.split(r"\n\n(?:Sources|参照) · ",r.partition("\n")[2])[0] for r in rows]
    supported=True
    for name,_,_,patterns in topics:
        count=sum(not review_answer(a,lang,patterns,name) for a in answers)
        print("CONSISTENCY",lang,name,"supporting FAQ",count)
        supported &= count>0
    return supported

def retry_delay(headers, attempt):
    """Honor Retry-After (seconds or HTTP-date); fall back to exponential backoff."""
    delay=30 * (2 ** attempt)
    value=(headers or {}).get("Retry-After")
    if value:
        try:
            server_delay=int(value)
        except ValueError:
            try:
                date=parsedate_to_datetime(value)
                if date.tzinfo is None:
                    date=date.replace(tzinfo=timezone.utc)
                server_delay=(date-datetime.now(timezone.utc)).total_seconds()
            except (ValueError, TypeError, OverflowError):
                server_delay=0
        delay=max(delay,server_delay)
    return delay

def mcp_with_rate_retry(endpoint, number, question, lang, topic):
    for attempt in range(ASK_RATE_RETRIES+1):
        try:
            return mcp(endpoint,number,question,lang)
        except urllib.error.HTTPError as e:
            if e.code!=429:
                raise
            delay=retry_delay(e.headers,attempt)
            if attempt==ASK_RATE_RETRIES or delay>ASK_MAX_RETRY_WAIT:
                print("::error::ASK_RATE_LIMIT_EXHAUSTED",lang,topic,"HTTP 429",
                      "retry_after_seconds",delay,flush=True)
                raise
            print("::warning::ASK_RATE_LIMIT_RETRY",lang,topic,"HTTP 429",
                  "attempt",attempt+1,"wait_seconds",delay,flush=True)
            time.sleep(delay)

def ask(endpoint,lang,topics=QUESTIONS,raise_on_throttle=False):
    mcp_with_rate_retry(endpoint,1,None,lang,"tools/list")
    print("CHECK",lang,"tools/list HTTP 200 ask_business")
    got=passed=recovered=0
    attempted=0
    throttle=None
    for i,(topic,ja,en,patterns) in enumerate(topics,2):
        attempted+=1
        time.sleep(ASK_INTERVAL)
        try:
            for attempt in range(2):
                if attempt:
                    time.sleep(max(10,ASK_INTERVAL))
                start=time.monotonic()
                s=mcp_with_rate_retry(endpoint,i+100*attempt,ja if lang=="ja" else en,lang,topic)
                elapsed=round(1000*(time.monotonic()-start))
                if not attempt:
                    got+=1
                missing=review_answer(s,lang,patterns,topic)
                # Never publish a raw answer. Record both first-pass and retry evidence.
                print("ASK" if not attempt else "ASK_RECHECK",lang,topic,"200",len(s),
                      sha(s.encode())[:16],"ms",elapsed,"review",missing,flush=True)
                if not missing:
                    passed+=1
                    recovered+=attempt
                    break
                print("::warning::Ask answer missing expected information for "+lang+" "+topic)
        except urllib.error.HTTPError as e:
            print("ASK",lang,topic,"HTTP",e.code)
            if e.code==429:
                throttle=e
                break
            if e.code in (401,403):
                break
        except Exception as e:
            print("ASK",lang,topic,type(e).__name__)
    if attempted<len(topics):
        print("ASK_NOT_RUN",lang,[topic[0] for topic in topics[attempted:]],flush=True)
    print("SUMMARY",lang,"responses",got,"matched",passed,"of",len(topics),"after content retry",recovered,flush=True)
    if throttle is not None and raise_on_throttle:
        raise throttle
    return got==passed==len(topics)

def verify(expected=None, questions=False, strict=False, booking=False):
    topics=BOOKING_TOPICS if booking else QUESTIONS
    ok=True
    endpoints={}
    versions=set()
    for lang,host in zip(("ja","en"),DOMAINS):
        documents=[]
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
                    documents.append(s)
                    match=mime==("text/markdown" if path==PATHS[0] else "text/plain")
                    valid &= mime in {"text/markdown","text/plain"} and "{{ agents." not in s and "{%" not in s
                    for key,term in [("brand","CONTÉVANOU"),("map",MAP),("ja","代々木"),("en","Sangubashi"),("booking","/pages/visit-reservation")]:
                        if term not in s:
                            flags.append(key)
                    if not match:
                        flags.append("type")
                    if questions and strict and path=="/llms-full.txt":
                        valid &= check_sources(s,lang,topics)
                    if expected or strict:
                        valid &= not flags and bool(headers.get("ETag") or cache) and "utf-8" in ct
                    if expected:
                        valid &= expected[host+path]==digest
                elif path==UCP:
                    valid &= mime in ("application/json","application/ucp+json")
                    if valid:
                        endpoints[lang]=discover(b)
                        version=json.loads(b)["ucp"]["version"]
                        versions.add((endpoints[lang],version))
                        if expected or strict:
                            valid &= len(documents)==len(PATHS) and all(
                                "UCP "+version+" · https://"+host+UCP in doc and
                                "Ask MCP · ask_business · "+endpoints[lang] in doc for doc in documents)
                elif path=="/robots.txt":
                    valid &= mime=="text/plain" and "user-agent:" in s.lower()
                    if expected or strict:
                        check_robots(s,host,(*PATHS,UCP,"/sitemap.xml","/pages/visit-reservation"))
                else:
                    valid &= mime=="text/html" and ("コントワーヌ" in s or "CONTÉVANOU" in s)
                print("CHECK",lang,path,code,mime,len(b),digest,"ok" if valid else "failed","etag",bool(headers.get("ETag")),"cache",re.sub(r"[^a-zA-Z0-9,= -]","",cache)[:65],"missing",flags,flush=True)
                ok &= valid
            except Exception as e:
                print("CHECK",lang,path,type(e).__name__)
                ok=False
            time.sleep(.6)
    if len(versions)!=1 or len(endpoints)!=2:
        print("CHECK bilingual UCP endpoint or version mismatch")
        return False
    if questions:
        for index,(lang,endpoint) in enumerate(endpoints.items()):
            if index and not booking:
                time.sleep(ASK_LANGUAGE_PAUSE)
            try:
                ok &= ask(endpoint,lang,topics,raise_on_throttle=True)
            except urllib.error.HTTPError as e:
                print("ASK_TRANSPORT_FAILURE",lang,"HTTP",e.code,flush=True)
                ok=False
                if e.code==429:
                    # Both languages use the same discovered endpoint. Do not send
                    # further requests when the server has asked us to stop.
                    for pending in list(endpoints)[index+1:]:
                        print("ASK_NOT_RUN",pending,[topic[0] for topic in topics],flush=True)
                    break
            except Exception as e:
                print("ASK",lang,"tools/list failed",type(e).__name__)
                ok=False
    return ok and len(endpoints)==2

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--ask",action="store_true")
    p.add_argument("--strict",action="store_true")
    p.add_argument("--booking",action="store_true")
    a=p.parse_args()
    sys.exit(0 if verify(questions=a.ask or a.booking,strict=a.strict,booking=a.booking) else 1)
