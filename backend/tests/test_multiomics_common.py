"""Shared helpers for the multi-omics modules."""
import numpy as np
import pandas as pd
import pytest
from scipy.stats import spearmanr

from app.services.multiomics_common import (
    align_layers, bh_fdr, clr_transform, cluster_stability, corr_matrix,
    correlation_pvalues, design_matrix, gower_distance, mantel_r,
    paired_difference, repeated_cv_scores, residualise, variance_partition,
)

RNG = np.random.default_rng(7)


def _layers(n=30, p=8, q=6, prefix=("S", "S")):
    X = pd.DataFrame(RNG.gamma(2, 1, (n, p)), index=[f"{prefix[0]}{i}" for i in range(n)],
                     columns=[f"m{i}" for i in range(p)])
    Y = pd.DataFrame(RNG.gamma(2, 1, (n, q)), index=[f"{prefix[1]}{i}" for i in range(n)],
                     columns=[f"t{i}" for i in range(q)])
    return X.T, Y.T          # features x samples, as sessions store them


class TestAlign:
    def test_exact_ids(self):
        df, df2 = _layers()
        a = align_layers(df, df2)
        assert a["n_samples"] == 30 and a["n_exact"] == 30 and a["n_by_design"] == 0
        assert list(a["X"].index) == list(a["Y"].index)
        assert a["X"].shape == (30, 8) and a["Y"].shape == (30, 6)

    def test_unlike_ids_pair_by_design_key(self):
        df, df2 = _layers(prefix=("MGX_", "MBX_"))
        meta = pd.DataFrame({"subject": [f"P{i // 2}" for i in range(30)] * 2,
                             "week": [i % 2 for i in range(30)] * 2},
                            index=[f"MGX_{i}" for i in range(30)] + [f"MBX_{i}" for i in range(30)])
        with pytest.raises(ValueError):
            align_layers(df, df2)                     # IDs differ: nothing shared
        a = align_layers(df, df2, meta, link_by=["subject", "week"])
        assert a["n_by_design"] == 30 and a["n_samples"] == 30
        # MGX_i and MBX_i share (subject i//2, week i%2): they pair one-to-one, in key order
        assert a["samples"][:3] == ["MGX_0", "MGX_1", "MGX_2"]
        assert a["samples_layer2"][:3] == ["MBX_0", "MBX_1", "MBX_2"]
        assert all(x.replace("MGX", "MBX") == y for x, y in zip(a["samples"], a["samples_layer2"]))

    def test_ambiguous_and_unmatched_are_counted_not_paired(self):
        df, df2 = _layers(20, prefix=("A", "B"))
        meta = pd.DataFrame({"subject": [f"P{i // 2}" for i in range(20)] * 2,
                             "time": [i % 2 for i in range(20)] * 2},
                            index=[f"A{i}" for i in range(20)] + [f"B{i}" for i in range(20)])
        # A1 takes A0's key (P0, t0) -> both ambiguous and dropped, never paired arbitrarily
        meta.loc["A1", "subject"] = "P0"
        meta.loc["A1", "time"] = 0
        a = align_layers(df, df2, meta, link_by=["subject", "time"])
        assert a["n_ambiguous"] == 2           # A0 and A1
        assert a["n_by_design"] == 18          # A2..A19 pair cleanly with B2..B19
        assert "A0" not in a["samples"] and "A1" not in a["samples"]
        assert a["n_unmatched_layer2"] == 2     # B0, B1 lost their partners and are reported

    def test_too_few_shared_samples_is_an_error(self):
        df, df2 = _layers(20)
        df2.columns = [f"X{i}" for i in range(18)] + ["S18", "S19"]
        with pytest.raises(ValueError, match="shared"):
            align_layers(df, df2, min_samples=3)


class TestTransforms:
    def test_clr_is_centred_and_handles_zeros(self):
        X = pd.DataFrame([[0.5, 0.5, 0.0], [0.2, 0.0, 0.8]])
        Z = clr_transform(X)
        assert np.allclose(Z.values.sum(axis=1), 0.0, atol=1e-12)
        # a zero becomes the smallest value, not -13.8
        assert Z.values[0, 2] < Z.values[0, 0]

    def test_clr_preserves_ranking_of_non_zero_parts(self):
        vals = RNG.gamma(1, 1, (40, 12))
        vals[RNG.random((40, 12)) < 0.3] = 0.0            # pandas 3 .values is read-only: set zeros first
        X = pd.DataFrame(vals)
        Z = clr_transform(X)
        xv, zv = X.values, Z.values
        # within every sample the order of the non-zero parts is preserved, and a
        # zero becomes the smallest value instead of log(1e-6) ~ -13.8
        for i in range(40):
            nz = xv[i] > 0
            order = np.argsort(xv[i, nz])
            assert np.all(np.diff(zv[i, nz][order]) > 0)
            if (~nz).any():
                assert zv[i, ~nz].max() < zv[i, nz].min()
        assert zv.min() > -20


class TestCovariates:
    def test_design_is_full_rank_with_mixed_columns(self):
        meta = pd.DataFrame({"age": [20, 30, 40, 50, 60, 70], "sex": ["f", "m", "f", "m", "f", "m"],
                             "const": ["a"] * 6, "batch": ["b1", "b1", "b2", "b2", "b3", "b3"]})
        D, labels = design_matrix(meta, ["age", "sex", "const", "batch"])
        assert D.shape[1] == np.linalg.matrix_rank(D)
        assert labels[0] == "intercept" and "const" not in " ".join(labels)
        assert "sex=m" in labels and "batch=b2" in labels

    def test_residualise_removes_the_confound(self):
        n = 200
        age = RNG.normal(50, 10, n)
        x = RNG.normal(0, 1, n) + 0.0 * age
        y = 0.8 * x + 0.05 * age + RNG.normal(0, 0.2, n)       # y depends on age and x
        D, _ = design_matrix(pd.DataFrame({"age": age}), ["age"])
        r_x, r_y = residualise(x.reshape(-1, 1), D).ravel(), residualise(y.reshape(-1, 1), D).ravel()
        assert abs(np.corrcoef(r_x, r_y)[0, 1] - np.corrcoef(x, y)[0, 1]) > 0.02   # age part removed
        assert np.std(residualise(age.reshape(-1, 1), D)) < 1e-8

    def test_variance_partition(self):
        n = 300
        c = RNG.normal(0, 1, n)
        x = RNG.normal(0, 1, n) + 0.3 * c
        y = 1.0 * c + RNG.normal(0, 0.3, n)                  # y driven by the covariate only
        D, _ = design_matrix(pd.DataFrame({"c": c}), ["c"])
        vp = variance_partition(y, x, D)
        assert vp["r2_covariates"] > 0.85 and abs(vp["partial_r"]) < 0.2


class TestStatistics:
    def test_corr_matrix_matches_scipy(self):
        A = RNG.normal(size=(60, 5))
        B = RNG.normal(size=(60, 4))
        B[:, 0] = pd.Series(A[:, 0]).rank().values * 1.0 + RNG.normal(0, 0.5, 60)   # monotone link
        R = corr_matrix(A, B, "spearman")
        assert R.shape == (5, 4)
        ref = spearmanr(A[:, 0], B[:, 0]).statistic
        assert abs(R[0, 0] - ref) < 1e-10 and ref > 0.9
        assert abs(R[1, 1] - spearmanr(A[:, 1], B[:, 1]).statistic) < 1e-10

    def test_bh_fdr_matches_definition(self):
        p = np.array([0.001, 0.008, 0.039, 0.041, 0.042, 0.06, 0.074, 0.205, 0.212, 0.216])
        from statsmodels.stats.multitest import multipletests
        q = bh_fdr(p)
        assert np.allclose(q, multipletests(p, method="fdr_bh")[1])

    def test_pvalues_shrink_with_n(self):
        r = np.array([[0.5]])
        assert correlation_pvalues(r, 10)[0, 0] > correlation_pvalues(r, 100)[0, 0] > 0

    def test_mantel_and_gower(self):
        A = RNG.normal(size=(25, 4))
        from scipy.spatial.distance import pdist, squareform
        dx = squareform(pdist(A))
        dy = squareform(pdist(A + RNG.normal(0, 0.1, A.shape)))
        assert mantel_r(dx, dy, "pearson") > 0.9
        meta = pd.DataFrame({"g": ["a", "b"] * 12 + ["a"], "v": np.arange(25, dtype=float)})
        G = gower_distance(meta)
        assert G.shape == (25, 25) and np.allclose(np.diag(G), 0) and G.max() <= 1.0


class TestPredictionAndStability:
    def test_repeated_cv_recovers_a_signal_and_reports_chance_for_noise(self):
        n = 120
        y = np.array([0, 1] * (n // 2))
        X_sig = RNG.normal(size=(n, 5)) + y[:, None] * 1.5
        X_noise = RNG.normal(size=(n, 5))
        from sklearn.linear_model import LogisticRegression
        from sklearn.metrics import roc_auc_score
        from sklearn.preprocessing import StandardScaler

        def fit_predict(X):
            def _inner(tr, te):
                sc = StandardScaler().fit(X[tr])
                model = LogisticRegression().fit(sc.transform(X[tr]), y[tr])
                return model.predict_proba(sc.transform(X[te]))[:, 1]
            return _inner

        sig = repeated_cv_scores(X_sig, y, fit_predict(X_sig), 5, 3, score=roc_auc_score)
        noise = repeated_cv_scores(X_noise, y, fit_predict(X_noise), 5, 3, score=roc_auc_score)
        assert sig["mean"] > 0.95 and abs(noise["mean"] - 0.5) < 0.12
        assert sig["ci_low"] <= sig["mean"] <= sig["ci_high"] and len(sig["scores"]) == 3

    def test_group_safe_folds(self):
        n = 60
        groups = np.repeat(np.arange(15), 4)
        seen = []

        def fit_predict(tr, te):
            seen.append((set(groups[tr]), set(groups[te])))
            return np.zeros(len(te))

        repeated_cv_scores(RNG.normal(size=(n, 3)), np.array([0, 1] * 30), fit_predict, 5, 2, groups=groups)
        assert seen and all(not (a & b) for a, b in seen)

    def test_group_safe_repeats_really_differ(self):
        """GroupKFold assigns groups to folds by group SIZE alone, so the earlier
        row permutation produced identical repeats and a degenerate interval."""
        from app.services.multiomics_common import group_safe_folds

        groups = np.repeat(np.arange(20), 3)             # 20 subjects x 3 samples, same size
        y = np.tile([0, 1], 30)
        for stratify in (True, False):
            splits = group_safe_folds(y, groups, 5, 4, seed=3, stratify=stratify)
            assert len(splits) == 20
            partitions = {frozenset(frozenset(te.tolist()) for _tr, te in splits[r * 5:(r + 1) * 5])
                          for r in range(4)}
            assert len(partitions) == 4                  # every repeat is a new partition
            for tr, te in splits:
                assert not (set(groups[tr].tolist()) & set(groups[te].tolist()))
                assert len(te) == 12 and not (set(te.tolist()) & set(tr.tolist()))

    def test_cluster_stability_separates_real_from_chance(self):
        # two well-separated blobs: stable; uniform noise: not
        def blobs(k):
            centres = RNG.normal(0, 8, (k, 2))
            Z = np.vstack([c + RNG.normal(0, 0.3, (20, 2)) for c in centres])
            from sklearn.cluster import KMeans
            return lambda idx, kk: KMeans(n_clusters=kk, n_init=3, random_state=0).fit_predict(Z[idx])
        stable = cluster_stability(blobs(2), 40, [2], n_bootstrap=20)
        noisy = cluster_stability(lambda idx, k: RNG.integers(0, k, len(idx)), 40, [2], n_bootstrap=20)
        assert stable["per_k"][2]["jaccard_mean"] > 0.9
        assert noisy["per_k"][2]["jaccard_mean"] < 0.6

    def test_paired_difference(self):
        d = paired_difference(np.array([0.8, 0.85, 0.9]), np.array([0.6, 0.62, 0.58]))
        assert d["mean"] > 0.2 and d["pvalue"] < 0.1 and d["n"] == 3
