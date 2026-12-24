import argparse
import asyncio
import json
from urllib.parse import urlsplit

from .crawl import Crawler, OWN_HOSTS, Page, inspect_page
from .storage import Store


async def markdown(html, url):
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig

    async with AsyncWebCrawler(config=BrowserConfig(headless=True, text_mode=True)) as browser:
        result = await browser.arun(url="raw:" + html, config=CrawlerRunConfig(
            base_url=url, exclude_external_links=True, exclude_external_images=True,
            page_timeout=15000, process_iframes=False, remove_overlay_elements=False))
        if not result.success or not result.markdown:
            raise RuntimeError("Markdown conversion failed")
        return result.markdown.raw_markdown


def main():
    parser = argparse.ArgumentParser(description="Extract a permitted public page with robots and host checks")
    parser.add_argument("url")
    parser.add_argument("--allowed-host", action="append", default=[])
    parser.add_argument("--format", choices=["json", "html", "markdown"], default="json")
    parser.add_argument("--cache", default=":memory:")
    args = parser.parse_args()
    hosts = OWN_HOSTS | frozenset(args.allowed_host)
    if urlsplit(args.url).hostname not in hosts:
        parser.error("Set --allowed-host only for a site where automated access is permitted")
    with Store(args.cache) as store:
        reply = Crawler(store, hosts).get(args.url, cache_age=600)
    if reply.status != 200 or reply.reason:
        raise SystemExit(f"HTTP {reply.status} {reply.reason}".strip())
    body = reply.body.decode("utf-8-sig", errors="replace")
    if args.format == "html":
        print(body)
    elif args.format == "markdown":
        # Remove script, frame and other active elements before giving cached HTML to Chromium.
        from lxml import html

        tree = html.fromstring(body)
        for element in tree.xpath("//script|//iframe|//object|//embed|//img|//source|//video|//audio|//link|//style|//meta|//base|//svg|//form"):
            element.drop_tree()
        for element in tree.iter():
            for key in list(element.attrib):
                if key not in {"alt", "title", "id", "class", "lang"} and not (key == "href" and element.tag == "a"):
                    del element.attrib[key]
        print(asyncio.run(markdown(html.tostring(tree, encoding="unicode"), reply.url)))
    else:
        page = Page(reply.url)
        page.feed(body)
        data = inspect_page(reply)
        data.update({"text": "\n".join(page.body_text)[:120000], "jsonld": page.jsonld})
        print(json.dumps(data, ensure_ascii=False))


if __name__ == "__main__":
    main()
