"""One scoped release against six pre-reviewed public snapshots. No regeneration."""
import json
from pathlib import Path
from cloud import Cloud, Abort, check, as_json
from release import parse_manifest, promote, check_http
from verify import request, sha, utf8, DOMAINS
from render import render, FORM, BOOK


def run():
    scope = json.loads(Path(__file__).with_name("checksums.json").read_text())
    c = Cloud()
    old = c.read("ai:current")
    manifest = parse_manifest(old)
    print("CURRENT", manifest["count"], sha(old), flush=True)
    for name, digest in sorted(manifest["files"].items()):
        print("BASE", name, digest, flush=True)
    if manifest["files"] == scope["after"]:
        check(check_http(manifest), "current public verification")
        print("UNCHANGED no writes needed")
        return
    check(manifest["files"] == scope["before"], "source changed, review the current release")
    files = {}
    for name, digest in manifest["files"].items():
        host = name.split("/")[0]
        code, headers, body = request("https://" + name)
        check(code == 200 and sha(body) == digest, "live source differs from release")
        text = utf8(body)
        result = render(host, text)
        if name.endswith("/llms-full.txt"):
            selected = json.loads(Path(__file__).with_name("selected.json").read_text())
            check(len(selected) == 2, "expected two published articles")
            for before, after in selected:
                check(result.count(before) == 1 and after not in result, "published article changed")
                result = result.replace(before, after, 1)
        check(text.count("### ") == result.count("### ") and render(host, result) == result, "FAQ structure")
        files[name] = result.encode()
        check(sha(files[name]) == scope["after"][name], "unexpected output")
        print("PLAN", name, len(body), len(files[name]), sha(files[name]), flush=True)
    for u in [BOOK, FORM] + ["https://" + h + "/products/pds917g" for h in DOMAINS]:
        code, headers, data = request(u)
        print("TARGET", u, code, flush=True)
        check(code == 200 and headers.get_content_type() == "text/html" and data, "broken destination")
        if u == BOOK:
            check(FORM.encode() in data, "guide does not reference the form")
        if u.endswith("/pds917g"):
            check(b"11.7" in data and b"PDS917G" in data, "model data changed")
    check(check_http(manifest), "prior public release could not be verified")
    new = dict(manifest, files=scope["after"])
    check(c.read("ai:current") == old, "concurrent change")
    promote(c, new, files, old)
    check(c.read("ai:current") == as_json(new), "new manifest was replaced")
    print("CITATIONS LIVE", sha(as_json(new)), "rollback", sha(old), flush=True)


if __name__ == "__main__":
    try:
        run()
    except Abort as exc:
        raise SystemExit("STOP " + str(exc))
    except Exception as exc:
        raise SystemExit("STOP " + type(exc).__name__)
