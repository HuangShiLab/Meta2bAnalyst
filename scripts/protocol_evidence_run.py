#!/usr/bin/env python3
"""Run the multi-omics protocol playbooks on real paired data and record evidence.

The unit tests prove the modules on synthetic data with planted truth; this
script is the other half of the evidence: the shipped sample tables run through
the playbooks with the production executor, and every step's status, wall time
and headline numbers are written to JSON so the run can be quoted and repeated.

* ``huang261`` -- Huang et al. 2021 mBio: 261 paired plaque samples, 38 subjects
  x up to 7 timepoints, both layers under the same sample ID.
* ``hmp2_paired`` -- HMP2 / IBDMDB (Lloyd-Price et al. 2019): 448 sample pairs
  from 106 participants whose MGX and MBX layers share no sample ID (paired by
  Participant ID + week).  The MetaPhlAn table holds every taxonomic rank
  (each rank sums to 100 %); only the species-level rows are used.

It must run inside the backend image (it imports the application and needs R
for the WGCNA / mixOmics engines):

    docker run --rm -v <repo>/backend/app:/app/app:ro -v <repo>/sample_data:/data:ro \\
        -v <repo>:/out -w /app meta2banalyst-backend:local \\
        python /out/scripts/protocol_evidence_run.py --sample-data /data --out /out/docs/validation/multiomics_protocol

Usage:
    python scripts/protocol_evidence_run.py --dataset huang261 --playbooks core
    python scripts/protocol_evidence_run.py --dataset hmp2_paired --playbooks core,prediction,subtyping
"""
import argparse
import asyncio
import importlib.metadata
import json
import platform
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pandas as pd

PLAYBOOKS = {
    "core": "multiomics_protocol_core",
    "prediction": "multiomics_protocol_prediction",
    "subtyping": "multiomics_protocol_subtyping",
    "knowledge": "multiomics_protocol_knowledge",
}
# result keys that hold tables or plot data rather than headline numbers
_SKIP_KEYS = {
    "plot_data", "data", "coordinates", "eigenvalues", "plots", "volcano_plot", "sample_diversity",
    "group_metadata", "comparisons", "recommended_test_results", "group_statistics", "cross", "sig",
    "results", "table", "tables", "pairs", "top_pairs", "rank_table", "loadings", "scores", "factors",
    "candidates", "experiments", "module_table", "features", "stability_matrix", "labels", "colors",
    "modules", "clusters", "consensus", "matrix", "linkage", "dendrogram", "mes", "eigengenes",
}
_MAX_HIGHLIGHTS = 80


def load_dataset(name: str, root: Path):
    """Return (microbiome features x samples, metabolome features x samples, metadata, mapping)."""
    if name == "huang261":
        base = root / "multi-omics"
        mb = pd.read_csv(base / "Matched_microbes_abd_261.tsv", sep="\t", index_col=0)
        mt = pd.read_csv(base / "Matched_metabolites_abd_261.txt", sep="\t", index_col=0)
        md = pd.read_csv(base / "Matched_metadata_261.tsv", sep="\t", index_col=0)
        mapping = {"group_column": "Group", "reference_group": "Low_bleeder",
                   "subject_column": "Host_ID", "time_column": "Timepoint"}
    elif name in ("hmp2_paired", "hmp2_92"):          # hmp2_92: the old (wrong) tag
        col = root / "collections" / "hmp2_ibdmdb_2019"
        meta = pd.read_csv(col / "data" / "hmp2_metadata_mgx_mbx.tsv", sep="\t").set_index("External ID")
        mgx = pd.read_csv(col / "hmp2_mgx_upload.tsv", sep="\t", index_col=0)
        mbx = pd.read_csv(col / "hmp2_mbx_upload.tsv", sep="\t", index_col=0)
        # MetaPhlAn lists every rank (kingdom ... species, each summing to 100 %):
        # keep the species-level rows so a sample totals 100 and is profiled once
        mgx = mgx[mgx.index.str.contains(r"\|s__")]
        mgx = mgx.loc[:, mgx.sum(axis=0) > 0]            # 11 samples profile nothing below kingdom
        keep = ["Participant ID", "week_num", "diagnosis", "consent_age", "sex", "race",
                "Antibiotics", "site_name"]
        meta = meta[keep]
        mgx_ids = [c for c in mgx.columns if c in meta.index]
        mbx_ids = [c for c in mbx.columns if c in meta.index]

        def key(ids):
            return set(zip(meta.loc[ids, "Participant ID"], meta.loc[ids, "week_num"]))

        both = key(mgx_ids) & key(mbx_ids)
        mgx_sel = [c for c in mgx_ids if (meta.at[c, "Participant ID"], meta.at[c, "week_num"]) in both]
        mbx_sel = [c for c in mbx_ids if (meta.at[c, "Participant ID"], meta.at[c, "week_num"]) in both]
        mb, mt = mgx[mgx_sel], mbx[mbx_sel]
        md = pd.concat([meta.loc[mgx_sel], meta.loc[mbx_sel]])
        # the layers must share no sample ID, otherwise the design-key pairing is not exercised
        assert not (set(mb.columns) & set(mt.columns)), "layers share sample IDs; the raw naming is lost"
        # 25 MGX samples share their Participant ID + week with another MGX sample
        # (technical replicates): the pairing drops those keys as ambiguous
        mapping = {"group_column": "diagnosis", "reference_group": "nonIBD",
                   "subject_column": "Participant ID", "time_column": "week_num",
                   "link_by": ["Participant ID", "week_num"]}
    else:
        raise SystemExit(f"unknown dataset {name!r}")
    return mb, mt, md, mapping


def _jsonable(x: Any) -> Any:
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.floating,)):
        v = float(x)
        return v if np.isfinite(v) else None
    if isinstance(x, (np.bool_,)):
        return bool(x)
    if isinstance(x, np.ndarray):
        return None if x.size > 12 else [_jsonable(v) for v in x.tolist()]
    if isinstance(x, (pd.Timestamp,)):
        return str(x)
    if isinstance(x, (list, tuple)):
        return None if len(x) > 12 else [_jsonable(v) for v in x]
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in list(x.items())[:12]} if len(x) <= 12 else {"_n_items": len(x)}
    if isinstance(x, float):
        return x if np.isfinite(x) else None
    if isinstance(x, (str, int, float, bool)) or x is None:
        return x
    return str(x)[:120]


def highlights(result: Dict[str, Any]) -> Dict[str, Any]:
    """Headline numbers: every scalar in a result's small nested dicts (statistics,
    pairing, parameters, summary ...), with tables and plot data left out."""
    out: Dict[str, Any] = {}

    def walk(obj: Any, prefix: str, depth: int) -> None:
        if len(out) >= _MAX_HIGHLIGHTS or depth > 3:
            return
        for key, val in obj.items():
            if key in _SKIP_KEYS or str(key).startswith("_"):
                continue
            name = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(val, dict):
                if len(val) <= 40:
                    walk(val, name, depth + 1)
            elif isinstance(val, (list, tuple)):
                if len(val) <= 8 and all(
                        isinstance(x, (int, float, str, bool, type(None))) for x in val):
                    out[name] = _jsonable(list(val))
            elif isinstance(val, (pd.DataFrame, pd.Series, np.ndarray)):
                out[name] = f"<{type(val).__name__} {getattr(val, 'shape', '')}>"
            else:
                out[name] = _jsonable(val)

    if isinstance(result, dict):
        walk(result, "", 0)
    return out


def _to_execution_plan(plan: Dict[str, Any]):
    from app.agent.planner import ExecutionPlan, PlanStep
    return ExecutionPlan(query=plan["query"], estimated_time="",
                         steps=[PlanStep(id=s["id"], module=s["module"], params=s["params"],
                                        depends_on=s["depends_on"], description=s["description"])
                                for s in plan["steps"]])


async def run_playbook(playbook_id: str, data, mapping, out_dir: Path, tag: str) -> Dict[str, Any]:
    from app.agent.executor import WorkflowExecutor
    from app.agent.playbooks import instantiate_playbook

    mb, mt, md = data
    instantiated = instantiate_playbook(playbook_id, md, column_mapping=mapping or None)
    plan = instantiated["plan"]
    plan_steps = list(plan["steps"])
    record: Dict[str, Any] = {
        "playbook": playbook_id, "dataset": tag, "n_planned_steps": len(plan["steps"]),
        "step_order": [s["id"] for s in plan_steps],
        "resolved_roles": {k: v for k, v in instantiated.get("resolved_roles", {}).items()},
        "skipped_steps": instantiated.get("skipped_steps", []),
        "notes": instantiated.get("notes", []),
        "steps": [],
    }
    executor = WorkflowExecutor(session_id=f"evidence-{tag}")
    executor.set_session_data(mb, mt, md)
    # the executor yields a step's start and completion events together, so time
    # the step function itself
    times: Dict[str, float] = {}
    original = executor._execute_step

    async def timed(step, **kw):
        t0 = time.perf_counter()
        try:
            return await original(step, **kw)
        finally:
            times[step.id] = round(time.perf_counter() - t0, 2)

    executor._execute_step = timed
    async for ev in executor.execute(_to_execution_plan(plan)):
        d = ev.to_dict()
        kind = d.get("event_type")
        if kind in ("step_complete", "step_error", "step_skipped"):
            payload = d.get("payload") or {}
            entry = {
                "step": ev.step_id,
                "module": payload.get("module") or executor.step_modules.get(ev.step_id),
                "status": {"step_complete": "completed", "step_error": "failed",
                           "step_skipped": "skipped"}[kind],
                "seconds": times.get(ev.step_id),
            }
            if kind == "step_error":
                entry["error"] = str(payload.get("error"))[:600]
            elif ev.step_id in executor.state:
                res = executor.state[ev.step_id]
                entry["highlights"] = highlights(res if isinstance(res, dict) else {})
            record["steps"].append(entry)
    record["summary"] = {
        "planned": len(plan["steps"]),
        "completed": sum(1 for s in record["steps"] if s["status"] == "completed"),
        "failed": sum(1 for s in record["steps"] if s["status"] == "failed"),
        "skipped": sum(1 for s in record["steps"] if s["status"] == "skipped"),
        "executor_completed": sorted(executor.completed_steps),
        "executor_failed": sorted(executor.failed_steps),
    }
    record["total_seconds"] = round(sum(s["seconds"] or 0 for s in record["steps"]), 1)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{tag}_{playbook_id.replace('multiomics_protocol_', '')}.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=1, default=str) + "\n")
    return record


def environment_info(datasets: List[str], playbooks: List[str]) -> Dict[str, Any]:
    """What the run executed in, so a quoted number can be tied to an environment."""
    info: Dict[str, Any] = {
        "started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "datasets": datasets,
        "playbooks": playbooks,
    }
    for pkg in ("mofapy2", "numpy", "scipy", "scikit-learn", "scikit-bio", "statsmodels", "rpy2"):
        try:
            info[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            info[pkg] = None
    try:
        import rpy2.robjects as ro
        info["R"] = str(ro.r("R.version.string")[0])
        info["WGCNA"] = str(ro.r('tryCatch(as.character(packageVersion("WGCNA")), error=function(e) NA)')[0])
        info["mixOmics"] = str(ro.r('tryCatch(as.character(packageVersion("mixOmics")), error=function(e) NA)')[0])
    except Exception as e:                                   # pragma: no cover - no R in the image
        info["R"] = f"unavailable ({e})"
    return info


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", default="huang261,hmp2_paired")
    ap.add_argument("--playbooks", default="core")
    ap.add_argument("--sample-data", required=True, help="the repository's sample_data/ directory")
    ap.add_argument("--out", required=True, help="directory for the JSON records")
    args = ap.parse_args()

    from app.config import settings
    settings.UPLOAD_DIR = tempfile.mkdtemp(prefix="m2b-evidence-")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    datasets = [d.strip() for d in args.dataset.split(",") if d.strip()]
    playbooks = [p.strip() for p in args.playbooks.split(",") if p.strip()]
    (out_dir / "run_info.json").write_text(
        json.dumps(environment_info(datasets, playbooks), ensure_ascii=False, indent=1) + "\n")
    failures = 0
    for dataset in datasets:
        mb, mt, md, mapping = load_dataset(dataset, Path(args.sample_data))
        shared = len(set(mb.columns) & set(mt.columns))
        subj = mapping.get("subject_column")
        n_subj = int(md[subj].nunique()) if subj and subj in md.columns else None
        print(f"\n=== {dataset}: microbiome {mb.shape[0]} x {mb.shape[1]}, metabolome {mt.shape[0]} x "
              f"{mt.shape[1]}, metadata {md.shape[0]} rows x {md.shape[1]} cols, shared sample IDs: {shared}, "
              f"subjects: {n_subj}", flush=True)
        for short in playbooks:
            playbook = PLAYBOOKS[short]
            t0 = time.perf_counter()
            record = asyncio.run(run_playbook(playbook, (mb, mt, md), mapping, out_dir, dataset))
            wall = round(time.perf_counter() - t0, 1)
            print(f"--- {playbook}: planned {record['n_planned_steps']} steps | {record.get('summary')} | "
                  f"{wall} s", flush=True)
            for note in record["notes"]:
                print(f"    note: {note}", flush=True)
            order = {sid: i for i, sid in enumerate(record["step_order"])}
            for s in sorted(record["steps"], key=lambda s: order.get(s["step"], 999)):
                flag = "" if s["status"] == "completed" else f"  <-- {s['status']}: {s.get('error', '')}"
                hl = s.get("highlights") or {}
                shown = {k.split(".")[-1]: v for k, v in hl.items()
                         if k.split(".")[-1] in ("engine", "n_samples", "n_common_samples", "n_paired",
                                                 "r_squared", "pvalue", "correlation", "n_significant_fdr",
                                                 "n_significant_pairs", "best_strategy", "stability_jaccard_mean",
                                                 "n_clusters", "n_modules", "n_candidates", "permutation_scheme",
                                                 "n_pairs")
                         and "." in k and not k.startswith(("subject_collapse.", "repeated_measures."))}
                rec = (" | per subject: %s rows" % hl["subject_collapse.n_units"]) if "subject_collapse.n_units" in hl \
                    else (" | NOT merged: samples not independent" if "repeated_measures.n_subjects" in hl else "")
                print(f"    {s["step"]:32s} {str(s["module"]):26s} {s["status"]:9s} {str(s["seconds"]):>7s} "
                      f"{json.dumps(shown, ensure_ascii=False, default=str)[:200]}{rec}{flag}", flush=True)
                if s["status"] == "failed":
                    failures += 1
    print(f"\nfailed steps: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
