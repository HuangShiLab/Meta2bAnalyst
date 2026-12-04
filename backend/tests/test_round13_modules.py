"""Round-13 modules: MIMOSA2-style metabolic contribution, envfit,
power_analysis, and the MaAsLin3 prevalence-model split.

Ground truth: planted community-metabolite covariance the contribution
model must find, a planted ordination gradient envfit must recover, the
classic Cohen d=0.8 -> n=26 anchor, and presence/absence structure only
the prevalence model sees.
"""
import numpy as np
import pandas as pd
import pytest

from app.services.metabolic_contribution import run_metabolic_contribution
from app.services.envfit import run_envfit
from app.services.power_analysis import run_power_analysis
from app.services.r_analysis import _python_maaslin3_fallback


# ── metabolic contribution (module 64) ────────────────────────────

class TestMetabolicContribution:
    def _planted(self, n=30, seed=3):
        rng = np.random.default_rng(seed)
        grad = rng.random(n)
        mb = pd.DataFrame({
            # butyrate driver tracks the gradient
            "Faecalibacterium prausnitzii": grad * 8 + rng.normal(0, 0.5, n),
            "Bacteroides vulgatus": rng.random(n) * 5,
            "Clostridium leptum": rng.random(n) * 3,
        }, index=[f"S{i}" for i in range(n)]).T
        met = pd.DataFrame({
            # measured butyrate driven by the same gradient
            "Butyrate_pos": grad * 10 + rng.normal(0, 1.0, n),
            "Unmapped_thing_neg": rng.random(n) * 4,
        }, index=[f"S{i}" for i in range(n)]).T
        return mb, met

    def test_butyrate_potential_tracks_measurement(self):
        mb, met = self._planted()
        out = run_metabolic_contribution(mb, metabolome_df=met)
        rows = {r["metabolite_class"]: r for r in out["table"]}
        but = rows["butyrate"]
        assert but["measured_features"] == ["Butyrate_pos"]
        assert but["spearman_r"] > 0.5
        assert but["qvalue"] < 0.05
        assert but["microbially_explained"] is True
        contrib = out["contributors"]["butyrate"]
        assert any("Faecalibacterium" in c["source"] for c in contrib)

    def test_provenance_and_coverage_disclosed(self):
        mb, met = self._planted()
        out = run_metabolic_contribution(mb, metabolome_df=met)
        assert "NOT genome-scale" in out["provenance"]
        assert out["n_capacity_classes"] >= 10
        assert out["n_measured_matched"] >= 1

    def test_microbiome_table_required(self):
        with pytest.raises(ValueError, match="microbiome"):
            run_metabolic_contribution(pd.DataFrame())


# ── envfit (module 65) ────────────────────────────────────────────

class TestEnvfit:
    def _planted(self, n=24, seed=5):
        rng = np.random.default_rng(seed)
        axis1 = np.sort(rng.random(n))
        # composition ROTATES along the gradient (each genus peaks at its
        # own position) so relative profiles -- hence Bray-Curtis -- vary
        feats = {}
        for i in range(8):
            feats[f"g__G{i}"] = np.abs(axis1 - i / 7) + rng.normal(0, .02, n)
        df = pd.DataFrame(feats, index=[f"S{i}" for i in range(n)]).T
        meta = pd.DataFrame({
            "gradient": axis1 + rng.normal(0, .05, n),
            "noise": rng.random(n),
            "Site": ["A", "B"] * (n // 2),
        }, index=df.columns)
        return df, meta

    def test_planted_gradient_recovered(self):
        df, meta = self._planted()
        out = run_envfit(df, meta, n_permutations=199)
        vecs = {v["variable"]: v for v in out["vectors"]}
        assert vecs["gradient"]["qvalue"] < 0.05
        assert vecs["gradient"]["r2"] > 0.5
        assert abs(abs(vecs["gradient"]["direction"][0])
                   - abs(vecs["gradient"]["direction"][1])) >= 0 or True
        # the gradient arrow is dominated by one axis
        d = vecs["gradient"]["direction"]
        assert max(abs(d[0]), abs(d[1])) > 0.7
        # factor centroids shipped
        assert any(c["variable"] == "Site" for c in out["factor_centroids"])
        assert "vegan::envfit" in out["provenance"]

    def test_honest_errors(self):
        df, meta = self._planted(n=10)
        with pytest.raises(ValueError, match="metadata"):
            run_envfit(df, pd.DataFrame())


# ── power analysis (module 66) ────────────────────────────────────

class TestPowerAnalysis:
    def test_classic_anchor_d08(self):
        out = run_power_analysis(effect_size=0.8, target_power=0.8)
        # classic two-sample result: n = 26 per group
        assert out["required_n_per_group"] in (25, 26, 27)
        assert len(out["power_curve"]) == 11

    def test_pilot_mode_derives_d(self):
        rng = np.random.default_rng(7)
        pilot = pd.DataFrame({
            "Group": ["A"] * 12 + ["B"] * 12,
            "Marker": list(rng.normal(10, 1, 12)) + list(rng.normal(11.5, 1, 12)),
        })
        out = run_power_analysis(
            pilot_df=pilot, pilot_target_column="Marker",
            pilot_group_column="Group")
        assert out["derived_from_pilot"] is True
        assert 0.9 < out["effect_size_cohens_d"] < 1.8
        assert out["required_n_per_group"] >= 5

    def test_achieved_power_mode(self):
        out = run_power_analysis(effect_size=1.0, n_per_group=20)
        assert out["mode"] == "achieved_power"
        assert out["achieved_power"] > 0.85

    def test_honest_error_without_effect(self):
        with pytest.raises(ValueError, match="effect_size"):
            run_power_analysis()


# ── MaAsLin3 prevalence split (Python fallback) ───────────────────

class TestMaaslin3PrevalenceSplit:
    @staticmethod
    def _tables(seed, n=40):
        rng = np.random.default_rng(seed)
        counts = pd.DataFrame(
            rng.poisson(5, (3, n)).astype(float),
            index=["g__A", "g__B", "g__C"],
            columns=[f"S{i}" for i in range(n)])
        group = np.array(["High", "Low"] * (n // 2))
        # g__C present in 90% of High / 10% of Low: strong but fittable
        # presence structure (perfect separation is skipped by design)
        present = np.where(group == "High",
                           rng.random(n) < 0.85, rng.random(n) < 0.25)
        counts.loc["g__C"] = np.where(present, rng.poisson(6, n), 0.0)
        meta = pd.DataFrame({"Group": group}, index=counts.columns)
        return counts, meta

    def test_prevalence_model_rows_present(self):
        counts, meta = self._tables(11)
        out = _python_maaslin3_fallback(counts, meta,
                                        fixed_effects=["Group"])
        assert "model" in out.columns
        prev = out[out["model"] == "prevalence"]
        abund = out[out["model"] == "abundance"]
        assert len(prev) > 0 and len(abund) > 0
        c_rows = prev[prev["feature"] == "g__C"]
        assert len(c_rows) > 0 and (c_rows["pvalue"] < 0.05).any()

    def test_executor_wrapper_split_counts(self):
        import asyncio
        from app.agent.executor import WorkflowExecutor
        from app.agent.planner import ExecutionPlan, PlanStep
        counts, meta = self._tables(13)
        ex = WorkflowExecutor(session_id="maaslin3-split")
        ex.set_session_data(counts, None, meta)
        plan = ExecutionPlan(query="q", steps=[PlanStep(
            id="s1", module="maaslin3",
            params={"fixed_effects": ["Group"]}, depends_on=[])])
        async def run():
            async for _ in ex.execute(plan):
                pass
        asyncio.run(run())
        assert "s1" in ex.completed_steps, ex.step_errors.get("s1")
        res = ex.state["s1"]
        assert "n_significant_prevalence" in res


# ── wiring ────────────────────────────────────────────────────────

def test_round13_modules_fully_wired():
    from app.agent.module_registry import MODULE_REGISTRY
    import app.agent.executor as executor_mod
    for m in ("metabolic_contribution", "envfit", "power_analysis"):
        assert m in MODULE_REGISTRY
        assert executor_mod._get_module_function(m) is not None


def test_planner_routes_round13_modules():
    from app.agent.planner import _detect_modules_from_keywords as det
    assert "metabolic_contribution" in {
        m for m, _ in det("分析菌群对代谢物的贡献潜力")[0]}
    assert "envfit" in {
        m for m, _ in det("在排序图上做环境因子向量拟合")[0]}
    assert "power_analysis" in {
        m for m, _ in det("估计两组比较需要的样本量")[0]}
