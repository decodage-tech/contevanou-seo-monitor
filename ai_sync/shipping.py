"""Current export terms and checks shared by the public guides and Ask audit."""
import re
import unicodedata


SHIPPING_SOURCE_PATHS = ("/pages/shipping", "/policies/shipping-policy")
SHIPPING_SCOPE = {
    "ja": ("対象商品のオンライン決済は、米国・カナダ・オーストラリア・ニュージーランド・香港・シンガポール・"
           "アラブ首長国連邦の7つの国・地域に対応しています。その他の国・地域は、ご注文前に品番と配送先をお知らせください。"
           "配送可否と送料を個別に確認します。"),
    "en": ("Online checkout for eligible products is available for the United States, Canada, Australia, New Zealand, "
           "Hong Kong, Singapore and the United Arab Emirates. For other destinations, contact the boutique before ordering "
           "with the item reference and destination so we can confirm availability and shipping costs."),
}
SHIPPING_PRICE = {
    "ja": ("海外発送の商品代金は、東京店の税込価格と同額です。商品代金と送料は日本円（JPY）で決済し、"
           "日本の消費税は決済時に追加されません。"),
    "en": ("International orders use the same JPY merchandise price as the Japanese tax-inclusive price. "
           "Merchandise and shipping are charged in JPY. No Japanese consumption tax is added at checkout."),
}
SHIPPING_TRANSIT = {
    "ja": "7つの国・地域へのUPS配送は発送後通常1〜2営業日です。通関や配送地域により日数が延びる場合があります。",
    "en": ("UPS transit to the seven online destinations usually takes 1–2 business days after dispatch. "
           "Customs clearance or delivery to remote areas may take longer."),
}
SHIPPING_RESTRICTIONS = {
    "ja": "CITES（ワシントン条約）などの規制対象素材を使ったストラップは、単体・時計への装着品・付属品いずれも海外配送の対象外です。",
    "en": ("Straps made from materials subject to CITES or other trade restrictions are excluded from international shipping, "
           "including straps sold separately, fitted to a watch or included as spares."),
}
SHIPPING_FEES = {
    "ja": ("UPS送料は、割引後の商品小計（送料・別途課される税金を除く）が10万円未満で35,000円、"
           "10万円以上で18,900円です。"),
    "en": ("UPS shipping is ¥35,000 for a discounted merchandise subtotal below ¥100,000 and ¥18,900 for a subtotal of "
           "¥100,000 or more, before shipping and any separately charged taxes."),
}

SHIPPING_TERMS = {
    "ja": (SHIPPING_SCOPE["ja"] + " 対象は腕時計、NANISの一部ジュエリー、海外販売対象の時計ストラップです。 "
           + SHIPPING_RESTRICTIONS["ja"] + " " + SHIPPING_PRICE["ja"] + " " + SHIPPING_FEES["ja"] + " "
           + SHIPPING_TRANSIT["ja"] + " 配送条件はDAPです。輸入時の関税・税金等は原則として受取人のご負担です。"),
    "en": (SHIPPING_SCOPE["en"] + " Eligible items include watches, selected NANIS jewelry and watch straps. "
           + SHIPPING_RESTRICTIONS["en"] + " " + SHIPPING_PRICE["en"] + " " + SHIPPING_FEES["en"] + " "
           + SHIPPING_TRANSIT["en"] + " Under DAP, the recipient generally pays import duties and taxes."),
}

MARKETS = (
    r"米国|アメリカ|\bUnited States\b|\bU\.?S\.?A?\b", r"カナダ|\bCanada\b", r"オーストラリア|\bAustralia\b",
    r"ニュージーランド|\bNew Zealand\b", r"香港|\bHong Kong\b", r"シンガポール|\bSingapore\b",
    r"アラブ首長国連邦|\bUnited Arab Emirates\b|\bU\.?A\.?E\b",
)
CHECKOUT = (r"オンライン(?:ストア)?(?:で(?:の)?|の)?(?:決済|購入|注文)|オンラインで海外(?:配送|発送)|"
            r"\bonline (?:checkout|orders?|purchases?)\b")
QUALIFIED_WORLDWIDE = re.compile(
    r"\b(?:worldwide shipping is available|we ship worldwide) (?:on request|by arrangement|on a case-by-case basis) "
    r"for eligible (?:items|products)\b|対象商品(?:は|の)全世界への(?:配送|発送)(?:を|は)個別に(?:承り|確認し)ます", re.I)
RESTRICTED_STRAP = re.compile(
    r"(?:CITES|ワシントン条約)[^。.!?;]{0,120}?(?:ストラップ|ベルト)[^。.!?;]{0,90}?"
    r"(?:海外(?:への)?(?:配送|発送)(?:は|も)?(?:不可|できません|対象外)|海外(?:へは)?(?:送れません|発送できません))", re.I)
QUALIFIED_SCOPE = re.compile(
    r"(?:free (?:shipping|delivery)[^.!?;]{0,30}only (?:within|to|in) Japan\b|"
    r"(?:we )?(?:do not|don't|cannot|can't) (?:ship|deliver) (?:worldwide|to all (?:countries|destinations))\b|"
    r"送料無料(?:は|の対象は)?(?:日本)?国内(?:のみ|に限(?:ります|定))|"
    r"(?:全世界|すべての国)(?:へ|に)(?:の)?(?:配送|発送)(?:は|が)?(?:できません|不可(?:です)?))", re.I)
SCOPE_CONFLICT = re.compile(
    r"日本国内(?:のみ|に限|に限定)|国内(?:配送|発送)(?:のみ|に限|に限定)|"
    r"海外(?:への)?(?:配送|発送)(?:は|も)?(?:不可|できません|していません|承っておりません|対応して(?:い|おり)ません)|"
    r"全世界|すべての国|\bworldwide\b|all (?:countries|destinations)|"
    r"(?:すべての商品|全商品)[^。]{0,12}海外(?:配送|発送)(?:に対応|可能)|"
    r"\b(?:ship|deliver) all (?:items|products) (?:internationally|overseas|abroad)\b|"
    r"\bJapan only\b|limited to Japan|only (?:within|to addresses in|to|in) Japan\b|"
    r"(?:do not|don't|cannot|can't) (?:ship|deliver|dispatch) (?:eligible|internationally|overseas|abroad)|"
    r"(?:do not|don't) (?:offer|provide|support) international (?:shipping|delivery)|"
    r"no international (?:shipping|delivery)|international (?:shipping|delivery) is (?:unavailable|not (?:available|offered))", re.I)
OLD_PRICE = re.compile(
    r"日本(?:の)?消費税(?:を)?(?:含まない|除いた|抜き)[^。]{0,35}(?:価格|金額)|現地通貨(?:に換算|で決済)|"
    r"\b(?:export|international) (?:orders?|prices?)[^.!?;]{0,80}(?:excludes?|excluding) Japanese consumption tax|"
    r"(?:tax.exclusive (?:export|international) price|separate (?:JPY |export )?price excluding Japanese consumption tax)|"
    r"(?:separate|lower|different) (?:JPY )?export (?:prices?|pricing)|"
    r"(?:charged|converted|paid|priced) (?:into|in|to) (?:the |your )?local currency|the local equivalent of", re.I)
RANGE = r"1\s*[-–—~〜]\s*2|(?:1|one)\s+to\s+(?:2|two)"
UPS = r"(?<![a-z])UPS(?![a-z])"


def shipping_conflicts(answer):
    text = unicodedata.normalize("NFKC", answer)
    policy = QUALIFIED_WORLDWIDE.sub("", text)
    policy = RESTRICTED_STRAP.sub("", policy)
    policy = QUALIFIED_SCOPE.sub("", policy)
    clauses = re.split(r"[。！？!?;\n]+|\.(?=\s+[A-Z]|$)", policy)
    issues = []
    if SCOPE_CONFLICT.search(policy) or any(
        re.search(CHECKOUT + r"|UPS|ship(?:ping)?|配送|お届け", clause, re.I)
        and 5 <= sum(bool(re.search(country, clause, re.I)) for country in MARKETS) < len(MARKETS)
        for clause in clauses
    ):
        issues.append("conflicting shipping")
    if OLD_PRICE.search(text):
        issues.append("obsolete export price or currency")
    if re.search(r"UPS[^。.!?;]{0,100}(?:guaranteed|保証)[^。.!?;]{0,45}(?:business days|営業日)|"
                 r"UPS[^。.!?;]{0,100}(?:発注|注文|決済)(?:日|確認)?(?:から|後)[^。.!?;]{0,35}[12].{0,4}営業日|"
                 r"UPS[^。.!?;]{0,100}(?:within |in )?(?:3[–~-]5|1[–~-]9) (?:business )?days", text, re.I):
        issues.append("conflicting UPS transit")
    return issues


def shipping_policy_gaps(answer, lang):
    """Check the specific facts requested by the bilingual shipping probe."""
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", answer))
    if lang == "ja":
        checks = {
            "other destinations by inquiry": (r"その他の(?:国|地域|仕向地|配送先)|対象(?:国|地域)外", r"(?:お?問い合わせ|相談|お知らせ|ご連絡|確認)"),
            "same JPY merchandise price": (r"日本円|\bJPY\b", r"税込(?:み)?[^。]{0,45}(?:同額|同じ|統一)|(?:同額|同じ)[^。]{0,45}税込|"
                                           r"東京(?:店|の店頭|のブティック)[^。]{0,25}(?:同額|同じ)"),
            "no added Japanese consumption tax": (r"日本(?:の)?消費税[^。]{0,40}(?:追加[^。]{0,14}(?:ない|ません|なし)|加算[^。]{0,12}(?:ない|ません))",),
            "UPS transit estimate after dispatch": (UPS, rf"(?:発送|出荷)後[^。]{{0,35}}(?:通常|目安|おおむね)[^。]{{0,15}}(?:{RANGE})\s*営業日|"
                                                      rf"(?:通常|目安)[^。]{{0,20}}(?:{RANGE})\s*営業日[^。]{{0,25}}(?:発送|出荷)後"),
            "CITES strap restrictions": (r"CITES|ワシントン条約", r"ストラップ|ベルト", r"対象外|配送(?:不可|できません)|発送(?:不可|できません)"),
        }
    else:
        checks = {
            "other destinations by inquiry": (r"(?:other|outside|beyond|another|different) (?:these |the )?(?:countries|destinations|markets|regions|destination|country)|outside (?:the |these )?seven", r"contact|inquir|enquir|consult|ask"),
            "same JPY merchandise price": (r"\bJPY\b|Japanese yen", r"(?:same|match(?:es)?)[^.!?;]{0,90}(?:tax[- ]inclusive|including (?:Japanese )?tax)|"
                                           r"(?:tax[- ]inclusive|tax included)[^.!?;]{0,90}(?:same|match(?:es)?)|"
                                           r"(?:include Japanese consumption tax|inclusive of Japanese consumption tax)\.[^.!?;]{0,85}same (?:JPY|merchandise) price|"
                                           r"(?:same|match(?:es)?)[^.!?;]{0,70}(?:Tokyo boutique|Japanese in[- ]store price)"),
            "no added Japanese consumption tax": (r"\bno (?:additional )?Japanese consumption tax\b|Japanese consumption tax[^.!?;]{0,48}(?:not (?:added|charged)|isn[’']t (?:added|charged))",),
            "UPS transit estimate after dispatch": (UPS, rf"(?:usually|typically|normally|estimated|about)[^.!?;]{{0,45}}(?:{RANGE})\s+business days?[^.!?;]{{0,30}}(?:after|from|of) (?:dispatch|shipment|shipping)|"
                                                      rf"(?:after|from) (?:dispatch|shipment|shipping)[^.!?;]{{0,45}}(?:{RANGE})\s+business days?"),
            "CITES strap restrictions": (r"\bCITES\b", r"\bstraps?\b", r"excluded|cannot be shipped|can[’']t ship|do not ship|not eligible|not shipped|prohibited"),
        }
    issues = [name for name, patterns in checks.items() if not all(re.search(p, text, re.I) for p in patterns)]
    if not re.search(CHECKOUT, text, re.I) or not all(re.search(p, text, re.I) for p in MARKETS):
        issues.insert(0, "seven online checkout destinations")
    return issues
