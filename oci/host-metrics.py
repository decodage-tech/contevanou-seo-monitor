import json
import os
import shutil
import sys
import time
from pathlib import Path


def cpu():
    with open("/proc/stat") as stats:
        fields = list(map(int, stats.readline().split()[1:9]))
    return sum(fields), fields[3] + fields[4]


path = Path(sys.argv[1])
before, idle_before = cpu()
time.sleep(0.7)
after, idle_after = cpu()
usage = 100 * (1 - (idle_after - idle_before) / max(1, after - before))
mem = {line.split(":")[0]: int(line.split()[1]) for line in Path("/proc/meminfo").read_text().splitlines()
       if line.startswith(("MemTotal:", "MemAvailable:"))}
disk = shutil.disk_usage("/var/lib/docker")
sample = {"measured": int(time.time()), "host": os.uname().nodename, "cpu_logical": os.cpu_count(),
          "cpu_used_pct": round(usage, 1), "ram_total_mib": mem["MemTotal"] // 1024,
          "ram_used_mib": (mem["MemTotal"] - mem["MemAvailable"]) // 1024,
          "storage_total_gib": round(disk.total / 2**30, 1), "storage_used_gib": round(disk.used / 2**30, 1)}
temp = path.with_suffix(f".{os.getpid()}.tmp")
temp.write_text(json.dumps(sample))
temp.chmod(0o644)
temp.replace(path)
