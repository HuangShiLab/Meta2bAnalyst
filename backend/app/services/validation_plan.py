"""
Meta2bAnalyst - validation experiment planner (step 8 of the eight-step protocol)
================================================================================
Step 8 of Meta2bAnalyst's eight-step multi-omics protocol (a platform workflow
that follows a Chinese reading guide to Muller, Bamberger & Borenstein,
Nat. Microbiol. 2026): "plan validation experiments -- isolating culture,
targeted metabolite quantification, strain inoculation, gene-function assays,
animal models -- for the top candidates".

This module reads the completed steps of a plan (the flat result dicts the
executor stores: ``step_id``, ``test_method`` = the module id, plus that
module's result keys) and extracts *candidates for validation* by module
family:

* microbe-metabolite pairs (cross_correlation, adjusted_association, halla,
  mmvec, knowledge_linked_association, sparse_cca, o2pls, cross_site_network)
  from whatever pair table the module produced (``top_pairs``,
  ``significant_pairs``, ``linked_pairs``, ``edges``, ``results`` ...);
* differential features (microbiome_marker, metabolome_marker, aldex2,
  ancom_bc, maaslin3, songbird, paired_differential_test, deseq2, edger,
  lefse) from flat result tables or ``comparisons -> per-group results``;
* predictable metabolites (melonnpan, mimenet, cross_omics_gbdt) from
  ``prediction_table`` / per-target results;
* subtypes (snf, icluster, enterotype) from assignments / stability tables;
* multi-omics markers (integration_strategy, diablo) from loading tables;
* knowledge-supported links (metabolic_contribution) from its contribution
  table.

Every candidate gets a deterministic priority (-log10 of q/p capped at 50,
else |effect| x 10; a "rank" statistic is inverted so rank 1 wins), a
suggested validation experiment, a falsifier ("what result would refute it")
and a caveat.  When a module flagged its own rows ("significant" /
"predictable" / "microbially_explained") only flagged rows become candidates;
when it only reported q, rows with q > 0.1 are not carried into the plan.

Nothing is invented: if no candidate can be extracted the result honestly
says so (``status="no_candidates"``).

A wet lab cannot be replaced by computation -- this module only *plans* the
experiments; it can never perform them.

References
----------
- Muller, Bamberger & Borenstein. Nat. Microbiol. 11:1153-1167 (2026): the
  review whose question of what mechanisms may underlie observed statistical
  associations between omic layers motivates planning experiments that can
  falsify them.  The eight-step numbering is Meta2bAnalyst's (from a reading
  guide to the review), not the review's.
"""
from __future__ import annotations

import logging
import math
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from app.services.multiomics_common import (
    FIDELITY_STYLE,
    engine_record,
    sanitize_json,
    top_table,
)

logger = logging.getLogger(__name__)

ENGINE = "validation-plan-rules"
MODULE_ID = "validation_plan"
FIDELITY_NOTE = (
    "deterministic rule-based extraction of candidates from completed step "
    "results and their mapping to validation experiments (step 8 of the "
    "eight-step protocol); no wet-lab protocol can be generated from data alone."
)
REFERENCE = (
    "Muller, Bamberger & Borenstein 2026, Nat. Microbiol. 11:1153 (the review behind "
    "Meta2bAnalyst's eight-step protocol; the step numbering is the platform's)"
)

# ── module families: a module id matches when it CONTAINS the token ─────────
PAIR_TOKENS = ("cross_correlation", "adjusted_association", "halla", "mmvec",
               "knowledge_linked_association", "knowledge_link", "sparse_cca",
               "o2pls", "cross_site_network")
DIFFERENTIAL_TOKENS = ("microbiome_marker", "metabolome_marker", "aldex2",
                       "ancom_bc", "maaslin3", "songbird", "paired_differential",
                       "differential_test", "deseq2", "edger", "lefse")
PREDICTION_TOKENS = ("melonnpan", "mimenet", "cross_omics_gbdt", "gbdt")
SUBTYPE_TOKENS = ("snf", "icluster", "enterotype")
MARKER_TOKENS = ("integration_strategy", "diablo")
KNOWLEDGE_TOKENS = ("metabolic_contribution",)

# table keys each family reads, in the order they are tried
_PAIR_TABLE_KEYS = ("top_pairs", "significant_pairs", "linked_pairs", "pairs",
                    "edges", "links", "results", "table", "comparisons",
                    "significant_features")
_DIFF_TABLE_KEYS = ("results", "table", "significant_features", "top_markers",
                    "markers", "comparisons")
_PRED_TABLE_KEYS = ("prediction_table", "results", "table", "targets")

_MICROBE_KEYS = ("microbe", "microbe_feature", "microbe_name", "taxon", "bug", "source")
_METABOLITE_KEYS = ("metabolite", "metabolite_feature", "metabolite_name", "compound",
                    "target", "sink")
_NAME_KEYS = ("metabolite", "compound", "target", "feature", "taxon", "microbe", "otu",
              "asv", "variable", "term", "name", "id")
_EFFECT_KEYS = ("log2_fc", "log2fc", "log_fc", "effect", "effect_size", "beta", "coef",
                "coefficient", "estimate", "median_diff", "fold_change")
_Q_KEYS = ("q", "qvalue", "padj", "p_adj", "p_fdr", "fdr", "t_padj")
_P_KEYS = ("pvalue", "p", "p_value", "t_pvalue")
# magnitude-style statistics first (r, partial_r, conditional_prob ...); a
# genuine ordinal "rank" (1 = best) is tried LAST because mmvec calls its
# continuous higher-better score "rank" too -- inverting that one put the best
# mmvec pairs at the bottom of the plan.
_STAT_KEYS = ("r", "abs_r", "partial_r", "rho", "spearman_r", "pearson_r", "heldout_r",
              "cv_r", "mean_r2", "r2", "conditional_prob", "correlation", "corr",
              "score", "rank", "weight")
_CLUSTER_KEYS = ("cluster", "label", "k", "subtype", "community", "group")
_STABILITY_KEYS = ("stability", "jaccard", "jaccard_mean", "jaccard_mean_stability",
                   "stability_jaccard_mean", "consensus", "silhouette_score", "silhouette")
_LOADING_KEYS = ("top_features_per_component", "loadings", "x_loadings", "y_loadings",
                 "selected_features", "top_features", "markers", "significant_features")

#: candidate_type -> suggested validation experiment (step 8 of the eight-step protocol)
SUGGESTED_VALIDATION = {
    "microbe-metabolite pair": (
        "Targeted quantification of the metabolite in an independent cohort, adjusted for the "
        "same covariates; if a mechanism is claimed: isolate culture / strain inoculation "
        "(gnotobiotic) with metabolite measurement."),
    "differential microbe": (
        "Confirm relative or absolute abundance (qPCR) in an independent cohort; strain-level profiling."),
    "differential metabolite": (
        "Targeted LC-MS/MS quantification with QC samples; check whether it is predicted by the "
        "microbiome in held-out samples."),
    "predictable metabolite": (
        "Targeted LC-MS/MS quantification with QC samples; check whether it is predicted by the "
        "microbiome in held-out samples."),
    "subtype": (
        "Replicate the subgroup in an independent cohort with the same clustering rule; test "
        "whether an independent clinical variable separates the subgroups."),
    "multi-omics marker": (
        "Validate the marker set in an independent cohort; compare with the best single-omics model."),
    "knowledge-supported microbe-metabolite link": (
        "Check the gene/enzyme in the species' genome or metagenome; enzyme assay."),
}

FALSIFIER = {
    "microbe-metabolite pair": (
        "In the independent cohort the metabolite no longer tracks the microbe "
        "(|r| near 0 or q >= 0.05 after the same covariates), or the gnotobiotic "
        "inoculation fails to shift the metabolite."),
    "differential microbe": (
        "qPCR / strain profiling in the independent cohort shows no difference in the "
        "same direction, or the opposite direction."),
    "differential metabolite": (
        "Targeted LC-MS/MS does not reproduce the direction of change, or the microbiome "
        "does not predict the metabolite in held-out samples (r near 0)."),
    "predictable metabolite": (
        "Held-out prediction of the metabolite from the microbiome collapses to r near 0 in "
        "the independent cohort."),
    "subtype": (
        "The same clustering rule on the independent cohort does not reproduce the subgroup, "
        "or no independent clinical variable separates the clusters."),
    "multi-omics marker": (
        "The marker set does not beat the best single-omics model on held-out data of the "
        "independent cohort."),
    "knowledge-supported microbe-metabolite link": (
        "The gene/enzyme is absent from the species' genome or metagenome, or the enzyme "
        "assay shows no activity under physiological conditions."),
}

CAVEAT = {
    "microbe-metabolite pair": (
        "Co-occurrence is not production or consumption; the direction (who makes what) "
        "needs the culture or inoculation experiment."),
    "differential microbe": (
        "Relative abundances are compositional -- confirm with absolute quantification "
        "before claiming a bloom."),
    "differential metabolite": (
        "Untargeted intensities are semi-quantitative and drift between batches; targeted "
        "standards are needed."),
    "predictable metabolite": (
        "Held-out prediction shows transferability, not mechanism; correlated host microbes "
        "can carry the signal."),
    "subtype": (
        "Subgroups are data-driven hypotheses about population structure, not clinical entities."),
    "multi-omics marker": (
        "Multi-omics markers overfit without external validation; the set is cohort-specific."),
    "knowledge-supported microbe-metabolite link": (
        "The link is user prior knowledge plus a correlation; check genome/enzyme evidence for "
        "the strain actually present."),
}

_PRIORITY_CAP = 50.0
#: when a module did not flag rows itself, unflagged rows need at most this q
_LOOSE_Q_MAX = 0.1


# ──────────────────────────────────────────────────────────────────────────────
# tolerant record extraction
# ──────────────────────────────────────────────────────────────────────────────

def _records(value: Any) -> List[Dict[str, Any]]:
    """Whatever a module called a table (records list, DataFrame, Series, dict of
    dicts, dict of lists) -> list of plain dict records."""
    if value is None:
        return []
    if isinstance(value, pd.DataFrame):
        if value.index.name:
            return value.reset_index().to_dict(orient="records")
        return value.to_dict(orient="records")
    if isinstance(value, pd.Series):
        return [{"name": str(k), "value": v} for k, v in value.items()]
    if isinstance(value, dict):
        if value and all(isinstance(v, dict) for v in value.values()):
            return [{"key": str(k), **v} for k, v in value.items()]
        if value and all(isinstance(v, (list, tuple)) for v in value.values()):
            n = max((len(v) for v in value.values()), default=0)
            return [{k: v[i] for k, v in value.items() if i < len(v)} for i in range(n)]
        return [dict(value)]
    if isinstance(value, (list, tuple)):
        return [dict(r) if isinstance(r, dict) else {"value": r} for r in value]
    return []


def _table_records(result: Dict[str, Any], keys: Sequence[str]) -> List[Dict[str, Any]]:
    """First usable table under ``keys``; a ``comparisons``-style nested dict is
    read per group (``results`` / ``top_markers`` / ... lists concatenated,
    group key kept on every record)."""
    for key in keys:
        raw = result.get(key)
        if raw is None:
            continue
        if key == "comparisons" and isinstance(raw, dict):
            rows: List[Dict[str, Any]] = []
            for grp, sub in raw.items():
                sub_rows: List[Dict[str, Any]] = []
                if isinstance(sub, dict):
                    for inner in ("results", "top_markers", "markers", "significant"):
                        if sub.get(inner) is not None:
                            sub_rows = _records(sub[inner])
                            break
                else:
                    sub_rows = _records(sub)
                rows.extend({"group": str(grp), **r} for r in sub_rows)
            if rows:
                return rows
            continue
        rows = _records(raw)
        if rows:
            return rows
    return []


def _first(rec: Dict[str, Any], keys: Sequence[str]) -> Tuple[str, Any]:
    for k in keys:
        v = rec.get(k)
        if v is not None and not (isinstance(v, float) and not np.isfinite(v)):
            return k, v
    return "", None


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if np.isfinite(f) else None


def _flagged_out(rec: Dict[str, Any], q: Optional[float]) -> bool:
    """Should this row stay out of the plan?  A module flag ("significant",
    "predictable", "microbially_explained") decides; without a flag, q > 0.1
    keeps the row out (the module already ranked it, unflagged)."""
    for flag in ("significant", "predictable", "microbially_explained"):
        if flag in rec and rec[flag] is not None:
            return not bool(rec[flag])
    if q is not None and q > _LOOSE_Q_MAX:
        return True
    return False


def _family(module_id: str, tokens: Sequence[str]) -> bool:
    return any(tok in module_id for tok in tokens)


def _priority(q: Optional[float], p: Optional[float], effect: Optional[float],
              fallback: float = 0.0) -> float:
    """Deterministic candidate score: -log10(q or p) capped at 50, else the
    (already signed-friendly) |effect| x 10."""
    for v in (q, p):
        v = _num(v)
        if v is not None:
            if v <= 0:
                return _PRIORITY_CAP
            if v < 1:
                return float(min(-math.log10(v), _PRIORITY_CAP))
    if effect is not None:
        return float(min(abs(effect) * 10.0, _PRIORITY_CAP))
    return float(fallback)


def _priority_effect(stat_name: str, stat: Optional[float]) -> Optional[float]:
    """|effect| x 10 -- except a "rank" statistic, where rank 1 is the best and
    the inverted 1/rank keeps the ordering."""
    if stat is None:
        return None
    if stat_name == "rank":
        return 1.0 / max(stat, 1.0)
    return abs(stat)


def _short(s: Any, n: int = 40) -> str:
    s = str(s)
    return s if len(s) <= n else s[: n - 1] + "…"


def _flatten_loadings(value: Any) -> List[Dict[str, Any]]:
    """(feature, weight) pairs out of any loading structure: records list,
    {feature: weight}, {component: {block: {feature: weight}}} (diablo),
    DataFrames, plain name lists."""
    out: List[Dict[str, Any]] = []
    if value is None:
        return out
    if isinstance(value, pd.DataFrame):
        for r in value.reset_index().to_dict(orient="records"):
            _, nm = _first(r, _NAME_KEYS)
            if nm is not None and not isinstance(nm, (list, tuple, dict)):
                out.append({"feature": str(nm), "weight": _num(r.get("weight") or r.get("loading"))})
        return out
    if isinstance(value, pd.Series):
        return [{"feature": str(k), "weight": _num(v)} for k, v in value.items()]
    if isinstance(value, dict):
        if value and all(isinstance(v, (dict, list, tuple)) for v in value.values()):
            for v in value.values():
                out.extend(_flatten_loadings(v))
            return out
        for k, v in value.items():
            if isinstance(v, (dict, list, tuple)):
                out.extend(_flatten_loadings(v))
            else:
                out.append({"feature": str(k), "weight": _num(v)})
        return out
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, dict):
                _, nm = _first(item, _NAME_KEYS)
                if nm is not None and not isinstance(nm, (list, tuple, dict)):
                    out.append({"feature": str(nm),
                                "weight": _num(item.get("weight") or item.get("loading"))})
            elif item is not None and not isinstance(item, (list, tuple)):
                out.append({"feature": str(item), "weight": None})
        return out
    return out


# ──────────────────────────────────────────────────────────────────────────────
# per-family candidate extraction
# ──────────────────────────────────────────────────────────────────────────────

def _pair_candidates(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for rec in _table_records(result, _PAIR_TABLE_KEYS):
        mk, microbe = _first(rec, _MICROBE_KEYS)
        tk, metabolite = _first(rec, _METABOLITE_KEYS)
        if not microbe or not metabolite or mk == tk:
            continue
        if isinstance(microbe, (list, tuple, dict)) or isinstance(metabolite, (list, tuple, dict)):
            continue
        sk, stat = _first(rec, _STAT_KEYS)
        _, q = _first(rec, _Q_KEYS)
        _, p = _first(rec, _P_KEYS)
        stat_num = _num(stat)
        if _flagged_out(rec, _num(q)):
            continue
        out.append({
            "candidate_type": "microbe-metabolite pair",
            "candidate": f"{microbe} x {metabolite}",
            "microbe": str(microbe), "metabolite": str(metabolite),
            "statistic_name": sk or None,
            "statistic_value": stat_num,
            "priority_effect": _priority_effect(sk, stat_num),
            "effect": stat_num,
            "p": _num(p), "q": _num(q),
            "group": rec.get("group"),
        })
    return out


def _differential_candidates(result: Dict[str, Any], module_id: str = "") -> List[Dict[str, Any]]:
    out = []
    # microbiome_marker and metabolome_marker share ONE engine whose rows are
    # keyed 'metabolite' regardless of the layer -- only the module id says
    # which kingdom the rows belong to.  (Row-key guessing mis-typed every
    # microbiome_marker microbe as a metabolite and suggested LC-MS/MS.)
    if "microbiome" in module_id or "microbe" in module_id or "taxa" in module_id:
        layer_type = "differential microbe"
    elif "metabol" in module_id:
        layer_type = "differential metabolite"
    else:
        layer_type = None       # unknown layer: fall back to the row key
    for rec in _table_records(result, _DIFF_TABLE_KEYS):
        nk, name = _first(rec, _NAME_KEYS)
        if not name or isinstance(name, (list, tuple, dict)):
            continue
        ek, effect = _first(rec, _EFFECT_KEYS)
        _, q = _first(rec, _Q_KEYS)
        _, p = _first(rec, _P_KEYS)
        q_num, p_num = _num(q), _num(p)
        if _flagged_out(rec, q_num):
            continue
        if layer_type is not None:
            c_type = layer_type
        else:
            c_type = "differential metabolite" if nk in ("metabolite", "compound") else "differential microbe"
        out.append({
            "candidate_type": c_type,
            "candidate": str(name),
            "statistic_name": ek or None,
            "statistic_value": _num(effect),
            "priority_effect": _priority_effect("", _num(effect)),
            "effect": _num(effect),
            "p": p_num, "q": q_num,
            "group": rec.get("group"),
        })
    return out


def _prediction_candidates(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for rec in _table_records(result, _PRED_TABLE_KEYS):
        nk, name = _first(rec, _NAME_KEYS)
        if not name or isinstance(name, (list, tuple, dict)):
            continue
        rk, r = _first(rec, _STAT_KEYS)
        _, q = _first(rec, _Q_KEYS)
        _, p = _first(rec, _P_KEYS)
        q_num, p_num = _num(q), _num(p)
        if _flagged_out(rec, q_num):
            continue
        out.append({
            "candidate_type": "predictable metabolite",
            "candidate": str(name),
            "statistic_name": rk or None,
            "statistic_value": _num(r),
            "priority_effect": _priority_effect(rk, _num(r)),
            "effect": _num(r),
            "p": p_num, "q": q_num,
            "group": rec.get("group"),
        })
    return out


def _subtype_candidates(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Subtypes: the clusters of the SELECTED partition, with sizes from the
    assignments (records list / DataFrame / Series / dict) and the module's
    global stability statistic.  A per-k ``stability_table`` row is a scan
    diagnostic, NOT a subtype; it is only used when a module reports no
    assignments at all."""
    out: List[Dict[str, Any]] = []
    stats = result.get("statistics") if isinstance(result.get("statistics"), dict) else {}

    global_stab, global_source = None, None
    for k in _STABILITY_KEYS:
        if _num(stats.get(k)) is not None:
            global_stab, global_source = _num(stats.get(k)), k
            break

    top_feats = [f["feature"] for f in _flatten_loadings(result.get("top_features"))][:5]
    if not top_feats:
        # snf/icluster rank their driving features in cluster_markers
        for rec in _records(result.get("cluster_markers"))[:5]:
            nm = rec.get("feature")
            if nm is not None:
                top_feats.append(str(nm))

    seen: Dict[str, Dict[str, Any]] = {}
    assignments = result.get("assignments")
    if assignments is None:
        assignments = result.get("cluster_assignments")
    if assignments is not None and not isinstance(assignments, (str, bytes)):
        if isinstance(assignments, pd.Series):
            counts = Counter(str(v) for v in assignments.to_dict().values())
        elif isinstance(assignments, dict):
            counts = Counter(str(v) for v in assignments.values())
        else:
            counts = Counter()
            for rec in _records(assignments):
                _, cl = _first(rec, _CLUSTER_KEYS)
                if cl is not None:
                    counts[str(cl)] += 1
        for cl, cnt in counts.items():
            seen.setdefault(str(cl), {"cluster": cl, "stability": None,
                                      "size": float(cnt), "stability_source": global_source})

    if not seen:
        # fallback for modules that only report a per-k stability scan
        for rec in _records(result.get("stability_table")) or _records(result.get("per_k")):
            _, cl = _first(rec, _CLUSTER_KEYS)
            if cl is None:
                continue
            sk, stab = _first(rec, _STABILITY_KEYS)
            _, size = _first(rec, ("size", "n_samples", "n", "count"))
            seen.setdefault(str(cl), {"cluster": cl, "stability": _num(stab),
                                      "size": _num(size), "stability_source": sk or None})

    if isinstance(stats.get("cluster_sizes"), dict) and not seen:
        for cl, cnt in stats["cluster_sizes"].items():
            seen.setdefault(str(cl), {"cluster": cl, "stability": None, "size": _num(cnt),
                                      "stability_source": "statistics.cluster_sizes"})

    for cl, info in sorted(seen.items(), key=lambda kv: str(kv[0])):
        stab = info["stability"] if info["stability"] is not None else global_stab
        src = info["stability_source"] or global_source
        label = f"subtype '{cl}'" + (f" (n={int(info['size'])})" if info["size"] is not None else "")
        out.append({
            "candidate_type": "subtype",
            "candidate": label,
            "statistic_name": src,
            "statistic_value": stab,
            "priority_effect": stab,
            "effect": stab,
            "p": None, "q": None,
            "group": None,
            "size": info["size"],
            "top_features": top_feats,
        })
    return out


def _marker_candidates(result: Dict[str, Any], module_id: str = "") -> List[Dict[str, Any]]:
    """Multi-omics markers: one candidate for the marker set, top features
    attached.  integration_strategy emits no per-feature loadings -- there the
    honest extraction is the winning integration strategy and its score."""
    feats: List[Dict[str, Any]] = []
    for key in _LOADING_KEYS:
        raw = result.get(key)
        if raw is None:
            continue
        got = _flatten_loadings(raw)
        if got:
            feats = got
            break
    stats = result.get("statistics") if isinstance(result.get("statistics"), dict) else {}
    if not feats:
        if "integration_strategy" in module_id and _num(stats.get("best_strategy_score")) is not None:
            best = str(stats.get("best_strategy") or "integration")
            return [{
                "candidate_type": "multi-omics marker",
                "candidate": f"integration strategy '{best}'",
                "statistic_name": "best_strategy_score",
                "statistic_value": _num(stats.get("best_strategy_score")),
                "priority_effect": _num(stats.get("best_strategy_score")),
                "effect": _num(stats.get("best_strategy_score")),
                "p": _num(stats.get("difference_p")),
                "q": None,
                "group": None,
                "top_features": [],
            }]
        return []
    acc = None
    for k in ("balanced_accuracy", "accuracy", "mean_balanced_accuracy"):
        acc = _num(stats.get(k))
        if acc is not None:
            break
    weights = [abs(f["weight"]) for f in feats if f["weight"] is not None]
    mean_w = float(np.mean(weights)) if weights else None
    return [{
        "candidate_type": "multi-omics marker",
        "candidate": f"multi-omics marker set ({len(feats)} features)",
        "statistic_name": "balanced_accuracy" if acc is not None else ("mean |loading|" if mean_w is not None else None),
        "statistic_value": acc if acc is not None else mean_w,
        "priority_effect": acc if acc is not None else mean_w,
        "effect": acc if acc is not None else mean_w,
        "p": None, "q": None,
        "group": None,
        "top_features": [f["feature"] for f in feats[:5]],
    }]


def _knowledge_candidates(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    contributors = result.get("contributors") if isinstance(result.get("contributors"), dict) else {}
    out = []
    for rec in _table_records(result, ("table", "results")):
        cls = rec.get("metabolite_class") or rec.get("metabolite") or rec.get("class")
        if not cls or isinstance(cls, (list, tuple, dict)):
            continue
        r = _num(rec.get("spearman_r"))
        _, q = _first(rec, _Q_KEYS)
        p = _num(rec.get("pvalue"))
        if _flagged_out(rec, _num(q)):
            continue
        src = rec.get("source")
        contrib = contributors.get(str(cls)) or []
        measured = rec.get("measured_features")
        out.append({
            "candidate_type": "knowledge-supported microbe-metabolite link",
            "candidate": str(cls) + (f" ({src})" if src else ""),
            "statistic_name": "spearman_r" if r is not None else None,
            "statistic_value": r,
            "priority_effect": _priority_effect("", r),
            "effect": r,
            "p": p, "q": _num(q),
            "group": None,
            "n_contributors": len(contrib) if isinstance(contrib, list) else None,
            "measured": len(measured) > 0 if isinstance(measured, (list, tuple)) else None,
        })
    return out


# ──────────────────────────────────────────────────────────────────────────────
# public entry point
# ──────────────────────────────────────────────────────────────────────────────

def run_validation_plan(
    results: Any = None,
    candidate_steps: Optional[Sequence[str]] = None,
    top_n: int = 20,
    **kw: Any,
) -> Dict[str, Any]:
    """Plan validation experiments (step 8 of the eight-step protocol) for the top candidates of a
    plan's completed steps.

    Args:
        results: the list of completed step results of a plan -- each a flat
            dict with ``step_id`` and ``test_method`` (= the module id) plus
            that module's result keys (the shape the executor stores).  A
            dict keyed by step id is also accepted.
        candidate_steps: optional list of step ids to consider (default: all).
        top_n: cap on the number of candidates kept (by priority).

    Returns:
        dict with ``candidates`` (DataFrame, ordered by priority), the
        per-candidate ``suggested_validation`` / ``falsifier`` / ``caveat``,
        the ordered plan in ``report_text`` and a markdown checklist
        (``plan_markdown``), plus a priority bar plot.  ``status`` is
        ``"no_candidates"`` with zero rows when nothing passed the earlier
        steps -- candidates are never invented.
    """
    steps = _normalise_results(results)
    if candidate_steps is not None:
        # an LLM agent tends to pass one step id as a plain string
        if isinstance(candidate_steps, str):
            candidate_steps = [p.strip() for p in candidate_steps.split(",") if p.strip()]
        wanted = {str(s) for s in candidate_steps}
        steps = [s for s in steps if str(s.get("step_id")) in wanted]

    candidates: List[Dict[str, Any]] = []
    ignored: List[str] = []
    for step in steps:
        module_id = str(step.get("test_method") or step.get("job_type") or step.get("module") or "")
        if not module_id:
            ignored.append(str(step.get("step_id")))
            continue
        if _family(module_id, PAIR_TOKENS):
            rows = _pair_candidates(step)
        elif _family(module_id, DIFFERENTIAL_TOKENS):
            rows = _differential_candidates(step, module_id)
        elif _family(module_id, PREDICTION_TOKENS):
            rows = _prediction_candidates(step)
        elif _family(module_id, SUBTYPE_TOKENS):
            rows = _subtype_candidates(step)
        elif _family(module_id, MARKER_TOKENS):
            rows = _marker_candidates(step, module_id)
        elif _family(module_id, KNOWLEDGE_TOKENS):
            rows = _knowledge_candidates(step)
        else:
            ignored.append(str(step.get("step_id")))
            continue
        seen_step = set()
        for row in rows:
            key = (row["candidate_type"], row["candidate"])
            if key in seen_step:      # the same pair found twice in one result
                continue
            seen_step.add(key)
            row.update({
                "module": module_id,
                "step_id": str(step.get("step_id")) if step.get("step_id") is not None else None,
                "priority": _priority(row.get("q"), row.get("p"), row.get("priority_effect"),
                                      fallback=1.0 if row["candidate_type"] == "subtype" else 0.0),
                "suggested_validation": SUGGESTED_VALIDATION[row["candidate_type"]],
                "falsifier": FALSIFIER[row["candidate_type"]],
                "caveat": CAVEAT[row["candidate_type"]],
            })
            candidates.append(row)

    # deterministic order: priority desc, then a stable tie-break
    candidates.sort(key=lambda c: (-c["priority"], c["candidate_type"], c["candidate"],
                                   c["module"], str(c["step_id"])))
    top_n_num = _num(top_n)
    if top_n_num is None:
        raise ValueError(f"top_n must be an integer, got {top_n!r}")
    top_n = int(max(1, top_n_num))
    n_candidates_found = len(candidates)
    candidates = candidates[:top_n]
    for i, c in enumerate(candidates):
        c["rank"] = i + 1

    n_pairs = sum(1 for c in candidates if c["candidate_type"] == "microbe-metabolite pair")
    n_diff = sum(1 for c in candidates if c["candidate_type"].startswith("differential"))
    n_pred = sum(1 for c in candidates if c["candidate_type"] == "predictable metabolite")
    n_sub = sum(1 for c in candidates if c["candidate_type"] == "subtype")
    n_mark = sum(1 for c in candidates if c["candidate_type"] == "multi-omics marker")
    n_know = sum(1 for c in candidates
                 if c["candidate_type"] == "knowledge-supported microbe-metabolite link")
    status = "ok" if candidates else "no_candidates"
    top_candidate = (f"{candidates[0]['candidate']} [{candidates[0]['candidate_type']}]"
                     if candidates else None)

    stats = {
        "n_candidates": len(candidates),
        "n_candidates_found": n_candidates_found,
        "n_pairs": n_pairs,
        "n_differential": n_diff,
        "n_predictable": n_pred,
        "n_subtypes": n_sub,
        "n_markers": n_mark,
        "n_knowledge_links": n_know,
        "top_candidate": top_candidate,
        "status": status,
    }

    plan_lines = [f"{c['rank']}. {_short(c['candidate'], 60)} [{c['candidate_type']}] "
                  f"(priority {c['priority']:.2f}, from {c['module']}): {c['suggested_validation']}"
                  for c in candidates]
    plan_markdown = "\n".join(
        f"- [ ] **{c['rank']}. {c['candidate']}** ({c['candidate_type']}, from `{c['module']}`) -- "
        f"{c['suggested_validation']} *Falsifier:* {c['falsifier']}" for c in candidates)

    if status == "ok":
        kept_txt = (f"the top {len(candidates)} of {n_candidates_found} found"
                    if n_candidates_found > len(candidates)
                    else f"{len(candidates)} candidate(s) extracted")
        report_text = [
            f"Validation plan (step 8 of the eight-step protocol): {kept_txt} from "
            f"{len(steps)} completed step(s) -- {n_pairs} microbe-metabolite pair(s), {n_diff} "
            f"differential feature(s), {n_pred} predictable metabolite(s), {n_sub} subtype(s), "
            f"{n_mark} multi-omics marker set(s), {n_know} knowledge-supported link(s). "
            f"Top candidate: {top_candidate}.",
            "Ordered plan (highest priority first):\n" + "\n".join(plan_lines[:10])
            + (f"\n... and {len(candidates) - 10} more (see the candidates table)."
               if len(candidates) > 10 else ""),
            "A wet lab cannot be replaced by computation: these are hypotheses ranked by the "
            "statistics that produced them, and each candidate carries an explicit falsifier -- "
            "the observation that would remove it from the story.",
            f"Engine: {ENGINE} -- {FIDELITY_NOTE} Fidelity: {FIDELITY_STYLE}. Reference: {REFERENCE}",
        ]
    else:
        report_text = [
            "Validation plan (step 8 of the eight-step protocol): no candidate could be extracted from the "
            "completed step results -- nothing passed the earlier steps, so there is nothing to "
            "validate yet. Run the discovery steps first (cross-omics association, differential "
            "abundance, prediction, subtyping); this module does not invent candidates.",
            f"Engine: {ENGINE} -- {FIDELITY_NOTE} Fidelity: {FIDELITY_STYLE}. Reference: {REFERENCE}",
        ]
        plan_markdown = ""

    cand_df = pd.DataFrame(candidates)
    sig_rows = top_table(cand_df.head(10).set_index("rank")
                         if len(cand_df) else cand_df,
                         columns=["rank", "candidate", "candidate_type", "priority",
                                  "module", "step_id"]) if len(cand_df) else []

    result = {
        "method": MODULE_ID,
        "module": MODULE_ID,
        "engine": ENGINE,
        "provenance": engine_record(ENGINE, FIDELITY_STYLE, REFERENCE, FIDELITY_NOTE),
        "parameters": {"candidate_steps": list(candidate_steps) if candidate_steps else None,
                       "top_n": top_n},
        "n_candidates": len(candidates),
        "n_steps_considered": len(steps),
        "ignored_steps": sorted({s for s in ignored if s}),
        "candidates": cand_df,
        "plan_markdown": plan_markdown,
        "statistics": stats,
        "report_table": {"title": (f"Validation plan: {len(candidates)} candidate(s) by priority"
                                   if status == "ok" else "Validation plan: no candidates"),
                         "rows": sanitize_json(candidates[:200])},
        "significant_features": sig_rows,
        "n_significant": min(len(candidates), 10),
        "plot_data": _priority_figure(candidates, status),
        "report_text": report_text,
    }
    payload = {k: v for k, v in result.items() if k != "candidates"}
    out = sanitize_json(payload)
    out["candidates"] = cand_df
    return out


def _normalise_results(results: Any) -> List[Dict[str, Any]]:
    """Accept the executor's list of flat step results (or a dict keyed by step id)."""
    if results is None:
        return []
    if isinstance(results, dict):
        return [v for v in results.values() if isinstance(v, dict)]
    if isinstance(results, (list, tuple)):
        return [r for r in results if isinstance(r, dict)]
    return []


def _priority_figure(candidates: List[Dict[str, Any]], status: str) -> Dict[str, Any]:
    """Horizontal bar of candidates by priority, coloured by candidate type; an
    honestly empty annotated figure when there is nothing to validate."""
    colors = {
        "microbe-metabolite pair": "#2E86AB",
        "differential microbe": "#1B998B",
        "differential metabolite": "#F46036",
        "predictable metabolite": "#C5D86D",
        "subtype": "#A23B72",
        "multi-omics marker": "#6C4AB6",
        "knowledge-supported microbe-metabolite link": "#8C6A03",
    }
    fig = go.Figure()
    if status == "ok" and candidates:
        show = candidates[:15]
        for c in reversed(show):  # rank 1 ends up on top
            fig.add_trace(go.Bar(
                type="bar", orientation="h",
                y=[f"{c['rank']}. {_short(c['candidate'], 34)}"],
                x=[c["priority"]],
                marker_color=colors.get(c["candidate_type"], "#7f7f7f"),
                name=c["candidate_type"],
                hovertemplate="%{y}<br>priority %{x:.2f}<br>" + str(c["module"]) + "<extra></extra>"))
        fig.update_layout(
            title="Validation candidates by priority (top 15, rank 1 on top)",
            xaxis_title="priority (-log10 q/p capped at 50, else |effect| x 10)",
            yaxis_title="", template="plotly_white", width=860,
            height=max(420, 26 * len(show) + 120), showlegend=True)
    else:
        fig.add_trace(go.Bar(type="bar", orientation="h", y=[""], x=[0],
                             marker_color="#d9d9d9", showlegend=False))
        fig.update_layout(
            title="Validation candidates by priority",
            template="plotly_white", width=760, height=380,
            xaxis=dict(visible=False), yaxis=dict(visible=False),
            annotations=[dict(text="no candidates: nothing passed the earlier steps, "
                                   "so there is nothing to validate yet",
                              xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False,
                              font=dict(size=14, color="#666"))])
    return fig.to_dict()
