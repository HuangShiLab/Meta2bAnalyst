"""CLR marker discovery: zeros must not turn into NaN p-values.

``microbiome_marker`` (CLR + Wilcoxon) runs ``run_metabolomics_marker_discovery``
with ``transformation='clr'``. That path used to push the CLR values through
``log1p`` - undefined below -1 - so every taxon with a zero anywhere (a CLR far
below -1) received a NaN p-value and could never be reported as a marker, and
the fixed 1e-6 pseudocount sat 14 log-units below a count of 1.

Pinned here: finite p-values with zeros present, p-values that are exactly
the Mann-Whitney test on the centred log-ratio, multiplicative replacement
at a data-driven delta that the result discloses, and an all-zero sample
that does not poison the table.
"""
import re

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from app.agent.executor import _get_module_function
from app.services.metabolomics_analysis import run_metabolomics_marker_discovery
from app.services.multiomics_common import clr_transform


def _counts(n_per_group: int = 12, n_taxa: int = 20, seed: int = 5):
    """Sequencing-like count table (zeros included) with taxon_0 enriched in B."""
    rng = np.random.default_rng(seed)
    base = rng.dirichlet(np.ones(n_taxa) * 0.3)
    rows = []
    for i in range(2 * n_per_group):
        comp = base.copy()
        if i >= n_per_group:
            comp[0] *= 6.0
        comp = comp / comp.sum()
        rows.append(rng.multinomial(2000, comp))
    X = pd.DataFrame(rows, columns=[f"taxon_{j}" for j in range(n_taxa)],
                     index=[f"S{i}" for i in range(2 * n_per_group)])
    md = pd.DataFrame({"Group": ["A"] * n_per_group + ["B"] * n_per_group}, index=X.index)
    return X, md


def _run(X, md, **overrides):
    params = dict(group_column="Group", reference_group="A",
                  test_method="mannwhitney", transformation="clr")
    params.update(overrides)
    return run_metabolomics_marker_discovery(X, md, **params)


def _rows(out):
    return out["comparisons"]["B"]["results"]


def test_fixture_triggers_the_old_failure():
    """Under the old transform a zero gives CLR << -1 and log1p is undefined."""
    X, _ = _counts()
    assert (X.values == 0).any()
    old = np.log(X.replace(0, 1e-6))
    clr_old = old.sub(old.mean(axis=1), axis=0)
    assert np.isnan(np.log1p(clr_old.values)).any()


def test_zeros_do_not_produce_nan_pvalues():
    X, md = _counts()
    out = _run(X, md)
    assert len(_rows(out)) == X.shape[1]           # no feature silently lost
    assert all(np.isfinite(r["pvalue"]) and np.isfinite(r["padj"]) for r in _rows(out))


def test_pvalues_are_the_wilcoxon_test_on_the_centred_log_ratio():
    X, md = _counts()
    out = _run(X, md)
    clr = clr_transform(X)
    in_b = (md["Group"] == "B").values
    for r in _rows(out):
        col = r["metabolite"]
        _, p = stats.mannwhitneyu(clr[col].values[in_b], clr[col].values[~in_b],
                                  alternative="two-sided")
        assert r["pvalue"] == pytest.approx(p), col


def test_the_planted_taxon_is_found():
    X, md = _counts()
    planted = next(r for r in _rows(_run(X, md)) if r["metabolite"] == "taxon_0")
    assert planted["significant"] and planted["direction"] == "up"
    assert planted["padj"] < 1e-3


def test_zero_replacement_is_data_driven_and_disclosed():
    X, md = _counts()
    out = _run(X, md)
    note = out["clr_zero_handling"]
    assert note.startswith("multiplicative replacement, delta = ")
    delta = float(re.search(r"delta = ([0-9.e+-]+)", note).group(1))
    share = X.values[X.values > 0] / X.sum(axis=1).values[:, None]
    assert delta == pytest.approx(0.5 * share.min())
    assert delta > 1e-5                         # the old fixed 1e-6 is not used
    assert out["n_samples_without_signal"] == 0


def test_an_all_zero_sample_does_not_poison_the_table():
    X, md = _counts()
    X.loc["S3"] = 0
    out = _run(X, md)
    assert out["n_samples_without_signal"] == 1
    assert all(np.isfinite(r["pvalue"]) for r in _rows(out))
    planted = next(r for r in _rows(out) if r["metabolite"] == "taxon_0")
    assert planted["significant"]


def test_executor_module_runs_the_clr_path():
    """Session tables are features x samples; the module always uses CLR."""
    X, md = _counts()
    result = _get_module_function("microbiome_marker")(
        X.T, md, group_column="Group", reference_group="A")
    assert result["transformation"] == "clr" and result["test_method"] == "mannwhitney"
    assert all(np.isfinite(r["pvalue"]) for r in result["comparisons"]["B"]["results"])


def test_other_transformations_are_untouched():
    X, md = _counts()
    out = _run(X, md, transformation="log1p", test_method="welch")
    assert out["clr_zero_handling"] is None and out["n_samples_without_signal"] == 0
    g = np.log1p(X.values[(md["Group"] == "B").values])
    r = np.log1p(X.values[(md["Group"] == "A").values])
    first = _rows(out)[0]["pvalue"]
    assert first == pytest.approx(stats.ttest_ind(g[:, 0], r[:, 0], equal_var=False).pvalue)
