import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import assert from 'node:assert/strict';
const sha256Hex = s => createHash("sha256").update(s).digest("hex");
const src=readFileSync(new URL("receiver.mjs",import.meta.url),"utf8");
const {gitXml}=await import("data:text/javascript;base64,"+Buffer.from("const sha256Hex="+
  'async s => Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s))), x=>x.toString(16).padStart(2,"0")).join("");\n'+src+"\nexport {gitXml}").toString("base64"));
const doc = path => {
  const xml = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'+
    ["en","www"].map(h=>"  <url>\n    <loc>https://"+h+".contevanou.com/"+path+"</loc>\n  </url>\n").join("")+"</urlset>";
  return {xml,sha256:sha256Hex(xml),updatedAt:"2026-12-20T01:00:00Z"};
};
const base=doc("pages/access"), current=doc("pages/visit-reservation");
const obj={version:1,base:base.sha256,baseUpdatedAt:base.updatedAt,current,previous:base};
const run=async data => gitXml({SITEMAP_KV:{get:async key=> {
   if(key!=="xml:github:v1")throw Error();
   if(data===false)throw Error();
   return JSON.stringify(data);
}}},{source:"kv",xml:base.xml},base);
const good=await run(obj);
assert.equal(good.meta.urlCount,2);
assert.equal(good.cur.xml,current.xml);
assert.equal(good.meta.sha256,current.sha256);
for (const input of [null,false,{...obj,base:"invalid"},{...obj,baseUpdatedAt:"changed"}])
  assert.equal((await run(input)).cur.source,"kv");
for (const bad of [{...current,sha256:base.sha256},doc("account/hidden"),doc("pages/../products/y"),doc("pages/unsafe%2Fpath"),doc("pages/<script>")])
  assert.equal((await run({...obj,current:bad})).cur.source,"github-previous");
console.log("PASS receiver, legacy, prior, digest and URL guards");
