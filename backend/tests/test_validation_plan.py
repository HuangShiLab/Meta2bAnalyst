"""validation_plan service tests: candidates must be extracted from completed
step results (real module result shapes), prioritised deterministically and
mapped to concrete validation experiments -- and never invented.
"""
import json

import numpy as np
import pandas as pd
import pytest

from app.services.validation_plan import run_validation_plan


def _pair_step(step_id="s_pair", module="mmvec", n=6):
    """mmvec-style result: top_pairs as a list of dict records (rank 1 best)."""
    records = [{"microbe": f"Bug{i}", "metabolite": f"Met{i}", "rank": i + 1,
                "conditional_prob": 0.2 - 0.02 * i} for i in range(n)]
    return {"step_id": step_id, "test_method": module, "top_pairs": records}


def _differential_step(step_id="s_diff", module="metabolome_marker", n=8):
    """metabolome_marker-style result: comparisons -> per-group results records."""
    rng = np.random.default_rng(3)
    rows = []
    for i in range(n):
        padj = float(10 ** rng.uniform(-9, -1)) if i < 5 else 0.7
        rows.append({"metabolite": f"phenol_{i}", "mean_ref": 1.0, "mean_group": 2.0,
                     "fold_change": 2.0, "log2_fc": 1.0 + 0.1 * i, "pvalue": padj / 10,
                     "padj": padj, "significant": bool(i < 5),
                     "direction": "up" if i < 5 else "down"})
    return {"step_id": step_id, "test_method": module,
            "comparisons": {"case": {"n_significant": 5, "results": rows}}}


def _prediction_step(step_id="s_pred", module="cross_omics_gbdt", n=5):
    """gbdt-screen-style result: per-target records in ``results`` (t_padj)."""
    padj = [1e-5, 1e-4, 1e-3, 1e-2, 1e-1]
    rows = [{"target": f"acetate_{i}", "mean_r2": 0.6 - 0.1 * i, "t_pvalue": padj[i] / 10,
             "t_padj": padj[i], "n_scores": 25} for i in range(min(n, len(padj)))]
    return {"step_id": step_id, "test_method": module, "results": rows}


def _subtype_step(step_id="s_sub", module="enterotype"):
    """enterotype-style result: cluster_assignments Series + silhouette statistics."""
    labels = ["0", "0", "0", "1", "1", "2"]
    return {
        "step_id": step_id, "test_method": module,
        "cluster_assignments": pd.Series(labels, index=[f"S{i}" for i in range(6)], name="enterotype"),
        "statistics": {"n_samples": 6, "n_clusters": 3, "silhouette_score": 0.41,
                       "cluster_sizes": {"0": 3, "1": 2, "2": 1}},
        "top_features": [f"g__Bacteroides_{i}" for i in range(4)],
    }


def _results():
    return [_pair_step(), _differential_step(), _prediction_step(), _subtype_step()]


class TestValidationPlan:
    def test_candidates_extracted_with_correct_types(self):
        out = run_validation_plan(_results())
        assert out["statistics"]["status"] == "ok"
        types = {c["candidate_type"] for c in out["candidates"].to_dict(orient="records")}
        assert {"microbe-metabolite pair", "differential metabolite",
                "predictable metabolite", "subtype"} <= types
        s = out["statistics"]
        assert s["n_pairs"] == 6 and s["n_differential"] == 5
        assert s["n_predictable"] == 5 and s["n_subtypes"] == 3
        # pair candidate text and evidence.  Real mmvec 'rank' is a continuous
        # higher-better centred-logit score, so the surfaced statistic is the
        # effect magnitude 'conditional_prob'; surfacing 'rank' used to invert
        # the ordering (the best pair got the lowest priority).
        pairs = out["candidates"][out["candidates"]["candidate_type"] == "microbe-metabolite pair"]
        rec = pairs.iloc[0]
        assert rec["candidate"] == "Bug0 x Met0" and rec["module"] == "mmvec"
        assert rec["statistic_name"] == "conditional_prob"
        assert rec["statistic_value"] == pytest.approx(0.2)
        # differential candidates carry effect + padj from the nested comparisons
        diffs = out["candidates"][out["candidates"]["candidate_type"] == "differential metabolite"]
        assert len(diffs) == 5
        assert diffs["q"].notna().all() and (diffs["q"] < 0.1).all()
        assert set(diffs["group"]) == {"case"}
        # subtype candidates have size + stability (silhouette here) and top features
        subs = out["candidates"][out["candidates"]["candidate_type"] == "subtype"]
        assert len(subs) == 3 and subs["statistic_value"].notna().all()
        assert isinstance(subs.iloc[0]["top_features"], list) and subs.iloc[0]["top_features"]

    def test_suggested_validation_nonempty_per_type(self):
        out = run_validation_plan(_results())
        for _, c in out["candidates"].iterrows():
            assert isinstance(c["suggested_validation"], str) and len(c["suggested_validation"]) > 20
            assert isinstance(c["falsifier"], str) and len(c["falsifier"]) > 20
            assert isinstance(c["caveat"], str) and len(c["caveat"]) > 10
        mapping = out["candidates"].groupby("candidate_type")["suggested_validation"].first()
        assert mapping["microbe-metabolite pair"] != mapping["subtype"]
        assert "gnotobiotic" in mapping["microbe-metabolite pair"]
        assert "qPCR" in mapping["differential metabolite"] or "LC-MS/MS" in mapping["differential metabolite"]
        assert "LC-MS/MS" in mapping["predictable metabolite"]
        assert "independent cohort" in mapping["subtype"]
        assert "clustering rule" in mapping["subtype"]

    def test_ordering_by_priority_is_deterministic(self):
        a = run_validation_plan(_results())
        b = run_validation_plan(_results())
        order_a = list(a["candidates"]["candidate"])
        assert order_a == list(b["candidates"]["candidate"])
        pri = list(a["candidates"]["priority"])
        assert pri == sorted(pri, reverse=True)          # descending priority
        assert list(a["candidates"]["rank"]) == list(range(1, len(pri) + 1))
        # rank-1 pair (rank statistic 1) beats a rank-6 pair
        pairs = a["candidates"][a["candidates"]["candidate_type"] == "microbe-metabolite pair"]
        assert pairs.iloc[0]["candidate"] == "Bug0 x Met0"

    def test_top_n_caps_candidates(self):
        out = run_validation_plan(_results(), top_n=8)
        assert out["statistics"]["n_candidates"] == 8
        assert len(out["candidates"]) == 8
        assert out["candidates"]["priority"].iloc[0] >= out["candidates"]["priority"].iloc[-1]

    def test_candidate_steps_filter(self):
        out = run_validation_plan(_results(), candidate_steps=["s_pair"])
        types = set(out["candidates"]["candidate_type"])
        assert types == {"microbe-metabolite pair"}
        assert out["statistics"]["n_differential"] == 0
        assert out["n_steps_considered"] == 1
        # unknown step ids -> honest empty plan
        out2 = run_validation_plan(_results(), candidate_steps=["nope"])
        assert out2["statistics"]["status"] == "no_candidates"
        assert out2["statistics"]["n_candidates"] == 0

    def test_empty_results_give_no_candidates(self):
        for empty in (None, [], [{}]):
            out = run_validation_plan(empty)
            assert out["statistics"]["status"] == "no_candidates"
            assert out["statistics"]["n_candidates"] == 0
            assert out["report_table"]["rows"] == []
            assert out["significant_features"] == []
            assert out["n_significant"] == 0
            assert out["plan_markdown"] == ""
            assert isinstance(out["plot_data"], dict) and "annotations" in out["plot_data"]["layout"]
            assert any("nothing to validate yet" in t or "no candidate" in t
                       for t in out["report_text"])

    def test_unknown_module_ids_are_ignored_not_failed(self):
        results = _results() + [{"step_id": "s_x", "test_method": "heatmap", "plot_data": {}},
                                {"step_id": "s_y", "test_method": "rarefaction"}]
        out = run_validation_plan(results)
        assert out["statistics"]["status"] == "ok"
        assert set(out["ignored_steps"]) == {"s_x", "s_y"}
        assert not any(c["module"] in ("heatmap", "rarefaction")
                       for c in out["candidates"].to_dict(orient="records"))

    def test_output_contract_is_json_safe(self):
        out = run_validation_plan(_results())
        for key in ("method", "module", "engine", "provenance", "parameters", "n_candidates",
                    "statistics", "report_text", "report_table", "significant_features",
                    "n_significant", "plot_data", "plan_markdown"):
            assert key in out, key
        assert out["module"] == "validation_plan"
        assert isinstance(out["plan_markdown"], str) and out["plan_markdown"].startswith("- [ ]")
        assert isinstance(out["report_text"], list) and 2 <= len(out["report_text"]) <= 6
        assert any("wet lab cannot be replaced" in t for t in out["report_text"])
        assert any("Engine:" in t for t in out["report_text"])
        assert isinstance(out["report_table"]["title"], str)
        assert 1 <= len(out["significant_features"]) <= 10
        pd_ = out["plot_data"]
        assert pd_["layout"]["template"] == "plotly_white" or \
            "white" in json.dumps(pd_["layout"]["template"], default=str)
        assert len(pd_["data"]) >= 1
        json.dumps(out, default=str)                      # whole result serialises
        sanitized = out["candidates"].to_dict(orient="records")
        json.dumps(sanitized, default=str)

    def test_statistics_card_scalars(self):
        out = run_validation_plan(_results())
        s = out["statistics"]
        for key in ("n_candidates", "n_pairs", "n_differential", "n_predictable",
                    "n_subtypes", "n_markers", "n_knowledge_links", "top_candidate", "status"):
            assert key in s, key
        assert all(np.isscalar(v) or v is None for v in s.values())
        assert s["top_candidate"] and "[" in s["top_candidate"]

    def test_dataframes_and_knowledge_link_shapes(self):
        # a differential module returning a plain DataFrame + a knowledge module table
        diff_df = pd.DataFrame({"feature": ["g__A", "g__B"], "beta": [1.2, -0.8],
                                "qvalue": [1e-6, 0.03], "significant": [True, True]})
        knowledge = {"step_id": "s_k", "test_method": "metabolic_contribution",
                     "table": [{"metabolite_class": "butyrate", "source": "kj:K01908",
                                "spearman_r": 0.62, "pvalue": 0.001, "qvalue": 0.01,
                                "microbially_explained": True, "measured_features": ["butyrate_1"]},
                               {"metabolite_class": "lactate", "source": "kj:K00016",
                                "spearman_r": 0.1, "pvalue": 0.6, "qvalue": 0.9,
                                "microbially_explained": False, "measured_features": []}],
                     "contributors": {"butyrate": [{"source": "ko:K01908", "mean_weighted": 0.4}]}}
        # REAL diablo shape (verified by running run_diablo): a flat records table
        # under ``significant_features`` with block/component/feature/loading, plus
        # statistics.balanced_accuracy.  The nested {"component": {block: {feature:
        # weight}}} shape this fixture used to pin is NOT what diablo produces.
        diablo = {"step_id": "s_d", "test_method": "diablo",
                  "statistics": {"balanced_accuracy": 0.78},
                  "significant_features": [
                      {"component": "Component_1", "block": "microbiome", "feature": "g__X",
                       "loading": 0.31},
                      {"component": "Component_1", "block": "microbiome", "feature": "g__Y",
                       "loading": 0.22},
                      {"component": "Component_1", "block": "metabolome", "feature": "hippurate",
                       "loading": 0.5}]}
        results = [{"step_id": "s_m", "test_method": "maaslin3", "results": diff_df}, knowledge, diablo]
        out = run_validation_plan(results)
        cands = out["candidates"].to_dict(orient="records")
        types = {c["candidate_type"] for c in cands}
        assert {"differential microbe", "knowledge-supported microbe-metabolite link",
                "multi-omics marker"} <= types
        know = [c for c in cands if c["candidate_type"] == "knowledge-supported microbe-metabolite link"]
        assert [c["candidate"] for c in know] == ["butyrate (kj:K01908)"]   # unexplained lactate is out
        assert know[0]["n_contributors"] == 1
        marker = [c for c in cands if c["candidate_type"] == "multi-omics marker"][0]
        assert "g__X" in marker["top_features"] and marker["statistic_value"] == pytest.approx(0.78)
        assert marker["priority"] == pytest.approx(7.8)


# ─────────────────────────────── fixtures from REAL module outputs
# Shapes below were produced by running the real services on synthetic data
# (mmvec/halla/adjusted_association/melonnpan/integration_strategy/snf/
#  icluster/knowledge_linked_association/microbiome_marker/diablo) and are the
# exact key structures the executor flattens into ``results``.

def _mmvec_real_step(step_id="s_mmvec"):
    """Real mmvec top_pairs: 'rank' is a CONTINUOUS centred-logit score where
    HIGHER = stronger association (top_pairs sorted by -rank); 'rank_in_microbe'
    is the ordinal rank (1 = best); conditional_prob is the effect magnitude."""
    return {"step_id": step_id, "test_method": "mmvec",
            "top_pairs": [
                {"rank": 2.7382318, "microbe": "g__Bug9", "metabolite": "met_30",
                 "conditional_prob": 0.2568, "rank_in_microbe": 1},
                {"rank": 0.91002, "microbe": "g__Bug2", "metabolite": "met_5",
                 "conditional_prob": 0.0101, "rank_in_microbe": 12},
            ]}


def _adjusted_assoc_real_step(step_id="s_aa"):
    """Real adjusted_association 'pairs' records (partial Spearman)."""
    return {"step_id": step_id, "test_method": "adjusted_association",
            "pairs": [{"microbe": "g__Bug10", "metabolite": "hippurate",
                       "partial_r": 0.5686, "partial_r2": 0.2823,
                       "pvalue": 3.05e-05, "padj": 0.061,
                       "raw_r": 0.5665, "raw_pvalue": 2.7e-05, "raw_padj": 0.054,
                       "r2_covariates": 0.04}]}


def _halla_real_step(step_id="s_halla"):
    """Real halla 'pairs' records (BH-significant cluster-level pairs)."""
    return {"step_id": step_id, "test_method": "halla",
            "pairs": [{"microbe": "g__Bug0", "metabolite": "hippurate",
                       "corr": 0.4973, "pvalue": 0.0002, "padj": 0.031,
                       "cluster_pair": "X:cl48(50) x Y:cl38(40)"}]}


def _melonnpan_real_step(step_id="s_melonn"):
    return {"step_id": step_id, "test_method": "melonnpan",
            "prediction_table": [
                {"metabolite": "hippurate", "r": 0.4109, "rho": 0.4149,
                 "r2_out_of_fold": 0.167, "pvalue": 0.00372, "predictable": True,
                 "n_nonzero_coefs_mean": 14.7},
                {"metabolite": "met_7", "r": 0.21, "rho": 0.2,
                 "r2_out_of_fold": 0.04, "pvalue": 0.3, "predictable": False,
                 "n_nonzero_coefs_mean": 9.0}]}


def _integration_real_step(step_id="s_int"):
    """Real integration_strategy output: NO per-feature loadings; the evidence
    is the best strategy and its score (statistics) + the strategy table."""
    return {"step_id": step_id, "test_method": "integration_strategy",
            "statistics": {"best_strategy": "early", "best_strategy_score": 0.93,
                           "best_single_omic": "single_microbiome",
                           "best_single_omic_score": 0.91,
                           "difference_vs_best_single": 0.02,
                           "difference_p": 0.0049, "integration_improves": True},
            "significant_features": [{"strategy": "early", "score_mean": 0.93,
                                      "ci_low": 0.92, "ci_high": 0.94, "n_features": 50}]}


def _snf_real_step(step_id="s_snf", n_samples=12):
    """Real snf output: assignments is a records list; stability_table is the
    PER-k scan (not subtypes); the selected partition is k_selected=2."""
    labels = [1] * 7 + [2] * 5
    return {"step_id": step_id, "test_method": "snf",
            "assignments": [{"sample": f"S{i}", "cluster": labels[i]} for i in range(n_samples)],
            "stability_table": [
                {"k": 2, "jaccard_mean": 0.975, "jaccard_min": 0.97, "ari_mean": 0.95,
                 "n_clusters": 2},
                {"k": 3, "jaccard_mean": 0.63, "jaccard_min": 0.5, "ari_mean": 0.6,
                 "n_clusters": 3}],
            "statistics": {"k_selected": 2, "k_rule": "argmax over k of "
                           "jaccard_mean * (silhouette + 1) / 2",
                           "silhouette": 0.41, "stability_jaccard_mean": 0.975,
                           "stability_jaccard_min": 0.97, "n_clusters_found": 2},
            "cluster_markers": [
                {"feature": "met_13", "block": "metabolome", "anova_F": 27.7,
                 "top_cluster": "cluster_1", "smd_top_cluster": 1.22},
                {"feature": "g__Bug10", "block": "microbiome", "anova_F": 19.1,
                 "top_cluster": "cluster_2", "smd_top_cluster": 0.9}]}


def _marker_real_step(step_id, module):
    """Real microbiome_marker / metabolome_marker shape: the executor binds BOTH
    module ids to run_metabolomics_marker_discovery, so rows are keyed
    'metabolite' regardless of the layer -- only the module id says which."""
    rows = [{"metabolite": f"feat_{i}", "mean_ref": 1.0, "mean_group": 3.0,
             "fold_change": 3.0, "log2_fc": 1.58, "pvalue": 1e-4, "padj": 0.01,
             "significant": True, "direction": "up"} for i in range(4)]
    rows.append({"metabolite": "feat_ns", "mean_ref": 1.0, "mean_group": 1.0,
                 "fold_change": 1.0, "log2_fc": 0.0, "pvalue": 0.9, "padj": 0.9,
                 "significant": False, "direction": "down"})
    return {"step_id": step_id, "test_method": module,
            "comparisons": {"Case": {"n_significant": 4, "results": rows}}}


class TestRealShapeExtraction:
    """Extraction against the exact result shapes the real modules produce."""

    def test_mmvec_rank_must_not_be_inverted(self):
        # 'rank' is higher-better (top_pairs sorted by -rank); surfacing it as an
        # ordinal rank inverted the ordering so the BEST mmvec pair ranked last.
        out = run_validation_plan([_mmvec_real_step()])
        pairs = out["candidates"].to_dict(orient="records")
        assert pairs[0]["candidate"] == "g__Bug9 x met_30"
        assert pairs[0]["statistic_name"] == "conditional_prob"
        assert pairs[0]["statistic_value"] == pytest.approx(0.2568)
        assert pairs[0]["priority"] > pairs[1]["priority"]

    def test_adjusted_association_partial_r_is_the_statistic(self):
        out = run_validation_plan([_adjusted_assoc_real_step()])
        rec = out["candidates"].iloc[0]
        assert rec["statistic_name"] == "partial_r"
        assert rec["statistic_value"] == pytest.approx(0.5686)
        assert rec["q"] == pytest.approx(0.061)
        assert rec["candidate_type"] == "microbe-metabolite pair"

    def test_halla_corr_is_the_statistic(self):
        out = run_validation_plan([_halla_real_step()])
        rec = out["candidates"].iloc[0]
        assert rec["statistic_name"] == "corr"
        assert rec["statistic_value"] == pytest.approx(0.4973)
        assert rec["q"] == pytest.approx(0.031)

    def test_melonnpan_only_predictable_rows(self):
        out = run_validation_plan([_melonnpan_real_step()])
        recs = out["candidates"].to_dict(orient="records")
        assert [r["candidate"] for r in recs] == ["hippurate"]
        assert recs[0]["statistic_name"] == "r"

    def test_integration_strategy_yields_a_strategy_candidate(self):
        # integration_strategy emits no feature loadings; the honest extraction
        # is the best integration strategy with its score.
        out = run_validation_plan([_integration_real_step()])
        recs = out["candidates"].to_dict(orient="records")
        assert len(recs) == 1
        assert recs[0]["candidate_type"] == "multi-omics marker"
        assert "early" in recs[0]["candidate"]
        assert recs[0]["statistic_name"] == "best_strategy_score"
        assert recs[0]["statistic_value"] == pytest.approx(0.93)
        assert "single-omics" in recs[0]["suggested_validation"]

    def test_snf_subtypes_come_from_assignments_with_sizes(self):
        # stability_table rows are the PER-k scan; the candidates must be the
        # clusters of the SELECTED k with their real sizes, not per-k scan rows.
        out = run_validation_plan([_snf_real_step()])
        subs = out["candidates"].to_dict(orient="records")
        assert len(subs) == 2
        by_cand = {s["candidate"]: s for s in subs}
        assert "subtype '1' (n=7)" in by_cand and "subtype '2' (n=5)" in by_cand
        assert all(s["statistic_name"] == "stability_jaccard_mean" for s in subs)
        assert all(s["statistic_value"] == pytest.approx(0.975) for s in subs)
        assert any("met_13" in s["top_features"] for s in subs)
        assert not any("subtype '3'" in s["candidate"] for s in subs)

    def test_marker_rows_typed_by_module_id(self):
        # Both marker modules emit rows keyed 'metabolite' (shared engine);
        # the module id decides microbe vs metabolite, not the row key.
        out_m = run_validation_plan([_marker_real_step("s_mb", "microbiome_marker")])
        recs_m = out_m["candidates"].to_dict(orient="records")
        assert recs_m and all(r["candidate_type"] == "differential microbe" for r in recs_m)
        assert len(recs_m) == 4                      # unflagged row stays out
        assert any("qPCR" in r["suggested_validation"] for r in recs_m)
        out_t = run_validation_plan([_marker_real_step("s_mt", "metabolome_marker")])
        recs_t = out_t["candidates"].to_dict(orient="records")
        assert recs_t and all(r["candidate_type"] == "differential metabolite" for r in recs_t)
        assert any("LC-MS/MS" in r["suggested_validation"] for r in recs_t)

    def test_string_candidate_steps_and_top_n_disclosure(self):
        results = [_mmvec_real_step(), _halla_real_step(), _snf_real_step()]
        out = run_validation_plan(results, candidate_steps="s_mmvec")
        assert out["n_steps_considered"] == 1
        assert {c["candidate_type"] for c in out["candidates"].to_dict(orient="records")} \
            == {"microbe-metabolite pair"}
        # top_n cut must be disclosed, not silently reported as everything found
        out2 = run_validation_plan(results, top_n=4)
        assert out2["statistics"]["n_candidates"] == 4
        assert out2["statistics"]["n_candidates_found"] > 4
        assert any("top 4" in t for t in out2["report_text"])

    def test_suggested_validation_never_promises_wet_lab_can_be_skipped(self):
        results = [_mmvec_real_step(), _adjusted_assoc_real_step(), _halla_real_step(),
                   _melonnpan_real_step(), _integration_real_step(), _snf_real_step(),
                   _marker_real_step("s_mb", "microbiome_marker")]
        out = run_validation_plan(results, top_n=50)
        for _, c in out["candidates"].iterrows():
            blob = f"{c['suggested_validation']} {c['falsifier']} {c['caveat']}".lower()
            assert "no experiment" not in blob and "can be skipped" not in blob
            assert "independent cohort" in blob or "experiment" in blob or "qPCR" in blob \
                or "LC-MS" in blob or "assay" in blob

    def test_full_real_shape_pipeline(self):
        results = [_mmvec_real_step(), _adjusted_assoc_real_step(), _halla_real_step(),
                   _melonnpan_real_step(), _integration_real_step(), _snf_real_step(),
                   _marker_real_step("s_mb", "microbiome_marker")]
        out = run_validation_plan(results, top_n=100)
        assert out["statistics"]["status"] == "ok"
        assert out["ignored_steps"] == []
        per_mod = out["candidates"].groupby("module")["candidate"].count().to_dict()
        assert per_mod.get("integration_strategy") == 1
        assert per_mod.get("snf") == 2
        assert per_mod.get("microbiome_marker") == 4
        json.dumps(out["candidates"].to_dict(orient="records"), default=str)
