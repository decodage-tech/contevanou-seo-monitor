"""Fetch an allowlisted public storefront page for the local HTML parser."""
import json
import re
import ssl
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


HOSTS = {"www.contevanou.com", "en.contevanou.com"}
METHOD_PATHS = {
    "GET": re.compile(r"/products/[a-z0-9-]+"),
    "HEAD": re.compile(r"/(?:collections|pages)/[a-z0-9-]+"),
}
AGENT = "ContevanouMonitor/1.0 (+https://www.contevanou.com/)"
ACCEPT = "text/html, application/xml, application/json, text/plain, */*;q=0.1"
MAX_BODY = 2_000_000
HEADERS = ("content-type", "x-robots-tag", "content-signal", "cf-mitigated")


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def write_reply(status, headers=None, body=b"", reason=None):
    selected = {key: headers[key] for key in HEADERS if headers is not None and key in headers}
    envelope = {"status": status, "headers": selected, "reason": reason}
    sys.stdout.buffer.write(json.dumps(envelope, separators=(",", ":")).encode() + b"\n" + body)


def fetch(method, url):
    destination = urlsplit(url)
    pattern = METHOD_PATHS.get(method)
    if (
        not pattern or destination.scheme != "https" or destination.netloc not in HOSTS
        or destination.query or destination.fragment or not pattern.fullmatch(destination.path)
    ):
        write_reply(400, reason="invalid_destination")
        return

    request = Request(url, method=method, headers={"User-Agent": AGENT, "Accept": ACCEPT})
    try:
        with build_opener(RejectRedirects).open(request, timeout=12) as response:
            body = response.read(MAX_BODY + 1) if method == "GET" and response.status == 200 else b""
            if len(body) > MAX_BODY:
                write_reply(413, reason="body_too_large")
                return
            write_reply(response.status, response.headers, body)
    except HTTPError as error:
        with error:
            write_reply(error.code, error.headers)
    except (OSError, URLError, ValueError) as error:
        cause = error.reason if isinstance(error, URLError) else error
        if isinstance(cause, ssl.SSLCertVerificationError):
            reason = "tls_certificate"
        elif isinstance(cause, TimeoutError):
            reason = "timeout"
        else:
            reason = "network"
        write_reply(503, reason=reason)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("A fixed public request method and URL are required.")
    fetch(sys.argv[1], sys.argv[2])
