"""Platform PERMANOVA on the IBD cohort with the subject column named by hand
(one parameter corrected; reported as a corrected run, not as the plan's output)."""
import json, sys
from pathlib import Path
sys.path.insert(0, "/Users/macstudio/Downloads/meta2banalyst/scripts")
import paper_plan_provenance as ppp

acc = ppp.acc
print("login:", acc.login())
status, sess = acc.call("POST", "/sessions", {"name": "provenance-lloydprice2019_ibd@hmp2_ibdmdb-permanova-corrected"})
sid = sess["id"]
for rel, ftype in ppp.DATASETS["hmp2_ibdmdb"]:
    path = ppp.SAMPLE / rel
    acc.upload(sid, path.name, path.read_bytes(), ftype)
steps = [
    {"id": "step1_validate", "module": "data_validator", "params": {}, "depends_on": []},
    {"id": "step7_permanova_mb", "module": "permanova", "depends_on": ["step1_validate"],
     "params": {"group_column": "diagnosis", "distance_metric": "braycurtis", "data_type": "microbiome", "subject_column": "Participant ID"}},
    {"id": "step10_permanova_mbx", "module": "permanova", "depends_on": ["step1_validate"],
     "params": {"group_column": "diagnosis", "distance_metric": "euclidean", "data_type": "metabolome", "subject_column": "Participant ID"}},
]
events = ppp.stream(sid, {"query": "corrected PERMANOVA steps of lloydprice2019_ibd", "n_steps": len(steps), "steps": steps})
out = {"note": "the two PERMANOVA steps of the frozen IBD plan with one parameter set by hand (subject_column 'Participant ID' instead of the unresolved 'subject'); everything else as generated", "steps": []}
for s in steps[1:]:
    last = next((e for e in reversed(events) if e.get("step_id") == s["id"] and e["event_type"] in ("step_complete", "step_error")), {})
    out["steps"].append({"id": s["id"], "module": s["module"], "params": s["params"], "outcome": last.get("event_type"),
                         "param_corrections": (last.get("payload") or {}).get("param_corrections"), "summary": ppp.shrink((last.get("payload") or {}).get("summary")),
                         "error": (last.get("payload") or {}).get("error")})
ppp.OUT.mkdir(parents=True, exist_ok=True)
(ppp.OUT / "lloydprice2019_ibd@hmp2_ibdmdb_permanova_corrected.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str))
print(json.dumps(out, ensure_ascii=False, indent=1, default=str)[:2500])
