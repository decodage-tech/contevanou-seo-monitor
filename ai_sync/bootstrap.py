"""One-time, hash-pinned initial staging. Never used for scheduled sync."""
import json
import base64
import zlib
from release import Cloud, Abort, check, sha, as_json, build, validate, origin_info, promote

INPUT="09617c6b804d5cb3abed3af359fd55af5f88120c5416bcfd6696f8ec50d7a5d3"
APPROVED="ac5020769730fdad09ded47d37c30a415bc4cbec51cfbdfa3a5a8ec1b12429dd"

if __name__=="__main__":
    try:
        c=Cloud()
        data=c.read("ai:input:"+INPUT)
        check(sha(data)==INPUT,"snapshot mismatch")
        facts=json.loads(zlib.decompress(base64.b64decode(data,validate=True)))
        m,files,urls=build(facts,origin_info())
        check(sha(as_json(m))==APPROVED and m["count"]==727,"independent rebuild differs")
        old=c.read("ai:current",True)
        check(old is None or old==as_json(m),"current release already supersedes snapshot")
        validate(m,urls)
        promote(c,m,files,old,bootstrap=True)
        check(not promote(c,m,files,c.read("ai:current")),"idempotence failure")
    except Abort as exc:
        raise SystemExit("BLOCK "+str(exc))
    except Exception as exc:
        raise SystemExit("BLOCK "+type(exc).__name__)
