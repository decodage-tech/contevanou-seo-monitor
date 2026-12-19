"""Transport for already public, customer-facing answers only. Never commit cleartext."""
import base64
import json
import os
from pathlib import Path
import subprocess
import time
import zlib

from build import ROOT, prepare
from cloud import as_json, check
from verify import sha

CERT = ROOT/"recipient.crt"
CERT_HASH = "e0c93042344246dbdabdbb9e986eb0e6d0d0d9901f1aab4e5e4ee5487f6a16a9"

def customer_rows(rows):
    # Apply the same controls before transport and after unpacking.
    return [dict(title=q,answer=a,refs=as_json(refs).decode(),category=None,source="manual",published="true")
            for q,a,refs in prepare(rows)]

def package(first,second,prior=None):
    check(sha(CERT.read_bytes())==CERT_HASH,"wrong public recipient")
    rows=customer_rows(first)
    check(rows==customer_rows(second),"Shopify changed during collection")
    raw=as_json(rows)
    check(0<len(raw)<4_000_000,"invalid source length")
    digest=sha(raw)
    if prior and prior.get("digest")==digest and prior.get("recipient")==CERT_HASH:
        # Git can compress a daily timestamp-only change with the previous revision.
        cms=base64.b64decode(prior["payload"],validate=True)
        check(prior["sealed"]==sha(cms),"previous delivery damaged")
    else:
        cms=subprocess.run(["openssl","cms","-encrypt","-binary","-aes-256-gcm","-outform","DER",
                            "-recip",str(CERT),"-keyopt","rsa_padding_mode:oaep","-keyopt","rsa_oaep_md:sha256"],
                           input=zlib.compress(raw,9),capture_output=True,check=True,timeout=15).stdout
    check(1024<len(cms)<700000,"invalid delivery size")
    return {"schema":1,"checked":int(time.time()),"recipient":CERT_HASH,
            "count":len(rows),"digest":digest,"sealed":sha(cms),"payload":base64.b64encode(cms).decode()}

def unpack(packet,key):
    check(packet["schema"]==1 and packet["recipient"]==CERT_HASH,"bad recipient")
    check(sha(CERT.read_bytes())==CERT_HASH,"wrong certificate")
    age=int(time.time())-packet["checked"]
    check(-300<=age<=21600,"stale collection retained previous release")
    cms=base64.b64decode(packet["payload"],validate=True)
    check(1024<len(cms)<700000 and sha(cms)==packet["sealed"],"bad sealed input")
    # Use an anonymous pipe. No key in argv, logs, files or child environment.
    with os.fdopen(os.memfd_create("ai-public-reader"),"w+b") as keyfd:
        keyfd.write(key.encode())
        keyfd.seek(0)
        fd=keyfd.fileno()
        blob=subprocess.run(["openssl","cms","-decrypt","-binary","-inform","DER","-recip",str(CERT),
                             "-inkey",f"/proc/self/fd/{fd}"],env={"PATH":"/usr/bin:/bin"},pass_fds=(fd,),
                            input=cms,capture_output=True,check=True,timeout=15).stdout
    d=zlib.decompressobj()
    data=d.decompress(blob,4_000_000)
    check(d.eof and not d.unused_data and sha(data)==packet["digest"],"input digest differs")
    rows=json.loads(data)
    check(len(rows)==packet["count"] and rows==customer_rows(rows),"customer-only validation failed")
    print("SOURCE encrypted Shopify collection verified",len(rows),"FAQ",age,"seconds old")
    return rows

def read_packet(path):
    p=Path(path)
    check(not p.is_symlink() and p.is_file() and 0<p.stat().st_size<1_000_000,"bad input file")
    return json.loads(p.read_bytes())
