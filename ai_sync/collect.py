"""Input files stay in the private working directory. Only the sealed packet goes to git."""
import json
import sys
from pathlib import Path
from transport import package, read_packet, as_json

def main():
    a,b,out,previous=sys.argv[1:]
    prior=None if previous=="-" else read_packet(previous)
    packet=package(json.loads(Path(a).read_bytes()),json.loads(Path(b).read_bytes()),prior)
    with open(out,"xb") as f:
        f.write(as_json(packet)+b"\n")
    print("SOURCE sealed customer FAQs",packet["count"],"unchanged",bool(prior and prior["digest"]==packet["digest"]))

if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit("BLOCK collection "+type(exc).__name__)
