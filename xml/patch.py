"""Local transformation of a verified backup of sitemap-supplement fef66280."""
from pathlib import Path
import sys,hashlib

def patch(src):
    start=src.index('    if (path === "/sitemap-supplement.xml")')
    end=src.index('    if (path === "/webhooks/shopify")', start)
    original=src[start:end]
    select='      const cur = await currentXml(env);\n      const meta = await readMeta(env, cur.xml);'
    response='      if (request.method === "HEAD") return new Response(null, { status: 200, headers });'
    if (original.count(select)!=2 or original.count(response)!=1 or "gitXml(" in src or
        original.count('    if (path === "/status")')!=1 or src.count('export default {')!=1):
        raise ValueError("source mismatch")
    upgraded=original.replace(select,'      const legacy = await currentXml(env);\n      const { cur, meta } = await gitXml(env, legacy, await readMeta(env, legacy.xml));')
    upgraded=upgraded.replace(response, '      headers["X-XML-Receiver"] = "github-v1";\n      if (request.headers.get("If-None-Match") === headers.etag) return new Response(null, {status: 304, headers});\n'+response)
    loader=Path(__file__).with_name("receiver.mjs").read_text()
    return (src[:start]+upgraded+src[end:]).replace('export default {',loader+'\nexport default {')

if __name__=="__main__":
    original=Path(sys.argv[1]).read_text()
    if hashlib.sha256(original.encode()).hexdigest()!=sys.argv[2]:
        raise SystemExit("verify backup SHA before patch")
    with Path(sys.argv[3]).open("x") as out:
        out.write(patch(original))
