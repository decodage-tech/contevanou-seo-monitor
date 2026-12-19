"""Offline scoped patch. Keep Workers versions/bindings outside git. No API writes."""
from pathlib import Path
import sys
from cloud import check, PREVIOUS
from verify import sha

def patch(src):
    check(sha(src)==PREVIOUS,"unreviewed Worker, capture a new backup and review changes")
    text=src.decode()
    anchor="export default {\n  async fetch(request) {"
    point="    const path = url.pathname;"
    check(text.count(anchor)==1 and text.count(point)==1,"ambiguous insertion point")
    loader=Path(__file__).with_name("worker-loader.mjs").read_text()
    return text.replace(anchor,loader+"\n"+anchor.replace("(request)","(request, env)")).replace(
        point,point+"\n    if (isPublicDocument(request, hostname, path)) {\n"
        "      return readPublicDocument(request, env, hostname, path);\n    }").encode()

if __name__=="__main__":
    data=patch(Path(sys.argv[1]).read_bytes())
    Path(sys.argv[2]).write_bytes(data)
    print("RELEASE scoped patch",len(data),sha(data))
