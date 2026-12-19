"""adjusted_association service tests.

Planted truth (seeded): a covariate ``age`` drives BOTH ``bug_conf`` and
``met_conf`` (confounded pair -- significant unadjusted, gone after
adjustment), while ``met_direct = f(bug_direct) + noise`` (direct effect --
survives adjustment).  Noise features fill the tables.
"""
import json

import numpy as np
import pandas as pd
import pytest
from scipy.stats import spearmanr
from scipy.stats import t as tdist

from app.services.adjusted_association import run_adjusted_association

N = 80


def _planted(n=N, n_noise=18, seed=7):
    """Features x samples tables with a confounded and a direct planted pair."""
    rng = np.random.default_rng(seed)
    conf = rng.normal(size=n)                      # the covariate driving both
    g = rng.normal(size=n)                         # latent of the direct microbe
    sex = np.where(rng.random(n) < 0.5, "M", "F")

    def sig(z):
        return 1.0 / (1.0 + np.exp(-z))

    # microbiome proportions: planted bugs move 0.04 -> 0.29 with their driver,
    # noise bugs are a stable 60% backbone with mild per-sample variation
    share_conf = 0.04 + 0.25 * sig(1.6 * conf + 0.3 * rng.normal(size=n))
    share_direct = 0.04 + 0.25 * sig(1.6 * g + 0.3 * rng.normal(size=n))
    base = rng.dirichlet(np.full(n_noise, 30.0)) * 0.60
    noise_props = base[None, :] * np.exp(0.15 * rng.normal(size=(n, n_noise)))
    props = np.column_stack([share_conf, share_direct, noise_props])
    props = props / props.sum(axis=1, keepdims=True)
    micro = rng.multinomial(10000, props).astype(float)          # samples x features

    met_conf = 800.0 * np.exp(0.8 * conf + 0.35 * rng.normal(size=n)) + 50.0
    met_direct = 800.0 * np.exp(0.9 * g + 0.35 * rng.normal(size=n)) + 50.0
    noise_met = 500.0 * np.exp(0.15 * rng.normal(size=(n, n_noise)))
    metab = np.column_stack([met_conf, met_direct, noise_met])

    samples = [f"S{i}" for i in range(n)]
    X = pd.DataFrame(micro.T, index=["bug_conf", "bug_direct"] + [f"noise_bug_{k}" for k in range(n_noise)],
                     columns=samples)
    Y = pd.DataFrame(metab.T, index=["met_conf", "met_direct"] + [f"noise_met_{k}" for k in range(n_noise)],
                     columns=samples)
    meta = pd.DataFrame({"age": conf * 15 + 50, "sex": sex}, index=samples)
    return X, Y, meta


CONF = ("bug_conf", "met_conf")
DIRECT = ("bug_direct", "met_direct")


def _row(out, pair):
    m = out["pairs"][(out["pairs"]["microbe"] == pair[0]) & (out["pairs"]["metabolite"] == pair[1])]
    assert len(m) == 1, f"pair {pair} not in table"
    return m.iloc[0]


class TestAdjustedAssociation:
    def test_confounded_pair_is_lost_after_adjustment(self):
        X, Y, meta = _planted()
        out = run_adjusted_association(X, Y, meta, covariates=["age", "sex"])
        s = out["statistics"]
        conf = _row(out, CONF)
        # the confounder drives both layers: significant unadjusted ...
        assert conf["raw_padj"] < 0.05, conf.to_dict()
        # ... but not after adjustment (this is the point of the method)
        assert conf["padj"] >= 0.05, conf.to_dict()
        assert s["n_lost_after_adjustment"] >= 1
        assert s["n_significant_both"] >= 1
        assert s["n_covariates"] == 2                       # age + sex=M (intercept excluded)
        assert "age" in s["covariate_columns"] and "sex=" in s["covariate_columns"]
        assert s["residual_df"] == N - 3                    # n minus the full design (intercept incl.)

    def test_direct_effect_survives_adjustment_and_ranks_first(self):
        X, Y, meta = _planted()
        out = run_adjusted_association(X, Y, meta, covariates=["age", "sex"])
        top = out["pairs"].iloc[0]
        assert (top["microbe"], top["metabolite"]) == DIRECT
        assert top["padj"] < 0.05 and abs(top["partial_r"]) > 0.5
        assert out["n_significant"] == out["statistics"]["n_significant"] >= 1
        assert out["significant_features"][0]["microbe"] == "bug_direct"

    def test_no_covariates_matches_scipy_spearman_exactly(self):
        X, Y, _ = _planted(seed=21)
        out = run_adjusted_association(X, Y, microbe_transform="none",
                                       metabolome_transform="none")
        Xm = X.to_numpy(dtype=float).T                      # samples x features
        Ym = Y.to_numpy(dtype=float).T
        R = out["unadjusted_correlations"].to_numpy()
        Rp = out["partial_correlations"].to_numpy()
        P = out["unadjusted_pvalues"].to_numpy()
        assert R.shape == (20, 20)
        for i in range(R.shape[0]):
            for j in range(R.shape[1]):
                r, p = spearmanr(Xm[:, i], Ym[:, j])
                assert abs(R[i, j] - r) < 1e-8, (i, j, R[i, j], r)
                assert abs(Rp[i, j] - r) < 1e-8             # intercept-only design == plain Spearman
                p_exp = 2 * tdist.sf(abs(r) * np.sqrt((N - 2) / (1 - r ** 2)), N - 2)
                assert abs(P[i, j] - p_exp) < 1e-8, (i, j, P[i, j], p_exp)

    def test_kendall_and_ols_rank_planted_pair_first(self):
        X, Y, meta = _planted()
        kend = run_adjusted_association(X, Y, meta, covariates=["age"], method="partial_kendall")
        assert kend["statistics"]["method"] == "partial_kendall"
        assert kend["statistics"]["n_pairs_tested"] == 250          # 5 * top_n candidates
        first = kend["pairs"].iloc[0]
        assert (first["microbe"], first["metabolite"]) == DIRECT
        assert first["padj"] < 0.05 and abs(first["tau"]) > 0.3
        # two-stage disclosure in the report
        assert any("two-stage" in t for t in kend["report_text"])

        ols = run_adjusted_association(X, Y, meta, covariates=["age"], method="ols")
        first = ols["pairs"].iloc[0]
        assert (first["microbe"], first["metabolite"]) == DIRECT
        assert first["padj"] < 0.05 and first["beta"] > 0           # metabolite increases with the microbe
        assert ols["statistics"]["n_pairs_tested"] == 250
        assert any("HC1" in t or "OLS" in t.upper() for t in ols["report_text"])

    def test_link_by_pairs_samples_when_ids_differ(self):
        X, Y, meta = _planted()
        Y2 = Y.copy()
        Y2.columns = [f"MBX_{i}" for i in range(N)]
        link_meta = pd.DataFrame(
            {"subject": [f"P{i}" for i in range(N)] * 2},
            index=[f"S{i}" for i in range(N)] + [f"MBX_{i}" for i in range(N)])
        with pytest.raises(ValueError, match="shared"):
            run_adjusted_association(X, Y2)
        out = run_adjusted_association(X, Y2, link_meta, link_by=["subject"])
        assert out["n_samples"] == N and out["alignment"]["n_by_design"] == N
        # no covariates here: the direct planted pair must still be recovered
        direct = _row(out, DIRECT)
        assert direct["padj"] < 0.05 and abs(direct["partial_r"]) > 0.5
        assert _row(out, CONF)["raw_padj"] < 0.05

    def test_feature_cap_and_imputation_are_reported(self):
        X, Y, meta = _planted(seed=13)
        Y = Y.copy()
        cells = [(k, k) for k in range(7)]                          # 7 missing metabolite cells
        for a, b in cells:
            Y.iloc[a, b] = np.nan
        out = run_adjusted_association(X, Y, meta, covariates=["age"], max_features=5)
        s = out["statistics"]
        assert s["n_microbes"] == 5 and s["n_features_dropped_microbiome"] == 15
        assert s["n_metabolites"] == 5
        assert s["n_imputed_metabolome"] == 7
        assert s["n_microbes_before_cap"] == 20
        assert any("highest-variance" in t for t in out["report_text"])
        # the planted direct pair is kept by the variance cap and stays on top
        first = out["pairs"].iloc[0]
        assert (first["microbe"], first["metabolite"]) == DIRECT

    def test_output_contract_no_mutation_deterministic(self):
        X, Y, meta = _planted()
        X0, Y0, M0 = X.copy(), Y.copy(), meta.copy()
        out = run_adjusted_association(X, Y, meta, covariates=["age", "sex"])
        for key in ("method", "module", "engine", "provenance", "parameters", "n_samples",
                    "statistics", "report_text", "significant_features", "report_table",
                    "n_significant", "plot_data"):
            assert key in out, key
        assert out["module"] == "adjusted_association"
        assert out["provenance"]["fidelity"] == "reimplementation"
        assert "Nat. Microbiol" in out["provenance"]["reference"]
        # reference cites the verified DOI; the protocol-step attribution is to
        # Meta2bAnalyst's eight-step protocol, not to the review's numbering
        assert "doi:10.1038/s41564-026-02328-0" in out["provenance"]["reference"]
        assert "eight-step protocol" in out["provenance"]["reference"]
        assert "protocol step 5" not in out["provenance"]["reference"]
        assert 2 <= len(out["report_text"]) <= 6
        assert any("relative abundances" in t for t in out["report_text"])
        assert any("Engine" in t for t in out["report_text"])
        # statistics is a flat card of scalars
        assert all(isinstance(v, (bool, int, float, str)) or v is None
                   for v in out["statistics"].values())
        assert len(out["significant_features"]) <= 10
        assert out["report_table"]["title"] and out["report_table"]["rows"]
        assert out["plot_data"]["data"] and out["plots"]["volcano"]["data"]
        # inputs are untouched
        pd.testing.assert_frame_equal(X, X0)
        pd.testing.assert_frame_equal(Y, Y0)
        pd.testing.assert_frame_equal(meta, M0)
        # JSON-safe apart from the DataFrames (executor serialises those separately)
        json.dumps({k: v for k, v in out.items() if not isinstance(v, pd.DataFrame)},
                   allow_nan=False)
        # deterministic
        out2 = run_adjusted_association(X, Y, meta, covariates=["age", "sex"])
        pd.testing.assert_frame_equal(out["pairs"], out2["pairs"])
        np.testing.assert_allclose(out["partial_correlations"].to_numpy(),
                                   out2["partial_correlations"].to_numpy())

    def test_honest_errors(self):
        X, Y, meta = _planted()
        with pytest.raises(ValueError, match="metabolome"):
            run_adjusted_association(X)
        with pytest.raises(ValueError, match="metadata"):
            run_adjusted_association(X, Y, None, covariates=["age"])
        with pytest.raises(ValueError, match="not found"):
            run_adjusted_association(X, Y, meta, covariates=["diet"])
        with pytest.raises(ValueError, match="unknown method"):
            run_adjusted_association(X, Y, meta, method="spearman")
        # 'zscore' is a metabolome-only transform in this module
        with pytest.raises(ValueError, match="metabolome layer only"):
            run_adjusted_association(X, Y, meta, microbe_transform="zscore")
        with pytest.raises(ValueError, match="unknown microbiome transform"):
            run_adjusted_association(X, Y, meta, microbe_transform="bogus")
        Yneg = Y.copy()
        Yneg.iloc[0, 0] = -5.0
        with pytest.raises(ValueError, match="negative"):
            run_adjusted_association(X, Yneg)               # default log transform
        # the documented escape hatch for negative intensities now works
        ok = run_adjusted_association(X, Yneg, metabolome_transform="zscore")
        assert ok["statistics"]["n_metabolites"] == Yneg.shape[0]
        assert np.isfinite(ok["partial_pvalues"].to_numpy()).all()

    def test_zscore_metabolome_transform_is_supported(self):
        # the docstring promises log | zscore | none for the metabolome; a
        # z-scored metabolome must run and be disclosed in the report
        X, Y, meta = _planted()
        out = run_adjusted_association(X, Y, meta, covariates=["age"],
                                       metabolome_transform="zscore")
        assert out["statistics"]["n_metabolites"] == 20
        assert "zscore" in "".join(out["report_text"])
        row = _row(out, DIRECT)
        assert abs(row["partial_r"]) > 0.3 and row["padj"] < 0.05

    def test_covariates_comma_string_and_whitespace(self):
        X, Y, meta = _planted()
        out = run_adjusted_association(X, Y, meta, covariates="age,sex")
        assert out["statistics"]["n_covariates"] == 2
        out2 = run_adjusted_association(X, Y, meta, covariates=[" age ", "SEX"])
        assert out2["statistics"]["n_covariates"] == 2      # case-insensitive + stripped
        # an unresolvable covariate is still a hard error
        with pytest.raises(ValueError, match="not found"):
            run_adjusted_association(X, Y, meta, covariates="age,diet")

    def test_string_parameters_are_coerced(self):
        X, Y, meta = _planted()
        out = run_adjusted_association(X, Y, meta, fdr="0.05", top_n="10",
                                       max_features="5", random_state="42")
        assert out["statistics"]["n_microbes"] == 5
        assert out["parameters"]["fdr"] == 0.05
        with pytest.raises(ValueError, match="fdr"):
            run_adjusted_association(X, Y, meta, fdr="0")

    def test_one_feature_metabolome_layer(self):
        X, Y, _ = _planted()
        out = run_adjusted_association(X, Y.iloc[[0]].copy(), microbe_transform="none",
                                       metabolome_transform="none")
        assert out["statistics"]["n_metabolites"] == 1
        assert len(out["pairs"]) == 20

    def test_transposed_table_is_rejected_with_a_clear_error(self):
        # an LLM agent passing samples x features used to get a misleading
        # "0 samples shared" alignment failure
        X, Y, meta = _planted()
        with pytest.raises(ValueError, match="transposed"):
            run_adjusted_association(X.T, Y, meta)
        with pytest.raises(ValueError, match="transposed"):
            run_adjusted_association(X, Y.T, meta)
