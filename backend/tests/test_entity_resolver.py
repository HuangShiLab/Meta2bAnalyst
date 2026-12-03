"""Entity-resolution layer tests (round 10, MetaboT borrow #1).

Ground truth: the failure classes we actually observed in live plan runs --
LLM-hallucinated column names ("metabolite", "age_years"), near-miss
spellings, and paper-flavoured group levels ("controls") -- must resolve
deterministically to the real session entities, with the method disclosed;
ambiguous names must stay unresolved rather than guess.
"""
import pandas as pd
import pytest

from app.agent.entity_resolver import (
    Resolution, resolve_column, resolve_group_level,
)
from app.agent.executor import WorkflowExecutor, _snap_column_name
from app.agent.planner import ExecutionPlan, PlanStep

COLS = ["SampleID", "Group", "Timepoint", "Age", "BMI", "MICS_score",
        "Disease_status"]


# ── resolve_column: cascade tiers ──────────────────────────────────

class TestResolveColumn:

    def test_exact_passthrough(self):
        assert resolve_column("Group", COLS) == Resolution("Group", "exact", 1.0)

    def test_normalized_case_and_separators(self):
        assert resolve_column("mics score", COLS).name == "MICS_score"
        assert resolve_column("MICS-SCORE", COLS).name == "MICS_score"
        assert resolve_column("bmi", COLS).name == "BMI"

    def test_synonym_role_match(self):
        res = resolve_column("diagnosis", COLS,
                             synonyms=("group", "condition", "diagnosis"))
        assert res.name == "Group" and res.method == "synonym"

    def test_token_subset_with_generic_decoration(self):
        # LLM decorates a real column: "age_years" is Age + generic token
        res = resolve_column("age_years", COLS)
        assert res.name == "Age" and res.method == "subset"
        res = resolve_column("bmi_value", COLS)
        assert res.name == "BMI"

    def test_subset_ambiguity_refuses(self):
        # "age_status_group" is explainable by BOTH Age_status and Age_group
        # (each a real column plus generic decoration) -> no auto-correction
        cols = ["Age_status", "Age_group", "Timepoint"]
        assert resolve_column("age_status_group", cols) is None
        # the un-decorated forms still resolve
        assert resolve_column("age_status_value", cols).name == "Age_status"

    def test_fuzzy_typo(self):
        res = resolve_column("MICS_scor", COLS)
        assert res.name == "MICS_score" and res.method == "fuzzy"
        res = resolve_column("Timepiont", COLS)
        assert res.name == "Timepoint"

    def test_fuzzy_ambiguity_refuses(self):
        # two candidates of similar shape: no guess
        cols = ["GroupA", "GroupB"]
        assert resolve_column("GroupC", cols) is None

    def test_fuzzy_respects_numeric_constraint(self):
        # the subset hit must satisfy the numeric constraint too
        res = resolve_column("bmi_value", COLS, numeric_columns=["Age", "BMI"])
        assert res.name == "BMI" and res.method == "subset"

    def test_numeric_constraint_blocks_non_numeric_fuzzy_hit(self):
        # only a non-numeric fuzzy hit exists -> constrained call refuses
        unconstrained = resolve_column("disease_stat", COLS)
        assert unconstrained is not None
        assert resolve_column("disease_stat", COLS, numeric_columns=[]) is None

    def test_no_match_returns_none(self):
        assert resolve_column("zzz_qqq", COLS) is None
        assert resolve_column("", COLS) is None
        assert resolve_column(None, COLS) is None


# ── resolve_group_level ────────────────────────────────────────────

class TestResolveGroupLevel:

    def test_levels(self):
        levels = ["Control", "Treated"]
        assert resolve_group_level("Control", levels).method == "exact"
        assert resolve_group_level("control", levels).name == "Control"
        # paper language "controls" is Control + generic plural decoration
        res = resolve_group_level("controls", levels)
        assert res.name == "Control" and res.method == "subset"
        res = resolve_group_level("contro1", levels)
        assert res.name == "Control" and res.method == "fuzzy"

    def test_level_ambiguity_refuses(self):
        assert resolve_group_level("Treat", ["Control", "Treated_2w",
                                             "Treated_4w"]) is None


# ── executor integration ───────────────────────────────────────────

def _meta(n=40):
    import numpy as np
    rng = np.random.default_rng(7)
    return pd.DataFrame({
        "SampleID": [f"S{i}" for i in range(n)],
        "Group": rng.choice(["Control", "Treated"], size=n),
        "Age": rng.normal(40, 10, n).round(1),
        "BMI": rng.normal(24, 3, n).round(1),
        "Timepoint": rng.choice([0, 14], size=n),
    })


def _normalize(module, params, meta=None):
    """Run the executor's param normalization in isolation; returns
    (corrected_kwargs, correction_records)."""
    ex = WorkflowExecutor(session_id="er-unit")
    ex.set_session_data(None, None, meta if meta is not None else _meta())
    kwargs = dict(params)
    corrections = ex._normalize_step_params(
        PlanStep(id="s1", module=module, params=params), kwargs)
    return kwargs, corrections


class TestNormalizeIntegration:

    def test_hallucinated_group_column_fuzzy(self):
        kwargs, corr = _normalize("dysbiosis_index",
                                  {"group_column": "Gruop",
                                   "reference_group": "controls"})
        assert kwargs["group_column"] == "Group"
        assert kwargs["reference_group"] == "Control"
        kinds = {c["parameter"]: c["kind"] for c in corr}
        assert kinds["group_column"] == "column_fuzzy"
        assert kinds["reference_group"] == "level_subset"

    def test_outcome_subset_before_role_guess(self):
        kwargs, corr = _normalize("gbdt_interaction",
                                  {"target_column": "age_years"})
        # "age_years" -> Age by the name the caller typed, NOT the
        # numeric_fallback role guess (which would pick BMI here: it is
        # the first numeric column after... order-dependent)
        assert kwargs["target_column"] == "Age"
        assert any(c["kind"] == "column_subset" and c["parameter"] == "target_column"
                   for c in corr)

    def test_outcome_numeric_fallback_still_last_resort(self):
        kwargs, corr = _normalize("gbdt_interaction",
                                  {"target_column": "the metabolite"})
        # pure paper language snaps nowhere -> role-guessed numeric column
        assert kwargs["target_column"] in ("Age", "BMI")
        assert any(c["kind"] == "numeric_fallback" for c in corr)

    def test_causal_reference_level_not_aliased_away(self):
        """Regression: _PARAM_ALIASES used to rewrite reference_level ->
        reference_group globally; causal_effect's REAL parameter is
        reference_level, so its intent was silently dropped (the service
        would then reject/ignore the unknown reference_group kwarg)."""
        kwargs, corr = _normalize("causal_effect",
                                  {"treatment_column": "Gruop",
                                   "outcome_column": "outcome",
                                   "reference_level": "Treated",
                                   "covariate_columns": ["age", "BMI"]})
        assert "reference_group" not in kwargs
        assert kwargs["reference_level"] == "Treated"
        assert kwargs["treatment_column"] == "Group"
        assert "Age" in kwargs["covariate_columns"]

    def test_causal_end_to_end_honours_reference_level(self):
        """Full pipeline: corrected params must reach the service -- the
        returned treated_level proves reference_level was not aliased away."""
        import asyncio
        import numpy as np
        rng = np.random.default_rng(11)
        n = 120
        meta = pd.DataFrame({
            "Group": rng.choice(["Control", "Treated"], size=n),
            "Age": rng.normal(40, 10, n).round(1),
            "BMI": rng.normal(24, 3, n).round(1),
            "outcome": rng.normal(0, 1, n),
        })
        ex = WorkflowExecutor(session_id="er-e2e")
        ex.set_session_data(None, None, meta)
        plan = ExecutionPlan(query="q", steps=[PlanStep(
            id="s1", module="causal_effect",
            params={"treatment_column": "Gruop", "outcome_column": "outcome",
                    "reference_level": "Treated",
                    "covariate_columns": ["age", "BMI"]})])
        async def run():
            async for _ in ex.execute(plan):
                pass
        asyncio.run(run())
        assert "s1" in ex.completed_steps, ex.step_errors.get("s1")
        est = ex.state["s1"]["estimate"]
        assert est["treated_level"] == "Control"   # reference honoured

    def test_snap_wrapper_still_works(self):
        assert _snap_column_name("gruop", COLS) == "Group"
        assert _snap_column_name("Group", COLS) == "Group"
        assert _snap_column_name("nope", COLS) is None
