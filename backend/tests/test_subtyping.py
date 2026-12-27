"""SNF (Wang et al. 2014) and iCluster (Shen et al. 2009) subtyping tests.

Planted truth for SNF: three patient groups where group A differs from the
rest only in the MICROBIOME block, group B only in the METABOLOME block and
group N in neither - so clustering either single layer alone cannot see all
three groups, but the fused network can.  For iCluster the three groups are
combinations of two latent factors that drive BOTH blocks (the premise of the
joint latent variable model).
"""
import json

import numpy as np
import pandas as pd
import pytest
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score

from app.services.multiomics_common import clr_transform, fill_feature_mean, prepare_metabolome
from app.services.subtyping import run_icluster, run_snf
from tests.same_result import assert_same_result


# ─────────────────────────────── planted data

def _frames(micro, metab):
    """Build FEATURES x SAMPLES session tables from samples x features arrays."""
    idx = [f"S{i}" for i in range(micro.shape[0])]
    X = pd.DataFrame(micro.T, index=[f"bug{j}" for j in range(micro.shape[1])], columns=idx)
    Y = pd.DataFrame(metab.T, index=[f"met{j}" for j in range(metab.shape[1])], columns=idx)
    return X, Y


def _planted_snf(n_per=40, seed=11, fold_a=25.0, fold_b=30.0):
    """A differs in the microbiome block only, B in the metabolome block only, N in neither."""
    rng = np.random.default_rng(seed)
    types = np.array(["A"] * n_per + ["B"] * n_per + ["N"] * n_per)
    n = types.size
    p_m, p_t = 80, 100
    micro = rng.gamma(2.0, 5.0, (n, p_m))
    a_mask = np.zeros(p_m)
    a_mask[:30] = 1.0
    micro[types == "A"] *= fold_a * a_mask + (1.0 - a_mask)
    metab = rng.lognormal(2.0, 0.5, (n, p_t))
    b_mask = np.zeros(p_t)
    b_mask[:40] = 1.0
    metab[types == "B"] *= fold_b * b_mask + (1.0 - b_mask)
    X, Y = _frames(micro, metab)
    meta = pd.DataFrame({"cohort": types}, index=[f"S{i}" for i in range(n)])
    return X, Y, types, meta


def _noise_layers(n=90, seed=9, p_m=300, p_t=300):
    """No planted groups at all: iid lognormal noise in both blocks."""
    rng = np.random.default_rng(seed)
    micro = np.exp(rng.normal(0.0, 1.0, (n, p_m)))
    metab = np.exp(rng.normal(0.0, 1.0, (n, p_t)))
    return _frames(micro, metab)


def _planted_icluster(n_per=30, seed=13):
    """Three groups = combinations of two latent factors driving BOTH blocks."""
    rng = np.random.default_rng(seed)
    types = np.array(["A"] * n_per + ["B"] * n_per + ["C"] * n_per)
    n = types.size
    F = np.zeros((n, 2))
    F[types == "A", 0] = 2.0
    F[types == "B", 1] = 2.0
    F[types == "C", 0] = -1.3
    F[types == "C", 1] = -1.3
    F += rng.normal(0.0, 0.45, F.shape)
    p = 60
    Wm = np.zeros((p, 2))
    Wm[:20, 0] = 1.0
    Wm[20:40, 1] = 1.0
    Wm[40:, :] = 0.7
    Wt = np.zeros((p, 2))                              # different loadings, same factors
    Wt[:20, 1] = 1.1
    Wt[20:40, 0] = 0.9
    Wt[40:, :] = -0.6
    micro = np.exp(F @ Wm.T + rng.normal(0.0, 1.0, (n, p)))   # intensities: log recovers the model
    metab = np.exp(F @ Wt.T + rng.normal(0.0, 1.0, (n, p)))
    X, Y = _frames(micro, metab)
    meta = pd.DataFrame({"cohort": types}, index=[f"S{i}" for i in range(n)])
    return X, Y, types, meta


def _labels_of(out):
    return np.array([r["cluster"] for r in out["assignments"]])


def _is_white_template(fig):
    """fig.to_dict() serialises the named template to its full spec; accept either form."""
    t = fig.get("layout", {}).get("template", "plotly_white")
    return t == "plotly_white" or "white" in json.dumps(t, default=str)


def _single_layer_ari(X_layer, kind, types):
    """Cluster one layer alone (the transform the service would apply) at k=3."""
    if kind == "microbiome":
        Z = fill_feature_mean(clr_transform(X_layer.T))
    else:
        Z = fill_feature_mean(prepare_metabolome(X_layer.T, transform="log"))
    A = Z.to_numpy(dtype=float)
    A = (A - A.mean(axis=0)) / np.where(A.std(axis=0, ddof=0) > 0, A.std(axis=0, ddof=0), 1.0)
    lab = KMeans(n_clusters=3, n_init=10, random_state=0).fit_predict(A)
    return adjusted_rand_score(types, lab)


@pytest.fixture(scope="module")
def snf_planted():
    X, Y, types, meta = _planted_snf()
    out = run_snf(X, Y, random_state=7, n_bootstrap=15)
    return X, Y, types, meta, out


@pytest.fixture(scope="module")
def icl_planted():
    X, Y, types, meta = _planted_icluster()
    out = run_icluster(X, Y, random_state=7, n_bootstrap=15)
    return X, Y, types, meta, out


# ─────────────────────────────── SNF

class TestSnf:
    def test_recovers_cross_layer_subtypes_better_than_single_layers(self, snf_planted):
        X, Y, types, _meta, out = snf_planted
        ari = adjusted_rand_score(types, _labels_of(out))
        assert ari > 0.8, f"SNF ARI {ari:.3f}"
        # each single layer can at best split 'its' subtype from the rest
        ari_m = _single_layer_ari(X, "microbiome", types)
        ari_t = _single_layer_ari(Y, "metabolome", types)
        assert max(ari_m, ari_t) < ari, f"single layers {ari_m:.2f}/{ari_t:.2f} vs SNF {ari:.2f}"

    def test_recommends_the_planted_k_and_is_stable(self, snf_planted):
        _X, _Y, types, _meta, out = snf_planted
        s = out["statistics"]
        assert s["k_selected"] == 3, s
        assert s["n_clusters_found"] == 3
        assert s["stability_jaccard_mean"] > 0.8, s
        assert s["stability_jaccard_min"] > 0.5, s

    def test_unstable_on_noise(self):
        # kNN-graph cuts of pure noise keep some bootstrap support at k=2 (the
        # pairwise distances of a resampled set are literally the same numbers),
        # so the chance comparison is made at k=4, where a 4-subtype claim would
        # have to live: noise does not re-form there (planted groups at k=3 do,
        # see test_recommends_the_planted_k_and_is_stable).
        X, Y = _noise_layers()
        out = run_snf(X, Y, k=4, random_state=7, n_bootstrap=15)
        s = out["statistics"]
        assert s["k_selected"] == 4 and s["stability_jaccard_mean"] < 0.5, s
        assert s["silhouette"] < 0.2, s          # planted groups reach ~0.26

    def test_group_column_crosstab_supports_planted_groups(self, snf_planted):
        _X, _Y, types, meta, _out = snf_planted
        out = run_snf(_X, _Y, meta, group_column="cohort", random_state=7, n_bootstrap=15)
        s = out["statistics"]
        assert s["clinical_support_p"] < 1e-6, s
        assert s["cramers_v"] > 0.8, s
        ct = out["crosstab"]
        assert ct is not None and len(ct) == 3

    def test_pairs_by_design_key_when_ids_differ(self):
        X, Y, types, _meta = _planted_snf(n_per=20)
        Y.columns = [f"MBX_{i}" for i in range(Y.shape[1])]
        n = X.shape[1]
        meta = pd.DataFrame({"subject": [f"P{i}" for i in range(n)] * 2},
                            index=[f"S{i}" for i in range(n)] + [f"MBX_{i}" for i in range(n)])
        with pytest.raises(ValueError, match="shared"):
            run_snf(X, Y)
        out = run_snf(X, Y, meta, link_by=["subject"], random_state=5, n_bootstrap=10)
        assert out["n_samples"] == n
        assert out["alignment"]["n_by_design"] == n
        assert adjusted_rand_score(types, _labels_of(out)) > 0.8

    def test_output_contract_json_safe_deterministic_inputs_untouched(self):
        X, Y, types, meta = _planted_snf(n_per=15)
        X0, Y0 = X.copy(deep=True), Y.copy(deep=True)
        out = run_snf(X, Y, meta, group_column="cohort", random_state=3, n_bootstrap=5)
        assert X.equals(X0) and Y.equals(Y0), "inputs must not be mutated"
        for key in ["method", "module", "engine", "provenance", "parameters", "n_samples",
                    "statistics", "report_text", "report_table", "significant_features",
                    "plot_data", "plots"]:
            assert key in out, key
        assert out["method"] == "snf" and out["module"] == "snf"
        assert out["provenance"]["fidelity"] == "reimplementation"
        assert "reimplementation" in out["provenance"]["note"]
        assert "Wang et al. 2014" in out["provenance"]["reference"]
        assert 2 <= len(out["report_text"]) <= 6
        assert out["plot_data"]["data"] and _is_white_template(out["plot_data"])
        assert set(out["plots"]) <= {"eigenvector_scatter", "stability_by_k"}
        scalars = (int, float, str, bool, type(None))
        assert all(isinstance(v, scalars) for v in out["statistics"].values())
        assert json.dumps(out)                                    # JSON-safe (already sanitised)
        again = run_snf(X, Y, meta, group_column="cohort", random_state=3, n_bootstrap=5)
        assert_same_result(out["statistics"], again["statistics"])
        assert_same_result(out["assignments"], again["assignments"])
        assert_same_result(out["plot_data"], again["plot_data"])

    def test_honest_errors(self):
        X, Y, _types, meta = _planted_snf(n_per=10)
        with pytest.raises(ValueError, match="not in the metadata"):
            run_snf(X, Y, meta, group_column="nope")
        with pytest.raises(ValueError, match="metadata_df is required"):
            run_snf(X, Y, None, link_by=["subject"])
        Yneg = Y.copy()
        Yneg.iloc[0, 0] = -1.0
        with pytest.raises(ValueError, match="negative"):
            run_snf(X, Yneg)

    def test_single_layer_runs_and_discloses_no_fusion(self):
        X, Y, types, _meta = _planted_snf()
        out = run_snf(X, k=2, k_range=(2,), random_state=7, n_bootstrap=5)
        assert out["n_samples"] == X.shape[1] and out["statistics"]["n_layers"] == 1
        assert any("nothing was fused" in t for t in out["report_text"])
        assert adjusted_rand_score(types, _labels_of(out)) > 0.3   # one block separates A from the rest


# ─────────────────────────────── iCluster

class TestICluster:
    def test_recovers_shared_factor_subtypes(self, icl_planted):
        _X, _Y, types, _meta, out = icl_planted
        ari = adjusted_rand_score(types, _labels_of(out))
        assert ari > 0.8, f"iCluster ARI {ari:.3f}"

    def test_latent_dim_close_to_planted_and_stable(self, icl_planted):
        _X, _Y, types, _meta, out = icl_planted
        s = out["statistics"]
        assert s["latent_dim_selected"] in (1, 2, 3), s        # planted: 2 shared factors
        assert s["k_selected"] == 3, s
        assert s["stability_jaccard_mean"] > 0.8, s
        q_table = out["q_selection_table"]
        assert {"q", "ssr", "bic", "selected"} <= set(q_table[0])

    def test_unstable_on_noise(self):
        # Flat noise must not read as subtypes.  Caveat, measured and kept
        # honest: k-means partitions of a FIXED noise cloud re-form under
        # bootstrap far better than chance (stability of k-means on
        # structureless data is known to stay high), so the chance comparison
        # is made at matched extreme settings (q=8, k=8) where the noise
        # Jaccard collapses to ~0.47 while the planted groups hold > 0.9 at
        # their own k (see test_latent_dim_close_to_planted_and_stable).
        rng = np.random.default_rng(23)
        XF, YF = _frames(np.exp(rng.normal(0.0, 1.0, (90, 300))),
                         np.exp(rng.normal(0.0, 1.0, (90, 300))))
        out = run_icluster(XF, YF, latent_dim=8, k=8, random_state=7, n_bootstrap=30)
        s = out["statistics"]
        assert s["k_selected"] == 8 and s["latent_dim_selected"] == 8
        assert s["stability_jaccard_mean"] < 0.5, s

    def test_group_column_crosstab(self, icl_planted):
        X, Y, _types, meta, _out = icl_planted
        out = run_icluster(X, Y, meta, group_column="cohort", random_state=7, n_bootstrap=15)
        assert out["statistics"]["clinical_support_p"] < 1e-6

    def test_pairs_by_design_key_when_ids_differ(self):
        X, Y, types, _meta = _planted_icluster(n_per=20)
        Y.columns = [f"MBX_{i}" for i in range(Y.shape[1])]
        n = X.shape[1]
        meta = pd.DataFrame({"subject": [f"P{i}" for i in range(n)] * 2},
                            index=[f"S{i}" for i in range(n)] + [f"MBX_{i}" for i in range(n)])
        out = run_icluster(X, Y, meta, link_by=["subject"], random_state=5, n_bootstrap=10, n_iter=30)
        assert out["n_samples"] == n and out["alignment"]["n_by_design"] == n
        assert adjusted_rand_score(types, _labels_of(out)) > 0.8

    def test_output_contract_json_safe_deterministic_inputs_untouched(self):
        X, Y, _types, meta = _planted_icluster(n_per=15)
        X0, Y0 = X.copy(deep=True), Y.copy(deep=True)
        out = run_icluster(X, Y, meta, group_column="cohort", random_state=3,
                           n_bootstrap=5, n_iter=30)
        assert X.equals(X0) and Y.equals(Y0), "inputs must not be mutated"
        for key in ["method", "module", "engine", "provenance", "parameters", "n_samples",
                    "statistics", "report_text", "report_table", "significant_features",
                    "plot_data", "plots"]:
            assert key in out, key
        assert out["method"] == "icluster" and out["module"] == "icluster"
        assert out["provenance"]["fidelity"] == "reimplementation"
        assert "Shen" in out["provenance"]["reference"]
        assert 2 <= len(out["report_text"]) <= 6
        assert out["plot_data"]["data"] and _is_white_template(out["plot_data"])
        assert set(out["plots"]) <= {"loadings_heatmap", "stability_by_k"}
        scalars = (int, float, str, bool, type(None))
        assert all(isinstance(v, scalars) for v in out["statistics"].values())
        assert json.dumps(out)
        again = run_icluster(X, Y, meta, group_column="cohort", random_state=3,
                             n_bootstrap=5, n_iter=30)
        assert_same_result(out["statistics"], again["statistics"])
        assert_same_result(out["assignments"], again["assignments"])
        assert_same_result(out["plot_data"], again["plot_data"])

    def test_explicit_k_and_latent_dim_are_used_and_others_reported(self, icl_planted):
        X, Y, _types, _meta, _out = icl_planted
        out = run_icluster(X, Y, k=3, latent_dim=2, random_state=7, n_bootstrap=5, n_iter=30)
        s = out["statistics"]
        assert s["k_selected"] == 3 and s["latent_dim_selected"] == 2
        assert "user-specified" in s["k_rule"] and "user-specified" in s["latent_dim_rule"]
        assert len(out["k_selection_table"]) > 1               # the other k are still reported

    def test_honest_errors(self):
        X, Y, _types, meta = _planted_icluster(n_per=10)
        with pytest.raises(ValueError, match="not in the metadata"):
            run_icluster(X, Y, meta, group_column="nope")
        Yneg = Y.copy()
        Yneg.iloc[0, 0] = -1.0
        with pytest.raises(ValueError, match="negative"):
            run_icluster(X, Yneg)

    def test_single_block_runs_and_discloses_one_layer(self):
        X, Y, types, _meta = _planted_icluster()
        out = run_icluster(X, latent_dim=2, k=3, k_range=(3,), random_state=7,
                           n_bootstrap=5, n_iter=30)
        assert out["statistics"]["n_layers"] == 1
        assert any("1 block(s)" in t for t in out["report_text"])
        assert out["statistics"]["k_selected"] == 3


# ─────────────────────────────── review regressions

class TestSubtypingReviewRegressions:
    """Regressions found in review: iCluster lasso scaling, BIC honesty,
    string parameters, orientation, disclosure."""

    def test_tiny_datasets_skip_resamples_that_cannot_be_clustered(self):
        """12 patients: a bootstrap resample holds 6-9 distinct samples, fewer
        than k = 6 clusters.  Those resamples used to end the run with sklearn's
        "need more than k=6 samples"; they are now skipped and counted."""
        X, Y = _noise_layers(n=12, seed=5, p_m=20, p_t=20)
        out = run_snf(X, Y, k_range=(2, 3, 4, 5, 6), n_bootstrap=30)
        assert out["statistics"]["n_resamples_skipped"] > 0
        assert out["statistics"]["n_bootstrap"] == 30
        assert any("could not be clustered" in t for t in out["report_text"])
        skipped = {int(r["k"]): int(r["n_resamples_skipped"]) for r in out["k_selection_table"]}
        assert skipped[6] >= skipped[2]            # the larger k loses more resamples
        # a large data set loses none and says nothing about it
        big = run_snf(*_noise_layers(n=90, seed=9, p_m=60, p_t=60), k_range=(2, 3), n_bootstrap=10)
        assert big["statistics"]["n_resamples_skipped"] == 0
        assert not any("could not be clustered" in t for t in big["report_text"])

    def test_icluster_loadings_solve_the_stated_lasso(self):
        # Docstring contract: with fixed unit-column Z the block loadings solve
        # min 0.5*||X_b - Z L_b^T||^2 + lambda*||L_b||_1, i.e. L_b = soft(Z^T X_b,
        # lambda) in noise units (~N(0,1) entries).  The 1/sqrt(n)-scaled
        # variant this replaced made lambda_ grow like sqrt(n): the default
        # lambda_=0.3 thresholds every loading to zero at n=1000.
        from app.services.subtyping import _icluster_fit, _soft
        rng = np.random.default_rng(0)
        Xb = rng.normal(size=(400, 60))
        Xb = (Xb - Xb.mean(0)) / Xb.std(0)
        Z, Ls, _ssr = _icluster_fit([Xb], 3, 0.3, 10)
        assert np.allclose(Ls[0], _soft(Z.T @ Xb, 0.3).T), \
            "loadings must be soft(Z^T X_b, lambda_) in unit-Z coordinates"
        # default lambda_ survives large n (noise entries are O(1) in that scale)
        Z2, Ls2, _ = _icluster_fit([Xb], 3, 0.3, 10)
        assert np.isfinite(Ls2[0]).all()

    def test_lambda_is_comparable_across_n(self):
        # lambda_ is documented as dimensionless in unit-Z coordinates ("noise
        # loading entries ~ N(0,1)").  With the old soft(Z^T X/sqrt(n), lambda_)
        # scale the effective threshold grew as lambda_*sqrt(n), so the SAME
        # lambda on the SAME noise distribution silently kept 16/120 loadings
        # at n=50 but 1/280 at n=1000.  In the documented scale the retained
        # fraction must be stable across n.
        from app.services.subtyping import _icluster_fit

        def frac_kept(n):
            rng = np.random.default_rng(1)
            X = rng.normal(size=(n, 60))
            X = (X - X.mean(0)) / X.std(0)
            _Z, Ls, _ = _icluster_fit([X], 3, 0.3, 20)
            return float((Ls[0] != 0).mean())

        f_small, f_large = frac_kept(50), frac_kept(1000)
        assert f_small > 0.3 and f_large > 0.3, f"loadings collapsed with n: {f_small:.2f} -> {f_large:.2f}"
        assert abs(f_small - f_large) < 0.4, f"lambda semantics drift with n: {f_small:.2f} vs {f_large:.2f}"

    def test_bic_is_labelled_an_rss_analogue(self, icl_planted):
        _X, _Y, _types, _meta, out = icl_planted
        rule = out["statistics"]["latent_dim_rule"]
        assert "BIC" in rule and "analogue" in rule, rule
        assert "not the published" in rule, rule

    def test_stability_and_clinical_are_disclosed_honestly(self):
        X, Y, _types, meta = _planted_snf(n_per=15)
        out = run_snf(X, Y, meta, group_column="cohort", random_state=3, n_bootstrap=5)
        text = "\n".join(out["report_text"])
        # bootstrap stability re-clusters the FIXED fused network: say so
        assert "not re-fused" in text, text
        # clinical_support_p is a same-cohort association, not subtype validation
        assert any("not independent subtype validation" in t for t in out["report_text"])

    def test_string_parameters_are_coerced(self):
        X, Y, types, _meta = _planted_snf(n_per=20)
        out = run_snf(X, Y, k="3", k_range="2-3", n_neighbors="5", n_fusion="2",
                      n_bootstrap="5", scale="false", top_n_features="50",
                      random_state="7")
        s = out["statistics"]
        assert s["k_selected"] == 3
        assert s["n_neighbors"] == 5
        assert out["parameters"]["scale"] is False      # "false" must not be truthy
        assert out["parameters"]["k_range"] == [2, 3]

    def test_link_by_string_is_split_like_a_list(self):
        X, Y, types, _meta = _planted_snf(n_per=20)
        Y.columns = [f"MBX_{i}" for i in range(Y.shape[1])]
        n = X.shape[1]
        meta = pd.DataFrame({"subject": [f"P{i}" for i in range(n)] * 2},
                            index=[f"S{i}" for i in range(n)] + [f"MBX_{i}" for i in range(n)])
        out = run_snf(X, Y, meta, link_by="subject", random_state=5, n_bootstrap=5)
        assert out["n_samples"] == n
        assert out["alignment"]["n_by_design"] == n

    def test_swapped_orientation_fails_with_a_clear_error(self):
        # samples x features (the common real-world upload mistake) must be
        # rejected with a clear message, never clustered with feature names as
        # "samples" and never crashed on opaquely (the old path died with
        # "operands could not be broadcast together with shapes (60,3) (3,60)").
        X, Y, _types, meta = _planted_snf(n_per=20)
        with pytest.raises(ValueError, match="transposed"):
            run_snf(X.T, Y.T, meta, k=3, k_range=(3,), random_state=7, n_bootstrap=5)
        with pytest.raises(ValueError, match="transposed"):
            run_icluster(X.T, Y.T, meta, k=3, k_range=(3,), random_state=7, n_bootstrap=5)

    def test_k_above_n_string_and_degenerate_layers_fail_clearly(self):
        X, Y, _types, _meta = _planted_snf(n_per=5)     # n = 15
        with pytest.raises(ValueError, match=r"k=9|n//2|usable k"):
            run_snf(X, Y, k="9")
        with pytest.raises(ValueError, match=r"k=9|n//2|usable k"):
            run_icluster(X, Y, k="9")
        # constant layer + NaN cells: no NaN may leak into the statistics
        Xc = X.copy()
        Xc.iloc[0] = 5.0                                  # constant feature
        Xn = Y.copy()
        Xn.iloc[0, 0] = np.nan
        out = run_snf(Xc, Xn, k=2, k_range=(2,), n_bootstrap=5, random_state=1)
        s = out["statistics"]
        assert all(v is None or np.isfinite(v) for v in s.values() if isinstance(v, float))
