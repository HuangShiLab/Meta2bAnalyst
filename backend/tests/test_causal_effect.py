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


class TestTreatmentLevels:
    """A treatment column with a third level (IR / IS / Unknown on the iPOP
    example), a misspelt reference, and a numeric 0 / 1 column."""

    @staticmethod
    def _three_levels():
        meta, _ = _make_data()
        rng = np.random.default_rng(3)
        meta.loc[rng.choice(meta.index, 40, replace=False), "Group"] = "Unknown"
        return meta

    def test_a_third_level_refuses_and_names_the_way_out(self):
        meta = self._three_levels()
        with pytest.raises(ValueError, match=r"treatment_column needs exactly 2 levels, got \['Unknown', 'control', 'treated'\].*"
                                             r"reference_level=\"control\", treated_level=\"treated\""):
            run_causal_effect(meta, treatment_column="Group", outcome_column="outcome")

    def test_two_named_levels_are_compared_and_the_rest_counted(self):
        meta = self._three_levels()
        out = run_causal_effect(meta, treatment_column="Group", outcome_column="outcome",
                                reference_level="control", treated_level="treated")
        assert (out["estimate"]["reference_level"], out["estimate"]["treated_level"]) == ("control", "treated")
        assert out["weights"]["n_excluded_other_levels"] == 40
        assert out["weights"]["n"] == 260
        assert any("40 sample(s) whose 'Group' is neither control nor treated were left out" in a
                   for a in out["assumptions"])
        assert abs(out["estimate"]["ate"] - TAU) < 0.3, out["estimate"]

    def test_a_misspelt_reference_refuses_instead_of_flipping(self):
        meta, _ = _make_data()
        with pytest.raises(ValueError, match=r"treatment level\(s\) \['controll'\] are not in the treatment column; its levels are \['control', 'treated'\]"):
            run_causal_effect(meta, treatment_column="Group", outcome_column="outcome", reference_level="controll")

    def test_a_numeric_zero_one_column_is_encoded(self):
        meta, _ = _make_data()
        meta["Group"] = (meta["Group"] == "treated").astype(int)
        out = run_causal_effect(meta, treatment_column="Group", outcome_column="outcome")
        assert (out["estimate"]["reference_level"], out["estimate"]["treated_level"]) == ("0", "1")
        assert out["weights"]["n"] == len(meta) and abs(out["estimate"]["ate"] - TAU) < 0.3, out["estimate"]

    def test_the_agent_module_takes_the_case_group_spelling(self):
        from app.agent.executor import _get_module_function

        meta = self._three_levels()
        run = _get_module_function("causal_effect")
        out = run(metadata_df=meta, treatment_column="Group", outcome_column="outcome",
                  reference_level="control", case_group="treated")
        assert out["estimate"]["treated_level"] == "treated" and out["weights"]["n_excluded_other_levels"] == 40

    def test_a_case_group_of_another_column_is_not_borrowed_as_the_treated_level(self):
        # an iPOP-style plan: treatment IR_IS (IR / IS / Unknown) beside case_group "Non-healthy",
        # which is a level of the Group column -- not of the treatment column
        from app.agent.executor import _get_module_function

        meta = self._three_levels()
        meta["IR_IS"] = ["IR"] * 100 + ["IS"] * 100 + ["Unknown"] * 100
        run = _get_module_function("causal_effect")
        with pytest.raises(ValueError, match=r"treatment_column needs exactly 2 levels, got \['IR', 'IS', 'Unknown'\]"):
            run(metadata_df=meta, treatment_column="IR_IS", outcome_column="outcome", reference_level="IS",
                case_group="Non-healthy")
        out = run(metadata_df=meta, treatment_column="IR_IS", outcome_column="outcome", reference_level="IS",
                  case_group="IR")
        assert out["estimate"]["treated_level"] == "IR" and out["weights"]["n_excluded_other_levels"] == 100
