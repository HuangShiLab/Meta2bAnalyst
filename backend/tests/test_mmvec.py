"""mmvec service tests: the ranks must recover planted microbe-metabolite co-occurrence.

Synthetic truth: samples come in K types; the microbes and the metabolites of
type k are abundant exactly in samples of type k.  A correct P(metabolite |
microbe) ranks the metabolites of a microbe's own type on top, predicts the
held-out samples better than the training-mean composition, and agrees with
the empirical composition seen with each microbe.
"""
import numpy as np
import pandas as pd
import pytest

from app.services.mmvec import run_mmvec

RNG = np.random.default_rng(11)


def _planted(n=150, k_types=3, per_type_microbes=5, per_type_metabolites=4, seed=11, cross_weight=1.0):
    """Synthetic truth.  ``cross_weight`` is the abundance of a microbe in samples
    of another type (1.0: every microbe is everywhere, only its own type is 9x
    higher; 0.05: microbes are nearly confined to their own type)."""
    rng = np.random.default_rng(seed)
    km, kt = k_types * per_type_microbes, k_types * per_type_metabolites
    truth = np.repeat(np.arange(k_types), per_type_microbes)
    sample_type = rng.integers(0, k_types, n)
    # microbe abundances: own-type microbes are 9x more abundant
    prof_m = np.array([cross_weight + 9.0 * (truth[j] == t) for t in sample_type for j in range(km)]).reshape(n, km)
    prof_m = prof_m / prof_m.sum(axis=1, keepdims=True)
    micro = rng.multinomial(8000, prof_m).astype(float)
    # metabolite compositions: own-type metabolites carry most of the mass, with cross-talk
    prof_t = np.array([0.05 + 0.9 * (j // per_type_metabolites == t) for t in sample_type for j in range(kt)]).reshape(n, kt)
    prof_t = prof_t * rng.gamma(4, 0.25, prof_t.shape)
    prof_t = prof_t / prof_t.sum(axis=1, keepdims=True)
    metab = rng.multinomial(6000, prof_t).astype(float)
    idx = [f"S{i}" for i in range(n)]
    X = pd.DataFrame(micro, index=idx, columns=[f"bug{j}" for j in range(km)]).T        # features x samples
    Y = pd.DataFrame(metab, index=idx, columns=[f"met{j}" for j in range(kt)]).T
    planted = truth[:, None] == np.arange(kt)[None, :] // per_type_metabolites   # (km x kt) bool
    return X, Y, planted


def _pair_auc(ranks: pd.DataFrame, planted: np.ndarray) -> float:
    r = ranks.values
    pos, neg = r[planted], r[~planted]
    # Mann-Whitney AUC: P(rank of a planted pair > rank of a non-planted pair)
    gt = (pos[:, None] > neg[None, :]).mean()
    eq = (pos[:, None] == neg[None, :]).mean()
    return float(gt + 0.5 * eq)


class TestMmvec:
    def test_ranks_recover_planted_cooccurrence(self):
        X, Y, planted = _planted()
        out = run_mmvec(X, Y, random_state=3, epochs=60)
        auc = _pair_auc(out["ranks"], planted)
        assert auc > 0.85, f"planted-pair AUC {auc:.3f}"
        # for most microbes the top-ranked metabolite is one of its own type
        top1 = [planted[i, np.argmax(out["ranks"].values[i])] for i in range(planted.shape[0])]
        assert np.mean(top1) >= 0.8

    def test_heldout_prediction_beats_baseline_and_agrees_with_empirical(self):
        # microbes nearly confined to their type: P(metabolite | microbe) is then
        # sharp enough to predict a held-out sample's metabolome from one microbe.
        # With every microbe everywhere (cross_weight=1) the conditional is a
        # mixture by construction and Q^2 tops out near 0.4 whatever the schedule.
        X, Y, _ = _planted(cross_weight=0.05)
        out = run_mmvec(X, Y, random_state=3, epochs=60, n_test=20)
        s = out["statistics"]
        assert s["q2"] > 0.5, s
        assert s["cv_mae"] < s["baseline_mae"]
        assert s["mean_spearman_vs_empirical"] > 0.6
        assert out["n_test"] == 20 and out["n_train"] == 130    # n_test random samples are held out

    def test_output_contract(self):
        X, Y, _ = _planted(n=60)
        out = run_mmvec(X, Y, random_state=1, epochs=20)
        R, P = out["ranks"], out["conditional_prob"]
        assert R.shape == (15, 12) and P.shape == R.shape
        assert np.allclose(R.values.sum(axis=1), 0.0, atol=1e-9)             # rows centred (official ranks())
        assert np.allclose(P.values.sum(axis=1), 1.0, atol=1e-9)             # proper conditional probabilities
        assert out["embeddings_u"].shape == (15, 4) and "bias" in out["embeddings_u"].columns
        assert out["engine"] == "mmvec-numpy" and out["provenance"]["fidelity"] == "reimplementation"
        assert "Nat. Methods" in out["provenance"]["reference"]
        assert len(out["significant_features"]) == 10 and out["plot_data"]["data"]
        assert any("co-occurrence, not production" in t for t in out["report_text"])
        import json
        json.dumps(out, default=str)                                            # JSON-safe result

    def test_deterministic_under_seed(self):
        X, Y, _ = _planted(n=50)
        a = run_mmvec(X, Y, random_state=5, epochs=10)
        b = run_mmvec(X, Y, random_state=5, epochs=10)
        assert np.allclose(a["ranks"].values, b["ranks"].values)

    def test_low_prevalence_microbes_are_dropped_and_reported(self):
        X, Y, _ = _planted(n=80)
        rare = X.iloc[0].copy()
        rare[:] = 0.0
        rare.iloc[:4] = 5.0                                       # present in only 4 samples (< min_feature_count)
        X = pd.concat([pd.DataFrame([rare.values], index=["rare_bug"], columns=X.columns), X])
        out = run_mmvec(X, Y, random_state=2, epochs=10)
        assert "rare_bug" not in out["ranks"].index
        assert out["n_microbes_dropped_low_prevalence"] == 1 and out["n_microbes"] == 15

    def test_honest_errors(self):
        X, Y, _ = _planted(n=30)
        with pytest.raises(ValueError, match="non-negative"):
            run_mmvec(-X, Y)
        Yn = Y.copy()
        Yn.iloc[:10, :] = 0.0                                      # rows are metabolites: only 2 stay measured
        with pytest.raises(ValueError, match="at least three"):
            run_mmvec(X, Yn)

    def test_pairs_by_design_key_when_ids_differ(self):
        X, Y, planted = _planted(n=60)
        Y.columns = [f"MBX_{i}" for i in range(60)]
        meta = pd.DataFrame({"subject": [f"P{i}" for i in range(60)] * 2},
                            index=[f"S{i}" for i in range(60)] + [f"MBX_{i}" for i in range(60)])
        with pytest.raises(ValueError, match="shared"):
            run_mmvec(X, Y)
        out = run_mmvec(X, Y, meta, link_by=["subject"], random_state=1, epochs=60)
        assert out["n_samples"] == 60 and out["alignment"]["n_by_design"] == 60
        assert _pair_auc(out["ranks"], planted) > 0.85
