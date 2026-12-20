"""Only validated public material crosses this boundary. Never deploy Worker code."""
import json
import os
import sys
from pathlib import Path
from email.parser import BytesParser
from email.policy import default
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ai_sync"))
from release import Cloud, parse_manifest, validate_staged, promote, check_http, check, sha, as_json
from sources import origin_info
from build import build, token, fetch_facts
from transport import customer_rows, read_packet, unpack
from verify import DOMAINS, PATHS, discover, SHOP, utf8

CONFIG = json.loads((Path(__file__).resolve().parents[1]/"config/backup-allowlist.json").read_bytes())
WORKER = "_shared/worker.mjs"
FAQ = "_shared/public-faq.json"
MANIFEST = "_shared/ai-delivery.json"
META = "_shared/discovery.json"

def reviewed_worker(body):
    target = CONFIG["workerSHA256"]
    if sha(body) == target:
        return body
    # Cloudflare may wrap a module in multipart/form-data. Never store bindings.
    first = body.partition(b"\r\n")[0]
    check(first.startswith(b"--") and len(first)<128 and b'"' not in first, "unreviewed Worker")
    doc = BytesParser(policy=default).parsebytes(
        b'Content-Type: multipart/form-data; boundary="'+first[2:]+b'"\r\n\r\n'+body)
    parts = [p.get_payload(decode=True) for p in doc.iter_parts()]
    matching = [part for part in parts if part and sha(part)==target]
    check(len(matching)==1, "pinned Worker differs")
    return matching[0]

def check_bundle(data):
    m = parse_manifest(data[MANIFEST])
    rows = json.loads(utf8(data[FAQ]))
    check(rows == customer_rows(rows) and len(rows) == m["count"], "not a public collection")
    discovery = json.loads(utf8(data[META]))
    check(set(discovery)==set(DOMAINS), "wrong domains")
    for h, (url, version, *indexes) in discovery.items():
        import re
        check(url in {"https://"+s+"/api/ucp/mcp" for s in (h,SHOP)}
              and re.fullmatch(r"\d{4}-\d{2}-\d{2}",version), "invalid discovery")
    rebuilt, files, _ = build(rows, discovery)
    check(data[MANIFEST]==as_json(rebuilt), "FAQ and manifest mismatch")
    for entry in CONFIG["sources"]:
        key = "/".join(entry[x] for x in ["locale","kind","name"])
        check(files[entry["url"].removeprefix("https://")]==data[key], "published bytes mismatch")
    check(sha(data[WORKER])==CONFIG['workerSHA256'], "unreviewed Worker")
    return m, files

def export_current(expected):
    cloud = Cloud()
    before = cloud.read("ai:current")
    check(sha(before)==expected, "different sync generation")
    validate_staged(cloud,parse_manifest(before))
    if os.getenv("SHOP_ID") and os.getenv("SHOP_SECRET"):
        access = token()
        rows = customer_rows(fetch_facts(access))
        check(rows==customer_rows(fetch_facts(access)), "Shopify update during collection")
    else:
        rows = unpack(read_packet("received/source/latest.json"), os.environ.pop("INPUT_KEY"))
    info = origin_info()
    m, _, _ = build(rows,info)
    check(as_json(m)==before, "source differs from release")
    worker = reviewed_worker(cloud.call("Worker source",cloud.worker,raw=True))
    check(cloud.read("ai:current")==before, "release changed")
    return {FAQ:as_json(rows),MANIFEST:before,META:as_json(info),WORKER:worker}

def publish(data, expected_current):
    # No source fetch: the selected snapshot is the sole recovery input.
    m, files = check_bundle(data)
    cloud = Cloud()
    old = cloud.read("ai:current")
    check(sha(old)==expected_current, "live generation differs from approval")
    validate_staged(cloud,parse_manifest(old))
    changed = promote(cloud,m,files,old)
    check(cloud.read("ai:current")==as_json(m), "publication drift")
    if changed:
        check(cloud.read("ai:previous")==old, "check previous generation")
    else:
        check(check_http(m), "unchanged release drift")

if __name__=="__main__":
    import base64
    try:
        mode = sys.argv[1]
        if mode=="collect":
            out=export_current(sys.argv[2])
            # Private pipe to the caller, never an Actions log.
            fd = int(os.environ['BRIDGE_FD'])
            check(fd==3, "private pipe required")
            with os.fdopen(fd, "wb") as dest:
                dest.write(as_json({k:base64.b64encode(v).decode() for k,v in out.items()}))
        elif mode=="guard":
            check(sha(Cloud().read("ai:current"))==sys.argv[2], "live drift")
        elif mode in ("validate","publish"):
            data={k:base64.b64decode(v,validate=True) for k,v in json.load(sys.stdin).items()}
            if mode=="validate":
                check_bundle(data)
            else:
                check(os.environ.get("GITHUB_EVENT_NAME")=="workflow_dispatch"
                      and os.environ.get("GITHUB_REF")=="refs/heads/main"
                      and os.environ.get("RECOVERY_APPROVAL")==sys.argv[2]
                      and os.environ.get("EXPECTED_CURRENT")==sys.argv[3], "manual approval required")
                publish(data,sys.argv[3])
        else:
            raise ValueError()
    except Exception as exc:
        raise SystemExit("Release check blocked: "+type(exc).__name__)
