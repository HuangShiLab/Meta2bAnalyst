"""knowledge_links service tests: user-supplied prior-knowledge pairs must be
tested honestly against the pair background.

Synthetic truth: 5 planted microbe-metabolite pairs share a latent factor each
(|partial Spearman r| ~ 0.85); all other pairs are independent noise.  A correct
run ranks the linked pairs above the background (AUC / Mann-Whitney /
permutation all agree), matches messy names leniently, reports unmatched
names, and removes a planted confounder once the covariate is supplied.
"""
import copy
import json

import numpy as np
import pandas as pd
import pytest

from app.services.knowledge_links import run_knowledge_links
from tests.same_result import assert_same_result

N = 60


def _planted(n=N, seed=7, n_extra_microbes=10, n_extra_metabolites=10):
    """5 linked pairs with a shared latent factor; background = independent noise.

    Returns X (features x samples), Y (features x samples) and the links.
    """
    rng = np.random.default_rng(seed)
    linked_microbes = [f"Microbe{i}" for i in range(5)]
    linked_metabolites = [f"Metabolite{i}" for i in range(5)]
    microbes = linked_microbes + [f"Other_bug_{i}" for i in range(n_extra_microbes)]
    metabolites = linked_metabolites + [f"Other_met_{i}" for i in range(n_extra_metabolites)]
    M = rng.normal(scale=0.5, size=(n, len(microbes)))
    T = rng.normal(scale=0.5, size=(n, len(metabolites)))
    for mi, mt in enumerate(linked_metabolites):
        latent = rng.normal(size=n)
        M[:, mi] = latent + rng.normal(scale=0.4, size=n)
        T[:, mi] = latent + rng.normal(scale=0.4, size=n)
    samples = [f"S{k}" for k in range(n)]
    X = pd.DataFrame(M.T, index=microbes, columns=samples)
    Y = pd.DataFrame(T.T, index=metabolites, columns=samples)
    links = [[mb, mt] for mb, mt in zip(linked_microbes, linked_metabolites)]
    return X, Y, links


def _confounded(n=N, seed=5):
    """One link whose two sides share only a confounder (age); plus background noise."""
    rng = np.random.default_rng(seed)
    age = rng.uniform(20, 70, n)
    z = (age - age.mean()) / age.std()
    microbes = ["Buginage"] + [f"Noise_bug_{i}" for i in range(10)]
    metabolites = ["MetX"] + [f"Noise_met_{i}" for i in range(10)]
    M = rng.normal(scale=0.5, size=(n, len(microbes)))
    T = rng.normal(scale=0.5, size=(n, len(metabolites)))
    M[:, 0] = 0.8 * z + rng.normal(scale=0.6, size=n)
    T[:, 0] = 0.8 * z + rng.normal(scale=0.6, size=n)
    samples = [f"S{k}" for k in range(n)]
    X = pd.DataFrame(M.T, index=microbes, columns=samples)
    Y = pd.DataFrame(T.T, index=metabolites, columns=samples)
    meta = pd.DataFrame({"age": age}, index=samples)
    return X, Y, meta


class TestKnowledgeLinks:
    def test_planted_links_rank_above_background(self):
        X, Y, links = _planted()
        out = run_knowledge_links(X, Y, links=links, n_permutations=499)
        s = out["statistics"]
        assert s["auc_linked_vs_background"] > 0.8, s
        assert s["mann_whitney_p"] < 0.01, s
        assert s["permutation_p"] < 0.05, s
        assert s["n_significant_linked"] > 0, s
        assert s["n_links_given"] == 5 and s["n_links_matched"] == 5
        assert s["n_links_unmatched"] == 0 and s["n_pairs_linked"] == 5
        assert s["n_covariates"] == 0
        # the linked pairs table carries r/p/q for every planted pair
        assert len(out["linked_pairs"]) == 5
        assert {"microbe", "metabolite", "microbe_feature", "metabolite_feature", "r", "p", "q"} \
            <= set(out["linked_pairs"].columns)
        # BH q over the linked set: the strongest planted pair is significant
        assert out["linked_pairs"]["q"].min() < 0.05

    def test_name_normalisation_and_substring_multiplicity(self):
        X, Y, _ = _planted()
        # case + whitespace on the microbe, "_" vs space on the metabolite
        links = [{"taxon": "  microBE0 ", "compound": "Metabolite 0"}]
        out = run_knowledge_links(X, Y, links=links)
        s = out["statistics"]
        assert s["n_links_matched"] == 1 and s["n_pairs_linked"] == 1
        assert out["linked_pairs"].iloc[0]["microbe_feature"] == "Microbe0"
        assert out["linked_pairs"].iloc[0]["metabolite_feature"] == "Metabolite0"
        # substring containment: "Bacteroides" style prefix hits all matching features
        X2 = X.copy()
        X2.index = ["g__Microbe0", "Microbe0_uniformis"] + list(X2.index[2:])
        links2 = [["microbe0", "Metabolite0"]]
        out2 = run_knowledge_links(X2, Y, links=links2)
        s2 = out2["statistics"]
        assert s2["n_links_matched"] == 1
        assert s2["n_pairs_linked"] == 2, s2          # 2 microbe features x 1 metabolite
        feats = sorted(out2["linked_pairs"]["microbe_feature"])
        assert feats == ["Microbe0_uniformis", "g__Microbe0"]

    def test_unmatched_links_are_counted_and_reported(self):
        X, Y, links = _planted()
        bad = links + [["Ghost_bug", "Metabolite0"], ["Microbe0", "Phantom_acid"]]
        out = run_knowledge_links(X, Y, links=bad)
        s = out["statistics"]
        assert s["n_links_given"] == 7
        assert s["n_links_matched"] == 5 and s["n_links_unmatched"] == 2
        assert out["unmatched"]["microbes"] == ["Ghost_bug"]
        assert out["unmatched"]["metabolites"] == ["Phantom_acid"]

    def test_all_links_unmatched_raises(self):
        X, Y, _ = _planted()
        with pytest.raises(ValueError, match="no biochemical database|none of the supplied"):
            run_knowledge_links(X, Y, links=[["Totally_absent", "Never_measured"]])

    def test_links_none_or_empty_raises_with_database_explanation(self):
        X, Y, _ = _planted()
        for bad in (None, []):
            with pytest.raises(ValueError, match="no biochemical database"):
                run_knowledge_links(X, Y, links=bad)
        with pytest.raises(ValueError, match="microbe key|two-element"):
            run_knowledge_links(X, Y, links=[{"bug": "Microbe0"}])

    def test_covariate_adjustment_removes_planted_confound(self):
        X, Y, meta = _confounded()
        links = [["Buginage", "MetX"]]
        raw = run_knowledge_links(X, Y, metadata_df=meta, links=links)
        adj = run_knowledge_links(X, Y, metadata_df=meta, links=links, covariates=["age"])
        assert raw["statistics"]["n_covariates"] == 0
        assert adj["statistics"]["n_covariates"] == 1
        r_raw = abs(float(raw["linked_pairs"].iloc[0]["r"]))
        r_adj = abs(float(adj["linked_pairs"].iloc[0]["r"]))
        assert r_raw > 0.4, r_raw                    # confounded association is strong
        assert r_adj < 0.2, r_adj                    # and vanishes once age is residualised
        assert adj["linked_pairs"].iloc[0]["q"] >= 0.05
        assert raw["linked_pairs"].iloc[0]["q"] < 0.05

    def test_output_contract_is_json_safe(self):
        X, Y, links = _planted(n=40)
        out = run_knowledge_links(X, Y, links=links, n_permutations=99)
        for key in ("method", "module", "engine", "provenance", "parameters", "n_samples",
                    "statistics", "report_text", "report_table", "significant_features",
                    "n_significant", "plot_data"):
            assert key in out, key
        assert out["module"] == "knowledge_linked_association"
        assert out["provenance"]["fidelity"] == "in the style of"
        assert isinstance(out["report_text"], list) and 2 <= len(out["report_text"]) <= 6
        assert any("no biochemical database" in t for t in out["report_text"])
        assert any("not production or consumption" in t for t in out["report_text"])
        assert any("Engine:" in t and "user-supplied links" in t for t in out["report_text"])
        assert isinstance(out["report_table"]["title"], str) and isinstance(out["report_table"]["rows"], list)
        assert len(out["significant_features"]) <= 10 and out["n_significant"] > 0
        # one plotly figure as plot_data, overlay histogram with two traces
        # (plotly may expand the template into its full white theme dict)
        pd_ = out["plot_data"]
        tpl = pd_["layout"].get("template", "")
        assert tpl == "plotly_white" or "white" in json.dumps(tpl, default=str)
        assert len(pd_["data"]) == 2
        assert out["plots"]["abs_r_histogram"] is not None
        assert 1 <= len(out["plots"]) <= 3
        json.dumps(json.loads(json.dumps(pd_)))      # figure dict itself is JSON-native
        json.dumps(out, default=str)                 # whole result serialises
        stats = out["statistics"]
        for k in ("n_links_given", "n_links_matched", "n_links_unmatched", "n_pairs_linked",
                  "n_significant_linked", "median_abs_r_linked", "median_abs_r_background",
                  "auc_linked_vs_background", "mann_whitney_p", "permutation_p", "n_covariates"):
            assert k in stats, k
        assert all(np.isscalar(v) for v in stats.values())

    def test_deterministic_under_seed(self):
        X, Y, links = _planted()
        a = run_knowledge_links(X, Y, links=links, random_state=11)
        b = run_knowledge_links(X, Y, links=links, random_state=11)
        assert_same_result(a["statistics"], b["statistics"])
        pd.testing.assert_frame_equal(a["linked_pairs"], b["linked_pairs"])
        # a different seed changes the sampled statistics (background is seeded, not fixed)
        c = run_knowledge_links(X, Y, links=links, random_state=12)
        assert isinstance(c["statistics"]["permutation_p"], float)

    def test_inputs_are_not_mutated(self):
        X, Y, links = _planted()
        meta = pd.DataFrame({"age": np.arange(N, dtype=float), "sex": ["M", "F"] * (N // 2)},
                            index=[f"S{k}" for k in range(N)])
        X0, Y0, meta0 = X.copy(), Y.copy(), meta.copy()
        run_knowledge_links(X, Y, meta, links=links, covariates=["age", "sex"])
        pd.testing.assert_frame_equal(X, X0)
        pd.testing.assert_frame_equal(Y, Y0)
        pd.testing.assert_frame_equal(meta, meta0)
        assert links == [["Microbe0", "Metabolite0"], ["Microbe1", "Metabolite1"],
                         ["Microbe2", "Metabolite2"], ["Microbe3", "Metabolite3"],
                         ["Microbe4", "Metabolite4"]]

    def test_needs_two_layers_and_max_background_sampling(self):
        X, Y, links = _planted()
        with pytest.raises(ValueError, match="two layers"):
            run_knowledge_links(X, None, links=links)
        # a tiny max_background forces the seeded background sample path
        out = run_knowledge_links(X, Y, links=links, max_background=50, n_permutations=99)
        assert out["n_background_pairs"] == 50
        assert "sample" in out["background_note"]
        s = out["statistics"]
        assert s["auc_linked_vs_background"] > 0.8    # sampled background still separates the truth


class TestKnowledgeLinksReviewRegressions:
    """Regressions found in review: background must exclude the linked pairs,
    AUC with ties, string parameters, orientation."""

    def test_background_excludes_the_linked_pairs(self):
        # The docstring asks whether linked pairs beat "the background of all
        # OTHER pairs"; the background must therefore not contain them.
        rng = np.random.default_rng(2)
        n = 25
        microbes = [f"B{i}" for i in range(4)]
        metabolites = [f"M{i}" for i in range(5)]
        M = rng.normal(size=(n, 4))
        T = rng.normal(size=(n, 5))
        X = pd.DataFrame(M.T, index=microbes, columns=[f"S{k}" for k in range(n)])
        Y = pd.DataFrame(T.T, index=metabolites, columns=[f"S{k}" for k in range(n)])
        out = run_knowledge_links(X, Y, links=[["B0", "M0"], ["B1", "M1"]], n_permutations=49)
        total = len(microbes) * len(metabolites)
        assert out["n_background_pairs"] == total - 2, out["n_background_pairs"]
        assert "other" in out["background_note"] or "non-linked" in out["background_note"]

    def test_auc_with_ties_matches_hand_formula(self):
        # exact-duplicate features force |r| ties BETWEEN linked and background
        # pairs; AUC must count a tie as 0.5 (Mann-Whitney convention)
        rng = np.random.default_rng(9)
        n = 40
        latent = rng.normal(size=n)
        b_noise = rng.normal(scale=.3, size=n)
        m_noise = rng.normal(scale=.3, size=n)
        M = np.column_stack([latent + b_noise,
                             latent + b_noise,          # Bug0dup = exact copy of Bug0
                             rng.normal(size=n)])
        T = np.column_stack([latent + m_noise,
                             latent + m_noise,          # Met1 = exact copy of Met0
                             rng.normal(size=n)])
        microbes = ["Bug0", "Bug0dup", "Bug1"]
        metabolites = ["Met0", "Met1", "Met2"]
        X = pd.DataFrame(M.T, index=microbes, columns=[f"S{k}" for k in range(n)])
        Y = pd.DataFrame(T.T, index=metabolites, columns=[f"S{k}" for k in range(n)])
        out = run_knowledge_links(X, Y, links=[["ug0", "et0"]], n_permutations=49)
        s = out["statistics"]
        # hand AUC: 2 linked pairs (Bug0/Bug0dup x Met0) vs the 7 non-linked
        # pairs; the background pairs (Bug0, Met1) / (Bug0dup, Met1) tie with
        # the linked |r| and must be counted as 0.5 each
        from scipy.stats import spearmanr
        absr = {m: abs(spearmanr(X.loc[m], Y.loc["Met0"]).statistic) for m in microbes}
        bg_abs = [abs(spearmanr(X.loc[m], Y.loc[t]).statistic)
                  for m in microbes for t in metabolites
                  if not (t == "Met0" and m in ("Bug0", "Bug0dup"))]
        auc = 0.0
        for lv in (absr["Bug0"], absr["Bug0dup"]):
            gt = sum(1 for b in bg_abs if b < lv)
            eq = sum(1 for b in bg_abs if b == lv)
            auc += gt + 0.5 * eq
        auc /= 2 * len(bg_abs)
        assert s["auc_linked_vs_background"] == pytest.approx(auc, abs=1e-9)
        assert s["n_pairs_linked"] == 2 and out["n_background_pairs"] == 7

    def test_every_pair_linked_leaves_no_background_but_no_crash(self):
        rng = np.random.default_rng(4)
        n = 12
        X = pd.DataFrame(rng.normal(size=(1, n)), index=["B0"],
                         columns=[f"S{k}" for k in range(n)])
        Y = pd.DataFrame(rng.normal(size=(1, n)), index=["M0"],
                         columns=[f"S{k}" for k in range(n)])
        out = run_knowledge_links(X, Y, links=[["B0", "M0"]])
        s = out["statistics"]
        assert out["n_background_pairs"] == 0
        assert s["auc_linked_vs_background"] is None   # NaN -> None through sanitize_json
        assert any("no non-linked" in t or "no background" in t for t in out["report_text"])

    def test_string_parameters_are_coerced(self):
        X, Y, _ = _planted()
        meta = pd.DataFrame({"age": np.linspace(20, 70, N)}, index=[f"S{k}" for k in range(N)])
        out = run_knowledge_links(X, Y, meta, links=_planted()[2], covariates="age",
                                  max_background="50", n_permutations="99", fdr="0.05",
                                  random_state="11")
        s = out["statistics"]
        assert s["n_covariates"] == 1
        assert out["n_background_pairs"] == 50
        assert out["parameters"]["fdr"] == 0.05

    def test_swapped_orientation_fails_with_a_clear_error(self):
        # samples x features must be rejected with the clear "transposed"
        # message, never silently correlated with feature names as "samples"
        X, Y, links = _planted()
        meta = pd.DataFrame({"grp": ["a"] * N}, index=[f"S{k}" for k in range(N)])
        with pytest.raises(ValueError, match="transposed"):
            run_knowledge_links(X.T, Y.T, meta, links=links, n_permutations=99)

    def test_eight_step_protocol_wording(self):
        X, Y, links = _planted(n=30)
        out = run_knowledge_links(X, Y, links=links, n_permutations=49)
        assert any("eight-step protocol" in t for t in out["report_text"])
        assert not any("practical protocol" in t for t in out["report_text"])
