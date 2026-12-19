#!/usr/bin/env python3
"""Emit all numbers needed for REPORT.md from method_kb.json + tools/ artifacts."""
import json, os, collections

KB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
kb = json.load(open(os.path.join(KB, "method_kb.json")))
cur = {e["id"]: e for e in json.load(open(os.path.join(KB, "tools", "curated_entries.json")))["entries"]}
ovr = json.load(open(os.path.join(KB, "tools", "overrides.json")))
stats = json.load(open(os.path.join(KB, "tools", "stats.json")))

mods = collections.defaultdict(lambda: collections.Counter())
for x in kb:
    mods[x["module"]][x["type"]] += 1

print("== totals ==")
print("entries:", len(kb))
print("modules:", len(mods), "of", stats["registry_modules"])
print("types:", dict(collections.Counter(x["type"] for x in kb)))
n_doi = sum(1 for x in kb if x["doi"])
n_ver = sum(1 for x in kb if x["doi"] and x["doi_verified"])
print("doi:", n_doi, "verified:", n_ver, "rate:", round(n_ver / n_doi, 4))
print("pmid:", sum(1 for x in kb if x["pmid"]), "pmcid:", sum(1 for x in kb if x["pmcid"]))
print("oa:", dict(collections.Counter(x["oa_status"] for x in kb)))

print("\n== per-module ==")
for m in sorted(mods):
    c = mods[m]
    print("%-26s %2d  (orig %d, soft %d, app %d)" % (m, sum(c.values()), c["original"], c["software"], c["application"]))

print("\n== pdfs ==")
pdfs = sorted(os.listdir(os.path.join(KB, "pdfs")))
tot = 0
bad = []
for f in pdfs:
    p = os.path.join(KB, "pdfs", f)
    sz = os.path.getsize(p)
    tot += sz
    with open(p, "rb") as fh:
        if fh.read(5) != b"%PDF-" or sz <= 20480:
            bad.append(f)
print("files:", len(pdfs), "bytes:", tot, "MB:", round(tot / 1048576, 1), "bad:", bad)

print("\n== C-section families ==")
fam = collections.defaultdict(list)
for eid, e in cur.items():
    if e.get("family"):
        fam[(e["module"], e["family"])].append(eid)
in_kb = {}
for x in kb:
    pass
for (m, f), eids in sorted(fam.items()):
    print("%-20s %-14s %s" % (m, f, eids))

print("\n== drops ==")
for k, v in ovr.items():
    if v.get("drop"):
        print("dropped:", k)
print("pmid-only entry:", [x["module"] for x in kb if not x["doi"]])

print("\n== entries without original-or-software module ==")
cov = collections.defaultdict(list)
for x in kb:
    cov[x["module"]].append(x["type"])
print([m for m, ts in cov.items() if not any(t in ("original", "software") for t in ts)])
