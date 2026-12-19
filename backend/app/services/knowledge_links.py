"""
Meta2bAnalyst - prior-restricted microbe-metabolite association (Anansi-style)
=============================================================================
Step 7 of Meta2bAnalyst's eight-step multi-omics protocol (a platform workflow
that follows a Chinese reading guide to Muller, Bamberger & Borenstein,
Nat. Microbiol. 2026): "add biological knowledge -- connect candidate microbes'
genes, metabolic reactions and measured metabolites, using MIMOSA, Anansi,
pathway databases".

This platform ships **no** biochemical database and calls no network, so the
prior knowledge must come from the user: ``links`` is a list of
microbe-metabolite pairs (an Anansi/AMON export, a KEGG/GOLD copy-paste, or a
literature claim).  The module then asks one honest question of the paired
layers: do the *user-asserted* pairs correlate more strongly than the
background of all other pairs?

* association engine: partial Spearman -- rank every microbe and metabolite
  column, residualise the ranks on the covariate design matrix (same
  ``design_matrix``/``residualise`` as every multi-omics module), correlate;
  p from the t-approximation with df = n - 2 - k;
* for every linked pair: r, p and BH q over the linked set;
* prior-knowledge test: |r| of the linked pairs vs the background of all
  OTHER pairs (or a seeded sample of ``max_background`` of them) --
  Mann-Whitney U (two-sided), AUC = P(|r| of a linked pair > |r| of a
  background pair), and a permutation p for the mean |r| of the linked set
  against random same-size sets drawn from that background.

Name matching is deliberately lenient (feature ids are messy): whitespace,
case, ``_``/``-`` are folded, then exact match, then substring containment in
both directions (e.g. "Bacteroides" matches "g__Bacteroides" and
"Bacteroides_uniformis"); all matches of a name are kept and their
multiplicity recorded.  Unmatched names are reported, never silently dropped.

A significant association here is still co-occurrence, not production or
consumption -- the point of step 8 of the eight-step protocol is to plan the
experiment that could falsify it.

References
----------
- Muller, Bamberger & Borenstein. Nat. Microbiol. 11:1153-1167 (2026): the
  review discussing knowledge-based integration of multi-omic datasets
  (Anansi).  The eight-step numbering is Meta2bAnalyst's (from a reading
  guide to the review), not the review's.
- Bastiaanssen T F S, Quinn T P, Cryan J F. Knowledge-based integration of
  multi-omic datasets with Anansi: annotation-based analysis of specific
  interactions. arXiv:2305.10832 (2023; preprint, no journal DOI).
"""
from __future__ import annotations

import itertools
import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from scipy.stats import mannwhitneyu

from app.services.multiomics_common import (
    FIDELITY_STYLE,
    align_layers,
    bh_fdr,
    check_orientation,
    corr_matrix,
    correlation_pvalues,
    design_matrix,
    engine_record,
    permutation_pvalue,
    resolve_covariates,
    residualise,
    sanitize_json,
    top_table,
)

logger = logging.getLogger(__name__)

ENGINE = "knowledge-links-partial-spearman"
MODULE_ID = "knowledge_linked_association"
FIDELITY_NOTE = (
    "Anansi-style prior-restricted association with user-supplied links "
    "(partial Spearman, BH over the linked set, |r| compared with the pair "
    "background); not the Anansi/AMON packages and no biochemical database "
    "is queried -- the links are the user's assertion."
)
REFERENCE = (
    "Muller, Bamberger & Borenstein 2026, Nat. Microbiol. 11:1153 (the review behind "
    "Meta2bAnalyst's eight-step protocol; it discusses Anansi-style knowledge-based "
    "integration, the step numbering is the platform's); Bastiaanssen, Quinn & Cryan 2023, "
    "Knowledge-based integration of multi-omic datasets with Anansi "
    "(arXiv:2305.10832, preprint)"
)

#: accepted key aliases for the two sides of a supplied link
MICROBE_KEYS = ("microbe", "taxon", "taxa", "bug")
METABOLITE_KEYS = ("metabolite", "compound", "feature")

#: names shorter than this are never substring-matched (they would hit everything)
_MIN_SUBSTRING = 3

_LINKS_HINT = (
    "links must be a list of prior-knowledge microbe-metabolite pairs, each item "
    "either a two-element [microbe, metabolite] list/tuple or a dict with a microbe key "
    "(microbe/taxon/taxa/bug) and a metabolite key (metabolite/compound/feature), e.g. "
    "[['Bacteroides uniformis', 'cholic acid'], {'microbe': 'Escherichia coli', "
    "'metabolite': 'indole'}] -- an Anansi/AMON export or copied from literature"
)


# ──────────────────────────────────────────────────────────────────────────────
# link parsing and lenient name matching
# ──────────────────────────────────────────────────────────────────────────────

def _normalise_name(s: Any) -> str:
    """Fold case, whitespace and ``_``/``-`` (-> single space) for matching."""
    return re.sub(r"[\s_\-]+", " ", str(s).strip()).strip().lower()


def _squash_name(s: Any) -> str:
    """All separators removed (``cholic acid`` -> ``cholicacid``): the last-resort
    exact alias used when folding and substring matching found nothing."""
    return re.sub(r"[\s_\-\.]+", "", str(s)).strip().lower()


def _match_name(name: Any, features: Sequence[str]) -> List[str]:
    """Feature ids matching ``name`` leniently: exact (normalised) first, then
    substring containment in both directions (both sides at least 3 chars so a
    stub name cannot match every feature), then the separator-free alias."""
    nn = _normalise_name(name)
    if not nn:
        return []
    norm_feats = [(str(f), _normalise_name(f)) for f in features]
    exact = [f for f, nf in norm_feats if nf == nn]
    if exact:
        return exact
    if len(nn) < _MIN_SUBSTRING:
        return []
    out = []
    for f, nf in norm_feats:
        if not nf or len(nf) < _MIN_SUBSTRING:
            continue
        if nn in nf or nf in nn:
            out.append(f)
    if out:
        return out
    sq = _squash_name(name)
    if len(sq) >= _MIN_SUBSTRING:
        return [f for f, nf in norm_feats if _squash_name(f) == sq]
    return []


def _parse_links(links: Any) -> List[Tuple[str, str]]:
    """User-supplied links -> [(microbe_name, metabolite_name), ...]."""
    if links is None or not isinstance(links, (list, tuple, set)) or len(links) == 0:
        raise ValueError(
            "no prior-knowledge links were supplied. This platform ships no biochemical "
            "database, so nothing can be matched without them: pass `links` as a list of "
            "microbe-metabolite pairs -- " + _LINKS_HINT)
    parsed: List[Tuple[str, str]] = []
    for i, item in enumerate(links):
        if isinstance(item, dict):
            keys = {str(k).strip().lower(): v for k, v in item.items()}
            microbe = next((keys[k] for k in MICROBE_KEYS if k in keys and keys[k] is not None), None)
            metabolite = next((keys[k] for k in METABOLITE_KEYS if k in keys and keys[k] is not None), None)
            if microbe is None or metabolite is None:
                raise ValueError(f"link #{i + 1} is a dict but needs one microbe key "
                                 f"({'/'.join(MICROBE_KEYS)}) and one metabolite key "
                                 f"({'/'.join(METABOLITE_KEYS)}); got {sorted(item.keys())}")
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            microbe, metabolite = item[0], item[1]
        else:
            raise ValueError(f"link #{i + 1} is {type(item).__name__}; expected a "
                             f"[microbe, metabolite] pair or a dict -- {_LINKS_HINT}")
        if microbe is None or metabolite is None or not str(microbe).strip() or not str(metabolite).strip():
            raise ValueError(f"link #{i + 1} has an empty microbe or metabolite name")
        parsed.append((str(microbe), str(metabolite)))
    return parsed


# ──────────────────────────────────────────────────────────────────────────────
# association engine
# ──────────────────────────────────────────────────────────────────────────────

def _rank_columns(M: np.ndarray) -> np.ndarray:
    """Column-wise average ranks with NaN propagated (same semantics as the
    shared helper -- re-implemented here to keep the public import surface)."""
    out = np.full_like(M, np.nan, dtype=float)
    for j in range(M.shape[1]):
        col = M[:, j]
        ok = ~np.isnan(col)
        if ok.sum() == 0:
            continue
        out[ok, j] = pd.Series(col[ok]).rank().to_numpy()
    return out


def _partial_spearman_matrix(Xv: np.ndarray, Yv: np.ndarray, D: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Rank both layers, residualise the ranks on the design, correlate.

    NaN ranks are mean-imputed only for the least-squares fit (a column mean
    is a constant and cannot invent a trend) and restored afterwards.  Small
    tables then correlate pairwise-complete observations; the dense path of
    ``corr_matrix`` (used when the pair count exceeds 4n) imputes the
    remaining missing ranks by their column mean before one matrix product --
    an approximation, slightly shrinking correlations with much missing data.
    """
    XR = _rank_columns(Xv)
    YR = _rank_columns(Yv)
    x_nan, y_nan = np.isnan(XR), np.isnan(YR)

    def _fill(M: np.ndarray, nan_mask: np.ndarray) -> np.ndarray:
        if nan_mask.any():
            col_mean = np.nanmean(M, axis=0)
            M = np.where(nan_mask, np.where(np.isnan(col_mean), 0.0, col_mean)[None, :], M)
        return M

    XRr = residualise(_fill(XR, x_nan), D)
    YRr = residualise(_fill(YR, y_nan), D)
    XRr[x_nan] = np.nan
    YRr[y_nan] = np.nan
    R = corr_matrix(XRr, YRr, method="pearson")
    return XR, YR, R


def _abs_r_histogram(bg: np.ndarray, linked: np.ndarray, n_perm: int) -> Dict[str, Any]:
    fig = go.Figure()
    fig.add_trace(go.Histogram(
        x=bg, name=f"background pairs (n={len(bg)})",
        marker_color="#8c8c8c", opacity=0.65, nbinsx=40))
    fig.add_trace(go.Histogram(
        x=linked, name=f"user-linked pairs (n={len(linked)})",
        marker_color="#d62728", opacity=0.75, nbinsx=40))
    fig.update_layout(
        title="|partial Spearman r|: user-linked pairs vs all pairs (background)",
        xaxis_title="|r|", yaxis_title="number of pairs",
        barmode="overlay", template="plotly_white", width=760, height=460,
        legend=dict(orientation="h", y=-0.2, x=0.5, xanchor="center"),
        annotations=[dict(text=f"permutation sets: {n_perm}", showarrow=False,
                          xref="paper", yref="paper", x=1, y=1.02, font=dict(size=10, color="#666"))],
    )
    return fig.to_dict()


def _linked_scatter(rows: List[Dict[str, Any]], fdr: float) -> Dict[str, Any]:
    fig = go.Figure()
    ok = [r for r in rows if np.isfinite(r["p"]) and r["p"] > 0]
    xs = [r["r"] for r in ok]
    ys = [float(-np.log10(max(r["p"], 1e-300))) for r in ok]
    cols = ["#d62728" if (np.isfinite(r["q"]) and r["q"] < fdr) else "#8c8c8c" for r in ok]
    fig.add_trace(go.Scatter(
        x=xs, y=ys, mode="markers", name="linked pairs",
        marker=dict(color=cols, size=8),
        text=[f"{r['microbe']} x {r['metabolite']}<br>feature: {r['microbe_feature']} / {r['metabolite_feature']}"
              for r in ok],
        hovertemplate="%{text}<br>r=%{x:.3f}<br>-log10(p)=%{y:.2f}<extra></extra>"))
    fig.update_layout(
        title="User-linked pairs: r vs -log10(p) (red = q < fdr)",
        xaxis_title="partial Spearman r", yaxis_title="-log10(p)",
        template="plotly_white", width=720, height=480)
    return fig.to_dict()


# ──────────────────────────────────────────────────────────────────────────────
# public entry point
# ──────────────────────────────────────────────────────────────────────────────

_TRUE_STRINGS = {"true", "t", "yes", "y", "1", "on"}
_FALSE_STRINGS = {"false", "f", "no", "n", "0", "off"}


def _as_int(value: Any, name: str) -> int:
    """Scalars arrive as strings from LLM agents ("50"); coerce or say clearly
    what was wrong instead of dying in a C-level comparison."""
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be an integer, got {value!r}") from None


def _as_float(value: Any, name: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number, got {value!r}") from None


def _as_name_list(value: Any, name: str) -> Optional[List[str]]:
    """A column-name list arrives as "age,sex" as often as ["age", "sex"]."""
    if value is None:
        return None
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    raise ValueError(f"{name} must be a column name or list of names, got {value!r}")


def run_knowledge_links(
    df: pd.DataFrame,
    df2: Optional[pd.DataFrame] = None,
    metadata_df: Optional[pd.DataFrame] = None,
    links: Any = None,
    covariates: Optional[Sequence[str]] = None,
    max_background: int = 20000,
    n_permutations: int = 999,
    fdr: float = 0.05,
    random_state: int = 42,
    link_by: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Anansi-style prior-restricted association with **user-supplied** links.

    Args:
        df, df2: microbe and metabolite tables, FEATURES x SAMPLES (session shape).
        metadata_df: samples x variables (sample IDs as index), needed for covariates.
        links: required list of prior-knowledge pairs -- 2-element
            ``[microbe, metabolite]`` lists/tuples or dicts with keys
            microbe/taxon/taxa/bug and metabolite/compound/feature
            (Anansi/AMON export or literature).  Empty/None raises: no
            biochemical database is shipped with this platform.
        covariates: metadata columns to residualise both layers' ranks on.
        max_background: cap on the background pair count (seeded sample of the
            non-linked pairs when they exceed it).
        n_permutations: random same-size background sets for the mean-|r|
            permutation p of the linked set.
        fdr: BH significance threshold over the linked pairs.
        random_state: seed for the background sample and permutations.
        link_by: metadata columns forming the design key when the layers name
            the same sample differently (see ``align_layers``).

    Returns:
        dict with the per-pair statistics (``linked_pairs``), the
        prior-knowledge test (AUC / Mann-Whitney / permutation) and the
        unmatched-name bookkeeping.
    """
    max_background = _as_int(max_background, "max_background")
    n_permutations = _as_int(n_permutations, "n_permutations")
    fdr = _as_float(fdr, "fdr")
    random_state = _as_int(random_state, "random_state")
    covariates = _as_name_list(covariates, "covariates")
    if isinstance(link_by, str):
        link_by = [p.strip() for p in link_by.split(",") if p.strip()]
    if isinstance(links, str):
        # an LLM agent may hand the link list over as a JSON string
        import json as _json
        try:
            links = _json.loads(links)
        except ValueError:
            raise ValueError("links could not be parsed: expected a list of "
                             "microbe-metabolite pairs (or a JSON-encoded one) -- "
                             + _LINKS_HINT) from None
    parsed = _parse_links(links)
    if df2 is None:
        raise ValueError("knowledge_links needs two layers: a microbe table and a "
                         "metabolome table (features x samples)")
    if metadata_df is not None:
        # a samples-x-features table must be rejected clearly, not correlated
        # with feature names as "samples"
        check_orientation(df, metadata_df, "microbiome")
        check_orientation(df2, metadata_df, "metabolome")
    al = align_layers(df, df2, metadata_df, link_by=link_by, with_metadata=bool(covariates))
    X, Y, meta = al["X"], al["Y"], al["meta"]
    n = int(al["n_samples"])
    microbe_features = [str(c) for c in X.columns]
    metabolite_features = [str(c) for c in Y.columns]

    # ── lenient matching, with multiplicity and unmatched bookkeeping ──
    microbe_cache: Dict[str, List[str]] = {}
    metabolite_cache: Dict[str, List[str]] = {}
    matches: List[Dict[str, Any]] = []
    for i, (m_name, t_name) in enumerate(parsed):
        if m_name not in microbe_cache:
            microbe_cache[m_name] = _match_name(m_name, microbe_features)
        if t_name not in metabolite_cache:
            metabolite_cache[t_name] = _match_name(t_name, metabolite_features)
        m_feats = microbe_cache[m_name]
        t_feats = metabolite_cache[t_name]
        matches.append({"link_index": i + 1, "microbe_name": m_name, "metabolite_name": t_name,
                        "microbe_features": m_feats, "metabolite_features": t_feats,
                        "multiplicity": len(m_feats) * len(t_feats)})

    unmatched_microbes = sorted({m["microbe_name"] for m in matches if not m["microbe_features"]})
    unmatched_metabolites = sorted({m["metabolite_name"] for m in matches if not m["metabolite_features"]})
    matched_links = [m for m in matches if m["microbe_features"] and m["metabolite_features"]]
    n_links_unmatched = len(matches) - len(matched_links)

    pair_rows: List[Dict[str, Any]] = []
    if matched_links:
        # the product below enumerates every (microbe feature x metabolite feature)
        # combination a link matches, i.e. all matches of a name are kept
        for m in matched_links:
            for mf, tf in itertools.product(m["microbe_features"], m["metabolite_features"]):
                pair_rows.append({
                    "link_index": m["link_index"], "microbe": m["microbe_name"],
                    "metabolite": m["metabolite_name"], "microbe_feature": mf,
                    "metabolite_feature": tf, "multiplicity": m["multiplicity"]})
    if not pair_rows:
        raise ValueError(
            "none of the supplied link names matched a feature id, so no prior-knowledge "
            f"association can be computed. Unmatched microbe names: {unmatched_microbes or '[]'}; "
            f"unmatched metabolite names: {unmatched_metabolites or '[]'}. Check the feature ids "
            "of the two tables (matching folds case, whitespace, '_' and '-' and also tries "
            "substring containment in both directions).")

    # ── covariates -> design ──
    covs = resolve_covariates(covariates, meta)
    if covariates and not covs:
        raise ValueError(
            f"covariates {list(covariates)} were requested but none was found in the metadata; "
            "knowledge_links cannot silently ignore a confounder -- fix the column names or "
            "drop the covariates")
    if covs and meta is None:
        raise ValueError("covariates were requested but no metadata table was supplied")
    if meta is not None:
        meta = meta.reindex(al["samples"])
    if meta is not None and covs:
        D, dlabels = design_matrix(meta, covs)
    else:
        D, dlabels = np.ones((n, 1)), ["intercept"]
    n_cov = max(len(dlabels) - 1, 0)

    # ── partial Spearman for every pair ──
    Xv = X.to_numpy(dtype=float)
    Yv = Y.to_numpy(dtype=float)
    _, _, R = _partial_spearman_matrix(Xv, Yv, D)
    P = correlation_pvalues(R, n, n_cov)

    n_my, n_t = len(microbe_features), len(metabolite_features)
    linked_idx = np.array([microbe_features.index(r["microbe_feature"]) * n_t
                           + metabolite_features.index(r["metabolite_feature"]) for r in pair_rows])
    linked_r = R.ravel()[linked_idx]
    linked_p = P.ravel()[linked_idx]
    linked_q = bh_fdr(linked_p)
    for row, r_, p_, q_ in zip(pair_rows, linked_r, linked_p, linked_q):
        row["r"] = float(r_)
        row["abs_r"] = float(abs(r_))
        row["p"] = float(p_)
        row["q"] = float(q_)

    # ── background: all OTHER pairs (the linked pairs themselves are the
    # hypothesis under test, not background), or a seeded sample when larger ──
    n_pairs_total = R.size
    linked_mask = np.zeros(n_pairs_total, dtype=bool)
    linked_mask[np.asarray(linked_idx, dtype=int)] = True
    pool = np.flatnonzero(~linked_mask)
    max_background = int(max(1, max_background))
    rng = np.random.default_rng(random_state)
    if pool.size == 0:
        bg_idx = np.array([], dtype=int)
        bg_note = ("no non-linked pairs: every microbe-metabolite pair of these tables is "
                   "user-linked, so there is no background to compare against")
    elif pool.size > max_background:
        bg_idx = np.sort(rng.choice(pool, size=max_background, replace=False))
        bg_note = f"seeded sample of {max_background} of the {pool.size} non-linked pairs"
    else:
        bg_idx = pool
        bg_note = f"all {pool.size} non-linked pairs"
    bg_abs = np.abs(R.ravel()[bg_idx]) if bg_idx.size else np.array([], float)
    linked_abs = np.array([r["abs_r"] for r in pair_rows], float)

    # ── prior-knowledge test: linked |r| vs background |r| ──
    mw_p, auc, perm_p = float("nan"), float("nan"), float("nan")
    if len(bg_abs) > 0:
        gt = float((linked_abs[:, None] > bg_abs[None, :]).sum())
        eq = float((linked_abs[:, None] == bg_abs[None, :]).sum())
        auc = (gt + 0.5 * eq) / (linked_abs.size * bg_abs.size)
        try:
            mw_p = float(mannwhitneyu(linked_abs, bg_abs, alternative="two-sided").pvalue)
        except ValueError as e:
            logger.info("mannwhitneyu on linked vs background failed: %s", e)
        observed = float(linked_abs.mean())
        k = int(min(linked_abs.size, len(bg_abs)))
        with_replace = linked_abs.size > len(bg_abs)
        null = np.array([float(bg_abs[rng.choice(len(bg_abs), size=k, replace=with_replace)].mean())
                         for _ in range(max(0, int(n_permutations)))], float)
        perm_p = permutation_pvalue(observed, null, alternative="greater") if null.size else float("nan")

    linked_df = pd.DataFrame(pair_rows)
    order = np.argsort(-linked_df["abs_r"].to_numpy(), kind="mergesort")
    linked_df = linked_df.iloc[order].reset_index(drop=True)
    n_sig = int((linked_df["q"] < float(fdr)).sum())

    stats = {
        "n_links_given": len(parsed),
        "n_links_matched": len(matched_links),
        "n_links_unmatched": n_links_unmatched,
        "n_pairs_linked": int(len(pair_rows)),
        "n_significant_linked": n_sig,
        "median_abs_r_linked": float(np.median(linked_abs)) if linked_abs.size else float("nan"),
        "median_abs_r_background": float(np.median(bg_abs)) if bg_abs.size else float("nan"),
        "auc_linked_vs_background": float(auc),
        "mann_whitney_p": float(mw_p),
        "permutation_p": float(perm_p),
        "n_covariates": int(n_cov),
    }

    cov_txt = ", ".join(dlabels[1:]) if n_cov else "none"
    report_text = [
        f"Prior-knowledge association, step 7 of the eight-step protocol. No biochemical database ships "
        f"with this platform: the {len(parsed)} link(s) are the user's assertion (an Anansi/AMON "
        f"export or literature), and this analysis only asks whether the data support them -- "
        f"{len(matched_links)} link(s) matched features ({len(pair_rows)} pairs after multiplicity); "
        f"{n_links_unmatched} link(s) matched nothing "
        f"(microbes: {unmatched_microbes or 'none'}, metabolites: {unmatched_metabolites or 'none'}).",
        f"How to read it: |r| of the user-linked pairs is compared with {bg_note}. "
        + (f"AUC = P(|r| of a linked pair > |r| of a background pair) = {stats['auc_linked_vs_background']:.3f} "
           f"(0.5 = no better than chance); Mann-Whitney p = {stats['mann_whitney_p']:.3g}; "
           f"permutation p for the mean |r| of the linked set = {stats['permutation_p']:.3g} "
           f"({n_permutations} random same-size sets). " if bg_abs.size else
           "With no background the AUC / Mann-Whitney / permutation comparison is undefined and is "
           "reported as NaN. ")
        + f"{n_sig} linked pair(s) reach q < {fdr}.",
        "A significant association is co-occurrence, not production or consumption: the microbe "
        "may host the reaction, ride along with the true producer, or simply share an environment "
        "with the metabolite. Only the step-8 validation experiment can settle direction.",
        f"Covariates adjusted for (partial Spearman on ranks residualised against the design): "
        f"{cov_txt}; n = {n} paired samples.",
        f"Engine: {ENGINE} -- {FIDELITY_NOTE} Fidelity: {FIDELITY_STYLE}. Reference: {REFERENCE}",
    ]

    fig = _abs_r_histogram(bg_abs, linked_abs, int(n_permutations))
    result = {
        "method": "knowledge_links",
        "module": MODULE_ID,
        "engine": ENGINE,
        "provenance": engine_record(ENGINE, FIDELITY_STYLE, REFERENCE, FIDELITY_NOTE),
        "parameters": {"covariates": list(covs), "max_background": max_background,
                       "n_permutations": int(n_permutations), "fdr": float(fdr),
                       "random_state": int(random_state), "link_by": list(al.get("link_by") or [])},
        "n_samples": n,
        "n_microbes": n_my, "n_metabolites": n_t,
        "n_background_pairs": int(len(bg_idx)),
        "background_note": bg_note,
        "linked_pairs": linked_df,
        "statistics": stats,
        "report_table": {"title": "", "rows": []},
        "significant_features": [],
        "n_significant": n_sig,
        "plot_data": fig,
        "plots": {"abs_r_histogram": fig, "linked_pairs_scatter": _linked_scatter(pair_rows, float(fdr))},
        "report_text": report_text,
        "unmatched": {"microbes": unmatched_microbes, "metabolites": unmatched_metabolites},
        "alignment": {k: v for k, v in al.items() if k.startswith("n_") or k == "link_by"},
    }
    # report_table / significant_features: plain records, capped for the PDF
    cap = 100
    rows = linked_df.head(cap).to_dict(orient="records")
    for row in rows:
        for k in ("r", "abs_r", "p", "q"):
            row[k] = float(f"{row[k]:.4g}") if np.isfinite(row[k]) else None
    result["report_table"] = {
        "title": (f"User-supplied links: {len(pair_rows)} pairs"
                  + (f" (first {cap} by |r|)" if len(pair_rows) > cap else "")),
        "rows": sanitize_json(rows),
    }
    sig = linked_df[linked_df["q"] < float(fdr)] if n_sig else linked_df
    result["significant_features"] = top_table(
        sig.head(10), columns=["microbe", "metabolite", "microbe_feature", "metabolite_feature", "r", "p", "q"])
    # keep the pairs table a live DataFrame (extra tables are welcome) while the
    # rest of the payload passes through the JSON-safety net
    payload = {k: v for k, v in result.items() if k != "linked_pairs"}
    out = sanitize_json(payload)
    out["linked_pairs"] = linked_df
    return out
