"""Per-step provenance of the frozen paper plans on a bundled dataset.

A frozen plan-from-paper fixture (backend/tests/fixtures/paper_plans/) is
replayed through the real API path: session, chunked upload, POST
/agent/execute, SSE events. For every step the script records

- the module and the parameters exactly as the language model generated them;
- what the executor changed before running (``param_corrections``: parameter,
  from, to, kind), which is also where the entity-resolution method appears
  (``column_exact`` ... ``column_fuzzy``, ``level_*``);
- whether the one-shot repair fired and what it reset (``param_repairs``);
- the outcome (completed, or the error text) and the small statistics the
  module returned (plot data are dropped).

Nothing in the plan is edited. The login is the acceptance harness's own.

Usage
    python3 scripts/paper_plan_provenance.py huang2021_mbio@huang2021_261 lloydprice2019_ibd@hmp2_ibdmdb
Writes meta2banalyst-paper/results/paper_plan_provenance/<plan>@<dataset>.json
"""
from __future__ import annotations

import csv
import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sample_data_acceptance as acc  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "backend" / "tests" / "fixtures" / "paper_plans"
SAMPLE = ROOT / "sample_data"
OUT = ROOT / "meta2banalyst-paper" / "results" / "paper_plan_provenance"

DATASETS = {
    "huang2021_261": [  # the platform's bundled 261-sample cohort (mBio 2021), both omics
        ("multi-omics/Matched_microbes_abd_261.tsv", "microbiome"),
        ("multi-omics/Matched_metabolites_abd_261.txt", "metabolome"),
        ("multi-omics/Matched_metadata_261.tsv", "metadata"),
    ],
    "hmp2_ibdmdb": [   # HMP2 / IBDMDB (Lloyd-Price 2019): MGX species, MBX top-2000 metabolites, metadata
        ("collections/hmp2_ibdmdb_2019/hmp2_mgx_upload.tsv", "microbiome"),
        ("collections/hmp2_ibdmdb_2019/hmp2_mbx_upload.tsv", "metabolome"),
        ("collections/hmp2_ibdmdb_2019/data/hmp2_metadata_mgx_mbx.tsv", "metadata"),
    ],
}
DROP_KEYS = {"plot", "plotly", "figure", "fig", "plot_data", "html", "svg", "png", "image", "base64"}


def shrink(obj, key="", depth=0):
    """Keep scalars and small containers; drop plot payloads and long lists."""
    if isinstance(obj, dict):
        return {k: ("<dropped>" if k.lower() in DROP_KEYS or "plot" in k.lower() or "fig" in k.lower() else shrink(v, k, depth + 1))
                for k, v in obj.items()} if depth < 6 else f"<dict of {len(obj)} keys>"
    if isinstance(obj, (list, tuple)):
        if len(obj) > 30:
            return f"<list of {len(obj)}>"
        return [shrink(v, key, depth + 1) for v in obj]
    if isinstance(obj, str) and len(obj) > 600:
        return obj[:600] + f"... <{len(obj)} chars>"
    return obj


def metadata_columns(path: Path) -> dict:
    with open(path, newline="") as fh:
        reader = csv.reader(fh, delimiter="\t")
        header = next(reader)
        first = next(reader, [])
    return {"n_columns": len(header), "columns": header[:80], "first_row_sample": first[:12]}


def stream(sid: str, plan: dict) -> list:
    req = urllib.request.Request(
        acc.BASE + "/agent/execute",
        data=json.dumps({"session_id": sid, "plan": plan}).encode(),
        headers={"Authorization": f"Bearer {acc.TOKEN}", "Content-Type": "application/json"},
        method="POST",
    )
    events = []
    with urllib.request.urlopen(req, timeout=7200) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("data:"):
                try:
                    events.append(json.loads(line[5:].strip()))
                except json.JSONDecodeError:
                    pass
    return events


def run(plan_name: str, dataset: str) -> dict:
    fixture = json.loads((FIXTURES / f"{plan_name}.json").read_text())
    plan = {"query": fixture["paper"], "n_steps": len(fixture["steps"]), "steps": fixture["steps"]}
    status, sess = acc.call("POST", "/sessions", {"name": f"provenance-{plan_name}@{dataset}"})
    sid = (sess or {}).get("id")
    assert sid, (status, sess)
    uploads = []
    for rel, ftype in DATASETS[dataset]:
        path = SAMPLE / rel
        st = acc.upload(sid, path.name, path.read_bytes(), ftype)
        uploads.append({"file": rel, "type": ftype, "bytes": path.stat().st_size, "status": st})
    t0 = time.time()
    events = stream(sid, plan)
    by_step: dict = {}
    for ev in events:
        if ev.get("step_id"):
            by_step.setdefault(ev["step_id"], []).append(ev)
    rows = []
    for step in fixture["steps"]:
        evs = by_step.get(step["id"], [])
        last = next((e for e in reversed(evs) if e["event_type"] in ("step_complete", "step_error")), None)
        payload = shrink((last or {}).get("payload") or {})
        rows.append({
            "id": step["id"], "module": step["module"],
            "params_as_generated": step.get("params") or {},
            "depends_on": step.get("depends_on") or [],
            "outcome": (last or {}).get("event_type", "not reached"),
            "param_corrections": payload.get("param_corrections") if isinstance(payload, dict) else None,
            "param_repairs": payload.get("param_repairs") if isinstance(payload, dict) else None,
            "repair_attempted": payload.get("repair_attempted") if isinstance(payload, dict) else None,
            "skipped_reason": payload.get("reason") if isinstance(payload, dict) else None,
            "error": (payload.get("error") if isinstance(payload, dict) else None),
            "payload": payload,
        })
    final = next((e["payload"] for e in reversed(events) if e.get("event_type") == "complete"), None)
    md = next((SAMPLE / rel for rel, t in DATASETS[dataset] if t == "metadata"), None)
    out = {
        "plan": plan_name, "dataset": dataset, "date": time.strftime("%Y-%m-%d %H:%M:%S"),
        "fixture_note": fixture.get("note"), "n_steps": len(fixture["steps"]),
        "uploads": uploads, "metadata": metadata_columns(md) if md else None,
        "final": shrink(final), "elapsed_s": round(time.time() - t0, 1),
        "n_event_types": {t: sum(1 for e in events if e.get("event_type") == t) for t in sorted({e.get("event_type") for e in events})},
        "steps": rows,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{plan_name}@{dataset}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    done = sum(1 for r in rows if r["outcome"] == "step_complete")
    print(f"{plan_name}@{dataset}: {done}/{len(rows)} steps completed in {out['elapsed_s']} s", flush=True)
    return out


def main() -> None:
    pairs = sys.argv[1:] or ["huang2021_mbio@huang2021_261", "lloydprice2019_ibd@huang2021_261",
                             "zhou2019_prediabetes@huang2021_261", "shibl2025_oral_obesity@huang2021_261",
                             "lloydprice2019_ibd@hmp2_ibdmdb"]
    print("login:", acc.login(), flush=True)
    for pair in pairs:
        plan_name, dataset = pair.split("@")
        try:
            run(plan_name, dataset)
        except Exception as e:  # record and continue with the next pair
            print(f"{pair}: FAILED {type(e).__name__}: {str(e)[:300]}", flush=True)


if __name__ == "__main__":
    main()
