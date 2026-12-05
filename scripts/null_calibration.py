"""Null-calibration study for four inferential modules (manuscript R5).

Simulates under the null (no true association / no true effect) or under
a planted effect (coverage), calling the REAL service functions, and
reports type-I error / FDR / KS uniformity / interval coverage.
Output: /paper_results/null_calibration.json  (frozen evidence).
"""
import json
import os
import sys
import time

RESULTS_DIR = os.environ.get("PAPER_RESULTS", "/paper_results")

import numpy as np
import pandas as pd
from scipy import stats

sys.path.insert(0, os.environ.get("BACKEND_ROOT", "/app"))
from app.services.differential_prevalence import run_differential_prevalence  # noqa: E402
from app.services.metabolite_enrichment import (  # noqa: E402
    run_metabolite_class_enrichment)
from app.services.envfit import run_envfit  # noqa: E402
from app.services.causal_effect import run_causal_effect  # noqa: E402

OUT = {}
rng_global = np.random.default_rng(20261205)


def ks_uniform(pvals):
    if len(pvals) < 5:
        return {"D": None, "p": None}
    r = stats.kstest(pvals, "uniform")
    return {"D": round(float(r.statistic), 4), "p": round(float(r.pvalue), 4)}


# ── A. differential_prevalence: null type-I + uniformity ─────────────────
t0 = time.time()
N_FEAT, N_PER_GROUP, REPS = 30, 20, 200
prevs = np.linspace(0.1, 0.9, N_FEAT)
p_null, q_reject_any = [], 0
for rep in range(REPS):
    rng = np.random.default_rng(7000 + rep)
    det = rng.random((N_FEAT, 2 * N_PER_GROUP)) < np.repeat(
        prevs[:, None], 2 * N_PER_GROUP, axis=1)
    df = pd.DataFrame(det.astype(float),
                      index=[f"f{i}" for i in range(N_FEAT)],
                      columns=[f"s{j}" for j in range(2 * N_PER_GROUP)])
    meta = pd.DataFrame({"grp": ["A"] * N_PER_GROUP + ["B"] * N_PER_GROUP},
                        index=df.columns)
    res = run_differential_prevalence(df, meta, group_column="grp",
                                      n_draws=4000, random_state=rep)
    p_null += [r["p_two_sided"] for r in res["table"]]
    q_reject_any += any(r["significant"] for r in res["table"])
p_null = np.array(p_null)
OUT["differential_prevalence"] = {
    "design": f"{REPS} null replicates x {N_FEAT} features "
              f"({N_PER_GROUP}+{N_PER_GROUP} samples, equal prevalence)",
    "n_pvalues": int(p_null.size),
    "typeI_alpha0.05": round(float((p_null < 0.05).mean()), 4),
    "per_run_any_significant": round(q_reject_any / REPS, 4),
    "ks_uniformity": ks_uniform(p_null),
}
print("A done", round(time.time() - t0, 1), "s",
      OUT["differential_prevalence"])

# ── B. metabolite_class_enrichment: null p uniformity + global FDR ───────
t0 = time.time()
UNIVERSE = [f"M{i:03d}" for i in range(60)]
CLASSES = [f"C{k}" for k in range(6)]
annotation = {f: CLASSES[i // 10] for i, f in enumerate(UNIVERSE)}
p_target, any_q = [], 0
REPS_B = 1000
for rep in range(REPS_B):
    rng = np.random.default_rng(9000 + rep)
    sig = list(rng.choice(UNIVERSE, size=12, replace=False))
    res = run_metabolite_class_enrichment(sig, UNIVERSE, annotation)
    rows = res.get("enrichment_table") or []
    if isinstance(rows, dict):
        rows = list(rows.values())
    prow = {r.get("class", r.get("category")): r for r in rows}
    if "C3" in prow:
        p_target.append(prow["C3"].get("pvalue", prow["C3"].get("p")))
    if any((r.get("qvalue", 1) or 1) < 0.05 for r in rows):
        any_q += 1
p_target = np.array([p for p in p_target if p is not None])
OUT["metabolite_class_enrichment"] = {
    "design": f"{REPS_B} draws of 12 significant from 60 features, "
              "6 balanced classes (no planted enrichment)",
    "n_pvalues": int(p_target.size),
    "typeI_alpha0.05": round(float((p_target < 0.05).mean()), 4),
    "global_false_discovery_rate": round(any_q / REPS_B, 4),
    "ks_uniformity": ks_uniform(p_target),
}
print("B done", round(time.time() - t0, 1), "s",
      OUT["metabolite_class_enrichment"])

# ── C. envfit: permutation-p null uniformity ─────────────────────────────
t0 = time.time()
p_env = []
REPS_C = 300
for rep in range(REPS_C):
    rng = np.random.default_rng(11000 + rep)
    X = rng.lognormal(0, 1.0, size=(40, 30))
    df = pd.DataFrame(X, index=[f"tax{i}" for i in range(40)],
                      columns=[f"s{j}" for j in range(30)])
    meta = pd.DataFrame(
        {"depth": rng.random(30), "temp": rng.random(30)}, index=df.columns)
    res = run_envfit(df, meta, n_permutations=199, random_state=rep)
    vec = res.get("vectors") or []
    for v in vec:
        p_env.append(v.get("pvalue"))
p_env = np.array([p for p in p_env if p is not None])
OUT["envfit"] = {
    "design": f"{REPS_C} random tables (30 samples x 40 features), 2 random "
              "numeric variables, 199 permutations",
    "n_pvalues": int(p_env.size),
    "typeI_alpha0.05": round(float((p_env < 0.05).mean()), 4),
    "ks_uniformity": ks_uniform(p_env),
}
print("C done", round(time.time() - t0, 1), "s", OUT["envfit"])

# ── D. causal_effect: 95% CI coverage of a planted ATE ───────────────────
t0 = time.time()
def coverage(mode, reps=400):
    hit, est = 0, []
    for rep in range(reps):
        rng = np.random.default_rng(13000 + rep if mode == "cross" else 15000 + rep)
        if mode == "cross":
            n = 120
            x = rng.normal(size=n)
            t = (rng.logistic(x) > 0).astype(int)
            y = 1.5 * t + 0.8 * x + rng.normal(scale=1.0, size=n)
            meta = pd.DataFrame({"trt": t.astype(str), "y": y, "x": x},
                                index=[f"r{i}" for i in range(n)])
            res = run_causal_effect(meta, treatment_column="trt",
                                    outcome_column="y",
                                    covariate_columns=["x"],
                                    reference_level="0")
        else:  # longitudinal clustered
            ns, nt = 40, 3
            subj = np.repeat(np.arange(ns), nt)
            x = np.repeat(rng.normal(size=ns), nt)
            t = (rng.logistic(x) > 0).astype(int)
            y = 1.5 * t + 0.8 * x + rng.normal(scale=1.0, size=ns * nt)
            meta = pd.DataFrame(
                {"trt": t.astype(str), "y": y, "x": x,
                 "subject": [f"P{s}" for s in subj]},
                index=[f"r{i}" for i in range(ns * nt)])
            res = run_causal_effect(meta, treatment_column="trt",
                                    outcome_column="y",
                                    covariate_columns=["x"],
                                    subject_column="subject",
                                    reference_level="0")
        e = res["estimate"]
        lo, hi = e["ci95"]
        hit += bool(lo <= 1.5 <= hi)
        est.append(e["ate"])
    return {"reps": reps, "coverage": round(hit / reps, 4),
            "mean_ate": round(float(np.mean(est)), 4),
            "bias": round(float(np.mean(est) - 1.5), 4)}

OUT["causal_effect"] = {
    "planted_ate": 1.5,
    "cross_sectional_WLS_HC1": coverage("cross"),
    "longitudinal_clustered": coverage("long"),
}
print("D done", round(time.time() - t0, 1), "s", OUT["causal_effect"])

os.makedirs(RESULTS_DIR, exist_ok=True)
json.dump(OUT, open(f"{RESULTS_DIR}/null_calibration.json", "w"), indent=1)
print(f"written {RESULTS_DIR}/null_calibration.json")
