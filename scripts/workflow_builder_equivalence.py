#!/usr/bin/env python3
"""Workflow Builder round trip: a saved workflow is the plan it came from.

The builder has no language model and no planner: a user assembles modules on
a canvas and the page saves, lists and loads the result through /workflows.
This script measures what that round trip preserves. For every playbook that
can be instantiated on a demo session:

  1. the playbook is instantiated through the API, giving a plan P;
  2. P is saved as a workflow template and loaded back, giving P';
  3. P is executed twice and P' once through /agent/execute (SSE) and every
     step's module, outcome and headline statistics are compared. Running P
     twice separates what the round trip changes from what the engine itself
     does not reproduce between two identical runs.

It also checks that the save endpoint refuses what the builder could never
run: a module the platform does not have, and a dependency on a missing step.

    M2B_BASE_URL=http://localhost:8080 python3 scripts/workflow_builder_equivalence.py --out results.json
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BASE = os.environ.get("M2B_BASE_URL", "http://localhost:8080").rstrip("/")
API = BASE + "/api/v1"
REPO = Path(__file__).resolve().parents[1]
SAMPLE = REPO / "sample_data"
TOKEN: Optional[str] = None
NON_JSON = [0]  # SSE frames the browser could not parse

PLAYBOOKS = [
    "case_control_16s", "case_control_shotgun", "metabolome_case_control",
    "longitudinal_multiomics", "multiomics_protocol_core", "multiomics_protocol_prediction",
    "multiomics_protocol_subtyping", "multiomics_protocol_knowledge", "paired_intervention_16s",
]
SESSIONS = {
    # the multi-omics demo (Huang 2021: genus table, metabolites, 19-column metadata)
    "multi-omics": ("multi-omics", [
        ("Matched_microbes_abd_261.tsv", "microbiome"),
        ("Matched_metabolites_abd_261.txt", "metabolome"),
        ("Matched_metadata_261.tsv", "metadata"),
    ]),
}


def call(method: str, path: str, payload: Optional[Dict[str, Any]] = None, timeout: int = 1800) -> Tuple[int, Any]:
    headers = {"Authorization": f"Bearer {TOKEN}"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, _json(r.read())
    except urllib.error.HTTPError as e:
        return e.code, _json(e.read())


def _json(body: bytes) -> Any:
    try:
        return json.loads(body.decode())
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}  # 204 No Content and the like


def upload(session_id: str, path: Path, file_type: str) -> int:
    body = io.BytesIO()
    boundary = "----wfroundtrip"
    body.write(f'--{boundary}\r\nContent-Disposition: form-data; name="file_type"\r\n\r\n{file_type}\r\n'.encode())
    body.write(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
               f"Content-Type: application/octet-stream\r\n\r\n".encode())
    body.write(path.read_bytes())
    body.write(f"\r\n--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        f"{API}/sessions/{session_id}/upload", data=body.getvalue(), method="POST",
        headers={"Authorization": f"Bearer {TOKEN}",
                 "Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req, timeout=600) as r:
        return r.status


def execute(session_id: str, plan: Dict[str, Any], query: str) -> List[Dict[str, Any]]:
    """Run a plan through the SSE endpoint and return its parsed events."""
    req = urllib.request.Request(
        f"{API}/agent/execute", method="POST",
        data=json.dumps({"session_id": session_id, "query": query, "plan": plan}).encode(),
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
    )
    events: List[Dict[str, Any]] = []
    non_json = 0
    with urllib.request.urlopen(req, timeout=3600) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data: "):
                continue
            try:
                # parse the way a browser does: NaN and Infinity are not JSON
                events.append(json.loads(line[6:], parse_constant=_not_json))
            except json.JSONDecodeError:
                non_json += 1  # what the page's JSON.parse would refuse and drop
    NON_JSON[0] += non_json
    return events


def _not_json(constant: str) -> Any:
    raise json.JSONDecodeError(f"{constant} is not JSON", "", 0)


def step_view(events: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """One record per step: module, outcome and the statistics it reported."""
    out: Dict[str, Dict[str, Any]] = {}
    for e in events:
        if e.get("event_type") not in ("step_complete", "step_error", "step_skipped"):
            continue
        payload = e.get("payload") or {}
        stats = ((payload.get("summary") or {}).get("statistics")
                 if isinstance(payload.get("summary"), dict) else None)
        out[e["step_id"]] = {
            "module": payload.get("module"),
            "outcome": e["event_type"],
            "error": (payload.get("error") or "")[:300] or None,
            "statistics": stats,
        }
    return out


def same_statistics(a: Any, b: Any) -> Tuple[bool, float]:
    """Equal structure and values, floats to the last bit (returns max relative difference)."""
    worst = 0.0

    def walk(x, y):
        nonlocal worst
        if isinstance(x, bool) or isinstance(y, bool) or x is None or y is None:
            return x is y or x == y
        if isinstance(x, (int, float)) and isinstance(y, (int, float)):
            if x != x and y != y:
                return True  # NaN == NaN: an empty cell in an ANOVA table
            if x != y:
                worst = max(worst, abs(x - y) / max(1.0, abs(x), abs(y)))
            return x == y
        if isinstance(x, dict) and isinstance(y, dict):
            return x.keys() == y.keys() and all(walk(x[k], y[k]) for k in x)
        if isinstance(x, list) and isinstance(y, list):
            return len(x) == len(y) and all(map(walk, x, y))
        return x == y

    return bool(walk(a, b)), worst


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--keep", action="store_true", help="keep the sessions and templates it creates")
    args = ap.parse_args()

    global TOKEN
    status, auth = call("POST", "/auth/login", {"username": "student01", "password": "Meta2b-2026"})
    if status != 200 or not (auth or {}).get("token"):
        print("login failed:", status, auth)
        return 2
    TOKEN = auth["token"]

    report: Dict[str, Any] = {"base_url": BASE, "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                              "sessions": {}, "round_trips": [], "refusals": []}
    made_sessions, made_templates = [], []

    # ── what the save endpoint refuses ──
    for name, plan, expect in [
        ("unknown module", {"steps": [{"id": "s1", "module": "no_such_module_xyz", "params": {}, "depends_on": []}]}, 422),
        ("dangling dependency", {"steps": [{"id": "s1", "module": "permanova", "params": {}, "depends_on": ["ghost"]}]}, 422),
        ("empty workflow", {"steps": []}, 422),
    ]:
        st, resp = call("POST", "/workflows", {"name": f"wf-refusal-{uuid.uuid4().hex[:8]}", "plan": plan})
        report["refusals"].append({"case": name, "status": st, "expected": expect,
                                   "detail": str(resp.get("detail", ""))[:200] if isinstance(resp, dict) else "",
                                   "ok": st == expect})

    # ── round trips ──
    for dataset, (folder, files) in SESSIONS.items():
        st, sess = call("POST", "/sessions", {"name": f"wf-roundtrip-{dataset}"})
        sid = sess["id"]
        made_sessions.append(sid)
        for fname, ftype in files:
            upload(sid, SAMPLE / folder / fname, ftype)
        report["sessions"][dataset] = {"id": sid, "files": [f for f, _ in files]}

        for pid in PLAYBOOKS:
            row: Dict[str, Any] = {"playbook": pid, "dataset": dataset}
            st, inst = call("POST", f"/agent/playbooks/{pid}/instantiate", {"session_id": sid})
            row["instantiate_status"] = st
            if st != 200:
                row["outcome"] = "not instantiable on this dataset"
                row["detail"] = str(inst.get("detail", ""))[:300] if isinstance(inst, dict) else ""
                report["round_trips"].append(row)
                print(f"{pid:34s} instantiate {st}: {row['detail'][:90]}")
                continue
            plan = inst["plan"]
            row["n_steps"] = len(plan["steps"])
            row["modules"] = [s["module"] for s in plan["steps"]]
            row["corrections"] = inst.get("corrections") or []

            # save as a workflow template exactly as the builder does, then load it back
            layout = [{"id": s["id"], "x": 80 + 220 * i, "y": 120} for i, s in enumerate(plan["steps"])]
            name = f"wf-roundtrip-{pid}-{uuid.uuid4().hex[:6]}"
            st, saved = call("POST", "/workflows", {"name": name, "description": "round trip", "plan": plan, "layout": layout})
            row["save_status"] = st
            if st != 200:
                row["outcome"] = "save failed"
                row["detail"] = str(saved.get("detail", ""))[:300] if isinstance(saved, dict) else ""
                report["round_trips"].append(row)
                continue
            made_templates.append(saved["id"])
            st, loaded = call("GET", f"/workflows/{saved['id']}")
            row["plan_identical_after_round_trip"] = bool(st == 200 and loaded.get("plan") == plan)
            row["layout_identical_after_round_trip"] = bool(loaded.get("layout") == layout)

            # execute the plan twice as the playbook produced it, once as it came back
            runs = {}
            for label, run_plan in (("direct_a", plan), ("direct_b", plan), ("reloaded", loaded["plan"])):
                t0 = time.time()
                runs[label] = step_view(execute(sid, run_plan, plan.get("query", "")))
                row[f"{label}_seconds"] = round(time.time() - t0, 1)
            direct, reloaded = runs["direct_a"], runs["reloaded"]
            row["direct_steps"], row["reloaded_steps"] = direct, reloaded

            def compare(a: Dict[str, Dict[str, Any]], b: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
                same_outline = a.keys() == b.keys() and all(
                    a[k]["module"] == b[k]["module"] and a[k]["outcome"] == b[k]["outcome"] for k in a)
                differing, worst, compared = [], 0.0, 0
                for k in a:
                    if a[k]["outcome"] == "step_complete" and b.get(k, {}).get("outcome") == "step_complete":
                        ok, rel = same_statistics(a[k]["statistics"], b[k]["statistics"])
                        compared += 1
                        if not ok:
                            differing.append({"step": k, "module": a[k]["module"], "max_relative_difference": rel})
                            worst = max(worst, rel)
                return {"same_steps_and_outcomes": same_outline, "statistics_compared_steps": compared,
                        "statistics_identical": same_outline and not differing, "max_relative_difference": worst,
                        "differing_steps": differing}

            row["engine_repeat"] = compare(runs["direct_a"], runs["direct_b"])
            row["round_trip"] = compare(runs["direct_a"], runs["reloaded"])
            row["same_steps_and_outcomes"] = row["round_trip"]["same_steps_and_outcomes"]
            row["statistics_compared_steps"] = row["round_trip"]["statistics_compared_steps"]
            row["statistics_identical"] = row["round_trip"]["statistics_identical"]
            row["statistics_max_relative_difference"] = row["round_trip"]["max_relative_difference"]
            row["outcomes"] = {k: v["outcome"] for k, v in direct.items()}
            row["outcome"] = ("identical" if row["same_steps_and_outcomes"] and row["statistics_identical"]
                              and row["plan_identical_after_round_trip"] else "DIFFERENT")
            report["round_trips"].append(row)
            print(f"{pid:34s} steps={row['n_steps']:2d} plan_identical={row['plan_identical_after_round_trip']} "
                  f"outcomes={row['same_steps_and_outcomes']} stats: repeat={row['engine_repeat']['statistics_identical']} "
                  f"round_trip={row['statistics_identical']} "
                  f"differing={[d['step'] for d in row['round_trip']['differing_steps']]} "
                  f"({row['direct_a_seconds']}s + {row['direct_b_seconds']}s + {row['reloaded_seconds']}s)", flush=True)

    trips = [r for r in report["round_trips"] if r.get("outcome") in ("identical", "DIFFERENT")]
    differing = {d["module"] for r in trips for d in r["round_trip"]["differing_steps"]}
    report["summary"] = {
        "playbooks_tried": len(report["round_trips"]),
        "round_trips_executed": len(trips),
        "plans_identical_after_round_trip": sum(1 for r in trips if r.get("plan_identical_after_round_trip")),
        "layouts_identical_after_round_trip": sum(1 for r in trips if r.get("layout_identical_after_round_trip")),
        "steps_executed_per_run": sum(r.get("n_steps", 0) for r in trips),
        "statistics_compared_steps": sum(r.get("statistics_compared_steps", 0) for r in trips),
        "runs_identical_between_engine_repeats": sum(1 for r in trips if r["engine_repeat"]["statistics_identical"]),
        "runs_identical_after_round_trip": sum(1 for r in trips if r["statistics_identical"]),
        "identical": sum(1 for r in trips if r["outcome"] == "identical"),
        "modules_whose_statistics_differ_between_identical_runs": sorted(differing),
        "max_relative_difference": max((r.get("statistics_max_relative_difference", 0.0) for r in trips), default=0.0),
        "not_instantiable": [r["playbook"] for r in report["round_trips"] if r.get("outcome") == "not instantiable on this dataset"],
        "refusals_all_as_expected": all(r["ok"] for r in report["refusals"]),
        "sse_frames_the_browser_cannot_parse": NON_JSON[0],
    }
    report["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")

    Path(args.out).write_text(json.dumps(report, indent=1, ensure_ascii=False))

    if not args.keep:
        for tid in made_templates:
            call("DELETE", f"/workflows/{tid}")
        for sid in made_sessions:
            call("DELETE", f"/sessions/{sid}")

    print(json.dumps(report["summary"], indent=1))
    # the round trip is what is under test: it must change nothing that the engine itself reproduces
    consistent = all(r["round_trip"]["statistics_identical"] or not r["engine_repeat"]["statistics_identical"]
                     for r in trips)
    return (0 if report["summary"]["plans_identical_after_round_trip"] == len(trips) and consistent
            and NON_JSON[0] == 0 else 1)


if __name__ == "__main__":
    sys.exit(main())
