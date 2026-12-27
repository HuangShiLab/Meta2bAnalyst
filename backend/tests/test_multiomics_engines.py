"""Real engines behind the integration modules.

Each test plants a known structure in two omics layers and checks that the
engine reports it back, and that the result says which engine ran.  The R and
mofapy2 tests skip where those are not installed (the CI runner has neither).
"""
import json

import numpy as np
import pandas as pd
import pytest

from app.services.r_analysis import rpackage_available, rpy2_available
from tests.same_result import assert_same_result

HAS_R = rpy2_available()
HAS_MIXOMICS = HAS_R and rpackage_available("mixOmics")
HAS_WGCNA = HAS_R and rpackage_available("WGCNA")
needs_mixomics = pytest.mark.skipif(not HAS_MIXOMICS, reason="R package mixOmics not installed")
needs_wgcna = pytest.mark.skipif(not HAS_WGCNA, reason="R package WGCNA not installed")


def _needs_mofapy2():
    from app.services.mofa import mofapy2_available

    return mofapy2_available()


needs_mofapy2 = pytest.mark.skipif(not _needs_mofapy2(), reason="mofapy2 not installed")


def _layers(n=120, p1=60, p2=50, seed=7):
    """Two layers (features x samples) driven by one class-linked signal.

    8 microbiome features (bug0-bug7) and 6 metabolite features (met0-met5)
    carry the signal; everything else is noise.
    """
    rng = np.random.default_rng(seed)
    g = np.array(["case"] * (n // 2) + ["ctrl"] * (n // 2))
    z = (g == "case").astype(float) * 2 + rng.normal(0, 0.3, n)
    samples = [f"S{i:03d}" for i in range(n)]
    l1 = rng.normal(0, 0.4, p1)
    l1[:8] = rng.choice([-1.5, 1.5], 8)
    l2 = rng.normal(0, 0.4, p2)
    l2[:6] = rng.choice([-1.5, 1.5], 6)
    mb = rng.poisson(np.exp(2 + 0.9 * np.outer(z, l1) + rng.normal(0, 0.5, (n, p1)))).T
    mt = (10 + 0.8 * rng.normal(0, 1, (n, p2)) + 1.2 * np.outer(z, l2)).T.clip(min=0)
    mb = pd.DataFrame(mb, index=[f"bug{i}" for i in range(p1)], columns=samples)
    mt = pd.DataFrame(mt, index=[f"met{i}" for i in range(p2)], columns=samples)
    md = pd.DataFrame({"Group": g, "age": rng.normal(40, 10, n)}, index=samples)
    return mb, mt, md


def _selected(result, block):
    return {r["feature"] for r in result["significant_features"] if r["block"] == block}


# ─────────────────────────────── DIABLO


@needs_mixomics
class TestDiablo:
    def test_mixomics_selects_the_planted_features_and_separates_the_classes(self):
        from app.services.diablo import run_diablo

        mb, mt, md = _layers()
        out = run_diablo(mb, mt, md, group_column="Group", keep_x=[8], keep_y=[6], nrepeat=2)
        assert out["engine"] == "R::mixOmics::block.splsda"
        assert out["provenance"]["fidelity"] == "published software"
        assert len(_selected(out, "microbiome") & {f"bug{i}" for i in range(8)}) >= 6
        assert len(_selected(out, "metabolome") & {f"met{i}" for i in range(6)}) >= 5
        assert out["statistics"]["balanced_error_rate"] <= 0.1
        cm = out["statistics"]["confusion_matrix"]
        assert cm[0][0] >= 50 and cm[1][1] >= 50
        assert out["plot_data"]["sample_plot"]["data"], "the sample plot is drawn"
        assert any("chosen on the full data" in line for line in out["report_text"])

    def test_component_number_and_feature_counts_can_be_tuned(self):
        from app.services.diablo import run_diablo

        mb, mt, md = _layers()
        out = run_diablo(mb, mt, md, group_column="Group", n_components=0, tune=True, nrepeat=1)
        assert out["statistics"]["n_components"] <= 2
        assert out["statistics"]["component_selection"], "the balanced error rate per component is reported"
        assert out["statistics"]["keepx_tuning"], "tune.block.splsda chose the features per component"
        assert out["statistics"]["n_components"] == 1 or out["statistics"]["n_components"] == 2

    def test_design_key_pairing_and_single_valued_keep(self):
        from app.services.diablo import run_diablo

        mb, mt, md = _layers()
        # HMP2-style IDs: the two layers name the same visit differently
        mt2 = mt.copy()
        mt2.columns = [f"P{i // 2}-W{i % 2}" for i in range(mt2.shape[1])]
        md["subject"] = [f"P{i // 2}" for i in range(mb.shape[1])]
        md["week"] = [i % 2 for i in range(mb.shape[1])]
        # a real sample sheet lists the samples of every layer with the design columns
        extra = pd.DataFrame({
            "Group": md["Group"].values, "subject": md["subject"].values, "week": md["week"].values,
            "age": md["age"].values}, index=mt2.columns)
        md = pd.concat([md, extra])
        out = run_diablo(mb, mt2, md, group_column="Group", keep_x=8, keep_y=6,
                         link_by=["subject", "week"], nrepeat=1)
        assert out["alignment"]["n_by_design"] == mb.shape[1]
        assert out["statistics"]["keep_features_per_component"]["microbiome"][0] == 8

    def test_time_budget_is_a_note_not_a_hang(self):
        from app.services.diablo import run_diablo

        mb, mt, md = _layers()
        out = run_diablo(mb, mt, md, group_column="Group", n_components=2, tune=True, nrepeat=5,
                         max_minutes=0.02)
        # a zero budget stops the tuning stage; the final fit still runs
        assert any("tuning skipped" in n for n in out["statistics"]["engine_notes"])

    def test_without_r_the_approximation_is_labelled_as_such(self, monkeypatch):
        from app.services import r_mixomics
        from app.services.diablo import run_diablo

        monkeypatch.setattr(r_mixomics, "mixomics_available", lambda: False)
        mb, mt, md = _layers()
        out = run_diablo(mb, mt, md, group_column="Group")
        assert out["engine"] == "python-approx::concatenated-PLS-DA"
        assert out["provenance"]["fidelity"] == "approximation"
        assert any("must not be reported as DIABLO" in line for line in out["report_text"])
        with pytest.raises(RuntimeError, match="not available"):
            run_diablo(mb, mt, md, group_column="Group", engine="R")

    def test_bad_group_column_names_the_alternatives(self):
        from app.services.diablo import run_diablo

        mb, mt, md = _layers()
        with pytest.raises(ValueError, match="Available columns.*Group"):
            run_diablo(mb, mt, md, group_column="diagnosis")

    def test_partial_keepx_fills_only_the_missing_block(self):
        from app.services.diablo import run_diablo

        mb, mt, md = _layers()
        out = run_diablo(mb, mt, md, group_column="Group", n_components=2,
                         keep_x=[8], keep_y=None, nrepeat=1)
        keep = out["statistics"]["keep_features_per_component"]
        assert keep["microbiome"] == [8, 8]
        assert keep["metabolome"] == [10, 10]
        out = run_diablo(mb, mt, md, group_column="Group", n_components=2,
                         keep_x=None, keep_y=[6], nrepeat=1)
        keep = out["statistics"]["keep_features_per_component"]
        assert keep["microbiome"] == [10, 10]
        assert keep["metabolome"] == [6, 6]

    def test_tuning_does_not_override_given_keepx(self):
        from app.services.diablo import run_diablo

        mb, mt, md = _layers()
        out = run_diablo(mb, mt, md, group_column="Group", n_components=2,
                         keep_x=[8], keep_y=None, tune=True, nrepeat=1)
        keep = out["statistics"]["keep_features_per_component"]
        assert keep["microbiome"] == [8, 8], keep

    def test_tune_false_string_is_not_truthy(self):
        from app.services.diablo import run_diablo

        mb, mt, md = _layers()
        out = run_diablo(mb, mt, md, group_column="Group", n_components=2, tune="false", nrepeat=1)
        assert not out["statistics"]["keepx_tuning"], "tune='false' must not run tune.block.splsda"
        assert out["statistics"]["keep_features_per_component"]["microbiome"] == [10, 10]

    def test_duplicated_feature_names_are_rejected(self):
        from app.services.diablo import run_diablo

        mb, mt, md = _layers()
        names = list(mb.index)
        names[2] = names[1]
        mb2 = mb.copy()
        mb2.index = names
        with pytest.raises(ValueError, match="duplicat"):
            run_diablo(mb2, mt, md, group_column="Group")

    def test_design_matrix_parameter_is_honoured(self):
        from app.services.diablo import run_diablo

        mb, mt, md = _layers()
        out = run_diablo(mb, mt, md, group_column="Group", n_components=2, keep_x=[8], keep_y=[6],
                         nrepeat=1, design_matrix=np.array([[1.0, 0.4], [0.4, 1.0]]))
        assert "0.4" in out["provenance"]["note"], out["provenance"]["note"]
        with pytest.raises(ValueError, match="2x2"):
            run_diablo(mb, mt, md, group_column="Group",
                       design_matrix=np.array([[1.0, 0.4, 0.0], [0.4, 1.0, 0.0], [0.0, 0.0, 1.0]]))

    def test_missing_values_are_disclosed(self):
        from app.services.diablo import run_diablo

        mb, mt, md = _layers()
        mt2 = mt.copy().astype(float)
        mt2.iloc[0, 0] = np.nan
        mt2.iloc[5, 3] = np.nan
        out = run_diablo(mb, mt2, md, group_column="Group", n_components=2, keep_x=[8], keep_y=[6],
                         nrepeat=1)
        assert any("missing" in line.lower() for line in out["report_text"])

    def test_time_limit_is_reset_after_a_stage_budget(self):
        from app.services.diablo import run_diablo

        mb, mt, md = _layers()
        tight = run_diablo(mb, mt, md, group_column="Group", n_components=2, tune=True, nrepeat=2,
                           max_minutes=0.02)
        assert any("tuning skipped" in n for n in tight["statistics"]["engine_notes"])
        # a later call in the same R session must not inherit the time limit
        full = run_diablo(mb, mt, md, group_column="Group", n_components=2, tune=True, nrepeat=1)
        assert full["statistics"]["keepx_tuning"]

    def test_concurrent_calls_are_serialised_and_deterministic(self):
        from concurrent.futures import ThreadPoolExecutor

        from app.services.r_mixomics import r_block_splsda

        mb, mt, md = _layers()
        y = list(md["Group"])

        def run(_):
            # the wrappers take samples x features
            return r_block_splsda(mb.T, mt.T, y, ncomp=2, keep_x=[8], keep_y=[6], nrepeat=1, seed=42)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(run, [0, 1])
        assert first["ncomp"] == second["ncomp"] == 2
        assert first["loadings1"].equals(second["loadings1"]), "same data + seed must agree"
        assert len(first["loadings1"]) == mb.shape[0]

    def test_the_r_call_runs_in_a_child_with_a_hard_limit(self, monkeypatch):
        """The R work runs in a child process so a wedged mixOmics call cannot
        pin the worker: the hard limit stops it, and the same call in-process
        (M2B_R_IN_PROCESS=1) returns the same fit."""
        from app.services import r_mixomics

        mb, mt, md = _layers()
        y = list(md["Group"])
        with pytest.raises(TimeoutError, match="mixOmics DIABLO did not finish within 1 s"):
            r_mixomics.r_block_splsda(mb.T, mt.T, y, ncomp=2, keep_x=[8], keep_y=[6], nrepeat=1,
                                      seed=42, hard_timeout=1.0)
        call = dict(ncomp=2, keep_x=[8], keep_y=[6], nrepeat=1, seed=42)
        isolated = r_mixomics.r_block_splsda(mb.T, mt.T, y, **call)
        monkeypatch.setenv("M2B_R_IN_PROCESS", "1")
        in_process = r_mixomics.r_block_splsda(mb.T, mt.T, y, **call)
        assert isolated["ncomp"] == in_process["ncomp"] == 2
        assert np.allclose(np.asarray(isolated["variates1"].drop(columns=["sample"]), dtype=float),
                           np.asarray(in_process["variates1"].drop(columns=["sample"]), dtype=float))


# ─────────────────────────────── sPLS


@needs_mixomics
class TestSpls:
    def test_component_correlation_recovers_the_shared_signal(self):
        from app.services.diablo import run_spls

        mb, mt, md = _layers()
        out = run_spls(mb, mt, md, n_components=2, keep_x=[8], keep_y=[6], nrepeat=2)
        assert out["engine"] == "R::mixOmics::spls"
        corr = out["statistics"]["component_correlation"]
        assert corr[0][0] > 0.8
        top_bug = out["significant_features"][0]["feature"]
        assert top_bug.startswith("bug") and int(top_bug[3:]) < 8
        assert all("p-value" not in row for row in out["significant_features"]), (
            "sPLS selection has no p-value and must not pretend to have one"
        )
        assert out["report_table"]["rows"][0]["cor(X variate, Y variate)"] == pytest.approx(corr[0][0], abs=1e-3)

    def test_tuning_and_refusal_without_r(self, monkeypatch):
        from app.services import r_mixomics
        from app.services.diablo import run_spls

        mb, mt, md = _layers()
        out = run_spls(mb, mt, md, n_components=2, tune=True, nrepeat=1)
        assert out["statistics"]["n_components"] == 2
        assert any("tuned" in line for line in out["report_text"]) or out["statistics"]["engine_notes"]
        monkeypatch.setattr(r_mixomics, "mixomics_available", lambda: False)
        with pytest.raises(RuntimeError, match="no approximation"):
            run_spls(mb, mt, md)

    def test_spls_tuning_does_not_override_given_keepx(self):
        from app.services.diablo import run_spls

        mb, mt, md = _layers()
        out = run_spls(mb, mt, md, n_components=2, keep_x=[8], keep_y=None, tune=True, nrepeat=1)
        assert out["statistics"]["keep_features_per_component"]["microbiome"] == [8, 8]

    def test_spls_ncomp_cannot_exceed_the_data(self):
        from app.services.diablo import run_spls

        mb, mt, md = _layers()
        out = run_spls(mb.iloc[:, :40], mt.iloc[:, :40], md.iloc[:40], n_components=50, nrepeat=1)
        # 40 samples -> the wrapper caps ncomp at n - 2 (and at the feature counts)
        assert out["statistics"]["n_components"] <= 38
        assert out["statistics"]["n_components"] <= mt.shape[0]
        assert len(out["statistics"]["component_correlation"]) == out["statistics"]["n_components"]


# ─────────────────────────────── WGCNA


def _modules(n=120, seed=3):
    """Metabolite layer with two planted modules of 15 features; 4 microbes track module A."""
    rng = np.random.default_rng(seed)
    samples = [f"S{i:03d}" for i in range(n)]
    a, b = rng.normal(0, 1, n), rng.normal(0, 1, n)
    met = pd.DataFrame(rng.normal(0, 1, (n, 90)), index=samples, columns=[f"met{i}" for i in range(90)])
    for i in range(15):
        met[f"met{i}"] = a + rng.normal(0, 0.5, n)
    for i in range(40, 55):
        met[f"met{i}"] = b + rng.normal(0, 0.5, n)
    bug = pd.DataFrame(rng.normal(0, 1, (n, 30)), index=samples, columns=[f"bug{i}" for i in range(30)])
    for i in range(4):
        bug[f"bug{i}"] = a + rng.normal(0, 0.4, n)
    md = pd.DataFrame({"score": 2 * a + rng.normal(0, 1, n)}, index=samples)
    return bug.T, met.T, md


@needs_wgcna
class TestWgcna:
    def test_modules_and_the_cross_layer_association(self):
        from app.services.wgcna import run_wgcna

        bug, met, md = _modules()
        out = run_wgcna(met, md, power=6, other_df=bug)
        assert out["engine"] == "R::WGCNA::blockwiseModules"
        sizes = out["statistics"]["module_sizes"]
        assert sum(sizes.values()) == 30, sizes
        module_a = next(m for m, members in out["statistics"]["module_membership"].items()
                        if "met0" in members)
        assert set(out["statistics"]["module_membership"][module_a]) == {f"met{i}" for i in range(15)}
        assert out["n_samples"] == 120 and out["n_features"] == 90
        # the four planted microbes come out on top for module A and nowhere else
        cross = out["statistics"]["cross_layer_top"]
        top_a = [r for r in cross if r["module"] == module_a][:4]
        assert {r["feature"] for r in top_a} == {f"bug{i}" for i in range(4)}
        assert all(r["q"] < 0.001 for r in top_a)
        module_b = next(m for m, members in out["statistics"]["module_membership"].items()
                        if "met40" in members)
        tracking = {f"bug{i}" for i in range(4)}
        assert not any(r["module"] == module_b and r["feature"] in tracking and r["q"] < 0.05 for r in cross)
        # module A's eigengene tracks the planted trait
        # statistics.trait_correlations is column-major, like the previous implementation
        traits = out["statistics"]["trait_correlations"]["score"][module_a]
        assert abs(traits) > 0.7
        assert "dendrogram" in out["plot_data"] and "cross_layer_heatmap" in out["plot_data"]

    def test_auto_power_and_small_input_fall_back_with_disclosure(self):
        from app.services.wgcna import run_wgcna

        bug, met, md = _modules()
        out = run_wgcna(met, md)
        assert out["statistics"]["power_source"] in ("auto", "fallback")
        assert out["statistics"]["scale_free_r2_at_power"] is not None
        small = run_wgcna(met.iloc[:, :10], md)
        assert small["engine"] == "python-approx::TOM-cluster"
        assert any("needs at least 15" in line for line in small["report_text"])
        with pytest.raises(ValueError, match="at least 15 samples"):
            run_wgcna(met.iloc[:, :10], md, engine="R")

    def test_hclust_to_linkage_matches_scipy(self):
        from scipy.cluster.hierarchy import cophenet, linkage as scipy_linkage
        from scipy.spatial.distance import pdist

        from app.services.r_wgcna import hclust_to_linkage
        import rpy2.robjects as ro
        from rpy2.robjects import pandas2ri
        from rpy2.robjects.conversion import localconverter

        x = pd.DataFrame(np.random.default_rng(5).normal(0, 1, (25, 3)), columns=["a", "b", "c"])
        with localconverter(ro.default_converter + pandas2ri.converter):
            ro.globalenv["x"] = x
            ro.r('hc <- hclust(dist(x), method = "average")')
            merge = ro.globalenv["hc"]["merge"]
            height = ro.globalenv["hc"]["height"]
        link = hclust_to_linkage(np.asarray(merge), np.asarray(height))
        scipy_link = scipy_linkage(x.to_numpy(), method="average")
        assert np.allclose(cophenet(link), cophenet(scipy_link))
        # the fourth column (cluster sizes) and the heights must match scipy as well,
        # and the tree structure must be identical (up to R's left/right convention)
        assert np.allclose(link[:, 3], scipy_link[:, 3])
        assert np.allclose(link[:, 2], scipy_link[:, 2])
        assert np.array_equal(np.sort(link[:, :2], axis=1), np.sort(scipy_link[:, :2], axis=1))

    def test_short_labels_from_r_are_refused_not_mislabelled(self, monkeypatch):
        """If WGCNA ever returns fewer labels than features (goodGenes dropped
        genes), the module must refuse instead of shifting labels onto features."""
        from app.services import r_wgcna as rw
        from app.services.wgcna import run_wgcna

        bug, met, md = _modules()
        real = rw.r_wgcna

        def trimmed(*args, **kwargs):
            out = real(*args, **kwargs)
            out["labels"] = [int(v) for v in out["labels"]][:-1]
            out["good_genes"] = [bool(v) for v in np.asarray(out["good_genes"]).ravel()][:-1]
            return out

        monkeypatch.setattr(rw, "r_wgcna", trimmed)
        with pytest.raises(RuntimeError, match="module labels"):
            run_wgcna(met, md, power=6, engine="R")

    def test_power_zero_string_means_auto(self):
        from app.services.wgcna import run_wgcna

        bug, met, md = _modules()
        out = run_wgcna(met, md, power="0")
        assert out["parameters"]["power"] == "auto"
        with pytest.raises(ValueError, match="between 1 and 30"):
            run_wgcna(met, md, power="40")

    def test_engine_python_is_labelled(self):
        from app.services.wgcna import run_wgcna

        bug, met, md = _modules()
        out = run_wgcna(met, md, engine="python")
        assert out["engine"] == "python-approx::TOM-cluster"
        assert out["statistics"]["n_features"] == 90

    def test_the_r_call_runs_in_a_child_with_a_hard_limit(self, monkeypatch):
        """The R work runs in a child process so a wedged R call cannot pin the
        worker: the hard limit stops it, names the stage reached, and the same
        call in-process (M2B_R_IN_PROCESS=1) gives the same modules."""
        from app.services import r_wgcna as rw

        _bug, met, _md = _modules()
        with pytest.raises(TimeoutError, match="WGCNA did not finish within 1 s.*last stage reached"):
            rw.r_wgcna(met, power=6, hard_timeout=1.0)
        isolated = rw.r_wgcna(met, power=6)
        assert isolated["version"] and len(isolated["labels"]) == met.shape[1]
        monkeypatch.setenv("M2B_R_IN_PROCESS", "1")
        in_process = rw.r_wgcna(met, power=6)
        assert in_process["labels"] == isolated["labels"]
        assert np.allclose(in_process["merge"], isolated["merge"])


@needs_mofapy2
class TestMofa:
    def test_planted_factors_and_group_association(self):
        from app.services.mofa import run_mofa

        rng = np.random.default_rng(11)
        n, p1, p2, K = 150, 200, 100, 4
        Z = rng.normal(0, 1, (n, K))
        W1, W2 = rng.normal(0, 1, (K, p1)), rng.normal(0, 1, (K, p2))
        mb = rng.poisson(np.exp(3 + Z @ W1 * 0.9 + rng.normal(0, 1, (n, p1)))).T
        mt = (10 + Z @ W2 * 1.0 + rng.normal(0, 1, (n, p2))).T
        mb = pd.DataFrame(mb, index=[f"bug{i}" for i in range(p1)], columns=[f"S{i}" for i in range(n)])
        mt = pd.DataFrame(mt, index=[f"met{i}" for i in range(p2)], columns=mb.columns)
        md = pd.DataFrame({"Group": np.where(Z[:, 0] > 0, "high", "low")}, index=mb.columns)
        out = run_mofa(mb, mt, md, n_factors=K, group_column="Group", convergence="fast")
        assert out["engine"] == "mofapy2::MOFA+"
        r2m = out["statistics"]["variance_explained_microbiome"]
        assert all(0.10 <= v <= 0.32 for v in r2m), r2m
        assert r2m == sorted(r2m, reverse=True)
        assert out["statistics"]["n_active_factors"] == K
        # the group comes from Z[:, 0], so the factor tracking it must be reported
        # as the most group-associated one (whichever variance rank it landed on)
        best_factor, best_corr = None, -1.0
        for k in range(K):
            col = np.array([r[f"Factor{k + 1}"] for r in out["factor_scores"]], dtype=float)
            c = abs(np.corrcoef(Z[:, 0], col)[0, 1])
            if c > best_corr:
                best_factor, best_corr = f"Factor{k + 1}", c
        assert out["statistics"]["top_group_factor"]["factor"] == best_factor
        assert out["statistics"]["top_group_factor"]["q"] < 0.01
        assert len(out["factor_scores"]) == n

    def test_transposed_entry_and_approximation_label(self, monkeypatch):
        from app.services import mofa as mofa_mod
        from app.services.mofa import run_mofa, run_mofa_plus

        mb, mt, md = _layers()
        out = run_mofa(mb, mt, md, n_factors=3)
        via_old = run_mofa_plus(mb.T, mt.T, md, n_factors=3)
        assert [r["Factor1"] for r in out["factor_scores"]] == pytest.approx(
            [r["Factor1"] for r in via_old["factor_scores"]], abs=1e-9)
        monkeypatch.setattr(mofa_mod, "mofapy2_available", lambda: False)
        approx = run_mofa(mb, mt, md, n_factors=3, engine="auto")
        assert approx["engine"] == "python-approx::joint-PCA"
        assert any("must not be reported" in line for line in approx["report_text"])
        with pytest.raises(RuntimeError, match="not installed"):
            run_mofa(mb, mt, md, engine="mofapy2")

    def _one_sided_layers(self, seed=21):
        """Signal only in the microbiome layer, so a swapped view mapping shows."""
        rng = np.random.default_rng(seed)
        n, p1, p2 = 80, 40, 30
        Z = rng.normal(0, 1, (n, 3))
        W1 = rng.normal(0, 1, (3, p1))
        mb = rng.poisson(np.exp(3 + Z @ W1 * 0.8 + rng.normal(0, 0.4, (n, p1)))).T
        mt = (10 + rng.normal(0, 1, (n, p2))).T
        mb = pd.DataFrame(mb, index=[f"bug{i}" for i in range(p1)], columns=[f"S{i}" for i in range(n)])
        mt = pd.DataFrame(mt, index=[f"met{i}" for i in range(p2)], columns=mb.columns)
        return mb, mt

    def test_view_mapping_is_not_swapped(self):
        from app.services.mofa import run_mofa

        mb, mt = self._one_sided_layers()
        out = run_mofa(mb, mt, n_factors=3, convergence="fast", max_iterations=150)
        r2m = out["statistics"]["variance_explained_microbiome"]
        r2t = out["statistics"]["variance_explained_metabolome"]
        assert sum(r2m) > 0.15, r2m
        assert sum(r2m) > 5 * max(sum(r2t), 1e-3), (r2m, r2t)
        assert out["statistics"]["total_variance_explained"]["microbiome"] == pytest.approx(sum(r2m), abs=0.01)

    def test_same_seed_is_deterministic(self):
        from app.services.mofa import run_mofa

        mb, mt = self._one_sided_layers(seed=5)
        one = run_mofa(mb, mt, n_factors=3, convergence="fast", max_iterations=150, seed=7)
        two = run_mofa(mb, mt, n_factors=3, convergence="fast", max_iterations=150, seed=7)
        assert_same_result(one["statistics"]["variance_explained_microbiome"],
                           two["statistics"]["variance_explained_microbiome"])
        assert [r["Factor2"] for r in one["factor_scores"]] == pytest.approx(
            [r["Factor2"] for r in two["factor_scores"]], abs=1e-9)

    def test_design_key_pairing_keeps_one_sample_set(self):
        """Layers IDled apart (HMP2-style) pair positionally through the design
        key; mofapy2 matches samples by NAME, so without one shared index it
        saw 2n samples each observed in one view only and the factor table
        had twice as many rows as samples."""
        from app.services.mofa import run_mofa

        rng = np.random.default_rng(7)
        n, p1, p2 = 60, 40, 30
        mb = pd.DataFrame(rng.poisson(10, (p1, n)).astype(float),
                          index=[f"bug{i}" for i in range(p1)], columns=[f"MB_{i}" for i in range(n)])
        mt = pd.DataFrame(rng.lognormal(5, 1, (p2, n)),
                          index=[f"met{i}" for i in range(p2)], columns=[f"MT_{i}" for i in range(n)])
        rows = [dict(sample=f"MB_{i}", subject=f"S{i // 2}", week=str(i % 2),
                     diagnosis="CD" if i % 2 else "UC") for i in range(n)]
        rows += [dict(r, sample=f"MT_{i}") for i, r in enumerate(rows)]
        md = pd.DataFrame(rows).set_index("sample")
        out = run_mofa(mb, mt, md, n_factors=3, group_column="diagnosis",
                       link_by=["subject", "week"], convergence="fast", max_iterations=200)
        assert out["engine"] == "mofapy2::MOFA+"
        assert out["statistics"]["n_samples"] == n
        assert len(out["factor_scores"]) == n
        assert any("paired by design key" in line for line in out["report_text"])

    def test_missing_values_are_disclosed(self):
        from app.services.mofa import run_mofa

        mb, mt, md = _layers()
        mt2 = mt.copy().astype(float)
        mt2.iloc[0, 0] = np.nan
        out = run_mofa(mb, mt2, md, n_factors=3, convergence="fast", max_iterations=100)
        assert any("missing" in line.lower() for line in out["report_text"])

    def test_wrong_group_column_is_rejected(self):
        from app.services.mofa import run_mofa

        mb, mt, md = _layers()
        with pytest.raises(ValueError, match="Available columns.*Group"):
            run_mofa(mb, mt, md, n_factors=3, convergence="fast", max_iterations=50,
                     group_column="diagnosis")
        with pytest.raises(ValueError, match="metadata"):
            run_mofa(mb, mt, None, n_factors=3, convergence="fast", max_iterations=50,
                     group_column="Group")


# ─────────────────────────────── through the agent executor


@pytest.mark.asyncio
async def test_executor_dispatches_the_engines():
    from app.agent.executor import WorkflowExecutor
    from app.agent.planner import ExecutionPlan, PlanStep

    mb, mt, md = _modules()
    md["Group"] = ["a", "b"] * 60
    ex = WorkflowExecutor(session_id="engines-dispatch")
    ex.set_session_data(mb, mt, md)
    plan = ExecutionPlan(query="wgcna", estimated_time="", steps=[
        PlanStep(id="s1", module="wgcna", params={}, depends_on=[])])
    async for _ in ex.execute(plan):
        pass
    assert "s1" in ex.completed_steps, ex.step_errors.get("s1")
    out = ex.get_result("s1")
    assert out["engine"] in ("R::WGCNA::blockwiseModules", "python-approx::TOM-cluster")
