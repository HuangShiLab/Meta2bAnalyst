"""
Meta2bAnalyst - MiMeNet-style neural-network metabolite prediction
==================================================================

Answers the review question "can the microbiome predict the metabolome
non-linearly?" in the spirit of MiMeNet (Reiman et al. 2021, PLoS Comput. Biol.), which
models microbe -> metabolite relations with a multi-task neural network and
reports that it can beat linear models when the relations are non-linear.

What this module keeps from the published method: a small feed-forward network
predicting metabolite abundances from microbial abundances, with performance
reported as prediction accuracy.  What it replaces: the original Keras/
TensorFlow stack (no torch/TF in this image) is mapped onto a scikit-learn
``MLPRegressor`` fitted per outer fold for all metabolites jointly
(multi-output -- the multi-task spirit of MiMeNet), standardised features
included.  What this module adds for an honest reading: the same strictly
out-of-fold protocol as the MelonnPan-style elastic-net screen
(``app.services.melonnpan``) -- repeated K-fold, every step that learns from
the data (missing-value imputation, feature standardisation, the optional
in-fold microbe pre-selection, the network itself and its early-stopping
validation split) fitted inside the training fold -- so the two engines are
directly comparable and neither can score by resubstitution.  Held-out scores
are computed against the *measured* metabolite values only; the measured wall
time of the run is in ``statistics['runtime_seconds']``.

References
----------
- Reiman D, Layden B T, Dai Y, et al. MiMeNet: Exploring microbiome-
  metabolome relationships using neural networks. PLoS Comput. Biol.
  17(5):e1009021 (2021). doi:10.1371/journal.pcbi.1009021
- Mallick H, Franzosa E A, McIver L J, et al. Predictive metabolomic
  profiling of microbial communities using amplicon or metagenomic sequences.
  Nat. Commun. 10 (2019). doi:10.1038/s41467-019-10927-1  [the linear comparator]
"""
from __future__ import annotations

import logging
import time
import warnings
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from app.services.melonnpan import (
    cross_omics_prediction_screen, screen_bar_figure, screen_result_table,
    screen_scatter_figure, screen_statistics, screen_top_r_figure,
    transform_microbiome_layer,
)
from app.services.multiomics_common import (
    FIDELITY_STYLE, align_layers, check_orientation, engine_record,
    prepare_metabolome, sanitize_json, top_table,
)

logger = logging.getLogger(__name__)

ENGINE = "MLPRegressor (scikit-learn), MiMeNet-style"

#: sklearn's early stopping holds out 10 % of the training fold for the
#: stopping rule; below this many training samples that is too few to learn
#: anything from (sklearn itself refuses below 11), so the network runs a
#: fixed number of iterations instead
_EARLY_STOPPING_MIN_TRAIN = 30
FIDELITY_NOTE = (
    "Feed-forward neural network (scikit-learn MLPRegressor, one multi-output network per training "
    "fold) under the same strictly out-of-fold repeated-CV protocol as the MelonnPan-style screen; "
    "the published MiMeNet Keras/TensorFlow implementation cannot run in this image."
)
REFERENCE = ("Reiman D, Layden BT, Dai Y, et al. 2021, MiMeNet, PLoS Comput. Biol. "
             "17:e1009021, doi:10.1371/journal.pcbi.1009021 [MiMeNet]; "
             "Mallick H, Franzosa EA, McIver LJ, et al. 2019, Nat. Commun. 10:3136, "
             "doi:10.1038/s41467-019-10927-1 [linear comparator]")


def run_mimenet(
    df: pd.DataFrame,
    df2: Optional[pd.DataFrame] = None,
    metadata_df: Optional[pd.DataFrame] = None,
    hidden_layers: Sequence[int] = (64,),
    alpha: float = 1e-4,
    preselect: Optional[int] = None,
    n_splits: int = 5,
    n_repeats: int = 2,
    max_targets: int = 100,
    microbe_transform: str = "clr",
    metabolome_transform: str = "log",
    min_r: float = 0.3,
    random_state: int = 42,
    link_by: Optional[Sequence[str]] = None,
    max_microbes: int = 500,
) -> Dict[str, Any]:
    """MiMeNet-style screen: can a neural net predict metabolites from microbes?

    Same outer-CV / out-of-fold protocol, table, statistics and figures as
    :func:`run_melonnpan` (see melonnpan.py), with the estimator swapped: a
    standardised multi-output ``MLPRegressor`` per training fold.

    Args:
        df, df2, metadata_df: microbiome and metabolome tables FEATURES x
            SAMPLES, optional samples x variables metadata.
        hidden_layers, alpha: the network's hidden widths and L2 penalty.
        preselect: when set, keep only the top ``preselect`` microbes by mean
            univariate F statistic (f_regression against the metabolites),
            computed inside each training fold.  None keeps all microbes.
        n_splits, n_repeats: outer repeated K-fold protocol.
        max_targets: at most this many metabolites are modelled, highest
            variance first (the network is multi-output, so this bounds width
            and compute).
        microbe_transform, metabolome_transform, min_r, random_state, link_by:
            as in run_melonnpan.
        max_microbes: per layer, keep only this many highest-variance microbe
            features (original order kept; the drop is disclosed in the
            statistics and the report).

    Returns:
        dict with ``prediction_table`` (held-out r / rho / R^2 / p per
        metabolite), ``statistics``, figures and report text.  All performance
        numbers are OUT-OF-FOLD and scored against measured values only.
    """
    if df2 is None:
        raise ValueError("mimenet needs a second omics layer: pass the metabolome table as df2 "
                         "(features x samples)")
    if isinstance(hidden_layers, str):
        hidden_layers = [v for v in (s.strip() for s in hidden_layers.split(",")) if v]
    hidden = tuple(int(h) for h in (hidden_layers if isinstance(hidden_layers, (list, tuple))
                                    else (hidden_layers,)))
    if not hidden or any(h < 1 for h in hidden):
        raise ValueError(f"hidden_layers must hold positive layer widths, e.g. (64,), got "
                         f"{hidden_layers!r}")
    pre = None if preselect is None else int(preselect)
    if pre is not None and pre < 1:
        raise ValueError("preselect must be a positive integer or None")
    alpha = float(alpha)
    random_state = int(random_state)
    min_r = float(min_r)
    max_microbes = int(max_microbes)
    if max_microbes < 2:
        raise ValueError(f"max_microbes must be >= 2, got {max_microbes}")
    check_orientation(df, metadata_df, "microbiome")
    check_orientation(df2, metadata_df, "metabolome")

    al = align_layers(df, df2, metadata_df, link_by=link_by)
    X, Y = al["X"], al["Y"]
    X = transform_microbiome_layer(X, microbe_transform)
    Y = prepare_metabolome(Y, metabolome_transform)
    if X.shape[1] < 2:
        raise ValueError(f"only {X.shape[1]} usable microbe feature(s); the screen needs at least 2")

    # missing values stay missing here: imputation (and everything else that
    # learns) happens inside the training fold; scores use measured values only
    n_microbes_before = int(X.shape[1])
    if X.shape[1] > max_microbes:
        var = np.asarray(X.var(axis=0).values, float)
        keep = set(np.argsort(-np.nan_to_num(var))[:max_microbes].tolist())
        X = X.iloc[:, sorted(keep)]
    n_microbes_dropped = n_microbes_before - int(X.shape[1])

    n_targets_before = int(Y.shape[1])
    capped = False
    if n_targets_before > int(max_targets):
        var = np.asarray(Y.var(axis=0).values, float)
        keep = np.argsort(-var)[: int(max_targets)]
        Y = Y.iloc[:, keep]
        capped = True
    if Y.shape[1] < 1:
        raise ValueError("the metabolome table has no measurable metabolite to model")

    Xa = np.asarray(X.values, float)
    Ya = np.asarray(Y.values, float)
    names = [str(c) for c in Y.columns]

    from sklearn.exceptions import ConvergenceWarning
    from sklearn.feature_selection import f_regression
    from sklearn.neural_network import MLPRegressor
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    es_flags: List[bool] = []

    def fit_predict_all(Xtr, Ytr, Xte):
        # in-fold mean imputation: train-fold statistics, test rows filled with
        # them; the held-out TARGETS stay unimputed (scoring drops unmeasured)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)     # all-NaN columns -> mean 0
            mu_x = np.nanmean(Xtr, axis=0)
            mu_y = np.nanmean(Ytr, axis=0)
        mu_x = np.where(np.isfinite(mu_x), mu_x, 0.0)
        mu_y = np.where(np.isfinite(mu_y), mu_y, 0.0)
        Xtr = np.where(np.isnan(Xtr), mu_x, Xtr)
        Xte = np.where(np.isnan(Xte), mu_x, Xte)
        Ytr = np.where(np.isnan(Ytr), mu_y, Ytr)
        idx = np.arange(Xtr.shape[1])
        if pre is not None and pre < Xtr.shape[1]:
            # shared in-fold pre-selection: mean univariate F over the fold's
            # metabolites (SelectKBest(f_regression) semantics, aggregated so
            # ONE network can serve every target)
            Fs = np.column_stack([
                np.nan_to_num(np.asarray(f_regression(Xtr, Ytr[:, j])[0], float))
                for j in range(Ytr.shape[1])])
            scores = np.nanmean(Fs, axis=1)
            idx = np.argsort(-scores)[:pre]
        # targets are standardised on the training fold only (adam converges
        # poorly on raw intensities); predictions are back-transformed
        ysc = StandardScaler().fit(Ytr)
        # early stopping carves a validation set out of the training fold (10 %):
        # with few training samples that is one or two samples (and below 11
        # sklearn refuses), so the stopping point would be noise -- such folds
        # run a fixed number of iterations instead, and the result says so
        early_stopping = Xtr.shape[0] >= _EARLY_STOPPING_MIN_TRAIN
        es_flags.append(bool(early_stopping))
        pipe = Pipeline([
            ("scale", StandardScaler()),
            ("mlp", MLPRegressor(hidden_layer_sizes=hidden, alpha=alpha,
                                 early_stopping=early_stopping,
                                 max_iter=500 if early_stopping else 300,
                                 n_iter_no_change=25 if early_stopping else 10,
                                 random_state=random_state)),
        ])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", ConvergenceWarning)
            pipe.fit(Xtr[:, idx], ysc.transform(Ytr))
        preds = ysc.inverse_transform(np.asarray(pipe.predict(Xte[:, idx]), float))
        # the network has no per-target sparsity; the honest analogue of
        # n_nonzero_coefs is how many input features each fold's model used
        nz = np.full(Ytr.shape[1], float(len(idx)))
        return preds, nz

    t_screen = time.monotonic()
    screen = cross_omics_prediction_screen(Xa, Ya, fit_predict_all, n_splits, n_repeats, random_state)
    runtime_seconds = time.monotonic() - t_screen
    table = screen_result_table(names, Ya, screen["oof_predictions"],
                                screen["n_nonzero_coefs_mean"], min_r)
    stats = screen_statistics(table, al["n_samples"], X.shape[1], screen["n_folds"])
    stats.update({
        "n_splits": screen["n_splits"],
        "n_repeats": screen["n_repeats"],
        "n_targets_before_cap": n_targets_before,
        "targets_capped": bool(capped),
        "n_microbes_before_cap": n_microbes_before,
        "n_microbes_dropped_by_cap": n_microbes_dropped,
        "early_stopping_folds": f"{sum(es_flags)}/{len(es_flags)}",
        "runtime_seconds": round(float(runtime_seconds), 1),
    })
    n_pred = stats["n_predictable"]
    es_text = (
        "early stopping on a 10 % validation split of each training fold" if all(es_flags) else
        f"no early stopping: every training fold has fewer than {_EARLY_STOPPING_MIN_TRAIN} samples, so "
        "the network ran a fixed 300 iterations" if not any(es_flags) else
        f"early stopping only in the {sum(es_flags)} of {len(es_flags)} folds with at least "
        f"{_EARLY_STOPPING_MIN_TRAIN} training samples (fixed 300 iterations in the others)")

    bar = screen_bar_figure(table, min_r, ENGINE)
    best = table.iloc[0] if len(table) else None
    if best is not None and np.isfinite(best["r"]):
        j = names.index(str(best["metabolite"]))
        scatter = screen_scatter_figure(Ya[:, j], screen["oof_predictions"][:, j],
                                        str(best["metabolite"]), float(best["r"]), al["samples"])
    else:
        scatter = screen_scatter_figure(Ya[:, 0], screen["oof_predictions"][:, 0], names[0],
                                        float("nan"), al["samples"])
    top_r = screen_top_r_figure(table, min_r)

    lo, hi = stats["fraction_predictable_ci_low"], stats["fraction_predictable_ci_high"]
    sel_note = (f"; each training fold keeps only the top {pre} microbes by in-fold univariate F"
                if pre is not None else
                "; every microbe enters the network (set preselect for a sparse input layer)")
    report_text = [
        f"MiMeNet-style screen: a small neural network predicts {stats['n_targets']} metabolites "
        f"jointly from {X.shape[1]} microbe features in {al['n_samples']} samples; every score is "
        f"held-out (repeated {screen['n_splits']}-fold CV x {screen['n_repeats']} = {screen['n_folds']} "
        "folds), so it measures generalisation, not resubstitution. Imputation, standardisation and "
        "pre-selection ran inside the training fold, and held-out scores use the measured metabolite "
        "values only.",
        f"{n_pred} of {stats['n_targets']} metabolites ({stats['fraction_predictable']:.0%}, Wilson 95% CI "
        f"{lo:.0%}-{hi:.0%}) are predictable at held-out r >= {min_r} with p < 0.05. Compare with the "
        "MelonnPan-style elastic-net screen: the network can beat it when microbe-metabolite relations "
        "are non-linear, but on small samples the linear model is usually the steadier estimate.",
        "Predicted values are not measurements: use them to nominate well-predicted metabolites, not "
        "to replace assaying them. Neural nets overfit small cohorts easily -- which is exactly what "
        "the out-of-fold protocol exposes rather than hides.",
        f"Engine: {ENGINE} -- one multi-output network (hidden widths {list(hidden)}, L2 alpha {alpha}; "
        f"{es_text}) per training fold; features and targets are standardised inside each training "
        f"fold, predictions back-transformed{sel_note}. The {stats['n_folds']} network fits took "
        f"{stats['runtime_seconds']:.0f} s wall time on this machine.",
    ]
    if capped or n_microbes_dropped:
        cap_bits = []
        if capped:
            cap_bits.append(f"only the top {int(max_targets)} metabolites by variance were modelled")
        if n_microbes_dropped:
            cap_bits.append(f"only the top {max_microbes} microbe features by variance were kept "
                            f"({n_microbes_dropped} dropped)")
        report_text.append("Feature caps so the run stays fast: " + "; ".join(cap_bits) + ".")
    if al.get("link_by"):
        report_text.append(
            f"Samples paired across layers by design key {al['link_by']} ({al['n_by_design']} pairs; "
            f"{al['n_ambiguous']} ambiguous, dropped).")

    sig_src = table[np.asarray(table["predictable"].values, bool)]
    if len(sig_src) == 0:
        sig_src = table.head(5)
    table_named = table.set_index("metabolite")

    out = {
        "method": "mimenet-style neural-network prediction screen (microbiome -> metabolome)",
        "module": "mimenet",
        "engine": ENGINE,
        "provenance": engine_record(ENGINE, FIDELITY_STYLE, REFERENCE, FIDELITY_NOTE),
        "parameters": {
            "hidden_layers": list(hidden), "alpha": alpha, "preselect": pre,
            "n_splits": int(n_splits), "n_repeats": int(n_repeats),
            "max_targets": int(max_targets), "max_microbes": max_microbes,
            "microbe_transform": microbe_transform,
            "metabolome_transform": metabolome_transform, "min_r": min_r,
            "random_state": random_state, "link_by": list(al.get("link_by") or []),
        },
        "n_samples": int(al["n_samples"]),
        "n_microbes": int(X.shape[1]),
        "n_targets": int(len(table)),
        "n_targets_dropped_by_cap": int(n_targets_before - len(table)),
        "statistics": stats,
        "prediction_table": table,
        "report_table": {"title": "Out-of-fold neural-network prediction performance per metabolite (top 10)",
                         "rows": top_table(table_named, n=10)},
        "significant_features": top_table(sig_src.set_index("metabolite"), n=10),
        "n_significant": n_pred,
        "best_oof": pd.DataFrame({
            "sample_id": list(al["samples"]),
            "observed": Ya[:, names.index(str(best["metabolite"]))] if best is not None else Ya[:, 0],
            "predicted": screen["oof_predictions"][:, names.index(str(best["metabolite"]))]
            if best is not None else screen["oof_predictions"][:, 0],
        }),
        "plot_data": bar,
        "plots": {"best_scatter": scatter, "top_r_ranking": top_r},
        "report_text": report_text,
        "alignment": {k: v for k, v in al.items() if k.startswith("n_") or k == "link_by"},
    }
    frames = {k: v for k, v in out.items() if isinstance(v, pd.DataFrame)}
    out = sanitize_json({k: v for k, v in out.items() if k not in frames})
    out.update(frames)
    return out
