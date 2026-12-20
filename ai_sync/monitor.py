"""Query only this Worker's bot activity. No IP addresses or full headers leave the runner."""
from collections import Counter
from datetime import datetime,timezone,timedelta
import ipaddress
import json
import re
from urllib.parse import urlsplit

from cloud import Cloud, WORKER, Abort, as_json, check
from sources import NETWORKS, ranges
from verify import DOMAINS, PATHS, UCP, request, UA

NAMES=(*NETWORKS,"Claude-SearchBot")
BOT_PATTERN="GPTBot|OAI-SearchBot|ChatGPT-User|Googlebot|[Bb]ingbot|PerplexityBot|Claude-SearchBot"
GMT9=timezone(timedelta(hours=9))
SPECIAL=(*PATHS,UCP,"/robots.txt")
WAF="""query Blocks($zoneTag: string, $filter: FirewallEventsAdaptiveFilter_InputObject) {
 viewer { zones(filter: { zoneTag: $zoneTag }) {
  firewallEventsAdaptive(filter: $filter, limit: 500, orderBy:[datetime_DESC]) {
   datetime action clientIP clientRequestHTTPHost clientRequestPath userAgent source
  }
 } }
}"""

def match(ua,ip,lsts):
    if not ua or UA in ua or "CONTEVANOU-" in ua or "CONTEVANOU/" in ua:
        return None
    names=[n for n in NAMES if re.search(r"(?<![A-Za-z0-9-])"+n+r"(?![A-Za-z0-9-])",ua,re.I)]
    if len(names)!=1:
        return None
    name=names[0]
    nets=lsts.get(name)
    if not nets or not ip:
        return name,"unverified"
    try:
        client=ipaddress.ip_address(ip)
    except ValueError:
        return name,"unverified"
    return name,"match" if any(client in net for net in nets) else "mismatch"

def utc(t):
    return t.isoformat(timespec="seconds").replace("+00:00","Z")

def events(c,start,end):
    # Split full pages by timestamp to avoid a silently truncated 24-hour sample.
    def query(begin,finish,depth):
        body={"queryId":"contevanou-public-crawlers","view":"events","limit":200,
              "timeframe":{"from":begin,"to":finish},
              "parameters":{"filterCombination":"and","datasets":[],
                 "filters":[{"key":"$workers.scriptName","type":"string","operation":"eq","value":WORKER},
                            {"key":"$workers.event.request.headers.user-agent","type":"string","operation":"regex","value":BOT_PATTERN}]}}
        data=c.call("observability",c.root+"/workers/observability/telemetry/query",as_json(body),"POST",quiet=True)
        batch=data["events"]["events"]
        if len(batch)>=200 or data["events"].get("count",len(batch))>len(batch):
            check(depth<16 and finish-begin>1000,"log coverage incomplete")
            mid=(begin+finish)//2
            yield from query(begin,mid,depth+1)
            yield from query(mid,finish,depth+1)
        else:
            yield from batch
    seen=set()
    for r in query(int(start.timestamp()*1000),int(end.timestamp()*1000),0):
        w=r.get("$workers",{})
        if w.get("scriptName")!=WORKER or w.get("preview"):
            continue
        key=r.get("$metadata",{}).get("id")
        if key and key in seen:
            continue
        seen.add(key)
        e=w.get("event",{})
        req=e.get("request") or {}
        url=urlsplit(req.get("url",""))
        heads={k.lower():v for k,v in req.get("headers",{}).items()}
        if url.hostname not in DOMAINS or req.get("method") not in ("GET","HEAD"):
            continue
        ts=r["timestamp"]
        at=datetime.fromtimestamp(ts/1000,timezone.utc) if isinstance(ts,(float,int)) else datetime.fromisoformat(ts)
        yield at,url.hostname,url.path,heads.get("user-agent"),heads.get("cf-connecting-ip"),(e.get("response") or {}).get("status"),"reached_worker"

def firewall(c,start,end):
    variables={"zoneTag":c.zone,"filter":{"datetime_geq":utc(start),"datetime_leq":utc(end),
                 "action_in":["block","challenge","managed_challenge","jschallenge"]}}
    code,_,body=request("https://api.cloudflare.com/client/v4/graphql",
                         as_json({"query":WAF,"variables":variables}),
                         {"Content-Type":"application/json","Authorization":"Bearer "+c.token})
    result=json.loads(body)
    if code!=200 or result.get("errors"):
        reason=" ".join(str(e.get("message","")) for e in result.get("errors") or [])
        if re.search("permission|not authori|access denied|forbidden|unauth|does not have access",reason,re.I) or code in (401,403):
            raise Abort("firewall analytics access unavailable")
        if re.search("unknown|field|syntax|invalid|argument",reason,re.I):
            raise Abort("check firewall query schema")
        raise Abort("firewall analytics unavailable HTTP "+str(code))
    rows=result["data"]["viewer"]["zones"][0]["firewallEventsAdaptive"]
    if len(rows)>=500:
        print("WARNING WAF event sample truncated")
    for r in rows:
        if r["clientRequestHTTPHost"] in DOMAINS:
            yield (datetime.fromisoformat(r["datetime"]),r["clientRequestHTTPHost"],r["clientRequestPath"],
                   r["userAgent"],r["clientIP"],None,"firewall_"+r["action"])

def run():
    c=Cloud()
    nets={}
    for n in NETWORKS:
        try:
            nets[n]=[ipaddress.ip_network(cidr) for cidr in ranges(n)]
            print("BOT ranges",n,len(nets[n]))
        except Exception:
            print("WARNING range list unavailable",n)
    end=datetime.now(timezone.utc)
    start=end-timedelta(hours=24)
    print("BOT UTC",utc(start),utc(end))
    totals=Counter()
    samples={}
    for source in (events,firewall):
        complete=False
        try:
            for at,host,path,ua,ip,status,stage in source(c,start,end):
                check_result=match(ua,ip,nets)
                if not check_result:
                    continue
                name,verdict=check_result
                totals[name,verdict,stage,status]+=1
                # Detailed paths remain in the private Cloudflare UI; log only public endpoints.
                if path in SPECIAL:
                    k=name,verdict,stage,status,host,path
                    samples[k]=max(at,samples.get(k,at))
            complete=True
        except Exception as exc:
            print("WARNING",source.__name__,"not fully available",str(exc) if isinstance(exc,Abort) else type(exc).__name__)
        if source==events:
            observed=complete
        else:
            print("BOT firewall visibility","sampled" if complete else "unknown")
    for k,v in totals.items():
        print("BOT count",*k,v)
    for (name,verdict,stage,status,host,path),at in samples.items():
        print("BOT latest",at.astimezone(GMT9).isoformat(),name,verdict,stage,status,"https://"+host+path)
    check(observed,"Worker query failed")
    check("OAI-SearchBot" in nets and "ChatGPT-User" in nets,"missing OpenAI range data")

if __name__=="__main__":
    try:
        run()
    except Abort as exc:
        raise SystemExit("BLOCK "+str(exc))
    except Exception as exc:
        raise SystemExit("BLOCK "+type(exc).__name__)
