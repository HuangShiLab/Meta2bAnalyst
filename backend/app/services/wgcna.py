"""
Meta2bAnalyst - WGCNA Module (Weighted Gene Co-expression Network Analysis)
Adapted for microbiome co-occurrence network analysis.

Implements:
  1. Soft-thresholding adjacency construction (|correlation|^power)
  2. Topological Overlap Matrix (TOM) approximation
  3. Hierarchical clustering + dynamic tree cut for module detection
  4. Module-trait correlation heatmap
  5. Interactive Plotly dendrogram and heatmap visualization

Reference:
  Langfelder P, Horvath S. (2008) WGCNA: an R package for weighted
  correlation network analysis. BMC Bioinformatics 9:559.
"""
import logging
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from scipy.cluster.hierarchy import linkage, dendrogram, fcluster
from scipy.spatial.distance import squareform
from scipy.stats import spearmanr

logger = logging.getLogger(__name__)


def _sanitize_json(obj: Any) -> Any:
    """Recursively convert numpy types to native Python types for JSON serialization."""
    if isinstance(obj, (np.bool_, np.bool)):
        return bool(obj)
    if isinstance(obj, (np.integer, np.int64, np.int32)):
        return int(obj)
    if isinstance(obj, (np.floating, np.float64, np.float32)):
        return float(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, dict):
        return {k: _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json(v) for v in obj]
    if isinstance(obj, pd.DataFrame):
        return _sanitize_json(obj.to_dict(orient="records"))
    if isinstance(obj, pd.Series):
        return _sanitize_json(obj.to_dict())
    return obj


def _soft_threshold(correlation: np.ndarray, power: int) -> np.ndarray:
    """Apply soft-thresholding to correlation matrix."""
    adjacency = np.abs(correlation) ** power
    np.fill_diagonal(adjacency, 0.0)
    return adjacency


def _tom_similarity(adjacency: np.ndarray) -> np.ndarray:
    """Compute Topological Overlap Matrix (TOM) approximation.

    TOM_ij = (sum_k(a_ik * a_kj) + a_ij) / (min(k_i, k_j) + 1 - a_ij)
    """
    n = adjacency.shape[0]
    k = adjacency.sum(axis=1)
    a2 = adjacency @ adjacency
    numerator = a2 + adjacency
    k_min = np.minimum.outer(k, k)
    denominator = k_min + 1.0 - adjacency
    with np.errstate(divide="ignore", invalid="ignore"):
        tom = numerator / denominator
    np.fill_diagonal(tom, 1.0)
    tom = np.clip(tom, 0.0, 1.0)
    return tom


def _tom_dissimilarity(tom: np.ndarray) -> np.ndarray:
    """Convert TOM similarity to dissimilarity for clustering."""
    return 1.0 - tom


def _dynamic_tree_cut(
    linkage_matrix: np.ndarray,
    min_cluster_size: int = 10,
    cut_height: Optional[float] = None,
    deep_split: int = 2,
) -> np.ndarray:
    """Simplified dynamic tree cut for hierarchical clustering."""
    n_obs = linkage_matrix.shape[0] + 1

    if cut_height is None:
        max_dist = linkage_matrix[:, 2].max()
        cut_height = max_dist * 0.75

    labels = fcluster(linkage_matrix, t=cut_height, criterion="distance")
    labels = labels - 1

    # Merge small clusters
    unique, counts = np.unique(labels, return_counts=True)
    small_clusters = unique[counts < min_cluster_size]

    if len(small_clusters) > 0:
        large_mask = ~np.isin(labels, small_clusters)
        if large_mask.sum() == 0:
            return labels

        for sc in small_clusters:
            sc_mask = labels == sc
            best_label = -1
            best_count = -1
            for lc in unique[~np.isin(unique, small_clusters)]:
                lc_count = (labels == lc).sum()
                if lc_count > best_count:
                    best_count = lc_count
                    best_label = lc
            if best_label >= 0:
                labels[sc_mask] = best_label

    unique_labels = np.unique(labels)
    label_map = {old: new for new, old in enumerate(unique_labels)}
    labels = np.array([label_map[l] for l in labels])
    return labels


def _merge_similar_modules(
    data: np.ndarray,
    labels: np.ndarray,
    cut_height: float = 0.25,
) -> np.ndarray:
    """Merge modules with similar eigengene profiles."""
    from sklearn.decomposition import PCA

    unique_labels = np.unique(labels)
    if len(unique_labels) <= 1:
        return labels

    eigengenes = {}
    for lab in unique_labels:
        mask = labels == lab
        if mask.sum() < 2:
            eigengenes[lab] = data[:, mask].flatten()
            continue
        mod_data = data[:, mask]
        pca = PCA(n_components=1)
        eg = pca.fit_transform(mod_data)[:, 0]
        eigengenes[lab] = eg

    n_modules = len(unique_labels)
    eg_corr = np.zeros((n_modules, n_modules))
    for i, lab_i in enumerate(unique_labels):
        for j, lab_j in enumerate(unique_labels):
            if i == j:
                eg_corr[i, j] = 1.0
            else:
                r = np.corrcoef(eigengenes[lab_i], eigengenes[lab_j])[0, 1]
                eg_corr[i, j] = r if not np.isnan(r) else 0.0

    merge_threshold = 1.0 - cut_height
    merged = labels.copy()

    for i in range(n_modules):
        for j in range(i + 1, n_modules):
            if eg_corr[i, j] > merge_threshold:
                lab_i, lab_j = unique_labels[i], unique_labels[j]
                size_i = (merged == lab_i).sum()
                size_j = (merged == lab_j).sum()
                if size_i >= size_j:
                    merged[merged == lab_j] = lab_i
                else:
                    merged[merged == lab_i] = lab_j

    unique_merged = np.unique(merged)
    label_map = {old: new for new, old in enumerate(unique_merged)}
    merged = np.array([label_map[l] for l in merged])
    return merged


def _compute_module_trait_correlation(
    data: np.ndarray,
    labels: np.ndarray,
    metadata: pd.DataFrame,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Compute module-trait correlations and p-values."""
    from sklearn.decomposition import PCA

    unique_labels = np.unique(labels)
    n_modules = len(unique_labels)

    eigengenes = {}
    for lab in unique_labels:
        mask = labels == lab
        if mask.sum() < 2:
            eigengenes[lab] = data[:, mask].flatten()
        else:
            mod_data = data[:, mask]
            pca = PCA(n_components=1)
            eg = pca.fit_transform(mod_data)[:, 0]
            eigengenes[lab] = eg

    numeric_cols = [c for c in metadata.columns if pd.api.types.is_numeric_dtype(metadata[c])]

    if len(numeric_cols) == 0:
        idx = [f"Module_{i}" for i in unique_labels]
        return pd.DataFrame(index=idx), pd.DataFrame(index=idx)

    corr_matrix = np.zeros((n_modules, len(numeric_cols)))
    pval_matrix = np.ones((n_modules, len(numeric_cols)))

    for i, lab in enumerate(unique_labels):
        eg = eigengenes[lab]
        for j, col in enumerate(numeric_cols):
            trait = metadata[col].values
            valid = ~(np.isnan(eg) | np.isnan(trait))
            if valid.sum() < 3:
                continue
            try:
                r, p = spearmanr(eg[valid], trait[valid])
                corr_matrix[i, j] = r if not np.isnan(r) else 0.0
                pval_matrix[i, j] = p if not np.isnan(p) else 1.0
            except Exception:
                pass

    module_names = [f"Module_{i}" for i in unique_labels]
    corr_df = pd.DataFrame(corr_matrix, index=module_names, columns=numeric_cols)
    pval_df = pd.DataFrame(pval_matrix, index=module_names, columns=numeric_cols)
    return corr_df, pval_df


def _get_module_colors(n_modules: int) -> List[str]:
    """Return a palette of distinct colors for modules."""
    colors = [
        "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
        "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf",
        "#aec7e8", "#ffbb78", "#98df8a", "#ff9896", "#c5b0d5",
        "#c49c94", "#f7b6d2", "#c7c7c7", "#dbdb8d", "#9edae5",
        "#393b79", "#637939", "#8c6d31", "#843c39", "#7b4173",
        "#de9ed6", "#3182bd", "#6baed6", "#9ecae1", "#c6dbef",
    ]
    if n_modules <= len(colors):
        return colors[:n_modules]
    rng = np.random.RandomState(42)
    extra = [
        f"#{rng.randint(0, 256):02x}{rng.randint(0, 256):02x}{rng.randint(0, 256):02x}"
        for _ in range(n_modules - len(colors))
    ]
    return colors + extra


def plotly_dendrogram_with_modules(
    linkage_matrix: np.ndarray,
    labels: np.ndarray,
    feature_names: List[str],
    width: int = 1000,
    height: int = 600,
    color_of: Optional[Dict[Any, str]] = None,
    name_of: Optional[Dict[Any, str]] = None,
) -> dict:
    """Generate a dendrogram plot with module color bars.

    ``color_of``/``name_of`` map a label to its bar colour and legend name (used
    by the R engine, which reports WGCNA colour names with grey for unassigned
    features); without them the built-in palette and "Module <label>" are used.
    """
    n_obs = linkage_matrix.shape[0] + 1
    colors = _get_module_colors(len(np.unique(labels)))

    dendro = dendrogram(linkage_matrix, no_plot=True, color_threshold=0)
    leaves = dendro["leaves"]

    ordered_labels = labels[leaves]
    ordered_names = [feature_names[i] for i in leaves]
    module_colors = [
        color_of[int(l)] if color_of is not None and int(l) in color_of else colors[int(l) % len(colors)]
        for l in ordered_labels
    ]
    label_name = lambda lab: (  # noqa: E731
        name_of[int(lab)] if name_of is not None and int(lab) in name_of else f"Module {lab}"
    )

    icoord = np.array(dendro["icoord"])
    dcoord = np.array(dendro["dcoord"])

    edge_x = []
    edge_y = []
    for i in range(icoord.shape[0]):
        edge_x.extend([icoord[i, 0], icoord[i, 1], icoord[i, 2], icoord[i, 3], None])
        edge_y.extend([dcoord[i, 0], dcoord[i, 1], dcoord[i, 2], dcoord[i, 3], None])

    fig = go.Figure()

    fig.add_trace(go.Scatter(
        x=edge_x, y=edge_y,
        mode="lines",
        line=dict(color="#334155", width=1),
        hoverinfo="skip",
        showlegend=False,
    ))

    max_y = dcoord[:, [0, 3]].max() if dcoord.size > 0 else 1.0
    bar_height = max_y * 0.05

    fig.add_trace(go.Bar(
        x=list(range(n_obs)),
        y=[bar_height] * n_obs,
        marker=dict(color=module_colors),
        width=1.0,
        showlegend=False,
        hoverinfo="text",
        hovertext=[f"{name}<br>{label_name(ordered_labels[i])}" for i, name in enumerate(ordered_names)],
        opacity=1.0,
    ))

    fig.update_layout(
        title="WGCNA Dendrogram and Module Assignment",
        xaxis=dict(showgrid=False, zeroline=False, showticklabels=False),
        yaxis=dict(showgrid=False, zeroline=False, title="Distance"),
        plot_bgcolor="white",
        width=width,
        height=height,
        margin=dict(l=60, r=40, t=80, b=80),
        barmode="stack",
    )

    unique_modules = np.unique(ordered_labels)
    for mod in unique_modules:
        fig.add_trace(go.Scatter(
            x=[None], y=[None],
            mode="markers",
            marker=dict(size=12, color=color_of[int(mod)] if color_of is not None and int(mod) in color_of else colors[mod % len(colors)]),
            name=label_name(mod),
            showlegend=True,
        ))

    fig.update_layout(
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=-0.15,
            xanchor="center",
            x=0.5,
        ),
    )

    return fig.to_dict()


def plotly_module_trait_heatmap(
    corr_df: pd.DataFrame,
    pval_df: pd.DataFrame,
    width: int = 700,
    height: int = 500,
) -> dict:
    """Generate module-trait correlation heatmap."""
    if corr_df.empty or corr_df.shape[1] == 0:
        fig = go.Figure()
        fig.update_layout(
            title="Module-Trait Correlation (no numeric traits)",
            width=width, height=height,
        )
        return fig.to_dict()

    sig_text = pval_df.map(
        lambda p: "***" if p < 0.001 else "**" if p < 0.01 else "*" if p < 0.05 else ""
    )
    hover_text = [
        [
            f"{corr_df.index[i]} × {corr_df.columns[j]}<br>"
            f"r = {corr_df.iloc[i, j]:.3f}<br>p = {pval_df.iloc[i, j]:.4f}"
            for j in range(corr_df.shape[1])
        ]
        for i in range(corr_df.shape[0])
    ]

    fig = go.Figure(data=go.Heatmap(
        z=corr_df.values,
        x=corr_df.columns.tolist(),
        y=corr_df.index.tolist(),
        colorscale="RdBu_r",
        zmid=0,
        zmin=-1,
        zmax=1,
        text=sig_text.values,
        texttemplate="%{text}",
        textfont=dict(size=10, color="black"),
        hoverongaps=False,
        hovertemplate="%{customdata}<extra></extra>",
        customdata=hover_text,
    ))

    fig.update_layout(
        title="Module-Trait Correlation",
        xaxis_title="Trait",
        yaxis_title="Module",
        template="plotly_white",
        width=width,
        height=height,
        margin=dict(l=100, r=40, t=60, b=80),
    )

    return fig.to_dict()


def plotly_module_adjacency_heatmap(
    adjacency: np.ndarray,
    labels: np.ndarray,
    feature_names: List[str],
    width: int = 700,
    height: int = 700,
) -> dict:
    """Generate adjacency matrix heatmap ordered by modules."""
    order = np.argsort(labels)
    adj_sorted = adjacency[np.ix_(order, order)]

    fig = go.Figure(data=go.Heatmap(
        z=adj_sorted,
        x=[feature_names[i] for i in order],
        y=[feature_names[i] for i in order],
        colorscale="YlOrRd",
        zmin=0,
        zmax=1,
        hoverongaps=False,
        hovertemplate="%{x} × %{y}<br>Adj: %{z:.3f}<extra></extra>",
        colorbar=dict(title="Adjacency", x=1.02),
    ))

    fig.update_layout(
        title="Adjacency Matrix (ordered by module)",
        template="plotly_white",
        width=width,
        height=height,
        xaxis=dict(showticklabels=False),
        yaxis=dict(showticklabels=False),
        margin=dict(l=40, r=100, t=60, b=40),
    )

    return fig.to_dict()


ENGINE_R = "R::WGCNA::blockwiseModules"
ENGINE_PYTHON = "python-approx::TOM-cluster"

REFERENCE = ("Langfelder P, Horvath S. WGCNA: an R package for weighted correlation network "
             "analysis. BMC Bioinformatics 9:559 (2008), doi:10.1186/1471-2105-9-559")

APPROXIMATION_NOTE = (
    "Spearman correlation matrix, |r|^power adjacency with an approximate TOM and a "
    "fixed-height tree cut. It is not WGCNA's module detection (no soft-threshold "
    "diagnostic, no dynamic tree cut, no eigengene merging) and must not be reported as WGCNA."
)

#: most features the dendrogram and adjacency heatmap are drawn for
MAX_PLOTTED_FEATURES = 400

#: WGCNA module colours that plotly cannot parse by name (the rest are CSS colours)
WGCNA_COLOR_HEX = {
    "grey60": "#999999", "grey40": "#666666", "darkgrey": "#595959", "lightyellow": "#ffffe0",
    "greenyellow": "#adff2f", "lightcyan": "#e0ffff", "midnightblue": "#191970",
    "darkturquoise": "#00ced1", "firebrick4": "#ff3030", "darkolivegreen": "#556b2f",
    "lightsteelblue": "#b0c4de", "paleturquoise": "#afeeee", "darkmagenta": "#8b008b",
    "mediumpurple3": "#8968cd", "lightpink2": "#eea2ad", "darkseagreen4": "#698b69",
    "brown4": "#8b2323", "lightslateblue": "#8470ff", "antiquewhite2": "#eedfcc",
}


def _python_wgcna(
    df: pd.DataFrame,
    metadata_df: Optional[pd.DataFrame],
    power: int,
    min_module_size: int,
    merge_cut_height: float,
) -> Dict[str, Any]:
    """The original Python path, kept as the disclosed approximation."""
    data = df.values.T.astype(float)
    n_samples, n_features = data.shape
    feature_names = df.index.tolist()

    if n_features < 2:
        return {
            "error": "Need at least 2 features for WGCNA",
            "n_modules": 0,
            "plot_data": {},
            "statistics": {},
        }

    var_mask = df.var(axis=1) > 0
    if not var_mask.all():
        df = df.loc[var_mask]
        data = df.values.T.astype(float)
        n_features = data.shape[1]
        feature_names = df.index.tolist()
        logger.info(f"Removed {(~var_mask).sum()} zero-variance features")

    logger.info("Computing Spearman correlation matrix")
    corr_mat = np.ones((n_features, n_features), dtype=float)
    for i in range(n_features):
        for j in range(i + 1, n_features):
            x, y = data[:, i], data[:, j]
            if np.std(x) == 0 or np.std(y) == 0:
                corr_mat[i, j] = corr_mat[j, i] = 0.0
                continue
            try:
                r, _ = spearmanr(x, y)
                corr_mat[i, j] = corr_mat[j, i] = float(r) if not np.isnan(r) else 0.0
            except Exception:
                corr_mat[i, j] = corr_mat[j, i] = 0.0
    np.fill_diagonal(corr_mat, 1.0)
    corr_mat = np.clip(corr_mat, -1.0, 1.0)

    adjacency = _soft_threshold(corr_mat, power)
    tom = _tom_similarity(adjacency)
    linkage_matrix = linkage(squareform(_tom_dissimilarity(tom), checks=False), method="average")
    labels = _dynamic_tree_cut(linkage_matrix, min_cluster_size=min_module_size, deep_split=2)
    labels = _merge_similar_modules(data, labels, cut_height=merge_cut_height)
    n_modules = len(np.unique(labels))

    trait_corr = trait_pval = None
    if metadata_df is not None:
        common_samples = df.columns.intersection(metadata_df.index)
        if len(common_samples) > 0:
            meta_aligned = metadata_df.loc[common_samples]
            data_aligned = df[common_samples].values.T.astype(float)
            trait_corr, trait_pval = _compute_module_trait_correlation(data_aligned, labels, meta_aligned)

    plot_data = {
        "dendrogram": plotly_dendrogram_with_modules(linkage_matrix, labels, feature_names),
        "adjacency_heatmap": plotly_module_adjacency_heatmap(adjacency, labels, feature_names),
    }
    if trait_corr is not None and not trait_corr.empty:
        plot_data["trait_heatmap"] = plotly_module_trait_heatmap(trait_corr, trait_pval)

    statistics = {
        "n_features": n_features,
        "n_samples": n_samples,
        "n_modules": n_modules,
        "power": power,
        "min_module_size": min_module_size,
        "merge_cut_height": merge_cut_height,
        "module_sizes": {
            f"Module_{k}": int(v)
            for k, v in pd.Series(labels).value_counts().sort_index().to_dict().items()
        },
        "mean_connectivity": float(adjacency.sum(axis=1).mean()),
        "median_connectivity": float(np.median(adjacency.sum(axis=1))),
    }
    if trait_corr is not None and not trait_corr.empty:
        statistics["trait_correlations"] = _sanitize_json(trait_corr.to_dict())
        statistics["trait_pvalues"] = _sanitize_json(trait_pval.to_dict())
    statistics["module_membership"] = {
        f"Module_{lab}": [feature_names[i] for i in range(n_features) if labels[i] == lab]
        for lab in np.unique(labels)
    }
    return {"plot_data": plot_data, "statistics": statistics}


def _eigengene_trait_correlations(
    eigengenes: pd.DataFrame, metadata: Optional[pd.DataFrame]
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Spearman correlation and p-values between module eigengenes and numeric traits."""
    if metadata is None or eigengenes.shape[1] == 0:
        return pd.DataFrame(), pd.DataFrame()
    meta = metadata.copy()
    meta.index = [str(s) for s in meta.index]
    meta = meta[~meta.index.duplicated(keep="first")]
    numeric = [c for c in meta.columns if pd.api.types.is_numeric_dtype(meta[c])]
    if not numeric:
        return pd.DataFrame(), pd.DataFrame()
    common = [s for s in eigengenes.index if s in set(meta.index)]
    if len(common) < 5:
        return pd.DataFrame(), pd.DataFrame()
    E = eigengenes.loc[common]
    T = meta.loc[common, numeric].apply(pd.to_numeric, errors="coerce")
    corr = np.zeros((E.shape[1], len(numeric)))
    pval = np.ones_like(corr)
    for i, mod in enumerate(E.columns):
        for j, col in enumerate(numeric):
            e, t = E[mod].to_numpy(dtype=float), T[col].to_numpy(dtype=float)
            ok = ~(np.isnan(e) | np.isnan(t))
            if ok.sum() < 5:
                continue
            r, p = spearmanr(e[ok], t[ok])
            if not (np.isnan(r) or np.isnan(p)):
                corr[i, j], pval[i, j] = float(r), float(p)
    return (
        pd.DataFrame(corr, index=E.columns, columns=numeric),
        pd.DataFrame(pval, index=E.columns, columns=numeric),
    )


def _cross_layer_table(eigengenes: pd.DataFrame, other: pd.DataFrame) -> pd.DataFrame:
    """Spearman association between every module eigengene and every feature of the other layer."""
    from app.services.multiomics_common import bh_fdr, corr_matrix, correlation_pvalues

    common = [s for s in eigengenes.index if s in set(other.index)]
    if len(common) < 8 or eigengenes.shape[1] == 0:
        return pd.DataFrame(columns=["module", "feature", "rho", "p", "q", "n_samples"])
    E = eigengenes.loc[common]
    O = other.loc[common, [c for c in other.columns if other[c].var(axis=0, ddof=0) > 0]]
    R = corr_matrix(np.asarray(E.values, dtype=float), np.asarray(O.values, dtype=float), "spearman")
    P = correlation_pvalues(R, len(common))
    Q = bh_fdr(P)
    rows = []
    for i, mod in enumerate(E.columns):
        for j, feat in enumerate(O.columns):
            rows.append((mod, feat, float(R[i, j]), float(P[i, j]), float(Q[i, j]), len(common)))
    return pd.DataFrame(rows, columns=["module", "feature", "rho", "p", "q", "n_samples"])


def _adjacency(cor: np.ndarray, power: int, network_type: str) -> np.ndarray:
    """WGCNA adjacency for a correlation matrix (same definitions as the R side)."""
    if network_type == "signed":
        a = ((1.0 + cor) / 2.0) ** power
    elif network_type == "signed hybrid":
        a = np.clip(cor, 0.0, None) ** power
    else:
        a = np.abs(cor) ** power
    np.fill_diagonal(a, 0.0)
    return a


def _r_wgcna_path(
    data: pd.DataFrame,
    other: Optional[pd.DataFrame],
    metadata: Optional[pd.DataFrame],
    options: Dict[str, Any],
) -> Dict[str, Any]:
    """Run the R engine and assemble plots, tables and the cross-layer association."""
    from app.services import r_wgcna as rw
    from app.services.multiomics_common import top_table

    res = rw.r_wgcna(data, **options)
    features = data.columns.tolist()
    label_values = [int(v) for v in np.asarray(res["labels"]).ravel().tolist()]
    if len(label_values) != len(features):
        # blockwiseModules reports `goodGenes` for features it dropped (e.g.
        # zero-variance or imputation-failed); with WGCNA 1.74 the colours still
        # cover every input feature (dropped ones grey), but if that ever
        # changes a silent re-index would mislabel every feature
        n_bad = int((~np.asarray(res["good_genes"], dtype=bool).ravel()).sum())
        raise RuntimeError(
            f"WGCNA returned {len(label_values)} module labels for {len(features)} features "
            f"({n_bad} flagged by goodGenes); refusing to shift labels onto the wrong features"
        )
    labels = pd.Series(label_values, index=features, dtype=int)
    name_of_label = {int(lab): col for lab, col in zip(res["labels"], res["colors"])}
    module_ids = [m for m in sorted(set(labels.tolist())) if m != 0]

    mes = res["mes"]
    if "sample" in mes.columns:
        mes = mes.set_index("sample")
    mes.index = [str(s) for s in mes.index]
    mes = mes.loc[[s for s in data.index if s in set(mes.index)]]
    if module_ids:
        eig = pd.DataFrame({name_of_label[m]: mes[f"ME{m}"] for m in module_ids if f"ME{m}" in mes.columns})
        eig = eig.loc[[s for s in data.index if s in set(mes.index)]]
    else:
        eig = pd.DataFrame(index=data.index)   # every feature unassigned

    # module membership (kME): correlation of each feature with its module eigengene
    D = data.loc[eig.index]
    kme = pd.Series(np.nan, index=features, dtype=float)
    for m in module_ids:
        members = labels.index[labels == m]
        if len(members) == 0 or name_of_label[m] not in eig.columns:
            continue
        e = eig[name_of_label[m]].to_numpy(dtype=float)
        for f in members:
            x = D[f].to_numpy(dtype=float)
            if np.std(x) > 0 and np.std(e) > 0:
                kme[f] = float(np.corrcoef(x, e)[0, 1])
    feature_table = pd.DataFrame({
        "feature": features,
        "module": [name_of_label[int(m)] for m in labels.tolist()],
        "label": [int(m) for m in labels.tolist()],
        "kME": [None if pd.isna(kme[f]) else float(kme[f]) for f in features],
        "_kme": kme.to_numpy(dtype=float),
    })
    module_table = pd.DataFrame([
        {
            "module": name_of_label[m], "label": m, "n_features": int((labels == m).sum()),
            "median_kME": float(np.nanmedian(kme[labels == m].to_numpy(dtype=float))),
        }
        for m in module_ids
    ])

    trait_corr, trait_pval = _eigengene_trait_correlations(eig, metadata) if module_ids else (pd.DataFrame(), pd.DataFrame())
    if not trait_corr.empty and len(module_table):
        best = []
        for mod in trait_corr.index:
            pvals = trait_pval.loc[mod].to_numpy(dtype=float)
            j = int(np.nanargmin(pvals))
            best.append((mod, trait_corr.columns[j], float(trait_corr.loc[mod].iloc[j]), float(pvals[j])))
        module_table = module_table.merge(
            pd.DataFrame(best, columns=["module", "trait", "rho", "p"]), on="module", how="left"
        )

    cross = _cross_layer_table(eig, other) if other is not None else pd.DataFrame()
    if len(cross):
        cross = cross.reindex(cross["q"].sort_values().index)
        sig = cross[cross["q"] < 0.05]
        top_cross = cross.groupby("module", group_keys=False).head(5)
    else:
        sig, top_cross = cross, cross

    # ---- plots
    link = rw.hclust_to_linkage(np.asarray(res["merge"]), res["height"])
    leaf_genes = np.asarray(res["leaf_genes"], dtype=int) - 1  # 1-based positions in the input
    plot_data: Dict[str, Any] = {}
    color_of = {m: WGCNA_COLOR_HEX.get(name_of_label[m], name_of_label[m]) for m in name_of_label}
    legend = {
        m: f"{name_of_label[m]} (n={int((labels == m).sum())}{', unassigned' if m == 0 else ''})"
        for m in name_of_label
    }
    if len(features) <= MAX_PLOTTED_FEATURES:
        plot_data["dendrogram"] = plotly_dendrogram_with_modules(
            link, labels.to_numpy()[leaf_genes], [features[i] for i in leaf_genes],
            color_of=color_of, name_of=legend,
        )
        if len(features) >= 3:
            C = np.corrcoef(np.asarray(data.values, dtype=float).T)
            adj = _adjacency(np.nan_to_num(C, nan=0.0), int(res["power"]), options["network_type"])
            order = np.lexsort((leaf_genes, labels.to_numpy()))
            plot_data["adjacency_heatmap"] = plotly_module_adjacency_heatmap(
                adj[np.ix_(order, order)], np.zeros(len(order), dtype=int),
                [features[i] for i in order],
            )
    if not trait_corr.empty:
        plot_data["trait_heatmap"] = plotly_module_trait_heatmap(trait_corr, trait_pval)
    if len(top_cross):
        top_features = (
            top_cross.reindex(top_cross["rho"].abs().sort_values(ascending=False).index)["feature"].unique()[:40]
        )
        sub = cross[cross["feature"].isin(top_features)]
        hm = sub.pivot(index="feature", columns="module", values="rho")
        hm = hm.reindex(index=top_features, columns=[m for m in eig.columns if m in hm.columns])
        star = sub.pivot(index="feature", columns="module", values="q").reindex(index=hm.index, columns=hm.columns)
        text = star.map(
            lambda q: "" if pd.isna(q) else "***" if q < 0.001 else "**" if q < 0.01 else "*" if q < 0.05 else ""
        ).values.tolist()
        fig = go.Figure(data=go.Heatmap(
            z=np.nan_to_num(np.asarray(hm.values, dtype=float), nan=0.0), x=list(hm.columns), y=[str(f) for f in hm.index],
            colorscale="RdBu_r", zmid=0, zmin=-1, zmax=1,
            text=text, texttemplate="%{text}", textfont=dict(size=10, color="black"),
            colorbar=dict(title="Spearman rho"),
            hovertemplate="%{y} × %{x}<br>rho %{z:.3f}<extra></extra>",
        ))
        fig.update_layout(
            title="Module eigengenes vs features of the other layer (BH-adjusted: * q<0.05, ** q<0.01, *** q<0.001)",
            xaxis_title="Module", yaxis_title="Feature", template="plotly_white",
            width=800, height=max(400, 22 * len(hm.index)), margin=dict(l=160),
        )
        plot_data["cross_layer_heatmap"] = fig.to_dict()

    if not module_ids:
        notes = list(res["notes"]) + [
            "No co-expression module was found: every feature stays unassigned (grey). Lower "
            "min_module_size or check that the layer carries enough samples and signal."
        ]
        res["notes"] = notes

    sft = res["sft_table"]
    r2_at_power = mean_k = None
    if sft is not None and len(sft):
        row = sft[sft["power"] == res["power"]]
        if len(row):
            r2_at_power = float(row["scale_free_r2"].iloc[0])
            mean_k = float(row["mean_connectivity"].iloc[0])

    statistics = {
        "n_features": len(features),
        "n_samples": int(data.shape[0]),
        "n_modules": len(module_ids),
        "n_features_assigned": int((labels != 0).sum()),
        "n_features_unassigned": int((labels == 0).sum()),
        "power": res["power"],
        "power_source": (
            "fixed" if options.get("power") is not None
            else ("fallback" if any("power 6" in n for n in res["notes"]) else "auto")
        ),
        "scale_free_r2_at_power": r2_at_power,
        "mean_connectivity": mean_k,
        "min_module_size": options["min_module_size"],
        "merge_cut_height": options["merge_cut_height"],
        "network_type": options["network_type"],
        "correlation": options["correlation"],
        "module_sizes": {name_of_label[m]: int((labels == m).sum()) for m in module_ids},
        "module_table": top_table(module_table, n=50),
        "wgcna_version": res["version"],
        "engine_notes": res["notes"],
    }
    if not trait_corr.empty:
        statistics["trait_correlations"] = _sanitize_json(trait_corr.to_dict())
        statistics["trait_pvalues"] = _sanitize_json(trait_pval.to_dict())
    statistics["module_membership"] = {
        name_of_label[m]: labels.index[labels == m].tolist() for m in module_ids
    }
    top_by_module = {}
    for m in module_ids:
        sub = feature_table[(feature_table["label"] == m) & feature_table["_kme"].notna()]
        sub = sub.reindex(sub["_kme"].abs().sort_values(ascending=False).index).head(10)
        top_by_module[name_of_label[m]] = [{"feature": f, "kME": float(k)} for f, k in zip(sub["feature"], sub["_kme"])]
    statistics["top_features_by_module"] = top_by_module
    if len(cross):
        statistics["cross_layer"] = {
            "n_pairs_tested": int(len(cross)),
            "n_pairs_q_lt_0.05": int((cross["q"] < 0.05).sum()),
            "top_pair": top_table(cross, n=1, columns=["module", "feature", "rho", "p", "q"]),
        }
        statistics["cross_layer_top"] = top_table(cross, n=50, columns=["module", "feature", "rho", "p", "q"])
    return {
        "plot_data": plot_data, "statistics": statistics, "feature_table": feature_table,
        "module_table": module_table, "cross": cross, "sig": sig, "res": res,
        "trait_corr_empty": trait_corr.empty,
    }


def _is_auto_power(power: Any) -> bool:
    if power is None:
        return True
    if isinstance(power, str):
        return power.strip().lower() in ("", "auto", "0")
    return float(power) == 0


def run_wgcna(
    df: pd.DataFrame,
    metadata_df: Optional[pd.DataFrame] = None,
    power: Any = "auto",
    min_module_size: int = 10,
    merge_cut_height: float = 0.25,
    engine: str = "auto",
    network_type: str = "unsigned",
    correlation: str = "pearson",
    other_df: Optional[pd.DataFrame] = None,
    max_minutes: float = 5.0,
    max_features: int = 5000,
) -> Dict[str, Any]:
    """WGCNA co-expression modules on one feature layer.

    With R available the modules come from ``WGCNA::blockwiseModules`` (Langfelder
    & Horvath 2008): the soft threshold is chosen from the scale-free fit unless
    ``power`` is given, then dynamic tree cut and merging of similar modules,
    with module eigengenes.  When ``other_df`` (the other omics layer) is given,
    each module eigengene is correlated with every feature of that layer
    (Spearman, BH-adjusted), which is what links a metabolite module to the
    microbes that track it.  Without R, or with fewer than 15 samples, the call
    falls back to a simplified TOM clustering that is *not* WGCNA and carries
    ``engine='python-approx::TOM-cluster'``.

    Args:
        df: Feature table (features x samples) of the layer to find modules in.
        metadata_df: Optional metadata (samples x traits) for module-trait correlations.
        power: Soft-threshold power; 'auto' or 0 takes WGCNA's pickSoftThreshold
            (6 when no power reaches the scale-free cut-off).
        min_module_size, merge_cut_height: WGCNA parameters of the same names.
        engine: 'auto' (WGCNA when available), 'R' or 'python'.
        network_type: 'unsigned' (|r|^power), 'signed' or 'signed hybrid'.
        correlation: Pearson or Spearman correlations for the network.
        other_df: Optional second layer (features x samples) for the cross-layer
            eigengene association.
        max_minutes: Time budget for each R stage.
        max_features: Most variable features kept when the layer is wider.

    Returns:
        Dictionary with plot_data, statistics, provenance and report_text.
    """
    from app.services import r_wgcna as rw
    from app.services.multiomics_common import (
        FIDELITY_APPROXIMATION, FIDELITY_PUBLISHED, engine_record, fill_feature_mean,
        sanitize_json, to_samples_x_features, top_table,
    )

    if engine not in ("auto", "R", "python"):
        raise ValueError(f"engine must be 'auto', 'R' or 'python'; got {engine!r}")
    auto_power = _is_auto_power(power)
    fixed_power = None if auto_power else int(power)
    if fixed_power is not None and not 1 <= fixed_power <= 30:
        raise ValueError(f"power must be between 1 and 30, or 'auto'; got {power!r}")

    data = to_samples_x_features(df, "data")
    n_missing = int(data.isna().sum().sum())
    data = fill_feature_mean(data.loc[:, data.var(axis=0) > 0])
    dropped_features = 0
    if data.shape[1] > int(max_features):
        keep = data.var(axis=0).sort_values(ascending=False).index[: int(max_features)]
        dropped_features = int(data.shape[1] - len(keep))
        data = data[keep]
    if data.shape[1] < 2:
        raise ValueError("WGCNA needs at least 2 features with variance")
    other = None
    if other_df is not None:
        other = fill_feature_mean(to_samples_x_features(other_df, "other layer"))
        other = other.loc[:, other.var(axis=0) > 0]

    use_r = rw.wgcna_available() if engine == "auto" else engine == "R"
    can_r = use_r and data.shape[0] >= rw.MIN_SAMPLES_WGCNA and data.shape[1] >= 5
    if engine == "R" and not use_r:
        raise RuntimeError(
            "the R package WGCNA is not available in this environment, so WGCNA cannot "
            "be run as published; re-send with engine='python' to run the disclosed "
            "simplified clustering instead"
        )
    if engine == "R" and not can_r:
        raise ValueError(
            f"WGCNA needs at least {rw.MIN_SAMPLES_WGCNA} samples and 5 features; the table "
            f"has {data.shape[0]} samples and {data.shape[1]} features"
        )

    if can_r:
        try:
            out = _r_wgcna_path(data, other, metadata_df, dict(
                power=fixed_power, min_module_size=int(min_module_size),
                merge_cut_height=float(merge_cut_height), network_type=str(network_type),
                correlation=str(correlation), stage_seconds=float(max_minutes) * 60.0,
            ))
        except TimeoutError as exc:
            # the R child process hit its hard limit; say so instead of hanging the step
            raise RuntimeError(f"WGCNA's R process was stopped: {exc}") from exc
        statistics, plot_data = out["statistics"], out["plot_data"]
        provenance = engine_record(
            ENGINE_R, FIDELITY_PUBLISHED, REFERENCE,
            note=f"WGCNA {out['res']['version']} blockwiseModules ({network_type} network, "
                 f"{correlation} correlation, power {out['res']['power']}"
                 + (" chosen by pickSoftThreshold)" if auto_power else " as given)"),
        )
        notes = [
            f"WGCNA (R package {out['res']['version']}) found {statistics['n_modules']} module(s) in "
            f"{statistics['n_features']} features from {statistics['n_samples']} samples: "
            f"{statistics['n_features_assigned']} features assigned to modules, "
            f"{statistics['n_features_unassigned']} unassigned (grey).",
            f"Soft-threshold power {out['res']['power']}"
            + (f", scale-free topology R2 {statistics['scale_free_r2_at_power']:.3f}"
               if statistics["scale_free_r2_at_power"] is not None else "")
            + f" ({network_type} network, {correlation} correlation).",
        ]
        notes += [f"WGCNA note: {n}" for n in out["res"]["notes"]]
        if len(out["cross"]):
            cl = statistics["cross_layer"]
            notes.append(
                f"{cl['n_pairs_q_lt_0.05']} of {cl['n_pairs_tested']} module eigengene x feature "
                "pairs with the other layer reach BH q < 0.05 (Spearman)."
            )
        if not out["trait_corr_empty"]:
            notes.append(
                "Module-trait correlations are Spearman coefficients between eigengenes and "
                "numeric metadata columns; they are descriptive and not adjusted for multiple testing."
            )
        significant = [
            {"module": str(r["module"]), "feature": str(r["feature"]), "rho": float(r["rho"]),
             "p": float(r["p"]), "q": float(r["q"])}
            for _, r in out["sig"].head(200).iterrows()
        ] if len(out["cross"]) else []
        if len(out["cross"]):
            report_table = {
                "title": "Module eigengene x other-layer feature associations (lowest q)",
                "rows": top_table(out["cross"], n=10, columns=["module", "feature", "rho", "p", "q"]),
            }
        else:
            report_table = {"title": "WGCNA modules", "rows": top_table(out["module_table"], n=10)}
    else:
        if not use_r:
            why_approx = "the R package WGCNA is not installed on this server"
        else:
            why_approx = (f"the table has only {data.shape[0]} samples and WGCNA needs at least "
                          f"{rw.MIN_SAMPLES_WGCNA}")
        py = _python_wgcna(data.T, metadata_df, fixed_power or 6, int(min_module_size), float(merge_cut_height))
        if "error" in py:
            return py
        statistics, plot_data = py["statistics"], py["plot_data"]
        provenance = engine_record(ENGINE_PYTHON, FIDELITY_APPROXIMATION, REFERENCE, APPROXIMATION_NOTE)
        notes = [
            f"WGCNA could not be run as published because {why_approx}. What ran instead is a "
            "simplified clustering: Spearman correlations, |r|^power adjacency, an approximate TOM "
            "and a fixed-height tree cut.",
            "This approximation is not WGCNA (no scale-free diagnostic, no dynamic tree cut, no "
            f"eigengene merging) and must not be reported as WGCNA; treat the "
            f"{statistics['n_modules']} module(s) as exploratory.",
        ]
        significant = []
        report_table = {"title": "WGCNA modules (approximation)", "rows": []}

    if dropped_features:
        notes.append(
            f"Only the {data.shape[1]} most variable features were analysed ({dropped_features} dropped)."
        )
    if n_missing:
        notes.append(f"{n_missing} missing values were replaced by the feature mean before the analysis.")

    logger.info(f"WGCNA complete: engine={provenance['engine']}, modules={statistics.get('n_modules')}")
    return {
        "method": "wgcna",
        "module": "wgcna",
        "engine": provenance["engine"],
        "provenance": provenance,
        "parameters": {
            "power": ("auto" if auto_power else fixed_power), "min_module_size": min_module_size,
            "merge_cut_height": merge_cut_height, "engine": engine, "network_type": network_type,
            "correlation": correlation, "cross_layer": other_df is not None,
        },
        "n_samples": int(statistics.get("n_samples", data.shape[0])),
        "n_features": int(statistics.get("n_features", data.shape[1])),
        "plot_data": plot_data,
        "statistics": sanitize_json(statistics),
        "significant_features": significant,
        "n_significant": len(significant),
        "report_table": report_table,
        "report_text": notes,
    }
