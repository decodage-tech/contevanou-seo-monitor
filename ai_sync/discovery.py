"""Public discovery links and robots checks for the two storefronts."""
import re
from urllib.parse import urlsplit

SUPPLEMENT = "https://sitemaps.contevanou.com/sitemap-supplement.xml"


class StoreRobots:
    """Merge repeated groups (Cloudflare and Shopify each emit a '*' group).

    Evaluate only the named crawlers and canonical URL paths used by this
    project. A generic Allow: / must not hide a more specific restriction.
    """
    def __init__(self, text):
        self.sitemaps = set()
        self.groups = {}
        agents = []
        in_rules = False
        for line in text.lstrip("\ufeff").splitlines():
            key, _, value = line.split("#", 1)[0].partition(":")
            key, value = key.strip().lower(), value.strip()
            if key == "sitemap":
                self.sitemaps.add(value)
            elif key == "user-agent" and value:
                if in_rules:
                    agents = []
                in_rules = False
                agents.append(value.lower())
                self.groups.setdefault(value.lower(), [])
            elif key in ("allow", "disallow"):
                in_rules = True
                if not value.startswith("/"):
                    continue
                path = value.removesuffix("$")
                pattern = ".*".join(re.escape(s) for s in path.split("*"))
                regex = re.compile(pattern + ("$" if value.endswith("$") else ""))
                for agent in agents:
                    self.groups[agent].append((len(path.replace("*", "")), key == "allow", regex))

    def can_fetch(self, agent, url):
        rules = self.groups.get(agent.lower(), self.groups.get("*", []))
        path = urlsplit(url).path or "/"
        return max(((size, allow) for size, allow, rule in rules if rule.match(path)),
                   default=(-1, True))[1]


def check_robots(text, host, paths):
    robots = StoreRobots(text)
    if "*" not in robots.groups or "https://" + host + "/sitemap.xml" not in robots.sitemaps:
        raise ValueError("missing storefront robots group or standard sitemap")
    if any("sitemap-supplement" in url and url != SUPPLEMENT for url in robots.sitemaps):
        raise ValueError("stale supplemental sitemap")
    for agent in ("Googlebot", "OAI-SearchBot", "ChatGPT-User", "bingbot", "Claude-SearchBot", "PerplexityBot"):
        denied=[path for path in paths if not robots.can_fetch(agent,path)]
        print("ROBOTS_SEARCH",host,agent,"allowed",len(paths)-len(denied),"of",len(paths),flush=True)
        if denied and agent in ("Googlebot", "OAI-SearchBot", "ChatGPT-User"):
            raise ValueError("discovery path disallowed for " + agent)
        if denied:
            print("ROBOTS_REVIEW",host,agent,denied,flush=True)
    print("ROBOTS_SUPPLEMENT",host,"declared" if SUPPLEMENT in robots.sitemaps else "not declared",flush=True)
