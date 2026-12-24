"""Record OCI resource availability with an existing read-authorized OCI CLI profile."""
import argparse
import json
import os
import re
import subprocess
import time
from pathlib import Path


def cli(*args):
    result = subprocess.run(["oci", *args, "--region", "ap-tokyo-1", "--output", "json"],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=45)
    if result.returncode:
        raise RuntimeError("OCI CLI quota request failed")
    return json.loads(result.stdout)["data"]


def run():
    p = argparse.ArgumentParser()
    p.add_argument("--tenancy", default=os.getenv("OCI_TENANCY_OCID"))
    p.add_argument("--availability-domain", required=True)
    p.add_argument("--limit", action="append", metavar="SERVICE:LIMIT", required=True)
    p.add_argument("--output", type=Path, default=Path("/var/lib/contevanou-engine/metrics/oci-limits.json"))
    args = p.parse_args()
    if not args.tenancy or not args.tenancy.startswith("ocid1.tenancy."):
        p.error("Use the authorized OCI tenancy OCID")
    regions = cli("iam", "region-subscription", "list", "--tenancy-id", args.tenancy)
    if not any(r.get("is-home-region") and r["region-name"] == "ap-tokyo-1" for r in regions):
        raise SystemExit("The Always Free home region must be Tokyo")
    summary = {"measured": int(time.time()), "home_region": "ap-tokyo-1", "limits": {}}
    for pair in args.limit:
        if not re.fullmatch(r"[a-z0-9-]+:[a-z0-9-]+", pair):
            p.error("Use SERVICE:LIMIT from the OCI Limits console")
        service, limit = pair.split(":")
        detail = cli("limits", "resource-availability", "get", "--compartment-id", args.tenancy,
                     "--service-name", service, "--limit-name", limit, "--availability-domain", args.availability_domain)
        summary["limits"][pair] = {key: detail[key] for key in ("available", "used", "fractional-availability", "fractional-usage") if detail.get(key) is not None}
    target = args.output.with_suffix(f".{os.getpid()}.tmp")
    target.write_text(json.dumps(summary))
    target.chmod(0o644)
    target.replace(args.output)


if __name__ == "__main__":
    run()
