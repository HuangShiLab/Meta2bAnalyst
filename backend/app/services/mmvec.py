"""
Meta2bAnalyst - mmvec (microbe-metabolite vectors)
===================================================
A Python reimplementation of the model in the official package
(``biocore/mmvec``), written in NumPy so it runs in the shipped image.

The published model (Morton et al. 2019) learns embeddings ``u`` (microbes)
and ``v`` (metabolites) and ranks the co-occurrence of a microbe with every
metabolite by

    logit(metabolite j | microbe i) = <u_i, v_j> + v_bias_j + u_bias_i
                                      (+ 0 for a reference metabolite)

so that P(metabolite | microbe) = softmax(logits).  Training pairs are drawn
from the non-zero entries of the microbe table in proportion to the counts
(each pair is "microbe i seen in sample s"), and the loss is the multinomial
negative log-likelihood of sample s's metabolite composition under
P(. | microbe i), plus Gaussian priors on the parameters (Adam, betas
0.8/0.9, global-norm gradient clipping).  Default hyper-parameters are those
of the official ``paired-omics`` action: latent_dim 3, epochs 100,
batch_size 50, learning_rate 1e-3, min_feature_count 10, 5 held-out samples.

What this reproduces: the model, the pair sampling, the defaults, the
outputs (ranks = row-centred logits, conditional probabilities, embeddings
with their bias terms, a held-out prediction check on metabolite counts).
What it adds: early stopping on the held-out error (the official action runs
a fixed number of iterations) and a time budget.  What it does not copy: the
exact normalisation constant between likelihood and prior in the TensorFlow
code (here the prior is scaled by 1/n_train).

The official package itself needs TensorFlow <= 1.14 on Python 3.7 (x86
builds only) and about a day on 16 CPU cores to converge; it cannot run in
this image.

References
----------
- Morton J T, Sanders J, Eren A M, et al. Learning representations of
  microbe-metabolite interactions. Nat. Methods 16, 1306-1314 (2019).
  doi:10.1038/s41592-019-0616-3
- Morton J T, Aksenov A A, Nothias L F, et al. Learning models of microbial
  metabolism ratios from microbiome data via latent variable models.
  Genome Biol. 20, 138 (2019). doi:10.1186/s13059-019-1709-6
- source: https://github.com/biocore/mmvec (mmvec/multimodal.py, q2/_method.py, util.py)
"""
from __future__ import annotations

import logging
import math
import time
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from scipy.stats import spearmanr

from app.services.multiomics_common import (
    FIDELITY_REIMPLEMENTATION, align_layers, engine_record, sanitize_json, top_table,
)

logger = logging.getLogger(__name__)

ENGINE = "mmvec-numpy"
FIDELITY_NOTE = (
    "Python reimplementation of the biocore/mmvec model (count-weighted microbe contexts, "
    "multinomial likelihood, bias-augmented embeddings); not the TensorFlow package."
)
REFERENCE = "Morton et al. 2019, Nat. Methods 16:1306 (doi:10.1038/s41592-019-0616-3); " \
            "Morton et al. 2019, Genome Biol. 20:138 (doi:10.1186/s13059-019-1709-6)"


def _softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


def _free_logits(Um: np.ndarray, Ub: np.ndarray, Vm: np.ndarray, Vb: np.ndarray, rows: np.ndarray) -> np.ndarray:
    """Logits of the d2-1 non-reference metabolites for microbes ``rows``."""
    return Um[rows] @ Vm + Vb[None, :] + Ub[rows][:, None]


def _ranks_matrix(Um: np.ndarray, Ub: np.ndarray, Vm: np.ndarray, Vb: np.ndarray) -> np.ndarray:
    """microbes x metabolites, reference column 0, each row centred (official ``ranks()``)."""
    free = _free_logits(Um, Ub, Vm, Vb, np.arange(Um.shape[0]))
    res = np.hstack([np.zeros((Um.shape[0], 1)), free])
    return res - res.mean(axis=1, keepdims=True)


def _cond_prob(Um, Ub, Vm, Vb) -> np.ndarray:
    """P(metabolite | microbe): softmax over metabolites of the un-centred logits."""
    free = _free_logits(Um, Ub, Vm, Vb, np.arange(Um.shape[0]))
    return _softmax(np.hstack([np.zeros((Um.shape[0], 1)), free]))


def _heldout_mae(Um, Ub, Vm, Vb, X_te, Y_te, train_mean_prop) -> Dict[str, float]:
    """Mean absolute error of predicted metabolite counts on held-out samples.

    Every non-zero (microbe, sample) pair of the held-out microbe table is a
    prediction: the sample's total metabolite count times P(metabolite |
    microbe).  As in the official check (which draws its evaluation pairs in
    proportion to the counts) pairs are weighted by the microbe's count in the
    sample.  The baseline predicts the training-set mean composition.
    """
    s_idx, m_idx = np.nonzero(X_te.values)
    if s_idx.size == 0:
        return {"cv_mae": float("nan"), "baseline_mae": float("nan"), "q2": float("nan")}
    w = X_te.values[s_idx, m_idx].astype(float)
    w = w / w.sum()
    total = Y_te.values.sum(axis=1)
    observed = Y_te.values[s_idx]
    pred = total[s_idx][:, None] * _softmax(np.hstack([np.zeros((s_idx.size, 1)), _free_logits(Um, Ub, Vm, Vb, m_idx)]))
    base = total[s_idx][:, None] * train_mean_prop[None, :]
    mae_model = float((w[:, None] * np.abs(pred - observed)).sum())
    mae_base = float((w[:, None] * np.abs(base - observed)).sum())
    return {"cv_mae": mae_model, "baseline_mae": mae_base,
            "q2": float(1.0 - mae_model / mae_base) if mae_base > 0 else float("nan"),
            "n_heldout_pairs": int(s_idx.size)}


def _empirical_agreement(ranks: np.ndarray, X_tr: pd.DataFrame, Y_tr: pd.DataFrame) -> Dict[str, Any]:
    """Spearman agreement between model ranks and the empirical composition seen with each microbe."""
    mass = X_tr.values.sum(axis=0)
    ok = mass > 0
    emp = (X_tr.values.T @ Y_tr.values) / np.where(mass[:, None] > 0, mass[:, None], 1.0)
    emp_log = np.log(emp + 1e-9)
    per_microbe = {}
    for i in np.where(ok)[0]:
        per_microbe[str(X_tr.columns[i])] = float(spearmanr(ranks[i], emp_log[i]).statistic)
    vals = np.array(list(per_microbe.values()), float)
    vals = vals[np.isfinite(vals)]
    return {"mean_spearman_vs_empirical": float(vals.mean()) if vals.size else float("nan"),
            "per_microbe": per_microbe}


def _biplot(ranks: pd.DataFrame, top: int = 25) -> Dict[str, Any]:
    M = ranks.values
    Mc = M - M.mean(axis=0, keepdims=True)
    u, s, vt = np.linalg.svd(Mc, full_matrices=False)
    k = min(2, len(s))
    micro = u[:, :k] * np.sqrt(s[:k])
    metab = vt[:k].T * np.sqrt(s[:k])
    var = (s ** 2 / (s ** 2).sum() * 100)[:k] if (s ** 2).sum() else np.zeros(k)
    # label the most extreme points, not all of them
    mi = np.argsort(-np.linalg.norm(micro, axis=1))[:top]
    ti = np.argsort(-np.linalg.norm(metab, axis=1))[:top]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=micro[mi, 0], y=micro[mi, 1] if k > 1 else np.zeros(len(mi)), mode="markers+text",
                             text=[str(ranks.index[i]) for i in mi], textposition="top center", name="Microbes",
                             marker=dict(size=8, color="#2E86AB", opacity=0.85),
                             hovertemplate="<b>%{text}</b><br>axis 1 %{x:.3f}<br>axis 2 %{y:.3f}<extra></extra>"))
    fig.add_trace(go.Scatter(x=metab[ti, 0], y=metab[ti, 1] if k > 1 else np.zeros(len(ti)), mode="markers+text",
                             text=[str(ranks.columns[i]) for i in ti], textposition="bottom center", name="Metabolites",
                             marker=dict(size=8, color="#A23B72", symbol="diamond", opacity=0.85),
                             hovertemplate="<b>%{text}</b><br>axis 1 %{x:.3f}<br>axis 2 %{y:.3f}<extra></extra>"))
    fig.update_layout(title="mmvec ordination of microbe-metabolite ranks (SVD of the rank matrix)",
                      xaxis_title=f"axis 1 ({var[0]:.0f}% of squared ranks)" if len(var) else "axis 1",
                      yaxis_title=f"axis 2 ({var[1]:.0f}%)" if len(var) > 1 else "axis 2",
                      template="plotly_white", width=760, height=620,
                      legend=dict(orientation="h", y=-0.15, x=0.5, xanchor="center"))
    return fig.to_dict()


def _heatmap(ranks: pd.DataFrame, n_micro: int = 20, n_metab: int = 30) -> Dict[str, Any]:
    M = ranks.values
    rm = np.argsort(-np.nanstd(M, axis=1))[:n_micro]
    tm = np.argsort(-np.nanstd(M, axis=0))[:n_metab]
    z = M[np.ix_(rm, tm)]
    fig = go.Figure(go.Heatmap(z=z, x=[str(c) for c in ranks.columns[tm]], y=[str(i) for i in ranks.index[rm]],
                               colorscale="RdBu", zmid=0, colorbar=dict(title="rank (centred logit)")))
    fig.update_layout(title="mmvec ranks: most variable microbes x metabolites", template="plotly_white",
                      width=900, height=max(420, 16 * len(rm)), xaxis=dict(tickfont=dict(size=9)), yaxis=dict(tickfont=dict(size=9)))
    return fig.to_dict()


def run_mmvec(
    microbiome_df: pd.DataFrame,
    metabolome_df: pd.DataFrame,
    metadata_df: Optional[pd.DataFrame] = None,
    latent_dim: int = 3,
    epochs: int = 100,
    batch_size: int = 50,
    learning_rate: float = 1e-3,
    min_feature_count: int = 10,
    n_test: int = 5,
    training_column: Optional[str] = None,
    input_prior: float = 1.0,
    output_prior: float = 1.0,
    random_state: int = 42,
    max_minutes: float = 10.0,
    link_by: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """mmvec: microbe-metabolite conditional co-occurrence (see module docstring).

    Args:
        microbiome_df, metabolome_df: samples x features, non-negative (counts,
            relative abundances or intensities).
        latent_dim, epochs, batch_size, learning_rate, min_feature_count, n_test,
        training_column, input_prior, output_prior: the official parameters.
        training_column: metadata column labelling samples "Train" (others are
            held out); when absent ``n_test`` samples are held out at random.
        max_minutes: wall-clock budget for training; when it binds the run is
            reported as not converged.
        link_by: metadata columns forming the design key when the layers name
            the same sample differently (see multiomics_common.align_layers).

    Returns:
        dict with ``ranks`` (microbes x metabolites), ``conditional_prob``,
        ``embeddings_u`` / ``embeddings_v`` (bias terms included), the
        held-out check, the agreement with empirical co-occurrence and two
        Plotly figures.
    """
    al = align_layers(microbiome_df, metabolome_df, metadata_df, link_by=link_by, with_metadata=bool(training_column))
    X, Y, meta = al["X"], al["Y"], al["meta"]
    if (X.values < 0).any() or (Y.values < 0).any():
        raise ValueError("mmvec needs non-negative abundances / intensities in both layers")
    Y = Y.fillna(0.0)
    X = X.fillna(0.0)

    # official preprocessing: drop microbes seen in fewer than min_feature_count samples
    present = (X.values > 0).sum(axis=0)
    keep_m = present >= min_feature_count
    n_dropped = int((~keep_m).sum())
    X = X.loc[:, keep_m]
    if X.shape[1] < 2:
        raise ValueError(
            f"only {X.shape[1]} microbe(s) occur in at least {min_feature_count} samples; "
            f"lower min_feature_count or supply more samples")
    keep_t = (Y.values > 0).sum(axis=0) > 0
    Y = Y.loc[:, keep_t]
    if Y.shape[1] < 3:
        raise ValueError("the metabolome table needs at least three measured metabolites")

    n, d1, d2 = X.shape[0], X.shape[1], Y.shape[1]
    latent_dim = int(max(1, min(latent_dim, 10 * n)))       # README rule of thumb: 10x samples per latent dim
    rng = np.random.default_rng(random_state)

    # ── train / test split (official: training_column, else n_test random samples) ──
    if training_column and meta is not None and training_column in meta.columns:
        is_train = meta[training_column].astype(str).str.lower().eq("train").values
        if is_train.sum() < 5 or (~is_train).sum() < 1:
            raise ValueError(f"training_column {training_column!r} must label at least 5 'Train' samples and at least 1 other")
    else:
        n_test = int(max(1, min(n_test, n // 5)))
        is_train = np.ones(n, dtype=bool)
        is_train[rng.choice(n, size=n_test, replace=False)] = False
    X_tr, Y_tr, X_te, Y_te = X.values[is_train], Y.values[is_train], X.values[~is_train], Y.values[~is_train]
    n_train = int(is_train.sum())
    if n_train < 5:
        raise ValueError("mmvec needs at least 5 training samples")

    # ── training pairs: non-zero (sample, microbe) entries, weighted by the count ──
    s_all, m_all = np.nonzero(X_tr)
    w = X_tr[s_all, m_all].astype(float)
    w = w / w.sum()
    n_pairs = int(s_all.size)
    y_prop = Y_tr / np.maximum(Y_tr.sum(axis=1, keepdims=True), 1e-12)

    # ── parameters: official init is tf.random_normal, i.e. unit-variance normal ──
    # (a small init makes the bilinear product u.v start at ~0 and the model
    # spends the whole schedule in a slow start)
    Um = rng.normal(0, 1.0, (d1, latent_dim))
    Ub = np.zeros(d1)
    Vm = rng.normal(0, 1.0, (latent_dim, d2 - 1))
    Vb = np.zeros(d2 - 1)
    params = [Um, Ub, Vm, Vb]
    m_state = [np.zeros_like(p) for p in params]
    v_state = [np.zeros_like(p) for p in params]
    beta1, beta2, eps, clipnorm = 0.8, 0.9, 1e-8, 10.0
    prior_w = 1.0 / n_train

    iterations = max(1, int(epochs * n_pairs // max(batch_size, 1)))
    eval_every = max(1, iterations // 50)
    deadline = time.time() + 60.0 * max_minutes
    train_mean_prop = (Y_tr.sum(axis=0) / Y_tr.sum())
    loss_history, cv_history = [], []
    stopped, converged = "iterations", True
    steps_done = 0
    prev_loss, flat_streak = None, 0

    for t in range(iterations):
        pick = rng.choice(n_pairs, size=batch_size, p=w)
        s_idx, m_idx = s_all[pick], m_all[pick]
        free = Um[m_idx] @ Vm + Vb[None, :] + Ub[m_idx][:, None]
        logits = np.hstack([np.zeros((batch_size, 1)), free])
        P = _softmax(logits)
        Yb = y_prop[s_idx]
        loss_history.append(float(-(Yb * np.log(P + 1e-12)).sum(axis=1).mean()))
        G = (P - Yb) / batch_size
        Gf = G[:, 1:]
        g_U = Gf @ Vm.T                               # (b x p)
        g_V = Um[m_idx].T @ Gf                        # (p x d2-1)
        g_Ub = Gf.sum(axis=1)
        g_Vb = Gf.sum(axis=0)
        dUm = np.column_stack([np.bincount(m_idx, weights=g_U[:, k], minlength=d1) for k in range(latent_dim)])
        dUb = np.bincount(m_idx, weights=g_Ub, minlength=d1)
        grads = [
            dUm + Um * prior_w / input_prior ** 2,
            dUb + Ub * prior_w / input_prior ** 2,
            g_V + Vm * prior_w / output_prior ** 2,
            g_Vb + Vb * prior_w / output_prior ** 2,
        ]
        gnorm = math.sqrt(sum(float((g * g).sum()) for g in grads))
        scale = 1.0 if gnorm <= clipnorm else clipnorm / (gnorm + 1e-12)
        for i, (p, g) in enumerate(zip(params, grads)):
            g = g * scale
            m_state[i] = beta1 * m_state[i] + (1 - beta1) * g
            v_state[i] = beta2 * v_state[i] + (1 - beta2) * g * g
            mhat = m_state[i] / (1 - beta1 ** (t + 1))
            vhat = v_state[i] / (1 - beta2 ** (t + 1))
            p -= learning_rate * mhat / (np.sqrt(vhat) + eps)
        steps_done = t + 1

        if (t + 1) % eval_every == 0 or t == iterations - 1:
            cur_loss = float(np.mean(loss_history[-eval_every:]))
            cv = _heldout_mae(Um, Ub, Vm, Vb, pd.DataFrame(X_te), pd.DataFrame(Y_te), train_mean_prop)
            cv_history.append({"iteration": int(t + 1), **cv, "train_loss": cur_loss})
            if time.time() > deadline:
                stopped, converged = "time_budget", False
                break
            # Stop when the training objective has flattened (five consecutive
            # evaluation windows changing by < 0.01%, never before 60% of the
            # schedule).  The official action has no such stop and simply runs
            # its schedule; the held-out error is reported along the run but
            # never selects the parameters.
            if prev_loss is not None and steps_done >= 0.6 * iterations \
                    and abs(cur_loss - prev_loss) < 1e-4 * max(prev_loss, 1e-12):
                flat_streak += 1
                if flat_streak >= 5:
                    stopped, converged = "converged", True
                    break
            else:
                flat_streak = 0
            prev_loss = cur_loss

    ranks = _ranks_matrix(Um, Ub, Vm, Vb)
    prob = _cond_prob(Um, Ub, Vm, Vb)
    emp = _empirical_agreement(ranks, pd.DataFrame(X_tr), pd.DataFrame(Y_tr))

    ranks_df = pd.DataFrame(ranks, index=X.columns, columns=Y.columns)
    prob_df = pd.DataFrame(prob, index=X.columns, columns=Y.columns)
    # embeddings for every metabolite: the reference metabolite (column 0) has no
    # free parameters and sits at the origin
    emb_u = pd.DataFrame(np.hstack([Um, Ub[:, None]]), index=X.columns,
                         columns=[f"latent_{k + 1}" for k in range(latent_dim)] + ["bias"])
    emb_v = pd.DataFrame(np.hstack([np.vstack([np.zeros((1, latent_dim)), Vm.T]), np.hstack([[0.0], Vb])[:, None]]),
                         index=Y.columns,
                         columns=[f"latent_{k + 1}" for k in range(latent_dim)] + ["bias"])

    # top pairs: the highest centred rank of each microbe's best metabolites
    flat = [(float(ranks[i, j]), str(X.columns[i]), str(Y.columns[j]), float(prob[i, j]))
            for i in range(d1) for j in range(d2)]
    flat.sort(key=lambda r: -r[0])
    top_pairs = pd.DataFrame(flat[:50], columns=["rank", "microbe", "metabolite", "conditional_prob"])
    top_pairs["rank_in_microbe"] = [
        int((ranks[X.columns.get_loc(m)] > ranks[X.columns.get_loc(m), Y.columns.get_loc(t)]).sum()) + 1
        for m, t in zip(top_pairs["microbe"], top_pairs["metabolite"])]

    final_cv = cv_history[-1] if cv_history else {"cv_mae": float("nan"), "baseline_mae": float("nan"), "q2": float("nan")}
    best_cv = min((c["cv_mae"] for c in cv_history), default=float("nan"))
    stats = {
        "cv_mae": float(final_cv["cv_mae"]), "baseline_mae": float(final_cv["baseline_mae"]),
        "q2": float(final_cv["q2"]),
        "best_cv_mae_along_run": float(best_cv),          # optimistic: the minimum over the run
        "iterations_run": int(steps_done), "iterations_planned": int(iterations),
        "stopped_by": stopped, "converged": bool(converged),
        "final_train_loss": float(np.mean(loss_history[-eval_every:])) if loss_history else float("nan"),
        "mean_spearman_vs_empirical": float(emp["mean_spearman_vs_empirical"]),
        "n_training_pairs": n_pairs,
    }
    report_text = [
        f"mmvec: P(metabolite | microbe) learned from {n_train} training samples ({n_pairs} microbe-sample pairs); "
        f"{int((~is_train).sum())} sample(s) held out.",
        f"Held-out check: mean absolute error of predicted metabolite counts {stats['cv_mae']:.4g} against a baseline of "
        f"{stats['baseline_mae']:.4g} (Q^2 = {stats['q2']:.3f}). "
        + ("The model predicts held-out samples better than the training-mean composition."
           if stats["q2"] > 0.05 else
           "It does not beat the training-mean composition on held-out samples: treat the ranks as exploratory."),
        f"Model ranks agree with the empirical composition seen with each microbe at mean Spearman "
        f"{stats['mean_spearman_vs_empirical']:.3f}. Ranks are co-occurrence, not production or consumption: "
        "a high rank is a hypothesis for experiment, not a mechanism.",
        f"Engine: {ENGINE} -- {FIDELITY_NOTE} Training stopped by {stopped} at iteration {steps_done} of {iterations} "
        "(the held-out error is reported, not used to pick the parameters).",
    ]
    if al.get("link_by"):
        report_text.append(f"Samples paired across layers by design key {al['link_by']} "
                           f"({al['n_by_design']} pairs; {al['n_ambiguous']} ambiguous, dropped).")

    biplot = _biplot(ranks_df)
    return {
        "method": "mmvec",
        "module": "mmvec",
        "engine": ENGINE,
        "provenance": engine_record(ENGINE, FIDELITY_REIMPLEMENTATION, REFERENCE, FIDELITY_NOTE),
        "parameters": {"latent_dim": latent_dim, "epochs": epochs, "batch_size": batch_size, "learning_rate": learning_rate,
                       "min_feature_count": min_feature_count, "n_test": n_test, "training_column": training_column,
                       "input_prior": input_prior, "output_prior": output_prior, "random_state": random_state,
                       "link_by": list(al.get("link_by") or [])},
        "n_samples": int(n), "n_train": int(n_train), "n_test": int((~is_train).sum()),
        "n_microbes": int(d1), "n_metabolites": int(d2),
        "n_microbes_dropped_low_prevalence": n_dropped,
        "ranks": ranks_df, "conditional_prob": prob_df,
        "embeddings_u": emb_u, "embeddings_v": emb_v,
        "top_pairs": top_pairs,
        "statistics": stats,
        "loss_history": loss_history, "cv_history": cv_history,
        "plot_data": biplot,
        "plots": {"biplot": biplot, "rank_heatmap": _heatmap(ranks_df)},
        "significant_features": top_table(top_pairs.head(10), columns=["microbe", "metabolite", "rank", "conditional_prob", "rank_in_microbe"]),
        "n_significant": int(len(top_pairs)),
        "report_text": report_text,
        "alignment": {k: v for k, v in al.items() if k.startswith("n_") or k == "link_by"},
    }
