"""Causal effect (IPTW backend) service tests.

Ground truth: a planted linear SCM with a strong confounder. The naive
difference inherits confounding bias; the IPTW estimate recovers the true
tau, the weighted balance improves, and longitudinal (subject-clustered)
tables run through the same interface.
"""
import numpy as np
import pandas as pd
import pytest

from app.services.causal_effect import run_causal_effect

TAU = 2.0


def _make_data(n=300, seed=42, longitudinal=False):
    rng = np.random.default_rng(seed)
    x1 = rng.normal(0, 1, n)
    x2 = rng.normal(0, 1, n)
    x3_cat = rng.choice(["dietA", "dietB"], size=n, p=[0.6, 0.4])
    ps = 1 / (1 + np.exp(-(0.9 * x1 - 0.6 * x2 + 0.4 * (x3_cat == "dietB"))))
    a = rng.random(n) < ps
    y = TAU * a + 1.5 * x1 + 1.0 * x2 + rng.normal(0, 1, n)
    meta = pd.DataFrame({
        "Group": np.where(a, "treated", "control"),
        "Age": x1 * 10 + 40,
        "Diet": x3_cat,
        "MICS_score": x2 * 5 + 20,
        "outcome": y,
    })
    subject = None
    if longitudinal:
        # 150 subjects x 2 repeated measures sharing the outcome structure
        meta["Host_ID"] = [f"H{i % (n // 2)}" for i in range(n)]
        meta["time_num"] = [0.0] * (n // 2) + [14.0] * (n // 2)
        subject = "Host_ID"
    return meta, subject


class TestCausalEffect:

    def test_planted_ate_recovered(self):
        meta, _ = _make_data()
        out = run_causal_effect(meta, treatment_column="Group",
                                outcome_column="outcome")
        est = out["estimate"]
        assert abs(est["ate"] - TAU) < 0.3, est
        assert est["ci95"][0] < TAU < est["ci95"][1]
        assert est["pvalue"] < 0.01

    def test_confounding_bias_removed_vs_naive(self):
        meta, _ = _make_data()
        naive = (meta[meta.Group == "treated"].outcome.mean()
                 - meta[meta.Group == "control"].outcome.mean())
        out = run_causal_effect(meta, treatment_column="Group",
                                outcome_column="outcome")
        err_iptw = abs(out["estimate"]["ate"] - TAU)
        err_naive = abs(naive - TAU)
        assert err_iptw < err_naive, (err_iptw, err_naive)

    def test_balance_improves_and_diagnostics_ship(self):
        meta, _ = _make_data()
        out = run_causal_effect(meta, treatment_column="Group",
                                outcome_column="outcome")
        rows = out["balance_table"]
        before = np.mean([abs(r["smd_before"]) for r in rows])
        after = np.mean([abs(r["smd_after"]) for r in rows])
        assert after < before, (before, after)
        # strong confounders land in the table and are disclosed
        assert any("Age" in r["covariate"] for r in rows)
        assert out["weights"]["ess_overall"] > 100
        assert out["weights"]["n_truncated"] >= 0
        # the four disclosure assumptions are mandatory
        assert len(out["assumptions"]) >= 4
        assert "Ignorability" in out["assumptions"][0]
        assert out["plot_data"] is not None

    def test_longitudinal_clustered_path(self):
        meta, subject = _make_data(n=300, longitudinal=True)
        out = run_causal_effect(meta, treatment_column="Group",
                                outcome_column="outcome",
                                subject_column=subject)
        assert abs(out["estimate"]["ate"] - TAU) < 0.4
        assert any("subject-clustered" in a
                   for a in out["assumptions"] + [out["estimate"]["outcome_model_note"]])
        assert any("Longitudinal pooling" in a for a in out["assumptions"])

    def test_honest_errors(self):
        meta, _ = _make_data(n=60)
        meta.loc[:, "Group"] = "single"
        with pytest.raises(ValueError, match="exactly 2 levels"):
            run_causal_effect(meta, "Group", "outcome")
        meta2, _ = _make_data(n=60)
        meta2.loc[:, "fake"] = 1.0
        with pytest.raises(ValueError, match="not found"):
            run_causal_effect(meta2, "Group", "nope")
        with pytest.raises(ValueError, match="not found"):
            run_causal_effect(meta2, "Group", "outcome", covariate_columns=["nope"])
        # too few complete samples
        small, _ = _make_data(n=15)
        with pytest.raises(ValueError, match="complete samples"):
            run_causal_effect(small, "Group", "outcome")

    def test_explicit_covariates_and_reference(self):
        meta, _ = _make_data()
        out = run_causal_effect(meta, treatment_column="Group",
                                outcome_column="outcome",
                                covariate_columns=["Age", "MICS_score", "Diet"],
                                reference_level="treated")
        est = out["estimate"]
        assert est["treated_level"] == "control"  # reference honoured
        assert abs(est["ate"] + TAU) < 0.4  # sign flips with reference


@pytest.mark.asyncio
async def test_agent_dispatch_without_microbiome_table():
    """causal_effect needs only metadata; the executor passes no df for
    metadata-only modules, so the dispatch must not require it (round-7
    real-data run caught this)."""
    from app.agent.executor import WorkflowExecutor
    from app.agent.planner import ExecutionPlan, PlanStep

    meta, _ = _make_data(n=120)
    ex = WorkflowExecutor(session_id="causal-dispatch")
    ex.set_session_data(None, None, meta)
    plan = ExecutionPlan(query="q", steps=[PlanStep(
        id="s1", module="causal_effect",
        params={"treatment_column": "Group", "outcome_column": "outcome",
                "covariate_columns": ["Age", "MICS_score"]},
        depends_on=[])])
    last = None
    async for ev in ex.execute(plan):
        if ev.step_id == "s1":
            last = ev
    assert last is not None and last.event_type == "step_complete"
