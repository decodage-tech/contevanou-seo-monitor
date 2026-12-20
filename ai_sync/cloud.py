"""Restricted deployment client. No route, zone, binding or Worker writes."""
import json
import os
import re
import time
from urllib.parse import quote
from verify import request, sha, DOMAINS, PATHS

WORKER = "contevanou-markdown"
NAMESPACE = "contevanou-ai-public"
PREVIOUS = "b37b1b4970262d20fe2028258cf148a3381781c3c01e31078f6adb8f0f3481eb"
BACKUP = "backup:contevanou-markdown:2c363a88"
API = "https://api.cloudflare.com/client/v4"

class Abort(Exception):
    """Errors carry only fixed labels, never a request or response."""

def check(condition, label):
    if not condition:
        raise Abort(label)

def as_json(data):
    return json.dumps(data,ensure_ascii=False,separators=(",",":"),sort_keys=True).encode()


def log_deployment(client, script):
    """Read the versions serving traffic, independent of the KV content hash."""
    try:
        result=client.call("live deployment", script+"/deployments")
        versions=result["deployments"][0]["versions"]
        active=[]
        for version in versions:
            uid,traffic=version["version_id"],version["percentage"]
            check(re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",uid)
                  and type(traffic) in (int,float) and 0<=traffic<=100, "deployment metadata")
            if traffic:
                active.append((uid,traffic))
        check(abs(sum(t for _,t in active)-100)<.001,"traffic split")
        for uid,traffic in active:
            print("WORKER",script.rsplit("/",1)[-1],uid,"traffic",traffic)
    except (Abort, OSError, ValueError, KeyError, TypeError, IndexError):
        # Metadata access is read-only and optional. Never escalate token scopes.
        print("::warning::Active Worker version unavailable. Check the deployment dashboard.")


class Cloud:
    def __init__(self):
        self.token=os.environ.get("CF_AI","").strip()
        check(bool(self.token),"dedicated Cloudflare credential missing")
        state=self.call("token","/user/tokens/verify")
        check(state["status"]=="active","not active")
        zones=self.call("zone","/zones?name=contevanou.com")
        check(len(zones)==1 and zones[0]["name"]=="contevanou.com" and zones[0]["status"]=="active","zone mismatch")
        self.zone=zones[0]["id"]
        self.account=zones[0]["account"]["id"]
        check(all(re.fullmatch("[a-f0-9]{32}",v) for v in (self.account,self.zone)),"id mismatch")
        self.root="/accounts/"+self.account
        routes=self.call("routes","/zones/"+self.zone+"/workers/routes")
        active={r["pattern"] for r in routes if r.get("script")==WORKER}
        check(all(h+p in active for h in DOMAINS for p in PATHS),"incorrect route")
        self.worker=self.root+"/workers/scripts/"+WORKER
        config=self.call("worker",self.worker+"/settings")
        kv=[b["namespace_id"] for b in config["bindings"] if b["name"]=="AI_KB" and b["type"]=="kv_namespace"]
        check(len(kv)==1 and re.fullmatch("[a-f0-9]{32}",kv[0]),"KV binding")
        self.namespace=self.root+"/storage/kv/namespaces/"+kv[0]
        check(self.call("namespace",self.namespace)["title"]==NAMESPACE,"KV name mismatch")
        check(sha(self.read(BACKUP))==PREVIOUS,"unverified backup")
        log_deployment(self,self.worker)
        print("AUDIT active token, zone, six routes, live binding and rollback snapshot validated")
    def call(self,label,path,data=None,method=None,raw=False,optional=False,quiet=False):
        headers={"Authorization":"Bearer "+self.token,"Accept":"*/*"}
        if data is not None:
            headers["Content-Type"]="application/octet-stream" if method=="PUT" else "application/json"
        code,h,b=request(API+path,data,headers,method=method,limit=8_000_000)
        if optional and code==404:
            return None
        if not quiet or code!=200:
            print("CFSTATUS",label,code,flush=True)
        check(code==200,"Cloudflare "+label+" HTTP "+str(code))
        if raw:
            return b
        result=json.loads(b)
        check(result.get("success") is True,"Cloudflare "+label+" rejected")
        return result.get("result")
    def read(self,key,optional=False):
        return self.call("KV read",self.namespace+"/values/"+quote(key,safe=""),
                         raw=True,optional=optional,quiet=True)
    def write(self,key,data):
        check(bool(re.fullmatch(r"ai:(?:current|previous|file:[a-f0-9]{64})",key)),"key outside release")
        check(0<len(data)<2_000_000,"size")
        self.call("KV save",self.namespace+"/values/"+quote(key,safe=""),data,"PUT")
        for delay in (2,8,20,40,60):
            time.sleep(delay)
            if self.read(key,True)==data:
                return
        raise Abort("KV readback mismatch")

if __name__=="__main__":
    try:
        c=Cloud()
        content=c.call("Worker source",c.worker,raw=True)
        print("AUDIT Worker response size",len(content),"includes KV loader",b"AI_KB" in content)
    except Abort as exc:
        raise SystemExit("BLOCK "+str(exc))
    except Exception as exc:
        raise SystemExit("BLOCK "+type(exc).__name__)
