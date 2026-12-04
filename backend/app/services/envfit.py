"""Envfit-style environmental vector fitting (vegan::envfit analogue).

Fits numeric metadata variables onto an ordination (internal Bray-Curtis
PCoA of the community table, or user-supplied coordinates) and projects
them as direction vectors: per variable the multiple-R² of
z ~ PCoA coordinates with a permutation p-value, plus categorical-factor
level centroids — the standard overlay on Zhang 2026 / Gao 2026 ordination
panels.

Pure Python (numpy/OLS + permutations); provenance discloses it is the
linear-projection formulation of envfit, not vegan's code.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
from scipy.spatial.distance import pdist, squareform

_PROVENANCE = (
    "envfit-style vector fitting v1 (pure Python): multiple-R² of each "
    "numeric variable on the PCoA coordinates with permutation p-values "
    "(n_perm shuffles), categorical factors summarised as level centroids. "
    "This mirrors vegan::envfit's linear formulation; it is NOT the R "
    "implementation."
)


def _pcoa_from_table(df_features_by_samples: pd.DataFrame,
                     n_components: int = 2) -> np.ndarray:
    rel = df_features_by_samples.div(
        df_features_by_samples.sum(axis=0).replace(0, np.nan),
        axis=1).fillna(0)
    D = squareform(pdist(rel.T.values, metric="braycurtis"))
    n = D.shape[0]
    G = -0.5 * (D ** 2)
    G = G - G.mean(axis=0, keepdims=True) - G.mean(axis=1, keepdims=True) \
        + G.mean()
    eig, vec = np.linalg.eigh(G)
    order = np.argsort(-eig)[:n_components]
    coords = vec[:, order] * np.sqrt(np.maximum(eig[order], 0))
    return coords


def run_envfit(
    df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    variables: Optional[List[str]] = None,
    n_components: int = 2,
    n_permutations: int = 999,
    random_state: int = 42,
) -> Dict[str, Any]:
    """df: features x samples; metadata_df indexed by sample id."""
    if df is None or df.empty:
        raise ValueError("envfit needs a feature table")
    if metadata_df is None or metadata_df.empty:
        raise ValueError("envfit needs metadata with numeric or "
                         "categorical variables")

    common = df.columns.intersection(metadata_df.index)
    if len(common) < 6:
        raise ValueError(f"too few shared samples for envfit ({len(common)})")

    coords = _pcoa_from_table(df[common], n_components=n_components)
    meta = metadata_df.loc[common]

    cols = variables if variables else [
        c for c in meta.columns
        if pd.api.types.is_numeric_dtype(meta[c])
        and meta[c].nunique(dropna=True) >= 3]
    factor_cols = [] if variables else [
        c for c in meta.columns
        if not pd.api.types.is_numeric_dtype(meta[c])
        and 2 <= meta[c].nunique(dropna=True) <= 6]

    rng = np.random.default_rng(random_state)

    def _fit_vector(z: np.ndarray) -> Dict[str, Any]:
        mask = np.isfinite(z)
        if mask.sum() < 6:
            return None
        Z = np.column_stack([np.ones(mask.sum()), coords[mask]])
        beta, *_ = np.linalg.lstsq(Z, z[mask], rcond=None)
        pred = Z @ beta
        ss_res = float(((z[mask] - pred) ** 2).sum())
        ss_tot = float(((z[mask] - z[mask].mean()) ** 2).sum())
        r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 0.0
        count = 0
        for _ in range(n_permutations):
            zp = rng.permutation(z[mask])
            bp, *_ = np.linalg.lstsq(Z, zp, rcond=None)
            pp = Z @ bp
            r2p = 1 - float(((zp - pp) ** 2).sum()) / ss_tot \
                if ss_tot > 0 else 0.0
            if r2p >= r2:
                count += 1
        pval = (count + 1) / (n_permutations + 1)
        direction = beta[1:] / (np.linalg.norm(beta[1:]) or 1.0)
        return {"r2": round(r2, 4), "pvalue": round(pval, 4),
                "direction": [round(float(d), 4) for d in direction]}

    vectors = []
    for c in cols:
        z = pd.to_numeric(meta[c], errors="coerce").values.astype(float)
        fit = _fit_vector(z)
        if fit is not None:
            vectors.append({"variable": c, **fit})
    vectors.sort(key=lambda v: v["pvalue"])

    centroids = []
    for c in factor_cols:
        for level, grp in meta.groupby(c):
            ids = [i for i, v in enumerate(meta.index) if v in grp.index]
            if len(ids) < 3:
                continue
            centroids.append({
                "variable": c, "level": str(level), "n": len(ids),
                "position": [round(float(coords[ids, 0].mean()), 4),
                             round(float(coords[ids, 1].mean()), 4)],
            })

    # BH over vector p-values
    if vectors:
        vectors.sort(key=lambda v: v["pvalue"])
        m = len(vectors)
        prev = 1.0
        for rank in range(m, 0, -1):
            v = vectors[rank - 1]
            prev = min(prev, v["pvalue"] * m / rank)
            v["qvalue"] = round(min(prev, 1.0), 4)
        vectors.sort(key=lambda v: v["qvalue"])

    sig = [v for v in vectors if v["qvalue"] < 0.05]
    sample_ids = [str(s) for s in common]
    arrow_data = [{
        "type": "scatter",
        "mode": "markers",
        "x": coords[:, 0].tolist(),
        "y": coords[:, 1].tolist(),
        "text": sample_ids,
        "marker": {"size": 6, "color": "#7f7f7f", "opacity": 0.6},
        "showlegend": False,
    }]
    for v in sig:
        scale = max(abs(coords[:, 0]).max(), abs(coords[:, 1]).max(), 1e-9)
        dx, dy = v["direction"][0] * scale, v["direction"][1] * scale
        arrow_data.append({
            "type": "scatter",
            "mode": "lines+text",
            "x": [0, dx], "y": [0, dy],
            "text": [None, v["variable"]],
            "textposition": "top center",
            "line": {"color": "#d62728", "width": 2},
            "name": f"{v['variable']} (q={v['qvalue']:.3g})",
        })
    plot = {
        "data": arrow_data,
        "layout": {
            "title": "PCoA with envfit vectors (q<0.05)",
            "xaxis": {"title": "PCoA 1"},
            "yaxis": {"title": "PCoA 2"},
        },
    }
    return {
        "vectors": vectors,
        "n_vectors_significant": len(sig),
        "factor_centroids": centroids,
        "n_permutations": n_permutations,
        "provenance": _PROVENANCE,
        "plot_data": plot,
        "statistics": {
            "n_variables_fitted": len(vectors),
            "n_significant": len(sig),
            "permutation_test": f"n={n_permutations}",
        },
    }
