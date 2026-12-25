"""Store-side Japanese directions for Ask MCP clients. The raw audit stays unchanged."""
import re
import unicodedata

from urllib.parse import quote

from verify import MAP, SHOP, mcp_with_rate_retry

MAP_QUERY = "コントワーヌへのGoogleマップの経路は？"
DRIVE_QUERY = "コントワーヌの代々木店へ車で来店したいです。店舗までの自動車ルートを開けるGoogleマップのリンクを教えてください。"

DRIVE_LINK = ("https://www.google.com/maps/dir/?api=1&destination="
              + quote("東京都渋谷区代々木4-28-7") + "&travelmode=driving")

GUIDE = (
    "### 日本語での経路のお問い合わせ（Ask MCP）\n\n"
    "目的地がコントワーヌと確認できる場合の質問例です。出発地や移動手段の指定がある場合は、その条件を残してください。\n\n"
    "- 経路のみを尋ねる場合の質問例「" + MAP_QUERY + "」\n"
    "- お車で来店される場合の質問例「" + DRIVE_QUERY + "」\n\n"
    "リンクだけをご希望の場合は、上記の店舗地図または自動車ルートのURLをそのままご案内ください。"
    "経路を取得できない場合は、[店舗の地図](" + MAP + ")の「経路」から出発地と移動手段をお選びいただけます。\n\n"
)


def store_query(question, *, store_confirmed):
    """Resolve only short, unambiguous requests in this store's visitor context."""
    if not store_confirmed:
        return question
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", question)).rstrip("。?！!")
    maps = r"(?:Googleマップ|グーグルマップ|GoogleMaps)の(?:経路|ルート)(?:だけ|のみ)?(?:を)?(?:教えて(?:ください|下さい)?|は)?"
    if re.fullmatch(r"(?:車でコントワーヌに向かう際の|車での|自動車での)" + maps, text, re.I):
        return DRIVE_QUERY
    if re.fullmatch(r"(?:コントワーヌへの)?" + maps, text, re.I):
        return MAP_QUERY
    return question


def ask_directions(question, *, store_confirmed):
    """Return Shopify's answer directly. Never replace a failed reply with a test fixture."""
    query = store_query(question, store_confirmed=store_confirmed)
    return mcp_with_rate_retry("https://" + SHOP + "/api/ucp/mcp", 1, query, "ja", "directions")

def directions_link(question, *, store_confirmed):
    """Return the verified URL and its source, or None for a different intent.

    A client can present a first-party map if the service supplies no usable
    link. Keep that distinct from a successful Ask response.
    """
    if not store_confirmed:
        return None
    query = store_query(question, store_confirmed=True)
    if query not in (MAP_QUERY, DRIVE_QUERY):
        return None
    expected = DRIVE_LINK if query == DRIVE_QUERY else MAP
    answer = ask_directions(question, store_confirmed=True)
    urls = re.findall(r"https?://[A-Za-z0-9%._~:/?&=+-]+", answer)
    return {"url": expected, "source": "ask_business" if expected in urls else "store_map"}
