"""Scratch: per-worker, per-file and per-scope test time of an xdist run (junit xml + -v stdout)."""
import collections, re, sys, xml.etree.ElementTree as ET
xml_path, log_path = sys.argv[1], sys.argv[2]
times = {}
bad = []
for case in ET.parse(xml_path).iter("testcase"):
    cls, name = case.get("classname", ""), case.get("name", "")
    times[(cls, name)] = float(case.get("time") or 0)
    if case.find("failure") is not None or case.find("error") is not None:
        bad.append((times[(cls, name)], cls, name))
def key(nodeid):
    parts = nodeid.split("::")
    mod = parts[0][:-3].replace("/", ".")
    return (".".join([mod] + parts[1:-1]), parts[-1])
worker = {}
pat = re.compile(r"\[(gw\d+)\]\s+(?:\[\s*\d+%\]\s+)?(PASSED|FAILED|SKIPPED|ERROR|XFAIL|XPASS)\s+(\S+)")
for line in open(log_path, encoding="utf-8", errors="replace"):
    m = pat.search(line)
    if m:
        worker[key(m.group(3))] = m.group(1)
per_worker, per_file, per_scope = collections.Counter(), collections.Counter(), collections.Counter()
for (cls, name), t in times.items():
    per_worker[worker.get((cls, name), "?")] += t
    parts = cls.split(".")
    f = "/".join(parts[:2]) + ".py"
    per_file[f] += t
    per_scope[cls] += t
print("TOTAL", round(sum(times.values()), 1), "tests", len(times), "mapped to worker", sum(1 for k in times if k in worker))
print("== per worker"); [print(f"{t:8.1f} {w}") for w, t in sorted(per_worker.items())]
print("== per file (top 60)"); [print(f"{t:8.1f} {f}") for f, t in per_file.most_common(60)]
print("== per scope (top 40)"); [print(f"{t:8.1f} {s}") for s, t in per_scope.most_common(40)]
print("== failed or errored"); [print(f"{t:8.1f} {c}::{n}") for t, c, n in sorted(bad, reverse=True)]
