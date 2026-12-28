"""
Meta2bAnalyst - DIABLO Module
(Data Integration Analysis for Biomarker discovery using Latent variable
approaches for Omics studies)

Implements a pure-Python DIABLO-style multi-omics integration using
sparse PLS-DA (Partial Least Squares Discriminant Analysis):

  1. Preprocess each block: CLR for microbiome, log1p for metabolome
  2. Block scaling (variance normalization per block)
  3. PLS-DA via sklearn PLSRegression with one-hot encoded group labels
  4. Extract loadings and compute feature importance per block
  5. Cross-validated classification performance (balanced accuracy)
  6. Interactive Plotly sample and loading plots

Reference:
  Singh A, Shannon CP, Gautier B, et al. (2019) DIABLO: an integrative
  approach for identifying key molecular drivers from multi-omics assays.
  Bioinformatics 35(17): 3055-3062.
"""
import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from sklearn.cross_decomposition import PLSRegression
from sklearn.metrics import balanced_accuracy_score, confusion_matrix
from sklearn.model_selection import StratifiedKFold
from sklearn.preprocessing import LabelEncoder, OneHotEncoder
from app.services.multiomics_common import sanitize_json as _sanitize_json

logger = logging.getLogger(__name__)


def _clr_transform(df: pd.DataFrame) -> pd.DataFrame:
    """Centered Log-Ratio transformation with pseudo-count handling."""
    min_nonzero = df[df > 0].min().min()
    if pd.isna(min_nonzero) or min_nonzero == 0:
        min_nonzero = 1e-10
    pseudocount = 0.5 * min_nonzero

    df_pseudo = df + pseudocount
    log_df = np.log(df_pseudo)
    gm = log_df.mean(axis=0)
    clr = log_df.sub(gm, axis=1)
    return clr


def _block_scale(df: pd.DataFrame) -> pd.DataFrame:
    """Scale each block so that the sum of squared variances = 1."""
    total_var = np.sum(df.var(axis=1, skipna=True))
    if total_var > 0:
        scale_factor = np.sqrt(total_var)
        return df / scale_factor
    return df.copy()


def _one_hot_encode_groups(groups: pd.Series) -> Tuple[np.ndarray, np.ndarray]:
    """One-hot encode group labels for PLS-DA."""
    le = LabelEncoder()
    encoded = le.fit_transform(groups)

    ohe = OneHotEncoder(sparse_output=False, categories="auto")
    y_dummy = ohe.fit_transform(encoded.reshape(-1, 1))

    return y_dummy, le.classes_


# ─────────────────────────────── PLS-DA Core


def _run_plsda(
    X: np.ndarray,
    Y: np.ndarray,
    n_components: int = 2,
) -> Dict[str, Any]:
    """Run PLS-DA using sklearn PLSRegression."""
    n_components = min(n_components, X.shape[1], X.shape[0] - 1, Y.shape[1] - 1)
    if n_components < 1:
        raise ValueError("Cannot compute PLS with < 1 component")

    pls = PLSRegression(n_components=n_components, scale=True)
    pls.fit(X, Y)

    x_scores = pls.x_scores_
    y_scores = pls.y_scores_
    x_loadings = pls.x_loadings_
    y_loadings = pls.y_loadings_
    x_weights = pls.x_weights_
    y_pred_proba = pls.predict(X)
    y_pred_class = np.argmax(y_pred_proba, axis=1)

    x_explained = []
    for comp in range(n_components):
        t = x_scores[:, comp].reshape(-1, 1)
        p = x_loadings[:, comp].reshape(-1, 1)
        reconstructed = t @ p.T
        var_explained = np.var(reconstructed, axis=0).sum() / np.var(X, axis=0).sum()
        x_explained.append(float(var_explained))

    return {
        "x_scores": x_scores,
        "y_scores": y_scores,
        "x_loadings": x_loadings,
        "y_loadings": y_loadings,
        "x_weights": x_weights,
        "y_pred_proba": y_pred_proba,
        "y_pred_class": y_pred_class,
        "x_explained_variance": x_explained,
        "n_components": n_components,
    }


def _cross_validate_plsda(
    X: np.ndarray,
    y: np.ndarray,
    groups: pd.Series,
    n_components: int = 2,
    n_folds: int = 5,
) -> Dict[str, Any]:
    """Cross-validate PLS-DA classification performance."""
    le = LabelEncoder()
    group_int = le.fit_transform(groups)

    if len(np.unique(group_int)) < 2:
        return {
            "balanced_accuracy": 1.0,
            "per_fold_accuracy": [1.0],
            "confusion_matrix": [[len(group_int)]],
            "class_labels": le.classes_.tolist(),
        }

    min_class_count = pd.Series(group_int).value_counts().min()
    n_folds = min(n_folds, min_class_count) if min_class_count >= 2 else 2

    skf = StratifiedKFold(n_splits=n_folds, shuffle=True, random_state=42)

    fold_accuracies = []
    all_true = []
    all_pred = []

    for train_idx, test_idx in skf.split(X, group_int):
        X_train, X_test = X[train_idx], X[test_idx]
        y_train = y[train_idx]

        n_comp = min(n_components, X_train.shape[1], X_train.shape[0] - 1, y_train.shape[1] - 1)
        if n_comp < 1:
            continue

        pls = PLSRegression(n_components=n_comp, scale=True)
        pls.fit(X_train, y_train)

        y_pred_proba = pls.predict(X_test)
        y_pred = np.argmax(y_pred_proba, axis=1)

        fold_acc = balanced_accuracy_score(group_int[test_idx], y_pred)
        fold_accuracies.append(fold_acc)

        all_true.extend(group_int[test_idx])
        all_pred.extend(y_pred)

    if len(fold_accuracies) == 0:
        return {
            "balanced_accuracy": 0.0,
            "per_fold_accuracy": [],
            "confusion_matrix": [],
            "class_labels": le.classes_.tolist(),
        }

    cm = confusion_matrix(all_true, all_pred)

    return {
        "balanced_accuracy": float(np.mean(fold_accuracies)),
        "balanced_accuracy_std": float(np.std(fold_accuracies)),
        "per_fold_accuracy": [float(a) for a in fold_accuracies],
        "confusion_matrix": cm.tolist(),
        "class_labels": le.classes_.tolist(),
    }


# ─────────────────────────────── Plotly Visualizations


def _palette(n: int) -> List[str]:
    """Return a color palette with n distinct colors."""
    base = [
        "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
        "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf",
        "#aec7e8", "#ffbb78", "#98df8a", "#ff9896", "#c5b0d5",
    ]
    if n <= len(base):
        return base[:n]
    rng = np.random.RandomState(42)
    extra = [
        f"#{rng.randint(0, 256):02x}{rng.randint(0, 256):02x}{rng.randint(0, 256):02x}"
        for _ in range(n - len(base))
    ]
    return base + extra


def plotly_sample_plot(
    scores: np.ndarray,
    groups: pd.Series,
    sample_names: List[str],
    comp_x: int = 0,
    comp_y: int = 1,
    explained_var: Optional[List[float]] = None,
    width: int = 700,
    height: int = 600,
) -> dict:
    """Generate sample score plot colored by group."""
    n_components = scores.shape[1]
    comp_y = min(comp_y, n_components - 1)

    unique_groups = groups.unique()
    colors = _palette(len(unique_groups))
    fig = go.Figure()

    if n_components == 1:
        rng = np.random.RandomState(42)
        for i, grp in enumerate(unique_groups):
            mask = groups == grp
            x_vals = scores[mask, comp_x]
            y_vals = rng.uniform(-0.3, 0.3, size=x_vals.shape[0])
            fig.add_trace(go.Scatter(
                x=x_vals, y=y_vals,
                mode="markers+text",
                name=str(grp),
                text=[str(s) for s in np.array(sample_names)[mask]],
                textposition="top center",
                textfont=dict(size=8, color="#334155"),
                marker=dict(size=12, color=colors[i % len(colors)], opacity=0.8,
                            line=dict(width=1, color="white")),
                hovertemplate="<b>%{text}</b><br>Comp1: %{x:.3f}<extra></extra>",
            ))
        fig.update_yaxes(showticklabels=False, showgrid=False, zeroline=True,
                         zerolinecolor="#cbd5e1", zerolinewidth=1)
        x_title = "Component 1"
        y_title = ""
    else:
        for i, grp in enumerate(unique_groups):
            mask = groups == grp
            fig.add_trace(go.Scatter(
                x=scores[mask, comp_x],
                y=scores[mask, comp_y],
                mode="markers+text",
                name=str(grp),
                text=[str(s) for s in np.array(sample_names)[mask]],
                textposition="top center",
                textfont=dict(size=8, color="#334155"),
                marker=dict(size=12, color=colors[i % len(colors)], opacity=0.8,
                            line=dict(width=1, color="white")),
                hovertemplate=f"<b>%{{text}}</b><br>Comp{comp_x + 1}: %{{x:.3f}}<br>Comp{comp_y + 1}: %{{y:.3f}}<extra></extra>",
            ))
        x_title = f"Component {comp_x + 1}"
        y_title = f"Component {comp_y + 1}"

    if explained_var and comp_x < len(explained_var):
        x_title += f" ({explained_var[comp_x] * 100:.1f}%)"
    if n_components > 1 and explained_var and comp_y < len(explained_var):
        y_title += f" ({explained_var[comp_y] * 100:.1f}%)"

    fig.update_layout(
        title="DIABLO Sample Plot",
        xaxis_title=x_title,
        yaxis_title=y_title,
        template="plotly_white",
        width=width,
        height=height,
        hovermode="closest",
        legend=dict(orientation="h", yanchor="bottom", y=-0.15, xanchor="center", x=0.5),
    )
    return fig.to_dict()


def plotly_loading_plot(
    loadings: np.ndarray,
    feature_names: List[str],
    block_name: str,
    comp_x: int = 0,
    comp_y: int = 1,
    top_n: int = 30,
    width: int = 700,
    height: int = 600,
) -> dict:
    """Generate loading plot for a single block."""
    n_components = loadings.shape[1]
    comp_y = min(comp_y, n_components - 1)

    if n_components == 1:
        abs_loadings = np.abs(loadings[:, comp_x])
        top_idx = np.argsort(abs_loadings)[::-1][:top_n]
        fig = go.Figure()
        fig.add_trace(go.Bar(
            x=[feature_names[i] for i in top_idx],
            y=loadings[top_idx, comp_x],
            marker_color=["#1f77b4" if v >= 0 else "#d62728" for v in loadings[top_idx, comp_x]],
            hovertemplate="%{x}: %{y:.3f}<extra></extra>",
        ))
        fig.update_layout(
            title=f"DIABLO Loading Plot — {block_name}",
            xaxis_title="Feature",
            yaxis_title=f"Component {comp_x + 1} Loading",
            template="plotly_white",
            width=width,
            height=height,
        )
        return fig.to_dict()

    combined_loading = np.abs(loadings[:, comp_x]) + np.abs(loadings[:, comp_y])
    top_idx = np.argsort(combined_loading)[::-1][:top_n]

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=loadings[:, comp_x], y=loadings[:, comp_y],
        mode="markers",
        marker=dict(size=6, color="#94a3b8", opacity=0.4),
        name="All features",
        hovertemplate="%{text}<extra></extra>",
        text=feature_names,
        showlegend=False,
    ))
    fig.add_trace(go.Scatter(
        x=loadings[top_idx, comp_x],
        y=loadings[top_idx, comp_y],
        mode="markers+text",
        marker=dict(size=10, color="#1f77b4", opacity=0.9,
                    line=dict(width=1, color="white")),
        text=[feature_names[i] for i in top_idx],
        textposition="top center",
        textfont=dict(size=8, color="#0f172a"),
        name=f"Top {top_n} features",
        hovertemplate=f"<b>%{{text}}</b><br>Comp{comp_x + 1}: %{{x:.3f}}<br>Comp{comp_y + 1}: %{{y:.3f}}<extra></extra>",
    ))
    fig.add_hline(y=0, line_dash="dash", line_color="#cbd5e1", line_width=1)
    fig.add_vline(x=0, line_dash="dash", line_color="#cbd5e1", line_width=1)
    fig.update_layout(
        title=f"DIABLO Loading Plot — {block_name}",
        xaxis_title=f"Component {comp_x + 1}",
        yaxis_title=f"Component {comp_y + 1}",
        template="plotly_white",
        width=width,
        height=height,
        hovermode="closest",
        showlegend=False,
    )
    return fig.to_dict()


def plotly_correlation_circle_plot(
    x_loadings: np.ndarray,
    y_loadings: np.ndarray,
    x_feature_names: List[str],
    y_feature_names: List[str],
    comp_x: int = 0,
    comp_y: int = 1,
    top_n: int = 20,
    width: int = 700,
    height: int = 600,
) -> dict:
    """Generate correlation circle plot showing both blocks' loadings."""
    n_components = x_loadings.shape[1]
    comp_y = min(comp_y, n_components - 1)

    if n_components == 1:
        x_abs = np.abs(x_loadings[:, comp_x])
        y_abs = np.abs(y_loadings[:, comp_x])
        x_top_idx = np.argsort(x_abs)[::-1][:top_n]
        y_top_idx = np.argsort(y_abs)[::-1][:top_n]

        fig = make_subplots(rows=1, cols=2, subplot_titles=("Microbiome", "Metabolome"))
        fig.add_trace(go.Bar(
            x=[x_feature_names[i] for i in x_top_idx],
            y=x_loadings[x_top_idx, comp_x],
            marker_color=["#1f77b4" if v >= 0 else "#d62728" for v in x_loadings[x_top_idx, comp_x]],
            name="Microbiome",
        ), row=1, col=1)
        fig.add_trace(go.Bar(
            x=[y_feature_names[i] for i in y_top_idx],
            y=y_loadings[y_top_idx, comp_x],
            marker_color=["#ff7f0e" if v >= 0 else "#d62728" for v in y_loadings[y_top_idx, comp_x]],
            name="Metabolome",
        ), row=1, col=2)
        fig.update_layout(
            title="DIABLO Correlation Circle (1 Component)",
            template="plotly_white",
            width=width,
            height=height,
            showlegend=False,
        )
        return fig.to_dict()

    x_combined = np.abs(x_loadings[:, comp_x]) + np.abs(x_loadings[:, comp_y])
    y_combined = np.abs(y_loadings[:, comp_x]) + np.abs(y_loadings[:, comp_y])
    x_top_idx = np.argsort(x_combined)[::-1][:top_n]
    y_top_idx = np.argsort(y_combined)[::-1][:top_n]

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=x_loadings[:, comp_x], y=x_loadings[:, comp_y],
        mode="markers",
        marker=dict(size=5, color="#1f77b4", opacity=0.4),
        name="Microbiome",
        hovertemplate="%{text}<extra></extra>",
        text=x_feature_names,
    ))
    fig.add_trace(go.Scatter(
        x=y_loadings[:, comp_x], y=y_loadings[:, comp_y],
        mode="markers",
        marker=dict(size=5, color="#ff7f0e", opacity=0.4),
        name="Metabolome",
        hovertemplate="%{text}<extra></extra>",
        text=y_feature_names,
    ))
    fig.add_trace(go.Scatter(
        x=x_loadings[x_top_idx, comp_x],
        y=x_loadings[x_top_idx, comp_y],
        mode="markers+text",
        marker=dict(size=8, color="#1f77b4", opacity=0.9),
        text=[x_feature_names[i] for i in x_top_idx],
        textposition="top center",
        textfont=dict(size=7, color="#0f172a"),
        name="Top Microbiome",
        showlegend=False,
        hovertemplate=f"<b>%{{text}}</b><br>Comp{comp_x + 1}: %{{x:.3f}}<br>Comp{comp_y + 1}: %{{y:.3f}}<extra></extra>",
    ))
    fig.add_trace(go.Scatter(
        x=y_loadings[y_top_idx, comp_x],
        y=y_loadings[y_top_idx, comp_y],
        mode="markers+text",
        marker=dict(size=8, color="#ff7f0e", opacity=0.9),
        text=[y_feature_names[i] for i in y_top_idx],
        textposition="bottom center",
        textfont=dict(size=7, color="#0f172a"),
        name="Top Metabolome",
        showlegend=False,
        hovertemplate=f"<b>%{{text}}</b><br>Comp{comp_x + 1}: %{{x:.3f}}<br>Comp{comp_y + 1}: %{{y:.3f}}<extra></extra>",
    ))

    theta = np.linspace(0, 2 * np.pi, 100)
    fig.add_trace(go.Scatter(
        x=np.cos(theta), y=np.sin(theta),
        mode="lines",
        line=dict(color="#cbd5e1", dash="dash", width=1),
        showlegend=False,
        hoverinfo="skip",
    ))
    fig.add_hline(y=0, line_dash="dot", line_color="#cbd5e1", line_width=1)
    fig.add_vline(x=0, line_dash="dot", line_color="#cbd5e1", line_width=1)

    fig.update_layout(
        title="DIABLO Correlation Circle",
        xaxis_title=f"Component {comp_x + 1}",
        yaxis_title=f"Component {comp_y + 1}",
        template="plotly_white",
        width=width,
        height=height,
        hovermode="closest",
        legend=dict(orientation="h", yanchor="bottom", y=-0.15, xanchor="center", x=0.5),
    )
    return fig.to_dict()


# ─────────────────────────────── Main Runner

#: mixOmics block.splsda as described in the DIABLO paper
ENGINE_R = "R::mixOmics::block.splsda"
#: the concatenation PLS-DA that stands in where R is missing
ENGINE_PYTHON = "python-approx::concatenated-PLS-DA"

REFERENCE = ("Singh A, Shannon CP, Gautier B, et al. DIABLO: an integrative approach to "
             "identifying key molecular drivers from multi-omics assays. Bioinformatics "
             "35:3055-3062 (2019), doi:10.1093/bioinformatics/bty1054; Rohart F, Gautier B, "
             "Singh A, Le Cao KA. mixOmics. PLoS Comput. Biol. 13:e1005752 (2017), "
             "doi:10.1371/journal.pcbi.1005752")

APPROXIMATION_NOTE = (
    "PLS-DA on the two blocks concatenated after CLR/log transformation: one latent "
    "space for all features, no block design and no feature selection. This is not "
    "the DIABLO multi-block algorithm (mixOmics block.splsda) and must not be "
    "reported as DIABLO."
)


def _as_bool(value: Any, default: bool = False) -> bool:
    """Booleans in any form a caller or model may send ('false', 'no', 0, True...).

    ``bool('false')`` is True in Python, which would silently run a tuning step
    the caller asked to skip.
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ("true", "yes", "y", "1", "on", "t")


def _find_column(meta: pd.DataFrame, name: str) -> str:
    """Resolve a metadata column by exact or case-insensitive name."""
    if name in meta.columns:
        return name
    wanted = str(name).strip().lower()
    for c in meta.columns:
        if str(c).strip().lower() == wanted:
            return c
    raise ValueError(
        f"Group column '{name}' not found in the metadata. Available columns: "
        f"{', '.join(str(c) for c in meta.columns[:30])}"
    )


def _prepare_blocks(
    microbiome_df: pd.DataFrame,
    metabolome_df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    group_column: str,
    link_by=None,
) -> Dict[str, Any]:
    """Align the two layers on their shared samples and return analysis-scale blocks.

    Samples are paired by ID, or by the ``link_by`` design key (e.g. subject and
    timepoint).  The microbiome is CLR-transformed (multiplicative replacement of
    zeros), the metabolome log-transformed (z-scored when it holds negative values),
    zero-variance features are dropped and missing values replaced by the feature mean.
    """
    from app.services.multiomics_common import (
        align_layers, clr_transform, fill_feature_mean, prepare_metabolome,
    )

    col = _find_column(metadata_df, group_column)
    al = align_layers(microbiome_df, metabolome_df, metadata_df, link_by=link_by, with_metadata=True)
    X, Y, meta = al["X"], al["Y"], al["meta"]
    groups = meta[col]
    keep = (~(groups.isna() | (groups.astype(str).str.strip() == ""))).to_numpy()
    n_missing_group = int((~keep).sum())
    X, Y, groups = X.loc[keep], Y.loc[keep], groups[keep]
    labels = pd.Series([str(v) for v in groups], index=X.index, dtype=object)
    counts = labels.value_counts()
    if len(counts) < 2:
        raise ValueError(
            f"DIABLO needs at least two classes in '{col}'; found {len(counts)}"
        )
    if counts.min() < 2:
        raise ValueError(
            f"DIABLO cross-validation needs at least 2 samples per class; class "
            f"'{counts.idxmin()}' has {int(counts.min())}"
        )

    X = X.loc[:, X.var(axis=0) > 0]
    Y = Y.loc[:, Y.var(axis=0) > 0]
    for layer, frame in (("microbiome", X), ("metabolome", Y)):
        dup = int(pd.Index(frame.columns).duplicated().sum())
        if dup:
            raise ValueError(
                f"the {layer} table has {dup} duplicated feature name(s); DIABLO reports "
                "per-feature loadings and needs unique feature names"
            )
    n_missing = int(X.isna().sum().sum() + Y.isna().sum().sum())
    X = fill_feature_mean(X)
    Y = fill_feature_mean(Y)
    X_clr = clr_transform(X)
    try:
        Y_log = prepare_metabolome(Y, transform="log")
        metabolome_transform = "log(x + 1)"
    except ValueError:
        Y_log = prepare_metabolome(Y, transform="zscore")
        metabolome_transform = "z-score per feature (negative values present)"
    X_clr = X_clr.fillna(0.0)

    book = {k: v for k, v in al.items() if k.startswith("n_") or k == "link_by"}
    book.update(
        group_column=col,
        n_missing_group=n_missing_group,
        n_missing_imputed=n_missing,
        metabolome_transform=metabolome_transform,
        class_counts={str(k): int(v) for k, v in counts.items()},
    )
    return {"X": X_clr, "Y": Y_log, "labels": labels, "book": book}


def _python_fallback(X: pd.DataFrame, Y: pd.DataFrame, labels: pd.Series, n_components: int) -> Dict[str, Any]:
    """Concatenation PLS-DA (the disclosed approximation used without R)."""
    # the helpers below were written for features x samples frames
    mb_scaled = _block_scale(X.T)
    mt_scaled = _block_scale(Y.T)

    X_mb = np.asarray(mb_scaled.values, dtype=float).T
    X_mt = np.asarray(mt_scaled.values, dtype=float).T
    X_combined = np.hstack([X_mb, X_mt])

    y_dummy, class_labels = _one_hot_encode_groups(labels)
    plsda = _run_plsda(X_combined, y_dummy, n_components=n_components)
    cv = _cross_validate_plsda(X_combined, y_dummy, labels, n_components=n_components, n_folds=5)

    n_mb = X_mb.shape[1]
    mb_loadings, mt_loadings = plsda["x_loadings"][:n_mb, :], plsda["x_loadings"][n_mb:, :]
    mb_names, mt_names = X.columns.tolist(), Y.columns.tolist()

    top_features = {}
    for comp in range(plsda["n_components"]):
        mb_imp = np.abs(mb_loadings[:, comp])
        mt_imp = np.abs(mt_loadings[:, comp])
        top_features[f"Component_{comp + 1}"] = {
            "microbiome": {mb_names[i]: float(mb_imp[i]) for i in np.argsort(mb_imp)[::-1][:30]},
            "metabolome": {mt_names[i]: float(mt_imp[i]) for i in np.argsort(mt_imp)[::-1][:30]},
        }

    n_comp = plsda["n_components"]
    comp_y_plot = min(1, n_comp - 1)
    sample_names = labels.index.tolist()
    plot_data = {
        "sample_plot": plotly_sample_plot(
            scores=plsda["x_scores"], groups=labels, sample_names=sample_names,
            comp_x=0, comp_y=comp_y_plot, explained_var=plsda["x_explained_variance"],
        ),
        "microbiome_loading_plot": plotly_loading_plot(
            loadings=mb_loadings, feature_names=mb_names, block_name="Microbiome",
            comp_x=0, comp_y=comp_y_plot,
        ),
        "metabolome_loading_plot": plotly_loading_plot(
            loadings=mt_loadings, feature_names=mt_names, block_name="Metabolome",
            comp_x=0, comp_y=comp_y_plot,
        ),
        "correlation_circle": plotly_correlation_circle_plot(
            x_loadings=mb_loadings, y_loadings=mt_loadings,
            x_feature_names=mb_names, y_feature_names=mt_names,
            comp_x=0, comp_y=comp_y_plot,
        ),
    }
    comp_names = [f"Component_{i + 1}" for i in range(n_comp)]
    statistics = {
        "n_samples": int(len(labels)),
        "n_microbiome_features": int(n_mb),
        "n_metabolome_features": int(X_mt.shape[1]),
        "n_components": int(n_comp),
        "n_classes": int(len(class_labels)),
        "class_labels": class_labels.tolist(),
        "balanced_accuracy": cv["balanced_accuracy"],
        "balanced_accuracy_std": cv.get("balanced_accuracy_std", 0.0),
        "per_fold_accuracy": cv["per_fold_accuracy"],
        "confusion_matrix": cv["confusion_matrix"],
        "explained_variance_per_component": plsda["x_explained_variance"],
        "top_features_per_component": _sanitize_json(top_features),
        "microbiome_loadings": _sanitize_json(
            pd.DataFrame(mb_loadings, index=mb_names, columns=comp_names).to_dict()
        ),
        "metabolome_loadings": _sanitize_json(
            pd.DataFrame(mt_loadings, index=mt_names, columns=comp_names).to_dict()
        ),
    }
    selected = []
    for comp in range(n_comp):
        for block, loadings, names in (("microbiome", mb_loadings, mb_names), ("metabolome", mt_loadings, mt_names)):
            for i in np.argsort(np.abs(loadings[:, comp]))[::-1][:10]:
                selected.append({"component": comp_names[comp], "block": block,
                                 "feature": names[i], "loading": float(loadings[i, comp])})
    return {"plot_data": plot_data, "statistics": statistics, "selected": selected}


def _r_diablo(X: pd.DataFrame, Y: pd.DataFrame, labels: pd.Series, options: Dict[str, Any]) -> Dict[str, Any]:
    """mixOmics block.splsda + repeated cross-validation, assembled into plots and tables."""
    from app.services.r_mixomics import r_block_splsda

    # mixOmics pairs the blocks by row name: with design-key pairing the two
    # layers carry different sample IDs, so both are presented under the first
    # layer's IDs (same samples, same order)
    res = r_block_splsda(X.set_axis(labels.index, axis=0), Y.set_axis(labels.index, axis=0),
                         list(labels), **options)
    n_comp = int(res["ncomp"])
    comp_names = [f"Component_{i + 1}" for i in range(n_comp)]
    blocks = (("microbiome", "1"), ("metabolome", "2"))
    variates, loadings, names, frames = {}, {}, {}, {}
    for block, suffix in blocks:
        v = res[f"variates{suffix}"].set_index("sample")
        l = res[f"loadings{suffix}"].set_index("feature")
        v.index, l.index = [str(s) for s in v.index], [str(s) for s in l.index]
        v, l = v.loc[list(labels.index)], l.reindex(X.columns.tolist() if block == "microbiome" else Y.columns.tolist()).fillna(0.0)   # a removed feature carries no loading
        variates[block] = np.asarray(v.values, dtype=float)
        loadings[block] = np.asarray(l.values, dtype=float)
        names[block] = list(l.index)
        frames[block] = l

    # mixOmics plots the samples on the centroid (the mean of the block variates)
    centroid = np.mean([variates[b] for b, _ in blocks], axis=0)
    explained = {
        b: res[f"explained{suffix}"] for b, suffix in blocks
    }
    mean_explained = np.mean([explained[b] for b, _ in blocks], axis=0).tolist()

    comp_y_plot = min(1, n_comp - 1)
    sample_names = [str(s) for s in labels.index]
    plot_data = {
        "sample_plot": plotly_sample_plot(
            scores=centroid, groups=labels, sample_names=sample_names,
            comp_x=0, comp_y=comp_y_plot, explained_var=mean_explained,
        ),
    }
    for block, _ in blocks:
        plot_data[f"{block}_loading_plot"] = plotly_loading_plot(
            loadings=loadings[block], feature_names=names[block],
            block_name=block.capitalize(), comp_x=0, comp_y=comp_y_plot,
        )
    plot_data["correlation_circle"] = plotly_correlation_circle_plot(
        x_loadings=loadings["microbiome"], y_loadings=loadings["metabolome"],
        x_feature_names=names["microbiome"], y_feature_names=names["metabolome"],
        comp_x=0, comp_y=comp_y_plot,
    )

    top_features, selected = {}, []
    for k, comp in enumerate(comp_names):
        top_features[comp] = {}
        for block, _ in blocks:
            imp = np.abs(loadings[block][:, k])
            order = np.argsort(imp)[::-1]
            top_features[comp][block] = {names[block][i]: float(imp[i]) for i in order[:30] if imp[i] > 0}
            for i in order:
                if imp[i] > 0:
                    selected.append({"component": comp, "block": block,
                                     "feature": names[block][i], "loading": float(loadings[block][i, k])})

    def table(name: str) -> Dict[str, Any]:
        frame = res[name]
        if frame is None or len(frame) == 0:
            return {}
        out = frame.copy()
        label = out.columns[0]
        return {
            str(row[label]): {
                str(c): (None if pd.isna(row[c]) else float(row[c])) for c in out.columns[1:]
            }
            for _, row in out.iterrows()
        }

    averaged = table("averaged_error")
    ber = [averaged.get("Overall.BER", {}).get(c) for c in (res["averaged_error"].columns[1:] if res["averaged_error"] is not None else [])]
    er = [averaged.get("Overall.ER", {}).get(c) for c in (res["averaged_error"].columns[1:] if res["averaged_error"] is not None else [])]
    final_ber = next((v for v in reversed(ber) if v is not None), None)
    per_block_centroid = {
        b: (res[f"error_rate{suffix}"].set_index("distance").loc["centroids.dist"].iloc[-1]
            if res[f"error_rate{suffix}"] is not None and "centroids.dist" in res[f"error_rate{suffix}"]["distance"].values
            else None)
        for b, suffix in blocks
    }
    predicted = res["predicted"]
    predicted_map = {str(r["sample"]): str(r["predicted"]) for _, r in predicted.iterrows()}
    confusion = res["confusion"]
    classes = res["classes"]
    confusion_matrix = [
        [int(confusion[(confusion["observed"] == a) & (confusion["predicted"] == b)]["Freq"].sum()) for b in classes]
        for a in classes
    ]
    tuned = bool(res["tuning_table"])
    statistics = {
        "n_samples": int(len(labels)),
        "n_microbiome_features": int(X.shape[1]),
        "n_metabolome_features": int(Y.shape[1]),
        "n_components": n_comp,
        "n_classes": len(classes),
        # features mixOmics would refuse (near-zero variance) were removed before the fit; they carry a zero loading
        "removed_near_zero_variance": {"microbiome": [str(f) for f in res.get("removed1") or []],
                                       "metabolome": [str(f) for f in res.get("removed2") or []]},
        "class_labels": classes,
        # 1 - balanced error rate, so the summary line stays comparable with the other classifiers
        "balanced_accuracy": (1.0 - final_ber) if final_ber is not None else None,
        "balanced_error_rate": final_ber,
        "error_rate": next((v for v in reversed(er) if v is not None), None),
        "confusion_matrix": confusion_matrix,
        "explained_variance_per_component": mean_explained,
        "explained_variance_per_block": {b: list(explained[b]) for b, _ in blocks},
        "top_features_per_component": top_features,
        "keep_features_per_component": {"microbiome": res["keep1"], "metabolome": res["keep2"]},
        "n_features_selected": {"microbiome": len({s["feature"] for s in selected if s["block"] == "microbiome"}),
                                "metabolome": len({s["feature"] for s in selected if s["block"] == "metabolome"})},
        "error_rate_by_block": {b: table(f"error_rate{suffix}") for b, suffix in blocks},
        "error_rate_sd_by_block": {b: table(f"error_rate_sd{suffix}") for b, suffix in blocks},
        "averaged_predict_error_rate": averaged,
        "weighted_predict_error_rate": table("weighted_error"),
        "per_class_error_rate": {b: table(f"per_class_error{suffix}") for b, suffix in blocks},
        "component_selection": res["ncomp_table"],
        "keepx_tuning": res["tuning_table"],
        "mixomics_version": res["version"],
        "engine_notes": res["notes"],
        "microbiome_loadings": _sanitize_json(frames["microbiome"].to_dict()),
        "metabolome_loadings": _sanitize_json(frames["metabolome"].to_dict()),
    }
    return {
        "plot_data": plot_data, "statistics": statistics, "selected": selected,
        "predicted": predicted_map, "final_ber": final_ber, "per_block_centroid": per_block_centroid,
        "tuned": tuned,
    }


def run_diablo(
    microbiome_df: pd.DataFrame,
    metabolome_df: pd.DataFrame,
    metadata_df: pd.DataFrame,
    group_column: str,
    n_components: Optional[int] = 2,
    design_matrix: Optional[np.ndarray] = None,
    engine: str = "auto",
    tune: bool = False,
    folds: int = 5,
    nrepeat: int = 3,
    keep_x: Optional[Sequence[int]] = None,
    keep_y: Optional[Sequence[int]] = None,
    design_value: float = 1.0,
    default_keep: int = 10,
    max_minutes: float = 5.0,
    seed: int = 42,
    link_by: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """DIABLO: supervised multi-block integration that selects features from each omics layer.

    With R and mixOmics available the model is ``mixOmics::block.splsda``
    (Singh et al. 2019) assessed by repeated M-fold cross-validation.  Where R
    is missing the call falls back to a concatenation PLS-DA that is *not*
    DIABLO; the result then carries ``engine='python-approx::concatenated-PLS-DA'``.

    Args:
        microbiome_df, metabolome_df: Feature tables (features x samples).
        metadata_df: Metadata DataFrame (samples x traits).
        group_column: Column of ``metadata_df`` defining the classes.
        n_components: Number of components; 0 or None lets the cross-validated
            balanced error rate of the unsparse model decide (R engine only).
        engine: 'auto' (mixOmics when available), 'R' or 'python'.
        tune: Choose the features per component with ``tune.block.splsda``.
        folds, nrepeat: M-fold cross-validation layout for tuning and assessment.
        keep_x, keep_y: Features kept per component per block (overrides tuning).
        design_value: Off-diagonal of the block design, 0-1. 1 couples the blocks
            fully (the supervised DIABLO setting recommended for biomarker
            discovery), 0 fits the blocks independently.
        default_keep: Features per component when neither keepX nor tuning is given.
        max_minutes: Budget for each stage (component selection, tuning, final fit).
        link_by: Metadata columns (e.g. subject and timepoint) that pair the
            samples of the two layers when their IDs differ.

    Returns:
        Dictionary with plot_data, statistics, provenance and report_text.
    """
    from app.services import r_mixomics as rmix
    from app.services.multiomics_common import FIDELITY_APPROXIMATION, FIDELITY_PUBLISHED, engine_record, sanitize_json

    prepared = _prepare_blocks(microbiome_df, metabolome_df, metadata_df, group_column, link_by=link_by)
    X, Y, labels, book = prepared["X"], prepared["Y"], prepared["labels"], prepared["book"]
    if engine not in ("auto", "R", "python"):
        raise ValueError(f"engine must be 'auto', 'R' or 'python'; got {engine!r}")
    use_r = rmix.mixomics_available() if engine == "auto" else engine == "R"
    tune = _as_bool(tune)
    if engine == "R" and not use_r:
        raise RuntimeError(
            "the R package mixOmics is not available in this environment, so DIABLO "
            "cannot be run as published; re-send with engine='python' to run the "
            "disclosed concatenation PLS-DA approximation instead"
        )
    if design_matrix is None:
        design_matrix = np.array([[1.0, float(design_value)], [float(design_value), 1.0]])
    else:
        # an explicit design matrix (as the module schema allows) sets the
        # coupling; silently ignoring it would run a different model than asked.
        # The diagonal is ignored: block.splsda never couples a block to itself.
        dm = np.asarray(design_matrix, dtype=float)
        if dm.shape != (2, 2):
            raise ValueError(
                f"design_matrix must be a 2x2 block design (two blocks); got shape {dm.shape}"
            )
        if not np.allclose(dm, dm.T):
            raise ValueError(
                f"design_matrix must be symmetric; got {dm.tolist()}"
            )
        off = float(dm[0, 1])
        if not 0.0 <= off <= 1.0:
            raise ValueError(f"the off-diagonal of design_matrix must be within [0, 1]; got {off}")
        design_value = off

    notes: List[str] = []
    if use_r:
        ncomp_req = int(n_components) if n_components else None
        if ncomp_req is not None:
            ncomp_req = max(1, min(ncomp_req, len(labels) - 2, X.shape[1], Y.shape[1]))
        r_out = _r_diablo(X, Y, labels, dict(
            ncomp=ncomp_req, keep_x=keep_x, keep_y=keep_y, design_value=design_value,
            folds=folds, nrepeat=nrepeat, seed=seed, tune=tune, default_keep=default_keep,
            stage_seconds=float(max_minutes) * 60.0,
        ))
        plot_data, statistics, selected = r_out["plot_data"], r_out["statistics"], r_out["selected"]
        provenance = engine_record(
            ENGINE_R, FIDELITY_PUBLISHED, REFERENCE,
            note=f"mixOmics {r_out['statistics']['mixomics_version']} block.splsda "
                 f"(scheme horst, design value {design_value}); repeated {folds}-fold "
                 f"cross-validation with {nrepeat} repeat(s)",
        )
        statistics["classification"] = {
            "balanced_error_rate": r_out["final_ber"],
            "error_rate_by_block_centroids": r_out["per_block_centroid"],
            "predicted_class": r_out["predicted"],
            "loadings": "statistics.microbiome_loadings / statistics.metabolome_loadings",
        }
        keep = statistics["keep_features_per_component"]
        how = ("tuned with tune.block.splsda" if r_out["tuned"] else "fixed, not tuned")
        notes += [
            f"DIABLO (mixOmics block.splsda) fitted {statistics['n_components']} component(s) on "
            f"{statistics['n_samples']} samples ({statistics['n_classes']} classes) from "
            f"{statistics['n_microbiome_features']} microbiome and {statistics['n_metabolome_features']} "
            f"metabolite features; block design value {design_value} "
            + ("(blocks fully coupled, the supervised DIABLO setting)." if float(design_value) >= 1 else "(partially coupled blocks)."),
            f"Features selected per component: microbiome {keep['microbiome']}, metabolome "
            f"{keep['metabolome']} ({how}); {statistics['n_features_selected']['microbiome']} microbiome "
            f"and {statistics['n_features_selected']['metabolome']} metabolite features in total.",
            "Cross-validated balanced error rate at the last component: "
            + (f"{r_out['final_ber']:.3f}." if r_out["final_ber"] is not None else "not available."),
            "The component number and the selected features were chosen on the full data "
            "before this cross-validation, so the error rates are optimistic; they do not "
            "include the selection step.",
        ]
        removed = statistics["removed_near_zero_variance"]
        if removed["microbiome"] or removed["metabolome"]:
            notes.append(
                "Near-zero-variance features were removed before the mixOmics fit (mixOmics::nearZeroVar): "
                f"{len(removed['microbiome'])} microbiome and {len(removed['metabolome'])} metabolite features; "
                "they are listed in statistics.removed_near_zero_variance and carry a zero loading in the tables.")
        notes += [f"mixOmics note: {n}" for n in statistics["engine_notes"]]
    else:
        n_comp = int(n_components) if n_components else 2
        py = _python_fallback(X, Y, labels, n_comp)
        plot_data, statistics, selected = py["plot_data"], py["statistics"], py["selected"]
        statistics["design_matrix"] = np.asarray(design_matrix).tolist()
        provenance = engine_record(ENGINE_PYTHON, FIDELITY_APPROXIMATION, REFERENCE, APPROXIMATION_NOTE)
        notes = [
            "DIABLO could not be run as published because the R package mixOmics is not "
            "installed on this server. What ran instead is a PLS-DA on the concatenated "
            "CLR/log-transformed blocks.",
            "This approximation has no block design and no feature selection and must not be "
            "reported as DIABLO; run the module on a server with mixOmics to obtain DIABLO results.",
            f"Cross-validated balanced accuracy of the approximation: {statistics['balanced_accuracy']:.3f}.",
        ]

    if book.get("n_missing_imputed"):
        notes = list(notes) + [
            f"{int(book['n_missing_imputed'])} missing values were replaced by the feature mean "
            "before the CLR/log transformation."
        ]

    logger.info(
        f"DIABLO complete: engine={provenance['engine']}, "
        f"components={statistics['n_components']}, samples={statistics['n_samples']}"
    )
    return {
        "method": "diablo",
        "module": "diablo",
        "engine": provenance["engine"],
        "provenance": provenance,
        "parameters": {
            "group_column": book["group_column"], "n_components": n_components, "engine": engine,
            "tune": bool(tune), "folds": folds, "nrepeat": nrepeat, "keep_x": keep_x, "keep_y": keep_y,
            "design_value": float(design_value), "seed": seed, "link_by": book.get("link_by") or None,
        },
        "n_samples": int(statistics["n_samples"]),
        "alignment": {k: v for k, v in book.items() if k != "group_column"},
        "plot_data": plot_data,
        "statistics": sanitize_json(statistics),
        "significant_features": selected,
        "n_significant": len(selected),
        "report_text": notes,
    }


def run_spls(
    microbiome_df: pd.DataFrame,
    metabolome_df: pd.DataFrame,
    metadata_df: Optional[pd.DataFrame] = None,
    n_components: int = 2,
    keep_x: Optional[Sequence[int]] = None,
    keep_y: Optional[Sequence[int]] = None,
    tune: bool = False,
    folds: int = 5,
    nrepeat: int = 3,
    max_minutes: float = 5.0,
    seed: int = 42,
    link_by: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """sPLS (mixOmics ``spls``, regression mode): sparse covariance between two omics layers.

    Unsupervised counterpart of DIABLO: pairs of latent components, one per layer,
    are built from a small selection of features so that they correlate.  Needs R
    and mixOmics; there is no approximation.
    """
    from app.services import r_mixomics as rmix
    from app.services.multiomics_common import (
        FIDELITY_PUBLISHED, align_layers, clr_transform, engine_record, fill_feature_mean,
        prepare_metabolome, sanitize_json, top_table,
    )

    if not rmix.mixomics_available():
        raise RuntimeError(
            "the R package mixOmics is not available in this environment, so sPLS cannot "
            "be run; the module has no approximation"
        )
    tune = _as_bool(tune)
    al = align_layers(microbiome_df, metabolome_df, metadata_df, link_by=link_by)
    X, Y = al["X"], al["Y"]
    X = fill_feature_mean(X.loc[:, X.var(axis=0) > 0])
    Y = fill_feature_mean(Y.loc[:, Y.var(axis=0) > 0])
    X_clr = clr_transform(X).fillna(0.0)
    try:
        Y_log = prepare_metabolome(Y, transform="log")
    except ValueError:
        Y_log = prepare_metabolome(Y, transform="zscore")

    res = rmix.r_spls(
        X_clr, Y_log, ncomp=int(n_components), keep_x=keep_x, keep_y=keep_y, folds=folds,
        nrepeat=nrepeat, seed=seed, tune=tune, default_keep=10,
        stage_seconds=float(max_minutes) * 60.0,
    )
    n_comp = int(res["ncomp"])
    comp_names = [f"Component_{i + 1}" for i in range(n_comp)]
    lx = res["loadings_x"].set_index("feature")
    ly = res["loadings_y"].set_index("feature")
    lx.index, ly.index = [str(f) for f in lx.index], [str(f) for f in ly.index]
    lx, ly = lx.reindex(X_clr.columns.tolist()).fillna(0.0), ly.reindex(Y_log.columns.tolist()).fillna(0.0)   # removed features: zero loading
    vx = res["variates_x"].set_index("sample").loc[X_clr.index]
    vy = res["variates_y"].set_index("sample").loc[X_clr.index]
    corr = np.asarray(res["component_correlation"], dtype=float)
    stab = pd.DataFrame(res["stability_x"]).assign(block="microbiome") if res["stability_x"] else pd.DataFrame()
    stab_y = pd.DataFrame(res["stability_y"]).assign(block="metabolome") if res["stability_y"] else pd.DataFrame()
    stability = pd.concat([stab, stab_y], ignore_index=True) if len(stab) or len(stab_y) else pd.DataFrame()

    selected = []
    for k, comp in enumerate(comp_names):
        for block, frame in (("microbiome", lx), ("metabolome", ly)):
            col = f"comp{k + 1}"
            w = frame[col]
            for feat in w[np.abs(w.to_numpy(dtype=float)) > 1e-12].abs().sort_values(ascending=False).index:
                s_row = stability[(stability["block"] == block) & (stability["feature"] == feat) & (stability["component"] == k + 1)] if len(stability) else stability
                selected.append({
                    "component": comp, "block": block, "feature": feat,
                    "loading": float(frame.loc[feat, col]),
                    "cv_selection_frequency": float(s_row["stability"].iloc[0]) if len(s_row) else None,
                })

    # the same features correlate across layers on the raw analysis scale, as a check on the latent pairing
    r2 = pd.DataFrame(res["r2"])
    q2_total = pd.DataFrame(res["q2_total"])
    r2_pivot = r2.pivot(index="feature", columns="component", values="mean") if len(r2) else pd.DataFrame()

    comp_rows = []
    for k, comp in enumerate(comp_names):
        row = {"component": comp,
               "correlation_between_block_variates": float(corr[k, k]) if corr.size and k < corr.shape[0] else None,
               "n_features_microbiome": int(res["keep_x"][k]), "n_features_metabolome": int(res["keep_y"][k]),
               "variance_explained_microbiome": float(res["explained_x"][k]),
               "variance_explained_metabolome": float(res["explained_y"][k])}
        q = q2_total[q2_total["component"] == k + 1]
        row["Q2_total_cv"] = float(q["mean"].iloc[0]) if len(q) else None
        if len(r2_pivot) and (k + 1) in r2_pivot.columns:
            v = r2_pivot[k + 1].dropna()
            row["median_R2_cv_metabolites"] = float(v.median()) if len(v) else None
            row["n_metabolites_R2_cv_gt_0.5"] = int((v > 0.5).sum())
        comp_rows.append(row)
    component_table = pd.DataFrame(comp_rows)

    # ---- plots
    fig_corr = go.Figure()
    fig_corr.add_trace(go.Bar(
        x=comp_names, y=[r.get("correlation_between_block_variates") or 0.0 for r in comp_rows],
        marker_color="#1f77b4", name="cor(variate X, variate Y)",
    ))
    fig_corr.add_trace(go.Bar(
        x=comp_names, y=[r.get("Q2_total_cv") or 0.0 for r in comp_rows],
        marker_color="#ff7f0e", name="Q2 total (cross-validated)",
    ))
    fig_corr.update_layout(
        title="sPLS components: correlation between the block variates and predictive Q2",
        yaxis_title="value", template="plotly_white", width=700, height=450, barmode="group",
        legend=dict(orientation="h", yanchor="bottom", y=-0.25, xanchor="center", x=0.5),
    )

    def loading_figure(frame: pd.DataFrame, title: str) -> dict:
        cols = list(frame.columns)
        active = frame[(frame[cols].abs() > 1e-12).any(axis=1)]
        if active.empty:
            fig = go.Figure()
            fig.update_layout(title=f"{title} (no feature selected)", template="plotly_white", width=700, height=450)
            return fig.to_dict()
        score = active[cols].abs().max(axis=1)
        active = active.loc[score.sort_values(ascending=False).index[:30]]
        fig = go.Figure(data=go.Heatmap(
            z=active.values, x=comp_names, y=active.index.tolist(), colorscale="RdBu_r", zmid=0,
            colorbar=dict(title="Loading"), hovertemplate="%{y} × %{x}<br>loading %{z:.3f}<extra></extra>",
        ))
        fig.update_layout(title=title, xaxis_title="Component", yaxis_title="Feature",
                          template="plotly_white", width=700, height=max(400, 22 * len(active)))
        return fig.to_dict()

    plots = {
        "component_correlation": fig_corr.to_dict(),
        "microbiome_loadings": loading_figure(lx, "sPLS loadings — microbiome features selected"),
        "metabolome_loadings": loading_figure(ly, "sPLS loadings — metabolite features selected"),
    }
    if n_comp >= 1:
        fig_s = go.Figure()
        fig_s.add_trace(go.Scatter(
            x=np.asarray(vx.iloc[:, 0].values, dtype=float), y=np.asarray(vy.iloc[:, 0].values, dtype=float),
            mode="markers", text=[str(s) for s in vx.index],
            marker=dict(size=8, color="#2E86AB", opacity=0.8),
            hovertemplate="<b>%{text}</b><br>X variate 1: %{x:.3f}<br>Y variate 1: %{y:.3f}<extra></extra>",
        ))
        fig_s.update_layout(
            title=f"sPLS component 1: block variates (r = {corr[0, 0]:.3f})" if corr.size else "sPLS component 1",
            xaxis_title="Microbiome variate 1", yaxis_title="Metabolome variate 1",
            template="plotly_white", width=650, height=550,
        )
        plots["variates_component_1"] = fig_s.to_dict()

    statistics = {
        "n_samples": int(X_clr.shape[0]),
        "n_microbiome_features": int(X_clr.shape[1]),
        "n_metabolome_features": int(Y_log.shape[1]),
        "n_components": n_comp,
        "component_correlation": corr.tolist(),
        "correlation_per_component": [r.get("correlation_between_block_variates") for r in comp_rows],
        "q2_total_per_component": [r.get("Q2_total_cv") for r in comp_rows],
        "keep_features_per_component": {"microbiome": res["keep_x"], "metabolome": res["keep_y"]},
        "n_features_selected": {"microbiome": len({s["feature"] for s in selected if s["block"] == "microbiome"}),
                                "metabolite": len({s["feature"] for s in selected if s["block"] == "metabolome"})},
        "variance_explained_microbiome": res["explained_x"],
        "variance_explained_metabolome": res["explained_y"],
        "folds": int(folds), "nrepeat": int(nrepeat),
        "mixomics_version": res["version"],
        "engine_notes": res["notes"],
        "removed_near_zero_variance": {"microbiome": [str(f) for f in res.get("removed_x") or []],
                                       "metabolome": [str(f) for f in res.get("removed_y") or []]},
    }
    report_table = component_table.rename(columns={
        "correlation_between_block_variates": "cor(X variate, Y variate)",
        "n_features_microbiome": "microbiome features", "n_features_metabolome": "metabolite features",
        "variance_explained_microbiome": "var. explained microbiome",
        "variance_explained_metabolome": "var. explained metabolome",
        "median_R2_cv_metabolites": "median R2 (CV) metabolites",
        "n_metabolites_R2_cv_gt_0.5": "metabolites with R2 > 0.5",
    })
    corr_text = ", ".join(
        f"{r['component']}: r = {r['correlation_between_block_variates']:.3f}, Q2 = "
        f"{(r['Q2_total_cv'] if r['Q2_total_cv'] is not None else float('nan')):.3f}" for r in comp_rows
    )
    notes = [
        f"sPLS (mixOmics {res['version']}, regression mode) fitted {n_comp} component(s) on "
        f"{statistics['n_samples']} paired samples, selecting {res['keep_x']} microbiome and "
        f"{res['keep_y']} metabolite features per component"
        + (" (sizes tuned by tune.spls)." if res["tuning_table"] else " (sizes fixed, not tuned)."),
        f"Per component: {corr_text}.  The correlation is between the two latent variates; Q2 is the "
        "cross-validated predictive relevance of the component (a value at or below 0 means the "
        "component does not predict held-out metabolites).",
        "sPLS selection carries no p-value: a feature is listed because of its loading and its "
        "selection frequency across the cross-validation folds, not because an association test rejected.",
    ]
    removed = statistics["removed_near_zero_variance"]
    if removed["microbiome"] or removed["metabolome"]:
        notes.append("Near-zero-variance features were removed before the mixOmics fit (mixOmics::nearZeroVar): "
                     f"{len(removed['microbiome'])} microbiome and {len(removed['metabolome'])} metabolite features; "
                     "they are listed in statistics.removed_near_zero_variance and carry a zero loading in the tables.")
    notes += [f"mixOmics note: {n}" for n in res["notes"]]
    return {
        "method": "spls",
        "module": "spls",
        "engine": "R::mixOmics::spls",
        "provenance": engine_record(
            "R::mixOmics::spls", FIDELITY_PUBLISHED,
            "Le Cao KA, Martin PGA, Robert-Granie C, Besse P. Sparse canonical methods for biological "
            "data integration: application to a cross-platform study. BMC Bioinformatics 10:34 (2009), "
            "doi:10.1186/1471-2105-10-34; Rohart F, Gautier B, Singh A, Le Cao KA. mixOmics. PLoS "
            "Comput. Biol. 13:e1005752 (2017), doi:10.1371/journal.pcbi.1005752",
            note=f"mixOmics {res['version']} spls, mode regression; {folds}-fold cross-validation x {nrepeat}",
        ),
        "parameters": {"n_components": n_components, "keep_x": keep_x, "keep_y": keep_y, "tune": bool(tune),
                       "folds": folds, "nrepeat": nrepeat, "seed": seed,
                       "link_by": al.get("link_by") or None},
        "n_samples": statistics["n_samples"],
        "alignment": {k: v for k, v in al.items() if k.startswith("n_")},
        "plot_data": plots,
        "plots": plots,
        "statistics": sanitize_json(statistics),
        "significant_features": selected,
        "n_significant": len(selected),
        "report_table": {"title": "sPLS components", "rows": top_table(report_table, n=10)},
        "report_text": notes,
    }
