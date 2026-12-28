"""Deterministic results: skbio's permutation tests repeat bit for bit, and the
modules built on them give the same p-value on every run.

The defect these guard: skbio sums its statistics across OpenMP threads, so a
seeded PERMANOVA on fixed data reported p = 0.01 on one run and p = 0.02 on
the next - in the shipped image too.
"""
from contextlib import contextmanager

import numpy as np
import pandas as pd
import pytest
from scipy.spatial.distance import pdist, squareform

from app.services import deterministic
from app.services.cross_omics import mantel_test
from app.services.multiomics_common import permutation_pvalue
from app.services.omics_qc import _batch_permanova, _load_layer
from app.services.permanova_strata import _run_permanova_skbio, run_permanova_strata
from tests.same_result import assert_same_result

skbio_distance = pytest.importorskip("skbio.stats.distance")


# ─────────────────────────────── planted data

def _planted_batch(n=12, shift=1.0, seed=27, n_features=15):
    """Features x samples count table whose first third is boosted in batch B1,
    as in tests/test_omics_qc.py (the batch shift this test hinges on)."""
    rng = np.random.default_rng(seed)
    batch = np.array(["B0"] * (n // 2) + ["B1"] * (n - n // 2))
    lam = np.linspace(2.0, 200.0, n_features)
    boost = np.where((batch == "B1")[:, None] & (np.arange(n_features)[None, :] < n_features // 3),
                     1.0 + shift, 1.0)
    micro = rng.poisson(lam[None, :] * boost).astype(float)              # samples x features
    samples = [f"S{i}" for i in range(n)]
    X = pd.DataFrame(micro.T, index=[f"bug{j}" for j in range(n_features)], columns=samples)
    meta = pd.DataFrame({"batch": batch}, index=samples)
    return X, meta


def _two_sites(n_per=10, seed=3):
    """Samples x features table with a site and a group column."""
    rng = np.random.default_rng(seed)
    samples = [f"{s}_{i}" for s in ("Oral", "Gut") for i in range(n_per)]
    X = rng.poisson(40, (2 * n_per, 10)).astype(float)
    df = pd.DataFrame(X, index=samples, columns=[f"f{i}" for i in range(10)])
    meta = pd.DataFrame({"site": ["Oral"] * n_per + ["Gut"] * n_per,
                         "group": ["ctrl", "case"] * n_per}, index=samples)
    return df, meta


# ─────────────────────────────── the statistic itself

def test_the_batch_test_gives_the_same_p_value_on_every_run():
    """The tie: one drawn permutation is the observed grouping up to group
    order. Its pseudo-F equals the observed one up to reduction-order noise,
    so with twelve OpenMP threads it counted as "at least as large" in some
    runs and not in others."""
    X, meta = _planted_batch()
    Xl, _ = _load_layer(X, "microbiome")
    results = {_batch_permanova(Xl, "microbiome", meta, "batch", 99, 42)[:2] for _ in range(10)}
    assert len(results) == 1, results
    r2, p = results.pop()
    assert p in (0.01, 0.02) and 0.6 < r2 < 0.7


def test_the_thread_count_is_restored_afterwards():
    from threadpoolctl import threadpool_info

    def openmp_threads():
        return sorted(i["num_threads"] for i in threadpool_info() if i["user_api"] == "openmp")

    before = openmp_threads()
    if not before or min(before) == 1:
        pytest.skip("no multi-threaded OpenMP pool on this host")
    with deterministic.one_openmp_thread():
        assert set(openmp_threads()) == {1}
    assert openmp_threads() == before


class _Depth:
    """Stands in for threadpool_limits and counts how many limits are open."""

    def __init__(self):
        self.open = 0

    @contextmanager
    def __call__(self, limits=None, user_api=None):
        self.open += 1
        try:
            yield
        finally:
            self.open -= 1


@pytest.fixture
def skbio_seen_inside_a_limit(monkeypatch):
    """How many limits were open each time skbio's permutation tests ran."""
    depth = _Depth()
    monkeypatch.setattr(deterministic, "threadpool_limits", depth)
    seen = {}

    def spy(name):
        original = getattr(skbio_distance, name)

        def wrapped(*args, **kwargs):
            seen.setdefault(name, set()).add(depth.open)
            return original(*args, **kwargs)

        monkeypatch.setattr(skbio_distance, name, wrapped)

    spy("permanova")
    spy("mantel")
    return seen


def _each_platform_call():
    X, meta = _planted_batch()
    Xl, _ = _load_layer(X, "microbiome")
    dm = squareform(pdist(Xl.to_numpy(dtype=float), metric="braycurtis"))
    dm_df = pd.DataFrame(dm, index=Xl.index, columns=Xl.index)
    other = squareform(pdist(np.random.default_rng(8).normal(size=(len(Xl), 6))))
    sites, site_meta = _two_sites()
    from app.services.layer_association import _permanova
    from app.services.multisite_analysis import run_multisite_permanova

    return {
        "omics_qc": lambda: _batch_permanova(Xl, "microbiome", meta, "batch", 19, 42),
        "layer_association": lambda: _permanova(dm, list(meta["batch"]), 19, 42),
        "permanova_strata (fallback)": lambda: _run_permanova_skbio(dm_df, meta, "batch", 19),
        "multisite_permanova": lambda: run_multisite_permanova(sites, site_meta, site_column="site",
                                                              group_column="group", permutations=19),
        "cross_omics mantel": lambda: mantel_test(dm, other, method="spearman",
                                                  n_permutations=19, random_seed=1),
    }


@pytest.mark.parametrize("module", sorted(_each_platform_call()))
def test_every_skbio_permutation_test_runs_on_one_thread(module, skbio_seen_inside_a_limit):
    result = _each_platform_call()[module]()
    assert result is not None
    assert skbio_seen_inside_a_limit, "the call never reached skbio"
    assert {1} == set().union(*skbio_seen_inside_a_limit.values()), skbio_seen_inside_a_limit


# ─────────────────────────────── seeded permutations

def test_the_strata_fallback_is_seeded():
    X, meta = _planted_batch()
    dm = squareform(pdist(_load_layer(X, "microbiome")[0].to_numpy(dtype=float), metric="braycurtis"))
    dm_df = pd.DataFrame(dm, index=meta.index, columns=meta.index)
    first = _run_permanova_skbio(dm_df, meta, "batch", 99)
    second = _run_permanova_skbio(dm_df, meta, "batch", 99)
    assert first["pvalue"] == second["pvalue"]
    assert first["pseudo_f"] == second["pseudo_f"]


def test_permanova_strata_repeats_whichever_engine_ran():
    X, meta = _planted_batch()
    first = run_permanova_strata(X, meta, group_column="batch", n_permutations=99)["statistics"]
    second = run_permanova_strata(X, meta, group_column="batch", n_permutations=99)["statistics"]
    assert first["engine"] == second["engine"]
    assert first["pvalue"] == second["pvalue"]
    assert_same_result(first["aov_table"], second["aov_table"])     # NaN cells on the Residual row


def test_multisite_permanova_repeats():
    from app.services.multisite_analysis import run_multisite_permanova

    sites, meta = _two_sites()
    one = run_multisite_permanova(sites, meta, site_column="site", group_column="group",
                                 permutations=99)["statistics"]
    two = run_multisite_permanova(sites, meta, site_column="site", group_column="group",
                                  permutations=99)["statistics"]
    for key in ("site", "group"):
        assert one[key] == two[key], key
    assert one["pairwise"] == two["pairwise"]


# ─────────────────────────────── the platform's own permutation p-values

def test_a_tie_with_the_observed_statistic_counts_as_extreme():
    observed = 18.811494848435103
    tied = 18.811494848435096          # the same statistic after another order of summation
    clearly_smaller = observed - 1e-6
    null = lambda *values: np.array(values)  # noqa: E731
    assert permutation_pvalue(observed, null(clearly_smaller, clearly_smaller, clearly_smaller),
                              "greater") == 1 / 4
    assert permutation_pvalue(observed, null(tied, clearly_smaller, clearly_smaller),
                              "greater") == 2 / 4
    assert permutation_pvalue(1.0, null(1.0 + 5e-16, 2.0), "less") == 2 / 3
    assert permutation_pvalue(-observed, null(-tied, clearly_smaller)) == 2 / 3


def test_a_real_difference_is_not_a_tie():
    assert permutation_pvalue(1.0, np.array([1.0 - 1e-9]), "greater") == 1 / 2
    assert permutation_pvalue(1.0, np.array([1.0 - 1e-13]), "greater") == 2 / 2


# ─────────────────────────────── seeded ordination

def _wide_table(n=60, n_features=900, seed=11):
    """Samples x features: wider than 500, so sklearn's PCA picks its randomized solver."""
    rng = np.random.default_rng(seed)
    load = rng.normal(size=(3, n_features))
    scores = rng.normal(size=(n, 3))
    X = scores @ load + 0.1 * rng.normal(size=(n, n_features))
    return pd.DataFrame(X, index=[f"S{i}" for i in range(n)], columns=[f"f{j}" for j in range(n_features)])


def test_the_pca_ordination_repeats_bit_for_bit():
    """The randomized solver draws its starting vectors from an unseeded generator:
    on the demo data the m2 of the Procrustes fit moved in the ninth decimal
    between two runs of one plan."""
    from app.services.cross_omics import _ordinate

    table = _wide_table()
    first, _ = _ordinate(table, "euclidean", 2)
    second, _ = _ordinate(table, "euclidean", 2)
    assert np.array_equal(first, second)


def test_every_pca_in_the_services_is_seeded():
    """A PCA built without random_state repeats only while sklearn happens to pick
    its exact solver for the shape at hand."""
    from pathlib import Path

    services = Path(__file__).resolve().parents[1] / "app" / "services"
    unseeded = [f"{path.name}:{n}"
                for path in sorted(services.glob("*.py"))
                for n, line in enumerate(path.read_text().splitlines(), 1)
                if "PCA(" in line and "random_state" not in line and not line.lstrip().startswith("#")]
    assert unseeded == []


# ─────────────────────────────── every other random draw is seeded too

def _two_layers(n=24, seed=5):
    """Samples x features microbiome and metabolite tables with shared sample IDs."""
    rng = np.random.default_rng(seed)
    samples = [f"S{i}" for i in range(n)]
    mb = pd.DataFrame(rng.poisson(20, size=(n, 12)).astype(float), index=samples, columns=[f"bug{j}" for j in range(12)])
    latent = rng.normal(size=(n, 2))
    mt = pd.DataFrame(latent @ rng.normal(size=(2, 30)) + 0.3 * rng.normal(size=(n, 30)), index=samples,
                      columns=[f"met{j}" for j in range(30)])
    return mb, mt


def test_sparse_cca_repeats_bit_for_bit():
    """The permutation test drew its row orders from the unseeded global generator, so the
    P values moved between two runs of one plan."""
    from app.services.sparse_cca import run_sparse_cca_analysis

    mb, mt = _two_layers()
    params = {"n_permutations": 7, "max_iter": 200}
    first = run_sparse_cca_analysis(mb, mt, None, dict(params))
    second = run_sparse_cca_analysis(mb, mt, None, dict(params))
    assert first["pvalues"] == second["pvalues"]
    assert first["canonical_correlations"] == second["canonical_correlations"]


def test_rda_permutation_test_repeats_bit_for_bit():
    from app.services.rda_analysis import run_rda_analysis

    mb, mt = _two_layers()
    params = {"n_permutations": 7}
    first = run_rda_analysis(mb, mt, None, dict(params))
    second = run_rda_analysis(mb, mt, None, dict(params))
    assert first["permutation_pvalue"] == second["permutation_pvalue"]
    assert first["proportion_constrained"] == second["proportion_constrained"]


def test_the_rgcca_start_vectors_are_seeded():
    """The Python implementation starts each component from random vectors; unseeded, two
    runs of one plan gave different loadings."""
    from app.services.rgcca import _run_rgcca_python

    mb, mt = _two_layers()
    blocks = {"microbiome": mb, "metabolome": mt}
    first = _run_rgcca_python(blocks, None, True, 2)
    second = _run_rgcca_python(blocks, None, True, 2)
    assert_same_result(first, second)


def test_no_unseeded_draw_from_the_global_generator():
    """A draw through NumPy's global generator (np.random.permutation and the like) repeats
    only until some other code happens to draw first; the services use seeded Generators."""
    from pathlib import Path

    forbidden = ("np.random.permutation(", "np.random.randn(", "np.random.rand(", "np.random.choice(", "np.random.normal(",
                 "np.random.randint(", "np.random.shuffle(", "np.random.uniform(", "np.random.standard_normal(")
    unseeded = [f"{path.name}:{n}"
                for folder in ("services", "agent")
                for path in sorted((Path(__file__).resolve().parents[1] / "app" / folder).glob("*.py"))
                for n, line in enumerate(path.read_text().splitlines(), 1)
                if any(call in line for call in forbidden) and not line.lstrip().startswith("#")]
    assert unseeded == []
