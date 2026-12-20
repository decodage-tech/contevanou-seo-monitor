"""Immutable versioned KV documents, one release pointer, serialized by GitHub Actions."""
import json
import re
import time
import sys
from cloud import Cloud, Abort, check, as_json
from verify import DOMAINS, PATHS, verify, sha, request
from sources import validate_links, origin_info, check_map
from build import token, fetch_facts, build

def parse_manifest(data):
    m=json.loads(data)
    check(m["schema"]==1 and isinstance(m["count"],int) and m["count"]>=600,"bad manifest")
    check(set(m["files"])=={h+p for h in DOMAINS for p in PATHS},"unknown path")
    check(all(re.fullmatch("[a-f0-9]{64}",d) for d in m["files"].values()),"bad digest")
    return m

def validate_staged(cloud,manifest):
    for route,digest in manifest["files"].items():
        content=cloud.read("ai:file:"+digest)
        check(sha(content)==digest,"staged checksum mismatch")
        print("VERIFY",route,len(content),digest,flush=True)

def check_http(manifest):
    if not verify(expected=manifest["files"]):
        return False
    for path,digest in manifest["files"].items():
        url="https://"+path
        code,h,body=request(url,method="HEAD")
        if code!=200 or body or h.get("ETag","").removeprefix("W/")!='"'+digest+'"':
            print("WARNING HEAD or ETag mismatch",path,code)
            return False
        code,_,body=request(url,extra={"If-None-Match":h["ETag"]})
        if code!=304 or body:
            print("WARNING conditional GET mismatch",path,code)
            return False
    print("VERIFY six HEAD and conditional requests passed")
    return True

def promote(c,m,files,old,bootstrap=False):
    new=as_json(m)
    parse_manifest(new)
    if old is not None:
        before=parse_manifest(old)
        check(m["count"]>=.95*before["count"] and m["count"]<=1.20*before["count"],"abnormal count change")
        validate_staged(c,before)
        check(c.read("ai:current",True)==old,"concurrent release during validation")
        if new==old:
            print("RELEASE unchanged. KV writes 0")
            return False
    else:
        check(bootstrap,"missing last known-good release")
    for k,b in files.items():
        digest=sha(b)
        check(m["files"][k]==digest,"generated checksum mismatch")
        if old and digest in before["files"].values():
            continue
        # Do not negative-cache a new hash by probing it before its first write.
        c.write("ai:file:"+digest,b)
    validate_staged(c,m)
    check(c.read("ai:current",True)==old,"concurrent pointer change")
    c.write("ai:previous",old or new)
    check(c.read("ai:previous")== (old or new),"prior manifest unavailable")
    print("ROLLBACK verified manifest",sha(old or new))
    check(c.read("ai:current",True)==old,"release changed during validation")
    try:
        c.write("ai:current",new)
        if old:
            for delay in (75,60,90):
                time.sleep(delay)
                if check_http(m):
                    break
            else:
                raise Abort("edge did not converge")
    except Exception:
        if old and c.read("ai:current",True)==new:
            c.write("ai:current",old)
            print("RELEASE restored prior pointer")
            time.sleep(75)
            check(check_http(before),"rollback needs investigation")
        raise
    print("RELEASE committed",sha(new),m["count"],"public answers")
    return True

def validate(m,urls):
    check_map()
    validate_links(urls)
    print("SOURCE customer FAQs",m["count"],"manifest",sha(as_json(m)))

def audit(c):
    now=parse_manifest(c.read("ai:current"))
    validate_staged(c,now)
    check(check_http(now),"published files do not match KV")
    return now

def sync(c,prepared=False):
    old=c.read("ai:current")
    parse_manifest(old)
    if prepared:
        from transport import read_packet,unpack
        import os
        packet=read_packet("received/source/latest.json")
        rows=unpack(packet,os.environ.pop("INPUT_KEY"))
    else:
        key=token()
        rows=fetch_facts(key)
    discovery=origin_info()
    m,files,urls=build(rows,discovery)
    validate(m,urls)
    for h in DOMAINS:
        previous=c.read("ai:file:"+parse_manifest(old)["files"][h+"/llms-full.txt"])
        marker="## 公開商品・ブランド・記事・店舗情報"
        prior=previous.decode().partition(marker)[2].count("\n- https://")
        check(len(discovery[h][2])>=prior*.95,"abnormal catalog decrease")
    if not prepared:
        check(build(fetch_facts(key),discovery)[0]==m,"source changed during sync")
    changed=promote(c,m,files,old)
    if not changed:
        check(check_http(m),"live content drift")
    check(c.read("ai:current")==as_json(m),"published pointer drift")
    print("VERIFIED",sha(as_json(m)),"changed",changed,"UTC",time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()))
    record_receipt(m)

def record_receipt(m):
    # Never attach source rows or credentials to a public Actions run.
    import os
    from pathlib import Path
    if os.environ.get("GITHUB_ACTIONS") == "true":
        digest = sha(as_json(m))
        (Path(os.environ["RUNNER_TEMP"]) / "release.sha256").write_text(digest+"\n")
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print("release="+digest, file=out)

if __name__=="__main__":
    try:
        c=Cloud()
        if sys.argv[1:]==["audit"]:
            audit(c)
        elif sys.argv[1:]==["prepared"]:
            sync(c,True)
        elif sys.argv[1:]==["sync"]:
            sync(c)
        else:
            raise Abort("choose audit, prepared or sync")
    except Abort as exc:
        raise SystemExit("BLOCK "+str(exc))
    except Exception as exc:
        raise SystemExit("BLOCK "+type(exc).__name__)
