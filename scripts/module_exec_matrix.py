"""Full executor smoke matrix: run EVERY registered agent module once on a
shared synthetic dataset. Classifies each outcome as complete / honest
(data-precondition rejection) / error. Dev/QA tool, kept for repeatability."""
import json
import time
import traceback

import numpy as np
import pandas as pd

from app.agent.executor import WorkflowExecutor
from app.agent.module_registry import MODULE_REGISTRY
from app.agent.planner import ExecutionPlan, PlanStep

# ── shared synthetic data: 24 samples, subject x site x timepoint x group ──
rng = np.random.default_rng(42)
N = 24
samples = [f"S{i}" for i in range(N)]
mb = pd.DataFrame(rng.poisson(10, (40, N)).astype(float),
                  index=[f"g__Genus{i}" for i in range(40)], columns=samples)
met = pd.DataFrame(rng.lognormal(5, 0.6, (30, N)).astype(float),
                   index=[f"Met{i}" for i in range(30)], columns=samples)
# Plant structure the statistical modules can find:
# - Group is a SUBJECT-level trait (H0-H5 High, H6-H11 Low) so subject-level
#   alignment (drop_duplicates on Host_ID) still sees two levels;
# - g__Genus0 is High-enriched and g__Genus1 Low-enriched (dysbiosis index);
# - g__Genus5/g__Genus6 are sparse subsets (enterotype/JSD structure);
# - metabolite Met0 tracks the microbiome (cross-omics).
# 24 samples = 12 subjects x 2 paired draws: every subject contributes one
# (gut, DAY0, t=0) and one (oral, DAY14, t=14) sample; Group is subject-level.
hosts = [f"H{i % 12}" for i in range(N)]
site_of = ["gut"] * 12 + ["oral"] * 12
tp_of = ["DAY0"] * 12 + ["DAY14"] * 12
group_of = ["High_bleeder" if int(h[1:]) < 6 else "Low_bleeder" for h in hosts]
mb = pd.DataFrame(rng.poisson(10, (40, N)).astype(float),
                  index=[f"g__Genus{i}" for i in range(40)], columns=samples)
mb.loc["g__Genus0"] = np.where(np.array(group_of) == "High_bleeder",
                               30 + rng.normal(0, 4, N), 8 + rng.normal(0, 3, N))
mb.loc["g__Genus1"] = np.where(np.array(group_of) == "High_bleeder",
                               8 + rng.normal(0, 3, N), 30 + rng.normal(0, 4, N))
sparse_hi = rng.random(N) < 0.4
sparse_lo = ~sparse_hi
mb.loc["g__Genus5"] = np.where(sparse_hi, 40 + rng.normal(0, 5, N), 0.5)
mb.loc["g__Genus6"] = np.where(sparse_lo, 40 + rng.normal(0, 5, N), 0.5)
met = pd.DataFrame(rng.lognormal(5, 0.6, (30, N)).astype(float),
                   index=[f"Met{i}" for i in range(30)], columns=samples)
met.loc["Met0"] = 40 + 1.2 * mb.loc["g__Genus0"].values + rng.normal(0, 3, N)
md = pd.DataFrame({
    "Host_ID": hosts,
    "Site": site_of,
    "Timepoint": tp_of,
    "Group": group_of,
    "batch": ["b1" if i % 2 == 0 else "b2" for i in range(N)],
    "time_num": [0.0] * 12 + [14.0] * 12,
    "phenotype": (1.2 * met.loc["Met0"].values + rng.normal(0, 2, N)).tolist(),
}, index=samples)

# ── per-module parameter presets (only non-trivial ones) ──
BASE = {
    "group_column": "Group", "subject_column": "Host_ID",
    "time_column": "Timepoint", "batch_column": "batch", "site_column": "Site",
    "case_group": "High_bleeder", "reference_group": "Low_bleeder",
    "outcome_column": "phenotype", "n_permutations": 99, "n_perm": 99,
}
OVERRIDES = {
    "metabolome_pca": {"data_type": "metabolome", "scaling": "pareto"},
    "metabolome_alpha": {"data_type": "metabolome"},
    "metabolome_marker": {"data_type": "metabolome"},
    "metabolome_plsda": {"data_type": "metabolome"},
    "opls_da": {"group_column": "Group", "scaling": "pareto"},
    "gbdt_interaction": {"site_a": "gut", "site_b": "oral",
                         "site_column": "Site", "subject_column": "Host_ID",
                         "top_features_per_site": 3, "max_interactions": 4,
                         "cv_folds": 3, "n_repeats": 2, "n_targets": 3},
    "cross_omics_gbdt": {"n_bootstrap": 2, "cv_folds": 3, "n_targets": 3},
    "cross_site_permanova": {"n_permutations": 99, "max_features_per_site": 8},
    "mefisto": {"time_column": "time_num", "subject_column": "Host_ID", "n_components": 2},
    "batch_correction": {"method": "median"},
    "mofa": {"n_factors": 2},
    "diablo": {"n_components": 2},
    "o2pls": {"n_components": 2},
    "rgcca": {"n_components": 2},
    "sparse_cca": {"n_components": 2},
    "enterotype": {"k_max": 3},
    "random_forest": {"n_estimators": 40},
    "pathway_kegg": {},
    "maaslin3": {},
    "ancom_bc": {"group_column": "Group"},
    "paired_differential_test": {"group_column": "Timepoint", "subject_column": "Host_ID"},
    "wgcna": {},
    "mmvec": {"n_epochs": 20},
    "upset": {"group_column": "Site"},
    "icc_stability": {"subject_column": "Host_ID"},
    "dmi": {"subject_column": "Host_ID"},
    "source_tracking": {"group_column": "Site"},
    "bidirectional_mediation": {"outcome_column": "phenotype", "n_bootstrap": 100},
    "causal_effect": {"treatment_column": "Group", "outcome_column": "phenotype"},
    "power_analysis": {"effect_size": 0.8, "alpha": 0.05, "power": 0.8},
    "spatial_gradient": {"site_column": "Site"},
    "batch_correction": {"batch_column": "batch"},
    # eight-step protocol modules (2026-12 round); the rest run on BASE params
    "omics_qc": {"n_permutations": 99},
    "layer_association": {"n_permutations": 99, "n_repeats": 2},
    "partial_mantel": {"n_permutations": 99},
    "halla": {"n_permutations": 50},
    "spls": {"n_components": 2},
    "integration_strategy": {"n_repeats": 2},
    # knowledge_linked_association needs a user link table: an honest
    # data-precondition rejection is the expected outcome here
    "knowledge_linked_association": {},
}
# modules known to be slow (embedded R / heavy iterative fitting)
SLOW = {"ancom_bc", "aldex2", "maaslin3", "songbird", "diablo", "mofa",
        "o2pls", "rgcca", "spiec_easi", "unifrac", "mmvec", "pathway_kegg",
        "functional_prediction", "wgcna", "random_forest", "network_sparcc",
        "spls", "melonnpan", "snf", "icluster", "integration_strategy"}


def _extract_engine(payload):
    """Pull the implementation-engine disclosure out of a step_complete
    payload (statistics.engine / statistics.r_engine_used / r_engine_used)."""
    if not isinstance(payload, dict):
        return None
    for src in (payload.get("summary"), payload):
        if isinstance(src, dict):
            stats = src.get("statistics")
            if isinstance(stats, dict):
                for k in ("engine", "r_engine_used"):
                    if k in stats:
                        return str(stats[k])
            for k in ("r_engine_used", "engine"):
                if k in src:
                    return str(src[k])
    return None


def run_module(name):
    spec = MODULE_REGISTRY[name]
    params = dict(BASE)
    params.update(OVERRIDES.get(name, {}))
    params = {k: v for k, v in params.items() if v is not None}
    executor = WorkflowExecutor(session_id="smoke-matrix")
    executor.set_session_data(mb, met, md)
    plan = ExecutionPlan(query="smoke", steps=[
        PlanStep(id="s1", module=name, params=params, depends_on=[])])
    t0 = time.time()
    status, error, engine = "unknown", "", None
    try:
        for ev in executor.execute(plan, blocking_validation=False) if False else _drive(executor, plan):
            if ev.step_id == "s1":
                if ev.event_type == "step_complete":
                    status = "complete"
                    engine = _extract_engine(ev.payload)
                elif ev.event_type == "step_error":
                    status = "error"
                    error = str((ev.payload or {}).get("error", ""))[:220]
                elif ev.event_type == "step_skipped":
                    status = "skipped"
                    error = str((ev.payload or {}).get("reason", ""))[:220]
    except Exception as e:  # noqa: BLE001
        status, error = "exception", f"{type(e).__name__}: {str(e)[:180]}"
    if status == "complete":
        # the event payload carries a summary only; the result itself holds the
        # engine disclosure (top level, under provenance, or in statistics)
        res = executor.state.get("s1")
        if isinstance(res, dict):
            stats = res.get("statistics") if isinstance(res.get("statistics"), dict) else {}
            prov = res.get("provenance") if isinstance(res.get("provenance"), dict) else {}
            engine = res.get("engine") or prov.get("engine") or stats.get("engine") or engine
    return {"module": name, "status": status, "elapsed": round(time.time() - t0, 1),
            "error": error, "engine": str(engine) if engine else None}


def _drive(executor, plan):
    # executor.execute is an async generator; drive it synchronously
    import asyncio

    async def _collect():
        return [ev async for ev in executor.execute(plan)]

    return asyncio.run(_collect())


def main():
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "--only-errors":
        # decisive serial main-thread rerun of failed modules: rpy2's
        # conversion rules live in a contextvars.ContextVar and die in
        # worker threads, so thread-pool failures are NOT evidence.
        prev = json.load(open("/tmp/module_smoke.json"))
        errs = [r["module"] for r in prev if r["status"] != "complete"]
        out = []
        for i, n in enumerate(errs):
            try:
                out.append(run_module(n))
            except Exception as e:  # noqa: BLE001
                out.append({"module": n, "status": "exception",
                            "elapsed": 0, "error": f"{type(e).__name__}: {str(e)[:140]}"})
            print(f"...{i+1}/{len(errs)} {n}: {out[-1]['status']}", flush=True)
        json.dump(out, open("/tmp/module_smoke_serial.json", "w"), indent=1, ensure_ascii=False)
        by = {}
        for r in out:
            by[r["status"]] = by.get(r["status"], 0) + 1
        print("STATS:", by)
        print("\n-- still failing --")
        for r in out:
            if r["status"] != "complete":
                print(f"{r['module']:<26} {r['status']:<10} {r['elapsed']:>6}s  {r['error'][:130]}")
        return

    # rpy2's embedded R is NOT thread-safe.  Running the matrix with a thread
    # pool crashed the interpreter (R_Reprotect fatal error, "unable to
    # initialize the JIT") because several services entered R without the
    # shared lock; every in-process R entry point now takes
    # r_analysis.R_LOCK (with_r_lock; tests/test_r_lock.py).  The matrix still
    # runs every module serially in the main thread: one module's failure must
    # not be able to take the others down, and the R-backed engines that live
    # in child processes (WGCNA, mixOmics) do not share this R session at all.
    import os
    names = list(MODULE_REGISTRY)
    t0 = time.time()
    out = []
    for i, n in enumerate(sorted(names)):
        try:
            out.append(run_module(n))
        except Exception as e:  # noqa: BLE001
            out.append({"module": n, "status": "exception", "elapsed": 0,
                        "error": f"{type(e).__name__}: {str(e)[:180]}"})
        print(f"...{i + 1}/{len(names)} {n}: {out[-1]['status']} ({out[-1]['elapsed']}s)", flush=True)
    out.sort(key=lambda d: d["module"])
    json.dump(out, open(os.environ.get("MATRIX_OUT", "/tmp/module_smoke.json"), "w"), indent=1, ensure_ascii=False)
    by = {}
    for r in out:
        by[r["status"]] = by.get(r["status"], 0) + 1
    print("STATS:", by, f"| total {round(time.time()-t0,1)}s")
    print("\n-- errors --")
    for r in out:
        if r["status"] != "complete":
            print(f"{r['module']:<26} {r['status']:<10} {r['elapsed']:>6}s  {r['error'][:120]}")


if __name__ == "__main__":
    main()
