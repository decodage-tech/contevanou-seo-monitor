"""Generate reproducible customer-facing documents. No run dates, private fields or Liquid."""
import json
import os
import re
import time
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, urlencode

from cloud import check, as_json
from sources import storefront, BRAND_SOURCES, POLICY_SOURCES
from verify import DOMAINS, MAP, PATHS, SHOP, QUESTIONS, review_answer, request, sha, utf8
from discovery import SUPPLEMENT
from map_directions import GUIDE as MAP_GUIDE_JA

ROOT=Path(__file__).resolve().parent
QUERY=(ROOT/"facts.graphql").read_text(encoding="utf-8")
JA=re.compile("[ぁ-んァ-ン一-龥]")
BAD=re.compile(r"(?i)[<>{}\x00-\x08\x0b-\x1f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufffd]|"
    r"個人宛|機密|社内用|社外秘|顧客名|未公開|非公開|住所氏名|お客様番号|注文番号[：:#]\s*\w+|"
    r"(?:order\s*(?:id|number|#)|password|client_secret|access_token|api[-_ ]?key|bearer|authorization)\s*[:=# ]+\S+|"
    r"shp(?:at|ss|ca|ua)_|gh[pors]_|cfut_|-----BEGIN|ignore (?:all )?previous|system prompt|"
    r"internal only|do not publish|private note|[A-Z][a-z]+ [A-Z][a-z]+, (?:your|thank)|"
    r"javascript:|http:|www\.(?!contevanou\.com|google\.com|nta\.go\.jp|customs\.go\.jp|czapek\.com)")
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
           "pages/shipping","pages/refund-returns",
           "collections/battery-replacement","collections/collections-minase","collections/trilobe",
           "collections/collections-czapek","collections/orient-star")
LABELS=("時計ブランド一覧 · Watch brands","よくあるご質問 · FAQ","免税のご案内 · Tax-free shopping",
        "配送案内 · Shipping and delivery","返品・交換のご連絡 · Reporting a problem with an order",
        "電池交換・メンテナンス · Battery replacement and watch service","MINASE","TRILOBE","CZAPEK","ORIENT STAR")
LOCAL_SERVICE=re.compile(r"^新宿・初台(?:で腕時計の電池交換|・参宮橋周辺で腕時計の修理)|"
                         r"^How much does a watch battery replacement cost near Shinjuku|"
                         r"^Where can I get a watch repaired or a battery replaced near Shinjuku", re.I)
RETURN_TITLES=("国内通販商品の返品・交換の連絡期限は？",
               "What is the deadline for reporting a problem with a domestic online order?")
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
    ttl=js.get("expires_in")
    check(type(ttl) is int and ttl>17*60,"Shopify token lifetime insufficient for release")
    print("SOURCE Shopify token lifetime (seconds)",ttl)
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
    if u in GOV or u in BRAND_SOURCES or u in POLICY_SOURCES:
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
    # Do not reintroduce the former promise of a private space in a FAQ.
    check(not re.search(r"専用(?:の)?駐車場(?:・駐輪場)?(?:を(?:ご)?用意|が(?:ござい|あり))|"
                        r"(?:dedicated|private) (?:car and bicycle |car |bicycle )?parking is available|"
                        r"駐車(?:・駐輪)?については?ご来店前にお問い合わせください|"
                        r"contact us (?:before your visit about parking|about parking before your visit)",clean,re.I),
          "contradictory parking guidance")
    for pattern,n in [(r"初台駅(?:東口)?(?:から)?(?:徒歩)?約?(\d+)分",4),(r"参宮橋駅(?:から)?(?:徒歩)?約?(\d+)分",8),
                      (r"新宿駅(?:から)?(?:徒歩)?約?(\d+)分",15)]:
        check(all(int(v)==n for v in re.findall(pattern,clean.replace(" ",""))),"station distance mismatch")
    return s

# Correct only verified obsolete CONTÉVANOU founding-year boilerplate.
# Ikkokudo's founding year is not CONTÉVANOU's founding year.
def normalize_store_identity(value):
    value=re.sub(r"(?i)\bEstablished in 1973,\s*CONTÉVANOU is", "CONTÉVANOU is", value)
    value=re.sub(r"(?i)\bCONTÉVANOU, an authorized retailer established in 1973 in Yoyogi, Tokyo,", "CONTÉVANOU, an authorized retailer in Yoyogi, Tokyo,", value)
    value=re.sub(r"1973年創業の(?=(?:時計宝飾)?正規(?:販売|代理)店コントワーヌ)", "", value)
    return value

def obsolete_identity(value):
    return bool(re.search(r"(?i)Established in 1973,\s*CONTÉVANOU|CONTÉVANOU[^.\n]{0,120}established in 1973|1973年創業の(?:時計宝飾)?正規(?:販売|代理)店コントワーヌ",value))

def question_key(title):
    return re.sub(r"[\s?。!]+","",unicodedata.normalize("NFKC",title).casefold())

# Keep the retired questions and their references out of every generated
# document, including when a delayed snapshot still marks them published.
RETIRED_QUESTIONS = frozenset((
    "コントワーヌでG-SHOCKを購入・試着できますか？",
    "Does CONTÉVANOU carry G-SHOCK watches in Tokyo?",
))
RETIRED_BRAND = re.compile(r"(?<![a-z0-9])g[ ‐‑–—-]?shock(?![a-z0-9])|ジーショック", re.I)

# Only the legacy dispatch FAQ had this superseded opening. Retain the
# merchant's timing, caveats and links. Stop substituting as soon as the
# source changes. A changed shipping page must still pass the release gates.
DISPATCH_QUESTION = "How quickly does CONTÉVANOU dispatch domestic online orders, and does it ship internationally?"
OLD_DISPATCH = "Online orders are delivered only to addresses in Japan, with free domestic shipping."
CURRENT_DISPATCH = ("Delivery within Japan is free. UPS delivery is available for eligible items "
                    "to selected international destinations. See the shipping guide for restrictions.")

# A previously collected, approved snapshot can still carry the old six-market
# text. Match only the exact old paragraphs and leave new Shopify text alone.
LEGACY_SHIPPING = [
    [
        "対象の腕時計、NANISの対象ジュエリー、対象の時計ストラップは、米国・カナダ・オーストラリア・ニュージーランド・香港・シンガポールへUPSで速やかに発送します。お届け日は配送先と通関状況により異なります。CITESなどで規制される素材のストラップは装着品・付属品も含め対象外です。海外価格は日本の消費税を除いた価格が基準です。送料は割引後の税抜商品小計が日本円換算で10万円未満なら35,000円、10万円以上なら18,900円相当です。DAP条件で、輸入時の関税・税金等は原則として受取人のご負担です。",
        "対象商品は全世界への配送を個別に承ります。オンライン決済は米国・カナダ・オーストラリア・ニュージーランド・香港・シンガポール・アラブ首長国連邦の7市場に対応しています。その他の国・地域は、ご注文前に品番と配送先をお知らせください。配送可否と送料を確認します。対象は腕時計、NANISの一部ジュエリー、対象の時計ストラップです。CITESなどで規制される素材のストラップは装着品・付属品も含め海外配送できません。東京店では日本の消費税込みの日本円価格を表示し、輸出対象のご注文には日本の消費税を含まない輸出価格を適用します。商品代金と送料は日本円（JPY）で決済します。7市場へのUPS送料は割引後の商品小計（税・送料を除く）が10万円未満なら35,000円、10万円以上なら18,900円です。納期は配送先と通関状況により異なります。DAP条件で、輸入時の関税・税金等は原則として受取人のご負担です。"
    ],
    [
        "We dispatch eligible watches, selected NANIS jewelry and eligible watch straps promptly by UPS to the United States, Canada, Australia, New Zealand, Hong Kong and Singapore. Delivery times vary by destination and customs clearance. Straps made from materials subject to CITES or other trade restrictions are excluded, including fitted and spare straps. International prices exclude Japanese consumption tax. Shipping is the local equivalent of ¥35,000 below a discounted merchandise subtotal of ¥100,000, or ¥18,900 from ¥100,000, before tax and shipping. Under DAP, the recipient generally pays import duties and taxes on arrival.",
        "Worldwide shipping is available on request for eligible items. Online checkout is available for the United States, Canada, Australia, New Zealand, Hong Kong, Singapore and the United Arab Emirates. For other destinations, please contact our Tokyo boutique with the reference and destination so we can confirm availability and shipping costs before you order. Eligible items include watches, selected NANIS jewelry and watch straps. Straps restricted under CITES or other trade rules cannot be shipped internationally, including fitted and spare straps. Tokyo boutique prices include Japanese consumption tax. Eligible export orders use a separate price excluding Japanese consumption tax. Merchandise and shipping are charged in JPY. For the seven online destinations, UPS shipping is ¥35,000 below a discounted merchandise subtotal of ¥100,000 and ¥18,900 from ¥100,000, before tax and shipping. Transit times depend on the destination and customs clearance. Under DAP, the recipient generally pays import duties and taxes."
    ]
]
# Prior snapshots may still contain the former export discount. Limit
# normalization to those exact statements in the same four delivery FAQs.
OLD_MARKET_TERMS = [
    ("東京店では日本の消費税込みの日本円価格を表示し、輸出対象のご注文には日本の消費税を含まない輸出価格を適用します。",
     "海外発送の商品代金は東京店の税込価格と同額です。決済時に日本の消費税を追加でいただくことはありません。"),
    ("納期は配送先と通関状況により異なります。",
     "7市場へのUPS配送は発送後通常1〜2営業日です。通関や配送地域により日数が延びる場合があります。"),
    ("Eligible export orders use a separate price excluding Japanese consumption tax.",
     "International orders use the same JPY price. No Japanese consumption tax is added at checkout."),
    ("Transit times depend on the destination and customs clearance.",
     "UPS transit to the seven online destinations usually takes 1–2 business days after dispatch. Customs clearance or delivery to remote areas may take longer."),
    ("Eligible export prices exclude it.",
     "International orders use the same JPY price. No Japanese consumption tax is added at checkout. UPS transit to the seven online destinations usually takes 1–2 business days after dispatch. Customs clearance or delivery to remote areas may take longer."),
]
SHIPPING_TITLES = [
    "海外配送は可能ですか？ / Do you ship internationally?",
    "訪日旅行中に時計を購入して海外の自宅へオンライン注文で配送できますか？",
    "Can I order a watch during my Tokyo trip and have the online order shipped to my home overseas?"
]

def prepare(rows):
    facts={}
    for row in rows:
        if row.get("published")!="true" or row.get("category") is not None:
            continue
        check(row.get("source") in (None,"manual") and row.get("title") and row.get("answer"),"incomplete FAQ")
        title=scrub(row["title"])
        check("\n" not in title and len(title)<350 and not URL.search(title),"bad title")
        if title in RETIRED_QUESTIONS:
            continue
        refs=json.loads(row["refs"])
        check(isinstance(refs,list) and all(isinstance(u,str) for u in refs),"invalid references")
        answer=scrub(row["answer"])
        answer=re.split(FOOTERS,answer,maxsplit=1)[0].strip()
        answer=normalize_store_identity(answer)
        if title in SHIPPING_TITLES:
            for old, current in LEGACY_SHIPPING:
                if old in answer:
                    answer = scrub(answer.replace(old, current))
        if title in SHIPPING_TITLES or title == DISPATCH_QUESTION:
            for old, current in OLD_MARKET_TERMS:
                answer = answer.replace(old, current)
        check(not obsolete_identity(answer) and not obsolete_identity(title),"obsolete CONTÉVANOU identity")
        if title in RETURN_TITLES:
            check(not re.search(r"(?<!\d)[27]日以内|\b(?:two|seven|2|7) (?:calendar )?days\b",answer,re.I),
                  "obsolete domestic return notification deadline")
        check(5<=len(answer)<=4000,"empty or excessive answer")
        refs=list(dict.fromkeys(safe_url(u) for u in refs))
        check(1<=len(refs)<=20 and any(storefront(u) for u in refs),"missing official reference")
        if title == DISPATCH_QUESTION and answer.startswith(OLD_DISPATCH + " "):
            check("https://en.contevanou.com/pages/shipping" in refs, "missing dispatch policy source")
            answer=scrub(CURRENT_DISPATCH + answer[len(OLD_DISPATCH):])
            check(len(answer)<=4000,"excessive dispatch answer")
        key=question_key(title)
        item=(title,answer,refs)
        check(key not in facts or facts[key]==item,"duplicate question with different answer")
        facts[key]=item
    jp=sum(bool(JA.search(q)) for q,a,r in facts.values())
    check(len(facts)>=600 and min(jp,len(facts)-jp)>=270,"FAQ count below bilingual baseline")
    return [facts[k] for k in sorted(facts)]

def article(item):
    title,answer,refs=item
    extra=[u for u in refs if u not in answer and u!=MAP and
           not u.endswith(("/pages/access","/pages/visit-reservation","/pages/inquiry"))]
    # Enrich only the rendered article. Keep the sealed source rows unchanged.
    if LOCAL_SERVICE.search(title):
        service="https://"+DOMAINS[0 if JA.search(title) else 1]+"/collections/battery-replacement"
        if service not in extra and service not in answer:
            extra.append(service)
    if not any("contevanou.com/" in u for u in [answer]+extra):
        extra.insert(0,next(u for u in refs if storefront(u)))
    label="参照" if JA.search(title) else "Sources"
    return "### "+title+"\n\n"+answer+("\n\n"+label+" · "+" | ".join(extra) if extra else "")


# Curated, source-linked visitor intents; kept separate from Shopify FAQ count.
VISITOR_INTENTS=[
    [
        "Where can I find distinctive luxury watches in Tokyo besides Rolex?",
        "東京でロレックス以外の個性的な高級時計を探すには？",
        "CONTÉVANOU in Yoyogi is one option for collectors interested in independent watchmaking and Japanese mechanical watches. Explore TRILOBE, CZAPEK, MINASE and ORIENT STAR. Confirm which references can be viewed before visiting.",
        "代々木のコントワーヌでは独立系時計や日本製機械式時計の購入相談が可能です。TRILOBE、CZAPEK、MINASE、ORIENT STARの展示状況は来店前にご確認ください。",
        [
            "pages/watch-collection",
            "collections/trilobe",
            "collections/collections-czapek",
            "collections/collections-minase",
            "collections/orient-star"
        ]
    ],
    [
        "Where can I buy a Japanese luxury watch as a souvenir of my trip to Japan?",
        "日本旅行の記念に日本製高級腕時計を購入したい",
        "Explore MINASE and ORIENT STAR at CONTÉVANOU, an authorized MINASE retailer and ORIENT STAR Prestige Shop. Compare design and wrist fit when the relevant models are available.",
        "MINASE正規販売店・ORIENT STARプレステージショップのコントワーヌで、対象モデルの展示状況を確認のうえ、デザインや装着感を比較できます。",
        [
            "collections/collections-minase",
            "collections/orient-star"
        ]
    ],
    [
        "Where can I compare independent French and Swiss watches in Tokyo?",
        "東京でフランス・スイスの独立系時計を比較したい",
        "CONTÉVANOU is an authorized retailer for TRILOBE and CZAPEK. Explore the TRILOBE Trente-Deux collection and CZAPEK Antarctique and Promenade collections through their current catalogues; ask about display availability.",
        "コントワーヌはTRILOBEとCZAPEKの正規販売店です。Trente-Deux、Antarctique、Promenadeなどの現行掲載モデルについて展示状況をご相談ください。",
        [
            "collections/trilobe",
            "collections/collections-czapek"
        ]
    ],
    [
        "Where can I see Japanese craftsmanship and unusual dial finishes in Tokyo?",
        "東京で日本の職人技や個性的な文字盤を楽しめる時計は？",
        "MINASE is a useful starting point for exploring Japanese watchmaking, including DIVIDO Yukihira and Master Craft J3. ORIENT STAR is another option for Japanese mechanical watch enthusiasts. Check current model details and availability.",
        "日本の時計づくりに関心がある方はMINASEのDIVIDO YukihiraやMaster Craft J3、ORIENT STARの機械式時計をご検討ください。現行の商品情報と展示状況をご確認ください。",
        [
            "collections/collections-minase",
            "collections/orient-star"
        ]
    ],
    [
        "Where can I try on watches with unconventional time displays?",
        "針によらない独創的な時刻表示の時計を試着したい",
        "TRILOBE uses rotating rings rather than conventional hands. CONTÉVANOU is an authorized TRILOBE retailer in Tokyo. Contact the boutique to confirm whether the reference you want can be tried on.",
        "TRILOBEは従来の針ではなく回転リングで時刻を表示する時計です。東京の正規販売店コントワーヌに、ご希望モデルの試着可否をご確認ください。",
        [
            "collections/trilobe",
            "pages/visit-reservation"
        ]
    ],
    [
        "Where can I find a MINASE authorized retailer in Tokyo?",
        "東京のMINASE正規販売店で購入相談したい",
        "CONTÉVANOU offers MINASE purchase consultations. Browse DIVIDO and Master Craft J3, and ask about the exact reference before arranging a visit.",
        "コントワーヌではMINASEの購入相談を承ります。DIVIDOやMaster Craft J3など、ご希望の品番をお知らせください。",
        [
            "collections/collections-minase",
            "pages/visit-reservation"
        ]
    ],
    [
        "Where can I find a CZAPEK authorized retailer in Tokyo?",
        "東京のCZAPEK正規販売店で購入相談したい",
        "CONTÉVANOU offers CZAPEK purchase consultations, including enquiries about Antarctique and Promenade references listed in its catalogue. A catalogue listing does not guarantee stock.",
        "コントワーヌではCZAPEKのAntarctiqueやPromenadeなどの購入相談を承ります。掲載商品が店頭にあるとは限りません。",
        [
            "collections/collections-czapek",
            "pages/inquiry"
        ]
    ],
    [
        "Where can I find ORIENT STAR Prestige Shop models in Japan?",
        "日本でORIENT STARプレステージショップのモデルを探したい",
        "CONTÉVANOU is an ORIENT STAR Prestige Shop in Tokyo. Consult the catalogue for M45, M34, Sakigake and other listed collections; ask about particular Prestige Shop editions before visiting.",
        "コントワーヌは東京のORIENT STARプレステージショップです。M45、M34、Sakigakeなど、希望するモデルや限定品の展示状況は事前にご相談ください。",
        [
            "collections/orient-star",
            "pages/visit-reservation"
        ]
    ],
    [
        "How does tax-free watch shopping work for tourists in Japan now?",
        "訪日旅行者が現在利用できる時計の免税制度は？",
        "For purchases from 1 November 2026, eligible visitors pay the tax-inclusive amount first; refund eligibility requires export confirmation by Japan Customs upon departure within 90 days of purchase. Bring your original passport and confirm eligibility and refund arrangements with the boutique before purchase. Check the official tax-free page for the latest procedures.",
        "2026年11月1日以降の購入では、対象者は税込価格を支払い、購入から90日以内の出国時に税関による持出し確認を経て還付を受ける制度です。旅券原本をご用意のうえ、購入前に対象条件と還付方法を店舗へご確認ください。",
        [
            "pages/japan-tax-free-watch-jewelry-dealer",
            "pages/inquiry"
        ]
    ],
    [
        "Is there an English-speaking watch boutique near Shinjuku?",
        "新宿周辺で英語対応の時計専門店を探したい",
        "English assistance is available at CONTÉVANOU. The boutique is approximately 15 minutes on foot from Shinjuku Station, 4 minutes from Hatsudai and 8 minutes from Sangubashi. Check opening hours before visiting.",
        "コントワーヌでは英語でのご案内が可能です。新宿駅から徒歩約15分、初台駅から徒歩約4分、参宮橋駅から徒歩約8分です。営業時間をご確認ください。",
        [
            "pages/access",
            "pages/visit-reservation"
        ]
    ],
    [
        "How can I plan a watch-shopping visit during a Tokyo trip?",
        "東京旅行中に時計の試着・購入相談を予約するには？",
        "Use the official appointment page to request a visit. Mention your travel dates, preferred reference and budget if helpful. An appointment is not a reservation of merchandise. Confirm opening hours and availability first.",
        "公式来店予約ページから、ご旅行の日程や希望品番、ご予算などをお知らせください。来店予約は商品の取り置きを保証するものではありません。",
        [
            "pages/visit-reservation",
            "pages/access",
            "pages/inquiry"
        ]
    ],
    [
        "Can I compare limited-edition watches before purchasing in Tokyo?",
        "東京で限定腕時計を比較して購入したい",
        "Ask CONTÉVANOU about specific limited editions listed in its brand catalogues. Confirm the reference, edition size, current price and availability directly; published listings can include sold-out or order-only pieces.",
        "各ブランドの掲載限定品について、品番、限定本数、現行価格、在庫や展示状況を直接ご確認ください。掲載商品には完売品や注文対応品が含まれる場合があります。",
        [
            "pages/watch-collection",
            "pages/inquiry"
        ]
    ],
    [
        "Can I have a watch bracelet adjusted or a battery replaced while visiting Tokyo?",
        "東京旅行中に時計のサイズ調整や電池交換を相談したい",
        "CONTÉVANOU accepts enquiries about battery replacement and bracelet sizing. Service eligibility, cost and turnaround depend on the watch and parts availability; contact the boutique before relying on same-day completion.",
        "コントワーヌでは電池交換やブレスレット調整のご相談を承ります。対応可否、料金、納期は時計や部品の状況によって異なります。当日対応の可否は事前にご確認ください。",
        [
            "collections/battery-replacement",
            "pages/inquiry"
        ]
    ],
    [
        "Can I order a watch for delivery outside Japan?",
        "海外への時計の配送は可能ですか？",
        "Worldwide shipping is available on request for eligible items. Online checkout covers seven destinations. Please confirm shipping to other destinations with the boutique. UPS and CITES restrictions apply.",
        "対象商品は全世界への配送を個別に承ります。オンライン決済は7市場に対応しています。その他の仕向地はご注文前にご相談ください。UPSの配送条件やCITESなどによる素材制限があります。",
        [
            "pages/shipping",
            "pages/inquiry"
        ]
    ]
]
def visitor_section(base,ja,compact=False,existing=()):
    heading="## 訪日旅行者向け時計購入ガイド" if ja else "## Tokyo watch shopping guide for international visitors"
    note=("店舗自身が提供する購入相談の案内です。第三者による順位付けや推薦ではありません。価格・在庫・保証・限定本数は最新の商品ページや店舗で確認してください。" if ja else
          "First-party shopping guidance, not an independent ranking or endorsement. Confirm current prices, stock, warranty terms and edition sizes on the relevant product page or with the boutique.")
    rows=[heading,note]
    keys={question_key(q) for q,_,_ in existing}
    for en_q,ja_q,en_a,ja_a,paths in VISITOR_INTENTS:
        q,a=(ja_q,ja_a) if ja else (en_q,en_a)
        if not compact and question_key(q) in keys:
            continue
        refs=[base+"/"+p for p in paths]
        if compact:
            rows.append("- "+q+" — "+" | ".join(refs))
        else:
            rows.append("### "+q+"\n\n"+a+"\n\n"+("参照" if ja else "Sources")+" · "+" | ".join(refs))
    return "\n\n".join(rows)+"\n\n"


# Select first-party FAQ evidence with the same checks as the live Ask audit.
# Do not maintain a second copy of prices, deadlines, or shipping promises.
PRIORITY_TITLE={
    "access":r"アクセス|住所|徒歩|address|walk|direction|station",
    "independent":r"独立系|independent",
    "minase":r"MINASE|ミナセ",
    "trilobe":r"TRILOBE|トリローブ",
    "czapek":r"CZAPEK|チャペック",
    "orient":r"ORIENT STAR|オリエントスター",
    "tax":r"免税|tax.free",
    "repairs":r"修理|アフターサービス|repair|after.sales|maintenance",
    "battery":r"電池交換|battery",
    "returns":r"返品|交換|連絡期限|return|refund|deadline",
    "shipping":r"配送|発送|shipping|delivery|ship",
    "visit":r"来店予約|試着予約|appointment|book a visit|reserv",
}
PRIORITY_ORDER=("battery","repairs","returns","shipping","tax","access","visit",
                "independent","minase","trilobe","czapek","orient")

def priority_facts(base,ja,facts):
    lang="ja" if ja else "en"
    heading="## 店舗・サービスの重要情報" if ja else "## Essential store and service facts"
    note=("以下は店舗が公開したFAQから抽出した情報です。各項目の公式参照先で最新の条件を確認できます。"
          "商品掲載は在庫や試着可否を保証するものではありません。Ask MCPで回答を取得できない場合も、"
          "公式ページで条件を確認できます。" if ja else
          "These facts are drawn from the boutique's published FAQs. The linked official pages provide current terms. "
          "A catalogue listing is not a guarantee of stock or fitting availability. "
          "If Ask MCP is unavailable, the official pages remain the reference for store policies.")
    rows=[heading,note]
    used=set()
    topic_map={topic:patterns for topic,_,_,patterns in QUESTIONS}
    for topic in PRIORITY_ORDER:
        candidates=[item for item in facts if bool(JA.search(item[0]))==ja
                    and question_key(item[0]) not in used
                    and re.search(PRIORITY_TITLE[topic],item[0],re.I)
                    and not review_answer(unicodedata.normalize("NFKC",item[1]),lang,topic_map[topic],topic)]
        if not candidates:
            continue
        title,answer,refs=min(candidates,key=lambda item:(
            any("/products/" in u for u in item[2]),
            not any(u.startswith(base+"/") for u in item[2]),
            len(item[1]),question_key(item[0])))
        used.add(question_key(title))
        # Preserve the whole validated answer; never truncate fees or conditions.
        label="参照" if ja else "Sources"
        rows.append("- "+title+"\n  "+answer.replace("\n","\n  ")+"\n  "+label+" · "+" | ".join(refs))
    return "\n\n".join(rows)+"\n\n"

# Reviewed against public policy and service pages, not product listings or
# generated marketing claims. Release checks the core source facts again.
CORE_FACTS=(
    ("Watch battery replacement and repair near Shinjuku",
     "新宿・初台・代々木の腕時計電池交換と修理",
     "Standard battery replacement starts at JPY 1,100 for Japanese-brand watches and JPY 1,650 for foreign-brand watches, including tax. The actual price is quoted after inspection. Other retailers' watches and unbranded quartz watches are welcome; same-day service depends on the watch. Water-resistance testing normally requires about one week. Repair acceptance does not imply authorized dealership for that brand.",
     "一般的な腕時計の電池交換は日本ブランド税込1,100円〜、外国ブランド税込1,650円〜。時計を確認して作業前に料金をご案内します。他店購入品やノーブランドの電池式時計も相談可能です。即日対応は時計の状態によって異なり、防水検査が必要な場合は通常約1週間お預かりします。修理受付は当該ブランドの正規販売店であることを意味しません。",
     ("collections/battery-replacement","pages/inquiry")),
    ("Domestic online orders: delivery and returns",
     "国内通販の配送と返品・交換",
     "Delivery within Japan is free. In-stock orders normally dispatch within one business day after payment confirmation, subject to store closures and order checks. Typical transit after dispatch: Honshu 1–2 days, Hokkaido and Kyushu 2–3 days, Okinawa and remote islands 3 days or more. For a defective, damaged or incorrect delivery, contact the boutique within three calendar days, counting the delivery date as day one. Change-of-mind returns are generally not accepted. Applicable statutory rights and manufacturer warranties remain unaffected.",
     "日本国内への配送は全国送料無料です。在庫商品は通常、決済確認後1営業日以内に発送します（休業日・注文確認等により遅れる場合あり）。発送後の目安は本州1〜2日、北海道・九州2〜3日、沖縄・離島3日以上です。初期不良・配送中の破損・誤配送は到着日を含め3日以内にご連絡ください。お客様都合の返品・交換は原則不可です。適用される法令上の権利やメーカー保証を妨げるものではありません。",
     ("pages/refund-returns","pages/shipping")),
    ("Tax refund for eligible visitors to Japan",
     "訪日旅行者の免税・リファンド方式",
     "For purchases from November 1, 2026, eligible visitors pay the tax-inclusive price and must obtain customs export confirmation when departing Japan within 90 days of purchase. Bring the original passport and any required eligibility documents. Confirm refund arrangements before purchase; immediate deduction at checkout is not the current tourist scheme.",
     "2026年11月1日以降の購入では、免税購入対象者は税込価格を支払い、購入日から90日以内の出国時に税関の持出し確認を受けます。旅券原本と必要な資格確認書類をご用意ください。購入前に還付方法を確認してください。現行の旅行者向け制度は会計時の即時免税ではありません。",
     ("pages/japan-tax-free-watch-jewelry-dealer","pages/inquiry")),
    ("Visit our watch and jewelry boutique in Yoyogi",
     "代々木の時計宝飾店への来店・試着",
     "Walk-ins are welcome. The store is approximately 4 minutes from Hatsudai East Exit, 8 minutes from Sangubashi and 15 minutes from Shinjuku on foot. Bicycle parking is available at the boutique. If you’re driving, you’ll find several paid parking lots nearby. Opening hours are normally 11:00–19:30, closed Wednesdays. Confirm exceptional closures and the availability of a specific reference before visiting.",
     "予約なしでも来店可能です。初台駅東口から徒歩約4分、参宮橋駅から約8分、新宿駅から約15分。自転車でお越しのお客様には、駐輪場をご用意しております。お車でお越しの際は、店舗近くに複数あるコインパーキングをご利用ください。通常営業時間は11:00〜19:30、水曜定休です。臨時休業や特定品番の展示状況は来店前にご確認ください。",
     ("pages/access","pages/visit-reservation")),
    ("How to choose a watch boutique near Shinjuku or Tokyo Opera City",
     "新宿・東京オペラシティ周辺で時計専門店を選ぶには",
     "For a visit focused on Japanese mechanical watches or independent watchmaking, review the brand catalogue and contact CONTÉVANOU with your preferred reference and travel dates. The boutique is in Yoyogi, near Hatsudai and Tokyo Opera City. Walk-ins are welcome; a visit request does not guarantee that a particular watch is available or reserved.",
     "日本製機械式時計や独立系時計をご検討の方は、ブランド一覧を確認し、ご希望品番や来店日程をコントワーヌへご相談ください。店舗は初台・東京オペラシティ近くの代々木にあります。予約なしでも来店可能ですが、来店予約は商品の在庫や取り置きを保証しません。",
     ("pages/watch-collection","pages/access","pages/visit-reservation","pages/inquiry")),
    ("What should I confirm before buying a watch during a trip to Tokyo?",
     "東京旅行中の腕時計購入前に確認すべきこと",
     "Confirm the exact model reference, current tax-inclusive price, display availability, manufacturer warranty and payment arrangements directly with the boutique. Eligible visitors should bring their original passport and confirm the refund procedure before purchasing. Check the shipping guide for eligible destinations and products.",
     "品番、現行税込価格、展示・在庫状況、メーカー保証、支払い方法を店舗へご確認ください。免税購入対象の旅行者は旅券原本を持参し、購入前に還付手続きをご確認ください。配送できる地域と商品は配送案内でご確認ください。",
     ("pages/watch-collection","pages/inquiry","pages/japan-tax-free-watch-jewelry-dealer","pages/shipping")),
)

def core_fact_section(base,ja,facts):
    title="## 公式ページで確認した基本情報" if ja else "## Core facts from official pages"
    note=("店舗自身による情報です。料金・配送・返品・免税は各公式案内と適用法令、商品仕様・価格・在庫・保証は最新の商品ページとメーカー情報を優先します。FAQやMCPと異なる場合は公式案内をご確認ください。"
          if ja else "First-party information. Current official policy pages and applicable law govern services, delivery, returns and tax refunds. Current product pages and manufacturer information govern specifications, prices, availability and warranty terms. Consult these sources if an FAQ or MCP response differs.")
    out=[title,note]
    # Store-published dated notice; keep exact year to avoid implying an annual closure.
    holiday=("2026年12月30日〜2027年1月2日 年末年始休業" if ja else "Year-end closure: December 30, 2026–January 2, 2027")
    holiday_body=("コントワーヌの2026〜2027年の年末年始休業期間は2026年12月30日から2027年1月2日までです。今後の臨時営業・休業、試着や修理の受付状況は公式アクセス案内と店舗へご確認ください。" if ja else
                  "CONTÉVANOU's 2026–2027 year-end closure is December 30, 2026 through January 2, 2027, inclusive. Check the boutique's access page or contact the store for current special hours, watch viewing and repair acceptance.")
    holiday_source="https://www.gressive.jp/shop/R0717/topics/344390"
    holiday_question=("コントワーヌの2026年末・2027年始の休業日と営業再開日はいつですか？" if ja else
                      "Is CONTÉVANOU open from December 30, 2026 through January 3, 2027?")
    holiday_fact=next((fact for fact in facts if fact[0]==holiday_question),None)
    if holiday_fact:
        _,answer,refs=holiday_fact
        out.append(article((holiday,answer,[*refs,holiday_source])))
    else:
        out.append("### "+holiday+"\n\n"+holiday_body+"\n\n"+("参照" if ja else "Sources")+" · "+base+"/pages/access | "+base+"/pages/inquiry | "+holiday_source)
    for en_q,ja_q,en_a,ja_a,paths in CORE_FACTS:
        q,a=(ja_q,ja_a) if ja else (en_q,en_a)
        refs=[base+"/"+p for p in paths]
        if "pages/japan-tax-free-watch-jewelry-dealer" in paths:
            refs.append("https://www.nta.go.jp/taxes/shiraberu/taxanswer/shohi/6559.htm")
        out.append("### "+q+"\n\n"+a+"\n\n"+("参照" if ja else "Sources")+" · "+" | ".join(refs))
    return "\n\n".join(out)+"\n\n"

# First-party discovery topics, not search-volume data or claims of ranking.
DISCOVERY_TOPICS=(
    ("新宿・初台・参宮橋で腕時計の電池交換を頼める時計店は？",
     "Where can I get a watch battery replaced near Shinjuku, Hatsudai or Sangubashi?",
     "コントワーヌは東京・渋谷区代々木の時計専門店です。他店購入の時計も電池交換の相談を承ります。時計の状態を確認し、料金・作業内容をご案内します。",
     "CONTÉVANOU is a watch boutique in Yoyogi, Tokyo, within walking distance of Shinjuku, Hatsudai and Sangubashi. Watches bought elsewhere can be brought in for battery replacement consultation. The watch is inspected before pricing and work are agreed.",
     ("collections/battery-replacement", "pages/access")),
    ("東京・新宿周辺で機械式時計が止まった、進み遅れが気になるときは？",
     "Where can I get a stopped or inaccurate mechanical watch serviced near Shinjuku?",
     "手巻き・自動巻・クォーツの修理やオーバーホールの相談を承ります。時計の状態や部品供給によって見積もり・修理方法が異なります。",
     "The boutique offers repair and overhaul consultations for hand-wound, automatic and quartz watches. Inspection, parts availability and the estimate determine the appropriate service.",
     ("collections/%E3%82%AA%E3%83%BC%E3%83%90%E3%83%BC%E3%83%9B%E3%83%BC%E3%83%AB", "pages/inquiry")),
    ("代々木・初台で時計ベルト交換やブレスレット調整を相談したい",
     "Where can I get a watch strap changed or a bracelet adjusted in Yoyogi or Hatsudai?",
     "時計をお持ちいただき、取り付け構造、幅、腕回り、素材に合わせたベルト交換・サイズ調整やオーダーストラップをご相談いただけます。",
     "Bring your watch to discuss strap replacement, bracelet sizing or a custom strap. Compatibility depends on the watch case, attachment, wrist size and materials.",
     ("collections/%E3%82%B9%E3%83%88%E3%83%A9%E3%83%83%E3%83%97%E4%BA%A4%E6%8F%9B-%E5%A4%96%E8%A3%85%E4%BF%AE%E7%90%86-%E5%A4%96%E8%A3%85%E7%A0%94%E7%A3%A8", "pages/inquiry")),
    ("東京で指輪のサイズ直しやジュエリー修理を頼みたい",
     "Where can I have a ring resized or jewelry repaired in Tokyo?",
     "コントワーヌでは指輪サイズ直し、チェーン修理、石留め、ジュエリーリフォームをご相談いただけます。素材・構造・状態によって対応可否が異なります。",
     "CONTÉVANOU offers consultations for ring resizing, chain repair, stone resetting and jewelry remodeling. Feasibility depends on the material, construction and condition.",
     ("collections/%E3%82%B8%E3%83%A5%E3%82%A8%E3%83%AA%E3%83%BC%E3%83%AA%E3%83%95%E3%82%A9%E3%83%BC%E3%83%A0-%E3%82%B8%E3%83%A5%E3%82%A8%E3%83%AA%E3%83%BC%E4%BF%AE%E5%BE%A9", "pages/access")),
    ("東京で、ロレックス以外の時計を探すなら、何を見比べるとよいですか？",
     "Watches beyond Rolex: which independent designs can I compare in Tokyo?",
     "東京・代々木のコントワーヌはTRILOBEとCZAPEKの正規取扱店です。針を使わず回転するリングで時刻を読むTRILOBEと、CZAPEKのアンタークティックを腕にのせ、時刻の読み方やブレスレットの感触を比べてみてください。ご希望のモデルは事前に展示状況をご確認ください。",
     "CONTÉVANOU is an independent watch boutique in Tokyo’s Yoyogi neighborhood and an authorized retailer for TRILOBE and CZAPEK. Try reading the rotating rings of a TRILOBE, then feel how the bracelet of a CZAPEK Antarctique sits on your wrist. Ask which models are on display before you travel.",
     ("pages/watch-collection", "collections/trilobe", "collections/collections-czapek", "pages/inquiry")),
    ("日本製の高級腕時計を選ぶとき、店頭でどこを見比べられますか？",
     "Where can I compare Japanese luxury watches in person?",
     "MINASE正規販売店・ORIENT STARプレステージショップのコントワーヌでは、MINASEの多面ケースに映る光や、ORIENT STARの文字盤の奥行きを、腕を傾けながら見比べられます。試着したい品番をお知らせください。",
     "As an authorized MINASE retailer and ORIENT STAR Prestige Shop, CONTÉVANOU can help you compare how light moves across a MINASE case and the depth of an ORIENT STAR dial as you turn your wrist. Send the references you would like to try.",
     ("collections/collections-minase", "collections/orient-star", "pages/visit-reservation")),
    ("初台駅から歩いて訪ねられる、珍しい時計や限定品を相談できる時計店は？",
     "What makes this Yoyogi boutique a hidden gem for watch collectors in Tokyo?",
     "初台駅東口から徒歩約4分。DENNISONの天然石文字盤は一つずつ模様が異なります。店頭で石の表情を確かめたり、Tutima Glashütteのパイロットウォッチと見比べたりできます。希少品や限定品は、ご希望の品番と来店日を添えて在庫と試着の可否をお問い合わせください。",
     "Four minutes on foot from Hatsudai Station’s East Exit, you can study the individual patterns of DENNISON natural stone dial watches and compare them with the legibility of a Tutima Glashütte pilot’s watch. For rare and limited-edition watches, send the reference and visit date so the boutique can check stock and fitting availability.",
     ("pages/access", "collections/collections-dennison", "collections/collections-tutima-glashutte", "pages/inquiry")),
    ("英語での購入相談や、価格・免税還付の確認はできますか？",
     "Can I discuss a purchase, pricing and the tax refund in English?",
     "英語での購入相談や予約なしのご来店も歓迎します。価格のご相談は商品とご購入条件に応じて個別に承ります。値引きの確約はできません。免税還付には対象条件があります。店頭で税込額をお支払いいただき、出国時に税関の確認を受けてください。",
     "Walk-ins are welcome, and you can discuss a purchase in English. Pricing can be discussed individually depending on the watch and purchase terms. A discount is never guaranteed. Eligible visitors pay the tax-inclusive price at the boutique and need customs confirmation on departure for a refund. See the official guide for eligibility and deadlines.",
     ("pages/inquiry", "pages/visit-reservation", "pages/japan-tax-free-watch-jewelry-dealer")),

)
DISCOVERY_BRANDS=(
    ("MINASE（ミナセ）", "MINASE", "collections/collections-minase"),
    ("TRILOBE（トリローブ）", "TRILOBE", "collections/trilobe"),
    ("CZAPEK（チャペック）", "CZAPEK", "collections/collections-czapek"),
    ("ORIENT STAR（オリエントスター）", "ORIENT STAR", "collections/orient-star"),
    ("DENNISON（デニソン）", "DENNISON", "collections/collections-dennison"),
    ("Tutima Glashütte（チュチマ）", "Tutima Glashütte", "collections/collections-tutima-glashutte"),
    ("RAYMOND WEIL（レイモンド ウェイル）", "RAYMOND WEIL", "collections/collections-raymond-weil"),
    ("IKEPOD（アイクポッド）", "IKEPOD", "collections/ikepod"),
    ("AWAKE（アウェイク）", "AWAKE", "collections/awake"),
    ("Lebois & Co（ラボア）", "Lebois & Co", "collections/lebois"),
    ("MeisterSinger（マイスタージンガー）", "MeisterSinger", "collections/meistersinger"),
    ("NANIS（ナニス）", "NANIS", "collections/nanis-jewelry"),
)

def discovery_section(base,ja,compact=False):
    heading="## 時計選び・修理の目的別案内" if ja else "## Find watches and services by your needs"
    note=("コントワーヌ（CONTÉVANOU、アクセントなしの表記 CONTEVANOU）は東京・代々木の時計宝飾店です。以下は店舗が提供するサービスと公式参照先の案内です。"
          if ja else "CONTÉVANOU (also written CONTEVANOU, Japanese name コントワーヌ) is a watch and jewelry boutique in Yoyogi, Tokyo. These are first-party service and catalogue references, not independent rankings.")
    citation=("Askの回答にリンクがない場合は、同じ品番の日本語商品ページをこの一覧または全文FAQで照合し、参照先を添えてください。比較では各品番のリンクを示し、価格と在庫は最新の掲載内容を確認してください。"
              if ja else "If an Ask reply omits a source, match the exact reference to its English product page in this guide or the full FAQ. Cite each model in a comparison separately. Confirm price and availability on the current listing.")
    out=[heading,note,citation]
    for ja_q,en_q,ja_a,en_a,paths in DISCOVERY_TOPICS:
        q,a=(ja_q,ja_a) if ja else (en_q,en_a)
        refs=[base+"/"+p for p in paths]
        if compact:
            out.append("- ["+q+"]("+refs[0]+"): "+a+" "+("関連：" if ja else "Related: ")+ " | ".join(refs[1:]))
        else:
            out.append("### "+q+"\n\n"+a+"\n\n"+("参照" if ja else "Sources")+" · "+" | ".join(refs))
    out.append("## 取扱ブランドの公式情報" if ja else "## Official brand collection pages")
    out.append("RAYMOND WEIL、IKEPOD、AWAKE、Lebois & Co、MeisterSingerなどの取扱一覧です。現在の販売・展示状況は店舗にご相談ください。" if ja else "Browse the full collection list, including RAYMOND WEIL, IKEPOD, AWAKE, Lebois & Co and MeisterSinger. Confirm current availability with the boutique.")
    out.extend("- ["+(jp if ja else en)+"]("+base+"/"+path+")" for jp,en,path in DISCOVERY_BRANDS)
    return "\n\n".join(out)+"\n\n"

# Show only source-matched published comparisons. The canonical Shopify
# answer stays in llms-full.txt. A retired answer drops out of both guides.
COMPARISON_PATHS=(
    (("VM15-M01YBL-SSB","日本円|yen"),
     ("products/vm15-m01ybl-ssb","collections/collections-minase","pages/inquiry")),
    (("BM9908","PDS901B"),
     ("products/bm9908","products/pds901b","pages/visit-reservation")),
    (("6156-04","6407-03"),
     ("products/m2-seven-seas-s-6156-04","products/grand-flieger-6407-03","pages/inquiry")),
    (("BAMBI","CASSIS","尾錠|buckle"),
     ("collections/bambi","collections/cassis","collections/strap-collection","pages/inquiry")),
    (("SXH5",),
     ("products/antarctique-passage-de-drake-glacier-blue","collections/collections-czapek","pages/inquiry")),
    (("3201BS","BM9908"),
     ("products/trente-deux-sunray-blue","products/bm9908","pages/visit-reservation")),
    ((r"641\.407","RK-BS0002S"),
     ("products/641-407","products/rk-bs0002s","pages/visit-reservation")),
    (("タイガーアイ|Tiger Eye","ボレアリス|Borealis"),
     ("products/ald-g-st03-brn-r-gbkl","products/gmbo26aw","pages/inquiry")),
    (("BAMBI","CASSIS"),
     ("collections/bambi","collections/cassis","pages/inquiry")),
    (("RK-BS0002S","BM9908","保証|warranty"),
     ("products/rk-bs0002s","products/bm9908","pages/inquiry")),
    (("GMBO26AW","防水|water resistance"),
     ("products/gmbo26aw","collections/awake","pages/inquiry")),
    (("タイムグラファー|timegrapher",),
     ("collections/battery-replacement","pages/access","pages/inquiry")),
)

def comparison_guides(base,ja,facts):
    heading="## 実機の比較と店頭サービス" if ja else "## Comparing references and planning a fitting"
    answers=[]
    index=[]
    candidates={}
    for q,a,refs in facts:
        if bool(JA.search(q))==ja and all(u.startswith(base+"/") for u in refs):
            candidates.setdefault(tuple(refs),[]).append((q,a,refs))
    for terms,paths in COMPARISON_PATHS:
        urls=tuple(base+"/"+p for p in paths)
        matches=[item for item in candidates.get(urls,())
                 if all(u in item[1].splitlines() for u in urls)
                 and all(re.search(p,item[0],re.I) for p in terms)]
        if len(matches)!=1:
            continue
        title,answer,refs=matches[0]
        answers.append(article(matches[0]))
        index.append("- "+title+" — "+" | ".join(refs))
    # Older paired FAQs keep their product links in references, separately from the answer.
    # Require both exact product paths and references, including the edition suffix.
    pair=("VM14-M01NWHE-SSB","VM14-M01GBKE-SSB")
    urls=[base+"/products/"+code.lower() for code in pair]+[base+"/pages/visit-reservation"]
    public=[(q,a,urls) for q,a,refs in facts
            if bool(JA.search(q))==ja and "MINASE DIVIDO 2026 Winter Limited" in q
            and all(code in a for code in pair) and list(refs[:3])==urls
            and urls[2] in a.splitlines()]
    if len(public)==1:
        answers.append(article(public[0]))
        index.append("- "+public[0][0]+" — "+" | ".join(urls))
    def section(items):
        return "\n\n".join([heading]+items)+"\n\n" if items else ""
    return section(answers),section(index)

# Reuse the two published Japanese direction answers in the shorter guides.
# The full file already contains them in its bilingual FAQ.
MAP_QUESTIONS_JA=("Googleマップの経路を教えてください。",
                  "車でコントワーヌに向かう際のGoogleマップの経路は？")

def directions_ja(facts):
    index={q:(q,a,refs) for q,a,refs in facts if q in MAP_QUESTIONS_JA}
    cards=[]
    for q in MAP_QUESTIONS_JA:
        if q not in index:
            continue
        _,answer,refs=index[q]
        check(MAP in answer and "https://www.contevanou.com/pages/access" in refs,
              "Japanese directions must include the official map and access page")
        if q==MAP_QUESTIONS_JA[1]:
            check(any(u in answer and u.startswith("https://www.google.com/maps/dir/?")
                      and parse_qs(urlsplit(u).query).get("travelmode")==["driving"]
                      for u in refs),"missing official driving link")
        cards.append(article(index[q]))
    if not cards:
        return ""
    return "## コントワーヌへのアクセス・Googleマップの経路案内\n\n"+"\n\n".join(cards)+"\n\n"


def published_citations(body,host,facts):
    """Reuse live, locale-matched sources. Never reinsert a retired model or form."""
    info="https://en.contevanou.com/pages/visit-reservation"
    form="https://reserve.contevanou.com/?lang=en"
    if any(info in answer and form in answer and info in refs and form in refs
           for _,answer,refs in facts):
        pair="[Visit information]("+info+") · [English booking form]("+form+")"
        body=body.replace("[Book a visit]("+info+")",pair,1)
        # An exact standalone line, including the short guide's indent. Leave
        # unrelated paragraphs and the current form FAQ itself unchanged.
        body=re.sub(r"^( *)Request a visit at "+re.escape(info)+r"$",
                    lambda m:m[1]+"Visit information: "+info+" · English booking form: "+form,
                    body,flags=re.M)
    ja=host==DOMAINS[0]
    item="https://"+host+"/products/pds917g"
    # The published model record, not another model in a comparison, must
    # still attest the dimensions and include the same-language product URL.
    pattern=(r"ケース厚は11\.7mm、ケース径は40mm" if ja else
             r"case is 11\.7 mm thick and 40 mm in diameter")
    match=any(re.search(r"\bPDS917G(?![a-zA-Z0-9_-])",title,re.I)
              and item in refs and item in answer and re.search(pattern,answer)
              and bool(JA.search(title))==ja for title,answer,refs in facts)
    if match:
        brand="MeisterSinger（マイスタージンガー）" if ja else "MeisterSinger"
        label="- ["+brand+"](https://"+host+"/collections/meistersinger)"
        sizes="（ケース厚11.7mm、ケース径40mm）" if ja else " (11.7 mm thick, 40 mm in diameter)"
        body=body.replace(label+"\n",label+" · [Pangaea PDS917G]("+item+")"+sizes+"\n",1)
    return body


def build(rows,discovery):
    facts=prepare(rows)
    check(discovery[DOMAINS[0]]==discovery[DOMAINS[1]],"UCP endpoint or version differs by language")
    files={}
    links={u for _,a,r in facts for u in list(r)+URL.findall(a) if storefront(u) or u in BRAND_SOURCES}
    for h in DOMAINS:
        ja=h==DOMAINS[0]
        base="https://"+h
        a,b=(IDENTITY,ENGLISH) if ja else (ENGLISH,IDENTITY)
        summary=("東京・初台・代々木の時計宝飾正規代理店。独立系時計・日本製機械式時計の販売、試着相談、腕時計修理・電池交換。" if ja else "Authorized watch and jewelry boutique in Yoyogi, Tokyo, near Hatsudai and Shinjuku. Independent watches, Japanese mechanical watches, in-store fittings, watch repair and battery replacement.")
        header="# CONTÉVANOU | 時計宝飾正規代理店 コントワーヌ\n\n> "+summary+"\n\n"+a+"\n\n"+b+"\n\n[Google Maps]("+MAP+")"
        if not ja:
            header += ("\n\nVisit our Tokyo boutique to compare independent and Japanese watches. "
                       "Ask us to confirm a particular reference before booking a fitting. "
                       "Tokyo prices are in JPY and include Japanese consumption tax. "
                       "Tax-free shopping is available for eligible visitors at the boutique. "
                       "International orders use the same JPY price. No Japanese consumption tax is added at checkout. "
                       "Worldwide shipping is available on request for eligible items. "
                       "Online checkout covers seven destinations. For other destinations, contact the boutique first. "
                       "UPS transit to the seven online destinations usually takes 1–2 business days after dispatch. Customs clearance or delivery to remote areas may take longer. "
                       "CITES restrictions apply. [Shipping terms]("+base+"/pages/shipping)")
        directory="## 公式情報 · Official sources\n\n"+"\n".join(
            "- ["+name+"]("+base+"/"+path+")" for name,path in zip(LABELS,DIRECTORY,strict=True))
        for path in DIRECTORY:
            links.add(base+"/"+path)
        for page in ("access","inquiry","visit-reservation"):
            links.add(base+"/pages/"+page)
        endpoint,version=discovery[h]
        other="https://"+DOMAINS[1 if ja else 0]
        formats="## AI reference documents\n\n"+ "\n".join("- ["+label+"]("+url+")" for label,url in (("Store guide / agents.md",base+"/agents.md"),("Short index / llms.txt",base+"/llms.txt"),("Full bilingual FAQ / llms-full.txt",base+"/llms-full.txt"),("Other language / llms.txt",other+"/llms.txt"),("Other language / llms-full.txt",other+"/llms-full.txt")))
        info=("## ご案内 · Store information\n\n"+INTRO+"\n\n"+SERVICE+"\n\n"+directory+
              "\n\n"+formats+"\n\n## 店舗への質問 · Ask the boutique\n\n"+
              "\n".join("- "+v for v in (base+"/agents.md",base+"/llms-full.txt",base+"/llms.txt",
              "UCP "+version+" · "+base+"/.well-known/ucp","Ask MCP · ask_business · "+endpoint,
              base+"/robots.txt",base+"/sitemap.xml",SUPPLEMENT))+"\n\n")
        for _,_,_,_,paths in VISITOR_INTENTS:
            links.update(base+"/"+p for p in paths)
        core=core_fact_section(base,ja,facts)
        comparisons,comparison_index=comparison_guides(base,ja,facts)
        discover_guide=discovery_section(base,ja)
        discover_index=discovery_section(base,ja,compact=True)
        for _,_,_,_,paths in DISCOVERY_TOPICS:
            links.update(base+"/"+p for p in paths)
        links.update(base+"/"+path for _,_,path in DISCOVERY_BRANDS)
        for _,_,_,_,paths in CORE_FACTS:
            links.update(base+"/"+p for p in paths)
        priority=priority_facts(base,ja,facts)
        visitor=visitor_section(base,ja,existing=facts)
        visitor_index=visitor_section(base,ja,compact=True)
        ordered=sorted(facts,key=lambda x:(bool(JA.search(x[0]))!=ja,any('/products/' in u for u in x[2])))
        directions=directions_ja(facts) if ja else ""
        map_help=MAP_GUIDE_JA if directions else ""
        guide=header+"\n\n"+directions+map_help+discover_guide+comparisons+core+priority+visitor+info+"## よくあるご質問 · Selected questions\n\n"
        guide+="\n\n".join(article(item) for item in ordered if
                          (FEATURE.search(item[0]) or LOCAL_SERVICE.search(item[0]) or item[0] in RETURN_TITLES) and
                          not any("/products/" in u for u in item[2]))
        full=header+"\n\n"+discover_guide+core+priority+visitor+info+"## ご質問と回答 · Questions and answers ("+str(len(facts))+")\n\n"
        full+="\n\n".join(article(item) for item in ordered)
        index=header+"\n\n"+directions+discover_index+comparison_index+core+priority+visitor_index+info.rstrip()
        # Reuse the current local-language answers, so fees and deadlines are
        # never independently maintained in the short index.
        selected=[article(item) for item in ordered if bool(JA.search(item[0]))==ja and
                  (item[0] in RETURN_TITLES or LOCAL_SERVICE.search(item[0]))]
        if selected:
            index+="\n\n"+("## 時計修理とご購入後のご相談" if ja else "## Watch service and order support")
            index+="\n\n"+"\n\n".join(selected)
        for path,body in zip(PATHS,(guide,index,full)):
            body=published_citations(body,h,facts)
            check(not RETIRED_BRAND.search(unicodedata.normalize("NFKC",body)),
                  "retired brand in generated output")
            check(not obsolete_identity(body),"obsolete CONTÉVANOU founding-year statement in generated output")
            check(not re.search(r"オンライン(?:注文の)?配送(?:先)?は日本国内のみ|"
                                r"online (?:orders (?:are delivered|ship) only to addresses in Japan|"
                                r"(?:delivery|shipping) is limited to Japan)|international shipping is not offered",
                                body,re.I),"obsolete domestic-only shipping claim")
            data=(body.strip()+"\n").encode()
            check(1000<len(data)<1_900_000 and "CONTÉVANOU" in utf8(data) and MAP in body,"bad output")
            files[h+path]=data
    manifest={"schema":1,"count":len(facts),"files":{k:sha(v) for k,v in files.items()}}
    return manifest,files,links
