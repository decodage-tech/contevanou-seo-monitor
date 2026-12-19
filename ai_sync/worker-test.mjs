import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createHash } from "node:crypto";
import { pathToFileURL } from "node:url";
const loader = await readFile(new URL("./worker-loader.mjs", import.meta.url),"utf8");
const code = "const AI_FILE_HEADERS={};\n"+loader+"\nexport {isPublicDocument,readPublicDocument};";
const mod = await import("data:text/javascript;base64,"+Buffer.from(code).toString("base64"));
const host="en.contevanou.com", path="/llms-full.txt", url="https://"+host+path;
const bytes=Buffer.from("東京 CONTÉVANOU\n".repeat(180));
const hash=createHash("sha256").update(bytes).digest("hex");
const man={schema:1,count:727,files:{[host+path]:hash}};
const map=new Map([["ai:current",man],["ai:file:"+hash,bytes]]);
const env={AI_KB:{get:async key=>map.get(key)}};
const call=async options=>mod.readPublicDocument(new Request(url,options),env,host,path);
const res=await call({});
assert.equal(res.status,200);
assert.equal(await res.text(),bytes.toString());
assert.equal((await call({headers:{"If-None-Match":res.headers.get("etag")}})).status,304);
assert.equal(await (await call({method:"HEAD"})).text(),"");
map.set("ai:previous",man);
map.set("ai:current",{...man,files:{[host+path]:"f".repeat(64)}});
map.set("ai:file:"+"f".repeat(64),Buffer.alloc(3000));
assert.equal(await (await call({})).text(),bytes.toString());
const warn=console.warn;
try {
  console.warn=()=>{};
  assert.equal((await mod.readPublicDocument(new Request(url),env,host,"/agents.md")).status,503);
} finally { console.warn=warn; }
for(const p of ["/","/checkout","/robots.txt","/sitemap.xml","/api/ucp/mcp","/.well-known/ucp",
                 "/.well-known/agents.md","/products/example","/llms.txt/","/agents.md.bak","/pages/access"]){
  assert(!mod.isPublicDocument({method:"GET"},host,p));
}
assert(!mod.isPublicDocument({method:"POST"},host,path));
assert(!mod.isPublicDocument({method:"GET"},"contevanou.com",path));
if(process.argv[2]) {
  const live=(await import(pathToFileURL(process.argv[2]))).default;
  const original=(await import(pathToFileURL(process.argv[3]))).default;
  globalThis.fetch=async req=>new Response("origin "+req.method+" "+req.url,{status:202});
  for(const site of [host,"www.contevanou.com","contevanou.com","example.org"]) {
    for(const p of ["/","/sitemap.xml","/robots.txt","/.well-known/agents.md","/.well-known/ucp",
      "/api/ucp/mcp","/cart","/checkout","/products/x","/pages/access","/llms.txt","/agents.md","/llms-full.txt"]){
      for(const method of ["GET","HEAD","POST","OPTIONS"]) {
        const req=new Request("https://"+site+p,{method});
        if(mod.isPublicDocument(req,site,p)) continue;
        const a=await original.fetch(req),b=await live.fetch(req,env);
        assert.equal(a.status,b.status);
        assert.deepEqual([...a.headers],[...b.headers]);
        assert.equal(await a.text(),await b.text());
      }
    }
  }
  assert.equal(await (await live.fetch(new Request(url),env)).text(),bytes.toString());
}
console.log("VERIFY Worker route protection, HEAD/304 and corrupt release recovery passed");
