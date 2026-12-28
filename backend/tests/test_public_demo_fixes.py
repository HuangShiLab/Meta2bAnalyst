"""Defects the three public demo datasets exposed (HMP2/IBDMDB, MetaCardis, Thomas 2019 CRC).

Each was found by the acceptance matrix: every module on every bundled dataset.
None crashed the process; each came back as a step error whose text named no
condition a user could act on, or as a result built on the wrong reading of
the table.
"""
import numpy as np
import pandas as pd
import pytest

from app.services.cross_site_omics import cross_site_explained_variance, db_permanova, univariate_permanova_screen
from app.services.rarefaction import run_rarefaction


def _two_layers(n=40, seed=7, p_mb=6, p_mt=8):
    rng = np.random.default_rng(seed)
    samples = [f"S{i}" for i in range(n)]
    latent = rng.normal(size=(n, 2))
    mb = pd.DataFrame(rng.gamma(2.0, 5.0, size=(n, p_mb)) * (1 + 0.5 * latent[:, :1]), index=samples,
                      columns=[f"bug{j}" for j in range(p_mb)])
    mt = pd.DataFrame(latent @ rng.normal(size=(2, p_mt)) + 0.3 * rng.normal(size=(n, p_mt)), index=samples,
                      columns=[f"met{j}" for j in range(p_mt)])
    return mb, mt


# ─────────────────────────────── cross-site PERMANOVA

def _response_distance(drivers, seed=5, scale=1.5):
    """Euclidean distance between samples of a response built from linear drivers plus noise."""
    n = len(drivers)
    rng = np.random.default_rng(seed)
    Y = drivers[:, None] * np.array([1.0, 0.5, 0.2, -0.3]) + rng.normal(scale=scale, size=(n, 4))
    return np.sqrt(((Y[:, None, :] - Y[None, :, :]) ** 2).sum(axis=2))


def test_db_permanova_reports_no_f_for_a_model_without_residual():
    """With as many independent terms as samples the residual degrees of freedom reach zero;
    the pseudo-F divided by them (ZeroDivisionError on HMP2, 16 samples at one site) -- and the
    old loop, finding no permuted F above NaN, reported the smallest possible p for the term."""
    mb, _ = _two_layers(n=12, p_mb=14)                         # samples x features: what db_permanova takes
    dist = _response_distance(mb.values @ np.arange(14))
    res = db_permanova(mb, dist, n_perm=99)
    assert [t["df"] for t in res["terms"]] == [1] * 11 + [0, 0, 0]   # beyond the samples a term adds no dimension
    assert res["residual_df"] == 0                                  # ...and the model has no residual
    assert all(np.isnan(t["pseudo_f"]) and np.isnan(t["pvalue"]) for t in res["terms"])
    for p_mb in (9, 10):                                            # one or two residual degrees of freedom
        part = db_permanova(mb.iloc[:, :p_mb], dist, n_perm=99)
        assert part["residual_df"] == 12 - 1 - p_mb
        assert all(np.isfinite(t["pseudo_f"]) and 0 < t["pvalue"] <= 1 for t in part["terms"])


def test_the_model_r2_is_the_model_sum_of_squares_over_the_total():
    """The R2 of the full model used to lose 1/n: the intercept's sum of squares, which is
    zero for a double-centred response, was taken as trace(G) / n -- the total divided by n.
    The site's explanatory power was understated by that amount (0.0625 at 16 samples)."""
    n = 16
    mb, _ = _two_layers(n=n, p_mb=3)
    dist = _response_distance(mb.values @ np.array([1.0, 0.5, 0.2]))
    res = db_permanova(mb, dist, n_perm=0)
    G = -0.5 * (np.eye(n) - np.ones((n, n)) / n) @ (dist ** 2) @ (np.eye(n) - np.ones((n, n)) / n)
    design = np.column_stack([np.ones(n), mb.values])
    H = design @ np.linalg.pinv(design.T @ design) @ design.T
    assert res["cumulative_r2"] == pytest.approx(np.trace(H @ G) / np.trace(G), abs=1e-10)
    assert res["cumulative_r2"] == pytest.approx(sum(t["r2"] for t in res["terms"]), abs=1e-10)
    assert 0.4 < res["cumulative_r2"] < 0.95


def test_the_permutations_are_distinct_and_follow_the_seed():
    """One generator draws them all: a generator re-seeded per draw would repeat one permutation,
    and every p-value would collapse to 1/(n_perm + 1) or 1."""
    n = 12
    rng = np.random.default_rng(2)
    X = pd.DataFrame(rng.normal(size=(n, 2)), columns=["a", "b"])
    dist = _response_distance(X["a"].values)
    a = db_permanova(X, dist, n_perm=199, seed=7)["terms"][0]
    b = db_permanova(X, dist, n_perm=199, seed=7)["terms"][0]
    c = db_permanova(X, dist, n_perm=199, seed=8)["terms"][0]
    assert a == b                                             # reproducible
    assert 0.01 < a["pvalue"] < 0.5                           # not the floor, not 1: the draws differ
    assert a["pseudo_f"] == c["pseudo_f"]


def test_a_collinear_term_consumes_no_residual_degrees_of_freedom():
    """adonis2 counts the residual degrees of freedom from the rank of the model: a feature
    that is a copy of one already in the model adds a term but no dimension."""
    n = 12
    mb, _ = _two_layers(n=n, p_mb=3)
    X = mb.assign(copy_of_bug0=mb["bug0"])
    dist = _response_distance(mb.values @ np.array([1.0, 0.5, 0.2]))
    res = db_permanova(X, dist, n_perm=99)
    assert [t["df"] for t in res["terms"]] == [1, 1, 1, 0] and res["residual_df"] == 8
    assert abs(res["terms"][3]["pseudo_f"]) < 1e-6 and res["terms"][3]["pvalue"] == 1


def test_the_cumulative_model_keeps_residual_degrees_of_freedom():
    """A site with 16 samples and 17 significant features would fit 17 terms; the cumulative
    model is capped at n - 3 terms and the result says so."""
    n = 16
    rng = np.random.default_rng(9)
    latent = rng.normal(size=n)                                # one driver behind every feature...
    site = pd.DataFrame(latent[:, None] + 0.3 * rng.normal(size=(n, 15)), index=[f"S{i}" for i in range(n)],
                        columns=[f"bug{j}" for j in range(15)])
    target = pd.DataFrame(latent[:, None] * np.array([1.0, 0.6, 0.3]) + 0.5 * rng.normal(size=(n, 3)),
                          index=site.index)                   # ...and behind the metabolome
    out = cross_site_explained_variance({"site": site}, target, n_perm=99, max_features_per_site=None)
    row = out["sites"]["site"]
    assert row["n_significant"] == 15                          # every driver passes the screen
    assert row["cumulative_model_capped_by_sample_count"] is True
    assert row["n_terms_in_cumulative_model"] == n - 3
    assert 0.5 < row["cumulative_r2"] <= 1.0


def test_db_permanova_matches_vegan_adonis2():
    """The NumPy sequential model reproduces vegan::adonis2(by = "terms") given to both the
    same permutation matrix: sums of squares, R2, F, residual Df and p."""
    pytest.importorskip("rpy2")
    from app.services import r_analysis
    if not (r_analysis.R_AVAILABLE and r_analysis.rpackage_available("vegan")):
        pytest.skip("vegan is not installed in this image")
    import rpy2.robjects as ro
    from rpy2.robjects import vectors as rv

    n, n_perm = 30, 199
    mb, _ = _two_layers(n=n, p_mb=3)
    dist = _response_distance(mb.values @ np.array([1.0, 0.5, 0.2]))
    perm_rng = np.random.default_rng(11)
    perms = np.stack([perm_rng.permutation(n) for _ in range(n_perm)])
    ours = db_permanova(mb, dist, permutations=perms)

    with r_analysis.R_LOCK:
        r_analysis.ensure_rpy2_thread_context()
        # adonis2 takes a permutation set as the object permute::shuffleSet returns
        ro.r('''
        m2b_perms <- function(p) {
            p <- as.matrix(p); storage.mode(p) <- "integer"
            class(p) <- c("permutationMatrix", "matrix")
            attr(p, "control") <- permute::how(nperm = nrow(p))
            p
        }
        m2b_adonis <- function(d, X, perms) {
            as.data.frame(vegan::adonis2(as.dist(d) ~ ., data = X, permutations = m2b_perms(perms), by = "terms"))
        }''')
        r_dist = ro.r["matrix"](rv.FloatVector(dist.ravel(order="F")), nrow=n)
        r_x = ro.r["data.frame"](**{f"v{k}": rv.FloatVector(mb.values[:, k]) for k in range(mb.shape[1])})
        r_perms = ro.r["matrix"](rv.IntVector((perms + 1).ravel(order="F")), nrow=n_perm)
        fit = ro.r["m2b_adonis"](r_dist, r_x, r_perms)
    table = {name: np.asarray(fit.rx2(name), dtype=float)
             for name in ("Df", "SumOfSqs", "R2", "F", "Pr(>F)")}
    rows = [str(r) for r in ro.r["rownames"](fit)]
    assert rows == ["v0", "v1", "v2", "Residual", "Total"]
    for k in range(3):
        assert table["Df"][k] == 1
        assert table["R2"][k] == pytest.approx(ours["terms"][k]["r2"], rel=1e-6)
        assert table["F"][k] == pytest.approx(ours["terms"][k]["pseudo_f"], rel=1e-6)
        assert table["Pr(>F)"][k] == pytest.approx(ours["terms"][k]["pvalue"], abs=1e-12)
    assert table["Df"][3] == ours["residual_df"]
    assert 1 - table["SumOfSqs"][3] / table["SumOfSqs"][4] == pytest.approx(ours["cumulative_r2"], abs=1e-8)

    # the screen gives, for each feature alone, the one-term model on the same permutations
    ro.r("""m2b_adonis1 <- function(d, x, perms) {
        X <- data.frame(v1 = x)
        as.data.frame(vegan::adonis2(as.dist(d) ~ ., data = X, permutations = m2b_perms(perms)))
    }""")
    screen = univariate_permanova_screen(mb, dist, permutations=perms)
    for k, row in enumerate(screen):
        one_model = db_permanova(mb[[f"bug{k}"]], dist, permutations=perms)
        single = one_model["terms"][0]
        assert row["pseudo_f"] == pytest.approx(single["pseudo_f"], rel=1e-9) and row["pvalue"] == single["pvalue"]
        assert row["residual_df"] == one_model["residual_df"] == n - 2
        with r_analysis.R_LOCK:
            one = ro.r["m2b_adonis1"](r_dist, rv.FloatVector(mb.values[:, k]), r_perms)
        assert np.asarray(one.rx2("F"))[0] == pytest.approx(row["pseudo_f"], rel=1e-6)
        assert np.asarray(one.rx2("Pr(>F)"))[0] == pytest.approx(row["pvalue"], abs=1e-12)


# ─────────────────────────────── data validator: the scale of the values

def _scale_warnings(table: pd.DataFrame):
    from app.services.data_validator import DataValidator
    return [w for w in DataValidator().validate_abundance_data(table).warnings if "neither counts nor proportions" in w]


def test_the_validator_names_a_table_that_is_neither_counts_nor_proportions():
    """The MetaCardis serum metabolites are log values shifted per metabolite to be non-negative.
    Bray-Curtis and weighted UniFrac read such values as abundances and the distances then depend on
    the per-feature scaling; the validator said nothing and the distance modules ran on them."""
    rng = np.random.default_rng(4)
    intensities = pd.DataFrame(rng.lognormal(3.0, 1.0, size=(40, 30)) + 10.0,     # features x samples
                               index=[f"met{j}" for j in range(40)], columns=[f"S{i}" for i in range(30)])
    shifted = np.log(intensities) - np.log(intensities).min(axis=0)            # log values, shifted per metabolite
    assert _scale_warnings(shifted), "a shifted log table must carry the scale warning"
    assert "Euclidean or Aitchison" in _scale_warnings(shifted)[0]


def test_counts_proportions_and_percent_tables_carry_no_scale_warning():
    rng = np.random.default_rng(4)
    samples, features = [f"S{i}" for i in range(30)], [f"sp{j}" for j in range(40)]
    counts = pd.DataFrame(rng.poisson(50, size=(40, 30)), index=features, columns=samples)
    props = pd.DataFrame(rng.dirichlet(np.ones(40), size=30).T, index=features, columns=samples)
    percent = props * 100
    assert _scale_warnings(counts) == _scale_warnings(props) == _scale_warnings(percent) == []


# ─────────────────────────────── RDA permutation test

def test_rda_permutation_test_is_unchanged_by_the_gather_form_and_survives_zero_permutations():
    """The permutation statistic is trace(H_perm M) with H_perm[i, j] = H[idx[i], idx[j]]: the hat
    matrix is formed once instead of a QR per permutation (an 843-sample dataset exceeded the
    matrix's quarter-hour limit on those QRs). Zero permutations must give no p, not NaN."""
    import warnings
    from app.services.rda_analysis import run_rda_analysis

    mb, mt = _two_layers(n=60, p_mb=25, p_mt=30)
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        out = run_rda_analysis(mb, mt, None, {"n_permutations": 0})
        assert out["permutation_pvalue"] is None and np.isfinite(out["proportion_constrained"])
        tested = run_rda_analysis(mb, mt, None, {"n_permutations": 99})
        again = run_rda_analysis(mb, mt, None, {"n_permutations": 99})
    assert tested["permutation_pvalue"] == again["permutation_pvalue"] < 0.05   # a planted latent factor


# ─────────────────────────────── rarefaction

def test_rarefaction_refuses_a_percent_table_and_says_why():
    """The species tables of the three public cuts are relative abundances in percent; the
    module read them as counts and answered 'Max depth too small (5). Check data format.'"""
    rng = np.random.default_rng(3)
    table = pd.DataFrame(rng.dirichlet(np.ones(30), size=12) * 100, index=[f"S{i}" for i in range(12)],
                         columns=[f"sp{j}" for j in range(30)])
    with pytest.raises(ValueError, match="relative abundances"):
        run_rarefaction(table)


def test_rarefaction_keeps_the_pseudo_count_path_for_proportions_and_names_it():
    rng = np.random.default_rng(3)
    table = pd.DataFrame(rng.dirichlet(np.ones(30), size=12), index=[f"S{i}" for i in range(12)],
                         columns=[f"sp{j}" for j in range(30)])
    out = run_rarefaction(table, steps=3, iterations=2)
    assert "pseudo-counts" in out["statistics"]["input_scale"]


def test_rarefaction_runs_counts_as_uploaded():
    rng = np.random.default_rng(3)
    table = pd.DataFrame(rng.poisson(40, size=(12, 30)), index=[f"S{i}" for i in range(12)],
                         columns=[f"sp{j}" for j in range(30)])
    out = run_rarefaction(table, steps=3, iterations=2)
    assert out["statistics"]["input_scale"] == "counts as uploaded"


# ─────────────────────────────── mixOmics (R) refuses a block with a near-zero-variance feature

def _mixomics_or_skip():
    pytest.importorskip("rpy2")
    from app.services import r_mixomics
    if not r_mixomics.mixomics_available():
        pytest.skip("mixOmics is not installed in this image")
    return r_mixomics


def test_diablo_removes_near_zero_variance_features_before_the_fit():
    """mixOmics: 'There are features with zero variance in block ...' on the metabolome of
    HMP2 and MetaCardis (sparse features are constant inside a training fold)."""
    _mixomics_or_skip()
    from app.services.diablo import run_diablo

    mb, mt = _two_layers(n=40, p_mt=10)                        # features x samples, as a session holds them
    mb, mt = mb.T, mt.T
    mt.loc["sparse_feature"] = 0.0
    mt.loc["sparse_feature", ["S3", "S11"]] = [40.0, 41.0]    # three distinct values in 40 samples
    meta = pd.DataFrame({"group": ["a"] * 20 + ["b"] * 20}, index=mt.columns)
    out = run_diablo(mb, mt, meta, group_column="group", n_components=1, engine="R", nrepeat=1, max_minutes=5)
    stats = out["statistics"]
    removed = stats["removed_near_zero_variance"]
    assert removed["metabolome"] == ["sparse_feature"] and removed["microbiome"] == []
    assert stats["n_metabolome_features"] == mt.shape[0]      # the table keeps every feature
    assert any("Near-zero-variance" in line for line in out["report_text"])
    assert stats["balanced_accuracy"] is not None
