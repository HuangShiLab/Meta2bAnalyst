"""Round-12 P1 modules: metabolite class enrichment, differential
prevalence, enterotype JSD/auto-k/assignment protocol, and the LLM-usage
billing endpoint.

Ground truth: planted structure the statistics must recover (a bile-acid
enrichment exact to the hypergeometric, a presence/absence gap only the
prevalence test can see, three planted enterotypes), plus honest-refusal
guards and provenance disclosure.
"""
import asyncio
import json

import numpy as np
import pandas as pd
import pytest
from scipy.spatial.distance import jensenshannon

from app.services.metabolite_enrichment import (
    classify_metabolite, run_metabolite_class_enrichment,
)
from app.services.differential_prevalence import run_differential_prevalence


# ── metabolite class annotation + enrichment ───────────────────────

class TestClassifier:
    def test_common_families(self):
        assert classify_metabolite("Taurocholic.Acid.3.sulfate_pos") == "Bile acids"
        assert classify_metabolite("L.Palmitoyl.carnitine_neg") == "Acylcarnitines"
        assert classify_metabolite("Ala.Ala_neg") == "Dipeptides and tripeptides"
        assert classify_metabolite("Leu_neg") == "Amino acids"
        assert classify_metabolite("Cortisol_pos") == "Steroids"
        assert classify_metabolite(
            "Indole.3.propionate_pos") == "Tryptophan metabolites"
        assert classify_metabolite("Adonitol_pos") == "Sugar alcohols"
        assert classify_metabolite(
            "Pantothenic.Acid_TSQ") == "Vitamins and vitamin-like"

    def test_unknown_stays_none(self):
        assert classify_metabolite("zzz_unknown_pos") is None


class TestEnrichment:
    def _fixture(self):
        decoys = [f"Feature{i}_pos" for i in range(40)]
        known_bg = (["Glucose_pos", "Fructose_pos", "Leu_neg", "Ile_neg",
                     "Adonitol_pos", "Cortisol_neg", "Adenosine_pos",
                     "Indole.3.propionate_pos", "Ala.Gln_pos", "Sorbitol_pos"]
                    + ["Taurocholic.Acid_pos", "Deoxycholic.Acid_neg",
                       "Glycocholic.Acid_pos", "Lithocholic.Acid_neg",
                       "Ursodeoxycholic.Acid_pos"])
        sig = ["Taurocholic.Acid_pos", "Deoxycholic.Acid_neg",
               "Glycocholic.Acid_pos", "Lithocholic.Acid_neg",
               "Ursodeoxycholic.Acid_pos", "Feature3_pos"]
        return sig, decoys + known_bg

    def test_planted_bile_acid_enrichment_exact(self):
        sig, bg = self._fixture()
        out = run_metabolite_class_enrichment(sig, background_features=bg)
        top = out["enrichment_table"][0]
        assert top["class"] == "Bile acids"
        assert top["significant_in_class"] == 5
        # N=15 mapped, M=5, K=5, k=5 -> 1/C(15,5) = 1/3003
        assert abs(top["pvalue"] - 1 / 3003) < 1e-9
        assert top["qvalue"] < 0.05
        # coverage disclosed, unmapped never hidden
        cov = out["annotation_coverage"]
        assert cov["significant_mapped"] == 5
        assert cov["significant_total"] == 6
        assert out["n_unmapped_significant"] == 1
        assert "rule-based" in out["provenance"]

    def test_annotation_override_wins(self):
        sig, bg = self._fixture()
        out = run_metabolite_class_enrichment(
            sig, background_features=bg,
            annotation={"Feature3_pos": "Curated class",
                        **{f"Feature{i}_pos": "Curated class"
                           for i in range(40)}})
        assert any(r["class"] == "Curated class"
                   for r in out["enrichment_table"])

    def test_honest_refusal_on_low_coverage(self):
        with pytest.raises(ValueError, match="classifiable"):
            run_metabolite_class_enrichment(
                ["zzz1_pos", "zzz2_pos"],
                background_features=[f"zzz{i}_pos" for i in range(30)])

    def test_empty_significant_refused(self):
        with pytest.raises(ValueError, match="no significant"):
            run_metabolite_class_enrichment([], background_features=["Leu_neg"])


# ── differential prevalence ────────────────────────────────────────

def _prev_meta(n=60, seed=0):
    rng = np.random.default_rng(seed)
    meta = pd.DataFrame({
        "Group": ["CRC"] * (n // 2) + ["HC"] * (n // 2),
    }, index=[f"S{i}" for i in range(n)])
    feats = {}
    # feature present in 90% of CRC, 10% of HC -> strong positive diff
    crc = (rng.random(n // 2) < 0.9)
    hc = (rng.random(n // 2) < 0.1)
    feats["gap_bug"] = np.concatenate([crc, hc]).astype(float) * 5.0
    # noise feature: same prevalence everywhere
    feats["flat_bug"] = (rng.random(n) < 0.5).astype(float) * 3.0
    # absent everywhere -> excluded
    feats["ghost_bug"] = np.zeros(n)
    df = pd.DataFrame(feats, index=meta.index).T
    return df, meta


class TestDifferentialPrevalence:
    def test_planted_gap_recovered(self):
        df, meta = _prev_meta()
        out = run_differential_prevalence(df, meta, group_column="Group")
        rows = {r["feature"]: r for r in out["table"]}
        gap = rows["gap_bug"]
        assert gap["qvalue"] < 0.05 and gap["significant"]
        assert gap["diff"] > 0.3
        assert gap["higher_in"] == "CRC"
        flat = rows["flat_bug"]
        assert not flat["significant"]
        assert "ghost_bug" not in rows
        assert out["n_excluded_absent"] == 1
        assert "NOT the R DiPPER" in out["provenance"]

    def test_honest_errors(self):
        df, meta = _prev_meta(20)
        meta.loc[:, "Group"] = "one"
        with pytest.raises(ValueError, match="2 group levels"):
            run_differential_prevalence(df, meta, group_column="Group")
        with pytest.raises(ValueError, match="not found in metadata"):
            run_differential_prevalence(df, meta, group_column="nope")

    def test_executor_dispatch_microbiome_layer(self):
        from app.agent.executor import WorkflowExecutor
        from app.agent.planner import ExecutionPlan, PlanStep
        df, meta = _prev_meta()
        ex = WorkflowExecutor(session_id="prev-dispatch")
        ex.set_session_data(df, None, meta)
        plan = ExecutionPlan(query="q", steps=[PlanStep(
            id="s1", module="differential_prevalence",
            params={"group_column": "Group"}, depends_on=[])])
        async def run():
            async for _ in ex.execute(plan):
                pass
        asyncio.run(run())
        assert "s1" in ex.completed_steps, ex.step_errors.get("s1")
        assert ex.state["s1"]["n_features_tested"] == 2


# ── enterotype: JSD + auto-k + assignment protocol ─────────────────

class TestEnterotypeEnhancements:
    @staticmethod
    def _planted_df(n_per=20, seed=1):
        """Three enterotypes: each driven by its own genus block."""
        rng = np.random.default_rng(seed)
        profiles = []
        for t in range(3):
            base = np.array([0.05] * 15)
            base[t * 5:(t + 1) * 5] = 2.0
            for _ in range(n_per):
                profiles.append(base + rng.normal(0, 0.15, 15))
        df = pd.DataFrame(np.maximum(profiles, 0),
                          index=[f"S{i}" for i in range(3 * n_per)],
                          columns=[f"g__G{i}" for i in range(15)])
        return df

    def test_jsd_matches_scipy(self):
        from app.services.enterotype import _compute_jsd
        rng = np.random.default_rng(0)
        X = rng.random((6, 12))
        D = _compute_jsd(X)
        for i in range(6):
            for j in range(6):
                ref = jensenshannon(X[i] / X[i].sum(), X[j] / X[j].sum(),
                                    base=np.e)
                assert abs(D[i, j] - ref) < 1e-9

    def test_auto_k_and_assignment_protocol(self):
        from app.services.enterotype import run_enterotype
        df = self._planted_df()
        out = run_enterotype(df, n_clusters="auto", distance_metric="jsd")
        stats = out["statistics"]
        assert stats["n_clusters"] == 3
        assert "k_selection" in stats
        assert stats["k_selection"]["selected_k"] == 3
        proto = out["assignment_protocol"]
        assert proto is not None
        assert proto["agreement_pct"] >= 80
        assert set(proto["medoids"]) == {"enterotype_1", "enterotype_2",
                                         "enterotype_3"}
        medoid_feats = {k: set(v["top_features"]) for k, v in
                        proto["medoids"].items()}
        # each medoid is dominated by its own driving block
        blocks = [{f"g__G{i}" for i in range(b * 5, (b + 1) * 5)}
                  for b in range(3)]
        for feats in medoid_feats.values():
            assert any(len(feats & b) >= 3 for b in blocks)

    def test_explicit_k_still_works_with_jsd(self):
        from app.services.enterotype import run_enterotype
        df = self._planted_df(n_per=10)
        out = run_enterotype(df, n_clusters=3, distance_metric="jsd")
        assert out["statistics"]["distance_metric"] == "jsd"
        assert out["assignment_protocol"]["agreement_pct"] >= 80

    def test_variance_explained_is_against_the_whole_inertia(self):
        """The retained axes' share of every positive eigenvalue, not of their own sum: two axes were
        reported as 100% of the variance on every table with more than two positive axes."""
        from app.services.enterotype import _compute_distance_matrix, run_enterotype
        df = self._planted_df()
        pct = run_enterotype(df, n_clusters=3, distance_metric="jsd")["statistics"]["variance_explained_pct"]
        D = _compute_distance_matrix(df.values, metric="jsd")
        n = D.shape[0]
        H = np.eye(n) - np.ones((n, n)) / n
        eig = np.linalg.eigvalsh(-0.5 * H @ (D ** 2) @ H)
        positive = np.sort(eig[eig > 1e-10])[::-1]
        assert sum(pct) < 100 - 1e-6
        np.testing.assert_allclose(pct, 100 * positive[:len(pct)] / positive.sum(), rtol=1e-6)


# ── LLM usage billing endpoint ─────────────────────────────────────

class TestLlmUsageEndpoint:
    def test_records_month_filter_and_user_field(self, tmp_path, monkeypatch):
        from app.services import llm_client

        log = tmp_path / "llm_usage.jsonl"
        rows = [
            {"ts": "2026-12-01T10:00:00", "tag": "plan_from_paper",
             "user_id": "student01", "total_tokens": 8000,
             "prompt_tokens": 7000, "completion_tokens": 1000},
            {"ts": "2026-12-02T10:00:00", "tag": "interpret_narrative",
             "user_id": None, "total_tokens": 2000,
             "prompt_tokens": 1500, "completion_tokens": 500},
        ]
        log.write_text("\n".join(json.dumps(r) for r in rows))
        import app.config as cfg
        monkeypatch.setattr(cfg.settings, "LOG_DIR", str(tmp_path),
                            raising=False)
        recs = llm_client.get_usage_records(months=3)
        assert len(recs) == 2
        assert recs[0]["user_id"] == "student01"

    def test_endpoint_aggregates_by_month_tag_user(self, monkeypatch):
        from app.api.routes import agent as agent_routes
        monkeypatch.setattr(
            "app.services.llm_client.get_usage_records",
            lambda months: [
                {"ts": "2026-12-01T10:00:00", "tag": "plan_from_paper",
                 "user_id": "student01", "total_tokens": 8000,
                 "prompt_tokens": 7000, "completion_tokens": 1000},
                {"ts": "2026-12-02T11:00:00", "tag": "plan_from_paper",
                 "user_id": "student01", "total_tokens": 4000,
                 "prompt_tokens": 3500, "completion_tokens": 500},
                {"ts": "2026-12-03T11:00:00", "tag": "interpret_narrative",
                 "user_id": None, "total_tokens": 2000,
                 "prompt_tokens": 1500, "completion_tokens": 500},
            ])
        out = asyncio.run(agent_routes.llm_usage(months=3))
        dec = out["months"]["2026-12"]
        assert dec["calls"] == 3 and dec["total_tokens"] == 14000
        assert dec["by_tag"]["plan_from_paper"]["calls"] == 2
        assert dec["by_user"]["student01"]["total_tokens"] == 12000
        assert dec["by_user"]["(anonymous)"]["calls"] == 1

    def test_user_contextvar_roundtrip(self):
        from app.services.llm_client import reset_llm_user, set_llm_user
        tok = set_llm_user("teacher01")
        from app.services.llm_client import _llm_user_var
        assert _llm_user_var.get() == "teacher01"
        reset_llm_user(tok)
        assert _llm_user_var.get() is None


# ── registry wiring (三件套) ────────────────────────────────────────

def test_new_modules_are_fully_wired():
    from app.agent.module_registry import MODULE_REGISTRY
    import app.agent.executor as executor_mod
    for m in ("metabolite_class_enrichment", "differential_prevalence"):
        assert m in MODULE_REGISTRY
        # force dispatch-table build then assert the entry exists
        assert executor_mod._get_module_function(m) is not None


def test_planner_routes_new_modules():
    from app.agent.planner import _detect_modules_from_keywords as det
    names = {m for m, _ in det("对显著代谢物做化学类别富集分析")[0]}
    assert "metabolite_class_enrichment" in names
    names = {m for m, _ in det("比较两组菌群的差异患病率")[0]}
    assert "differential_prevalence" in names
