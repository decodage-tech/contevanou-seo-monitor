"""Generate reproducible customer-facing documents. No run dates, private fields or Liquid."""
import json
import os
import re
import time
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, urlencode

from cloud import check, as_json
from sources import storefront
from verify import DOMAINS, MAP, PATHS, SHOP, request, sha, utf8

ROOT=Path(__file__).resolve().parent
QUERY=(ROOT/"facts.graphql").read_text(encoding="utf-8")
JA=re.compile("[ぁ-んァ-ン一-龥]")
BAD=re.compile(r"(?i)[<>{}\x00-\x08\x0b-\x1f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufffd]|"
    r"個人宛|機密|社内用|社外秘|顧客名|未公開|非公開|住所氏名|お客様番号|注文番号[：:#]\s*\w+|"
    r"(?:order\s*(?:id|number|#)|password|client_secret|access_token|api[-_ ]?key|bearer|authorization)\s*[:=# ]+\S+|"
    r"shp(?:at|ss|ca|ua)_|gh[pors]_|cfut_|-----BEGIN|ignore (?:all )?previous|system prompt|"
    r"internal only|do not publish|private note|[A-Z][a-z]+ [A-Z][a-z]+, (?:your|thank)|"
    r"javascript:|http:|www\.(?!contevanou\.com|google\.com|nta\.go\.jp|customs\.go\.jp)")
URL=re.compile(r"https://[a-zA-Z0-9%._~:/?&=+-]+")
RETIRED={"/pages/strap-collection":"/pages/inquiry",
         "/pages/watch-shopping-tokyo-try-on":"/pages/watch-collection"}
GOV={"https://www.nta.go.jp/taxes/shiraberu/taxanswer/shohi/6559.htm",
     "https://www.customs.go.jp/kaigairyoko/taxrefund/C-details.html"}
SPECIAL={"https://www.google.com/maps?cid=809425507175620256",MAP}
FOOTERS=(r"\n\s*(?:【店舗住所・アクセス】|Store address & access\b|"
         r"1973年創業の(?:時計宝飾)?正規販売店コントワーヌ（東京|"
         r"CONTÉVANOU, (?:established in 1973|an authorized watch and jewelry retailer in Yoyogi)|"
         r"Established in 1973, CONTÉVANOU is an authorized watch and jewelry retailer in Yoyogi)")
IDENTITY="""時計宝飾正規代理店 コントワーヌ（CONTÉVANOU）
〒151-0053 東京都渋谷区代々木4丁目28-7 西参道テラス E1
初台駅東口から徒歩約4分、参宮橋駅から徒歩約8分、新宿駅から徒歩約15分
営業時間 11:00～19:30（水曜定休）
[アクセス](https://www.contevanou.com/pages/access) · [ご来店予約](https://www.contevanou.com/pages/visit-reservation) · [お問い合わせ](https://www.contevanou.com/pages/inquiry)"""
ENGLISH="""CONTÉVANOU | Authorized watch and jewelry retailer
Nishisando Terrace E1, 4-28-7 Yoyogi, Shibuya-ku, Tokyo 151-0053, Japan
Walk about 4 minutes from Hatsudai Station East Exit, 8 minutes from Sangubashi Station or 15 minutes from Shinjuku Station.
Open 11:00–19:30 Japan time. Closed Wednesdays.
[Directions](https://en.contevanou.com/pages/access) · [Book a visit](https://en.contevanou.com/pages/visit-reservation) · [Contact us](https://en.contevanou.com/pages/inquiry)"""
INTRO="""東京・代々木の店舗では独立系時計、日本製機械式時計、ジュエリーを実際に見比べていただけます。MINASE、TRILOBE、CZAPEKの正規販売店、ORIENT STARプレステージショップです。ご試着を希望される品番は、ご来店前に展示状況をお問い合わせください。

Explore independent watchmaking, Japanese mechanical watches and fine jewelry at our boutique near Shinjuku. CONTÉVANOU is an authorized retailer for MINASE, TRILOBE and CZAPEK, and an ORIENT STAR Prestige Shop. We offer consultations in English. Please confirm display availability before visiting to try on a specific reference."""
SERVICE="""対象となる訪日のお客様には店頭で免税手続きをご案内します。電池交換、オーバーホール、ストラップ交換、ブレスレット調整の費用と納期は、時計の状態や部品の在庫により異なります。

Eligible international visitors can ask about tax-free shopping in store. We also welcome enquiries about battery replacement, overhauls, straps and bracelet sizing. Estimates and turnaround times depend on the watch, its condition and parts availability."""
DIRECTORY=("pages/watch-collection","pages/faq","pages/japan-tax-free-watch-jewelry-dealer",
           "collections/battery-replacement","collections/collections-minase","collections/trilobe",
           "collections/collections-czapek","collections/orient-star")
LABELS=("時計ブランド一覧 · Watch brands","よくあるご質問 · FAQ","免税のご案内 · Tax-free shopping",
        "電池交換・メンテナンス · Service","MINASE","TRILOBE","CZAPEK","ORIENT STAR")
FEATURE=re.compile(r"^東京で.{0,15}(?:正規販売店|腕時計を購入|プレステージ)|^Where can I (?:find an authorized|buy or try on|find an ORIENT)|"
                   r"^コントワーヌの来店予約|^How do I book a visit|^コントワーヌの営業時間|^What are the opening hours|"
                   r"^海外からの旅行者|^Can international visitors shop tax-free|^新宿駅からコントワーヌ|^How do I walk to CONT|"
                   r"^腕時計の修理|^Can I (?:bring|have).*repair|^訪日旅行中に英語|^Can I arrange a watch fitting",re.I)

def token():
    client=os.environ.get("SHOP_ID","").strip()
    secret=os.environ.get("SHOP_SECRET","").strip()
    check(client and secret,"Shopify reader credentials missing")
    body=urlencode({"grant_type":"client_credentials","client_id":client,"client_secret":secret}).encode()
    code,_,b=request("https://"+SHOP+"/admin/oauth/access_token",body,
                     {"Content-Type":"application/x-www-form-urlencoded","Accept":"application/json"})
    check(code==200,"Shopify grant HTTP "+str(code))
    js=json.loads(b)
    check(set(js["scope"].split(","))=={"read_metaobjects"},"unexpected Shopify scopes")
    return js["access_token"]

def fetch_facts(key):
    cursor=None
    result=[]
    seen=set()
    for _ in range(80):
        body=as_json({"query":QUERY,"variables":{"cursor":cursor}})
        status,_,r=request("https://"+SHOP+"/admin/api/2026-10/graphql.json",body,
                            {"Content-Type":"application/json","Accept":"application/json","X-Shopify-Access-Token":key})
        check(status==200,"Admin HTTP "+str(status))
        doc=json.loads(r)
        check(not doc.get("errors"),"Admin rejected request")
        page=doc["data"]["metaobjects"]
        result.extend({k:(v or {}).get("value") for k,v in x.items()} for x in page["nodes"])
        if not page["pageInfo"]["hasNextPage"]:
            print("SOURCE records",len(result),"published",sum(r.get("published")=="true" for r in result))
            return result
        cursor=page["pageInfo"]["endCursor"]
        check(cursor and cursor not in seen and page["nodes"],"invalid Shopify cursor")
        seen.add(cursor)
        time.sleep(.5)
    raise ValueError("pagination exceeded")

def safe_url(u):
    if u in SPECIAL:
        return MAP
    if u in GOV:
        return u
    if u.startswith("https://www.google.com/maps/dir/?"):
        q=parse_qs(urlsplit(u).query,strict_parsing=True)
        check(set(q)<= {"api","origin","destination","travelmode","destination_place_id"} and
              len(q.get("destination",[]))==1 and "代々木" in q["destination"][0] and
              all(v in ("初台駅 東口 東京都","参宮橋駅 東京都","新宿駅 南口 東京都") for v in q.get("origin",[])) and
              q.get("api")==["1"] and q.get("travelmode") in (["walking"],["driving"],["transit"]),
              "unexpected map route")
        return u
    check(storefront(u),"unapproved link")
    p=urlsplit(u)
    return "https://"+p.netloc+RETIRED.get(p.path,p.path)

def scrub(s):
    s=unicodedata.normalize("NFC",s.replace("\r\n","\n")).strip()
    check(s and not BAD.search(s),"unsafe field")
    check(s.count("https:")==len(URL.findall(s)),"invalid links")
    def link(m):
        raw=m[0].rstrip(".")
        return safe_url(raw)+m[0][len(raw):]
    s=URL.sub(link,s)
    clean=unicodedata.normalize("NFKC",URL.sub("",s))
    clean=re.sub(r"(?i)(?<![a-zA-Z0-9_.+\-])info@contevanou\.com(?![a-zA-Z0-9_.\-])|(?:\+81[ -]?3|03)[ -]?3299[ -]?8008","",clean)
    check(not re.search(r"@|(?<!\d)(?:\d[ ()-]?){10,}|(?:\d{3}-\d{4})(?!\d)(?<!151-0053)|"
                        r"(?i:customer name|passport (?:number|no\.)[: ]+[A-Z0-9]+|contact me at|private email)|"
                        r"個人名|お客様氏名|(?:氏名|自宅|携帯番号|お届け先|担当者)[:：]|[\u4e00-\u9fff]{2,6}(?<!模)様[、へ宛]",clean),
          "possible personal information")
    check(not re.search(r"(?i)コントヴァヌ|RK-AV0128L|(?<!\d)(?:10:00|18:00|19:00)(?!\d)|"
                        r"7 days (?:of|after) delivery|到着日を含め[27]日|we ship (?:worldwide|internationally)|"
                        r"在庫確約|必ず試着|guaranteed in stock|not an authorized retailer|定休日[: ]*(?!水)[月火木金土日]曜",clean),
          "contradictory store information")
    for pattern,n in [(r"初台駅(?:東口)?(?:から)?(?:徒歩)?約?(\d+)分",4),(r"参宮橋駅(?:から)?(?:徒歩)?約?(\d+)分",8),
                      (r"新宿駅(?:から)?(?:徒歩)?約?(\d+)分",15)]:
        check(all(int(v)==n for v in re.findall(pattern,clean.replace(" ",""))),"station distance mismatch")
    return s

def prepare(rows):
    facts={}
    for row in rows:
        if row.get("published")!="true" or row.get("category") is not None:
            continue
        check(row.get("source") in (None,"manual") and row.get("title") and row.get("answer"),"incomplete FAQ")
        title=scrub(row["title"])
        check("\n" not in title and len(title)<350 and not URL.search(title),"bad title")
        answer=scrub(row["answer"])
        answer=re.split(FOOTERS,answer,maxsplit=1)[0].strip()
        check(5<=len(answer)<=4000,"empty or excessive answer")
        refs=list(dict.fromkeys(safe_url(u) for u in json.loads(row["refs"])))
        check(1<=len(refs)<=20 and any(storefront(u) for u in refs),"missing official reference")
        key=re.sub(r"[\s?。!]+","",unicodedata.normalize("NFKC",title).casefold())
        item=(title,answer,refs)
        check(key not in facts or facts[key]==item,"duplicate question with different answer")
        facts[key]=item
    jp=sum(bool(JA.search(q)) for q,a,r in facts.values())
    check(len(facts)>=600 and min(jp,len(facts)-jp)>=270,"FAQ count below bilingual baseline")
    print("FAQ normalized",len(facts),"ja",jp,"en",len(facts)-jp,
          "booking refs",sum("/pages/visit-reservation" in a+str(r) for q,a,r in facts.values()))
    return [facts[k] for k in sorted(facts)]

def article(item):
    title,answer,refs=item
    extra=[u for u in refs if u not in answer and u!=MAP and
           not u.endswith(("/pages/access","/pages/visit-reservation","/pages/inquiry"))]
    if not any("contevanou.com/" in u for u in [answer]+extra):
        extra.insert(0,next(u for u in refs if storefront(u)))
    label="参照" if JA.search(title) else "Sources"
    return "### "+title+"\n\n"+answer+("\n\n"+label+" · "+" | ".join(extra) if extra else "")

def directory_index(host, paths):
    from urllib.parse import quote, unquote
    check(host in DOMAINS and isinstance(paths,list) and 500<=len(paths)<=10000
          and sorted(set(paths))==paths,"invalid index")
    for path in paths:
        raw=unquote(path,errors="strict")
        check(re.fullmatch(r"/(?:(?:products|collections|pages)/[^/]+|blogs/[^/]+(?:/[^/]+)?)",path)
              and quote(raw,safe="/~")==path and raw.count("/")==path.count("/")
              and not any(x in (".","..") for x in raw.split("/"))
              and not re.search(r"[?#%\\@<>\x00-\x1f]|(?:shpat_|cfut_|github_pat_|example-t-shirt)",raw,re.I),
              "unsafe public index link")
    print("CATALOG",host,len(paths))
    return "\n".join("- https://"+host+path for path in paths)


def build(rows,discovery):
    facts=prepare(rows)
    files={}
    links={u for _,a,r in facts for u in list(r)+URL.findall(a) if storefront(u)}
    for h in DOMAINS:
        ja=h==DOMAINS[0]
        base="https://"+h
        a,b=(IDENTITY,ENGLISH) if ja else (ENGLISH,IDENTITY)
        header="# CONTÉVANOU | 時計宝飾正規代理店 コントワーヌ\n\n"+a+"\n\n"+b+"\n\n[Google Maps]("+MAP+")"
        directory="## 公式情報 · Official sources\n\n"+"\n".join(
            "- ["+name+"]("+base+"/"+path+")" for name,path in zip(LABELS,DIRECTORY))
        for path in DIRECTORY:
            links.add(base+"/"+path)
        for page in ("access","inquiry","visit-reservation"):
            links.add(base+"/pages/"+page)
        endpoint,version,*indexes=discovery[h]
        check(len(indexes)<=1,"invalid directory")
        if indexes:
            check({"/blogs/c-museum","/blogs/%E3%83%8B%E3%83%A5%E3%83%BC%E3%82%B9"}<=set(indexes[0]),"missing official blogs")
            directory+="\n- [C.Museum]("+base+"/blogs/c-museum)\n- [ニュース · News]("+base+"/blogs/%E3%83%8B%E3%83%A5%E3%83%BC%E3%82%B9)"
            directory+="\n\n公式ページで最新の価格・在庫・購入条件をご確認ください。\nCheck each official page for current pricing, availability and terms."
        info=("## ご案内 · Store information\n\n"+INTRO+"\n\n"+SERVICE+"\n\n"+directory+
              "\n\n## 店舗への質問 · Ask the boutique\n\n"+
              "\n".join("- "+v for v in (base+"/agents.md",base+"/llms-full.txt",base+"/llms.txt",
              "UCP "+version+" · "+base+"/.well-known/ucp","Ask MCP · ask_business · "+endpoint,
              base+"/sitemap.xml"))+"\n\n")
        ordered=sorted(facts,key=lambda x:(bool(JA.search(x[0]))!=ja,any('/products/' in u for u in x[2])))
        guide=header+"\n\n"+info+"## よくあるご質問 · Selected questions\n\n"
        guide+="\n\n".join(article(item) for item in ordered if FEATURE.search(item[0]) and
                          not any("/products/" in u for u in item[2]))
        full=header+"\n\n"+info+"## ご質問と回答 · Questions and answers ("+str(len(facts))+")\n\n"
        full+="\n\n".join(article(item) for item in ordered)
        index=header+"\n\n"+info.rstrip()
        if indexes:
            full+="\n\n## 公開商品・ブランド・記事・店舗情報 · Products, collections, articles and pages\n\n"+directory_index(h,indexes[0])
        for path,body in zip(PATHS,(guide,index,full)):
            data=(body.strip()+"\n").encode()
            check(1000<len(data)<1_900_000 and "CONTÉVANOU" in utf8(data) and MAP in body,"bad output")
            files[h+path]=data
    manifest={"schema":1,"count":len(facts),"files":{k:sha(v) for k,v in files.items()}}
    return manifest,files,links
