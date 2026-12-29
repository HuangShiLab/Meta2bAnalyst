"""One-shot repair loop + pre-confirm cost estimate tests (round 11).

Repair loop ground truth (MetaboT's construction-error vs data-absence
distinction): a step dying on a *naming* error ("column 'zzz' not found")
gets exactly one deterministic repair -- the offending params drop to the
module's own defaults, disclosed as param_repairs. Data absence and
statistical preconditions stay honest failures, and a failed repair is
labelled as a data limitation rather than a naming problem.
"""
import asyncio
import json

import pandas as pd
import pytest

import app.agent.executor as executor_mod
from app.agent.executor import WorkflowExecutor
from app.agent.module_registry import MODULE_REGISTRY, ModuleSpec
from app.agent.planner import ExecutionPlan, PlanStep

FAKE = "zz_repair_fake_module"


@pytest.fixture()
def fake_module():
    """Register a throwaway module whose behaviour the tests control."""
    calls = []

    def run(metadata_df=None, reference_group=None, group_column=None,
            covariate_columns=None, **kw):
        calls.append({"reference_group": reference_group,
                      "group_column": group_column,
                      "covariate_columns": list(covariate_columns or [])})
        if group_column is not None and group_column not in (
                metadata_df.columns if metadata_df is not None else []):
            raise ValueError(f"column '{group_column}' not found in metadata")
        if reference_group is not None and metadata_df is not None \
                and group_column in metadata_df.columns \
                and reference_group not in set(metadata_df[group_column]):
            raise ValueError(f"level '{reference_group}' not found")
        return {"status": "ok", "reference_group": reference_group}

    MODULE_REGISTRY[FAKE] = ModuleSpec(
        name=FAKE, description="repair-loop test double",
        category="individual_omics",
        input_requirements={"metadata": "optional"},
        parameters={}, output_spec={})
    executor_mod._MODULE_FUNCTIONS[FAKE] = run
    yield run, calls
    MODULE_REGISTRY.pop(FAKE, None)
    executor_mod._MODULE_FUNCTIONS.pop(FAKE, None)


def _meta():
    return pd.DataFrame({"Group": ["A", "B"] * 10, "Age": range(20)})


def _run_plan(params):
    ex = WorkflowExecutor(session_id="repair-test")
    ex.set_session_data(None, None, _meta())
    plan = ExecutionPlan(query="q", steps=[
        PlanStep(id="s1", module=FAKE, params=params, depends_on=[])])
    events = []

    async def go():
        async for ev in ex.execute(plan):
            events.append(ev)
    asyncio.run(go())
    return ex, events


class TestRepairLoop:

    def test_reference_level_error_repaired_by_drop(self, fake_module):
        run, calls = fake_module
        ex, events = _run_plan({"group_column": "Group",
                                "reference_group": "zzz"})
        # first attempt with the bad level, retry on module default
        assert [c["reference_group"] for c in calls] == ["zzz", None]
        assert "s1" in ex.completed_steps, ex.step_errors.get("s1")
        complete = next(e for e in events if e.event_type == "step_complete")
        repairs = complete.payload["param_repairs"]
        assert repairs == [{"parameter": "reference_group", "from": "zzz",
                            "to": "(module default)", "kind": "repair_drop"}]

    def test_grouping_column_stays_honest_failure(self, fake_module):
        """A missing GROUPING column defines the question, so the step fails
        honestly naming the column, never silently regrouped by the repair
        loop. Since the run applies the preview's rule, the step is refused
        before any module is called: five steps of two paper plans had run
        without their groups because the module tolerated the missing column."""
        run, calls = fake_module
        ex, events = _run_plan({"group_column": "insulin_resistance"})
        assert "s1" in ex.failed_steps
        assert len(calls) == 0  # refused by the executor's own check: no module run, no retry
        err = next(e for e in events if e.event_type == "step_error")
        assert "insulin_resistance" in err.payload["error"]
        assert "not found" in err.payload["error"]
        assert err.payload["repair_attempted"] is False

    def test_a_covariate_the_session_holds_is_kept_when_the_error_lists_it(self, fake_module):
        """A module's error names the missing covariate and, as available, columns the
        plan also names. The retry removes what the session lacks and keeps the rest
        (the live retry measurement of 2026-12-29 found a present covariate dropped)."""
        _run, calls = fake_module

        def run2(metadata_df=None, reference_group=None, group_column=None, covariate_columns=None, **kw):
            calls.append({"covariate_columns": list(covariate_columns or [])})
            if "zzz" in (covariate_columns or []):
                raise ValueError("covariate(s) ['zzz'] not found in the metadata columns ['Group', 'Age']; "
                                 "adjustment set must be explicit")
            return {"status": "ok"}

        executor_mod._MODULE_FUNCTIONS[FAKE] = run2
        ex, events = _run_plan({"group_column": "Group", "covariate_columns": ["age", "zzz"]})
        assert "s1" in ex.completed_steps, ex.step_errors.get("s1")
        # the executor first snaps 'age' to the column 'Age'; the retry then removes 'zzz' and keeps 'Age'
        assert [c["covariate_columns"] for c in calls] == [["Age", "zzz"], ["Age"]]
        repairs = next(e for e in events if e.event_type == "step_complete").payload["param_repairs"]
        assert repairs == [{"parameter": "covariate_columns", "from": "Age, zzz", "to": "Age",
                            "kind": "repair_filter", "note": "dropped: zzz"}]

    def test_a_reference_level_the_column_holds_is_not_dropped(self, fake_module):
        """An error that names the reference level only because it lists the levels the
        column has does not drop it: the step fails honestly, once."""
        _run, calls = fake_module

        def run2(metadata_df=None, reference_group=None, group_column=None, covariate_columns=None, **kw):
            calls.append({"reference_group": reference_group})
            raise ValueError(f"case group 'C' not found in {group_column}. Available levels: ['A', 'B']; "
                             f"reference '{reference_group}' is one of them")

        executor_mod._MODULE_FUNCTIONS[FAKE] = run2
        ex, events = _run_plan({"group_column": "Group", "reference_group": "B"})
        assert "s1" in ex.failed_steps
        assert len(calls) == 1
        err = next(e for e in events if e.event_type == "step_error")
        assert err.payload["repair_attempted"] is False

    def test_list_param_filtered_not_dropped(self, fake_module):
        run, _calls = fake_module

        def run_list(metadata_df=None, covariate_columns=None, **kw):
            bad = [c for c in (covariate_columns or [])
                   if c not in metadata_df.columns]
            if bad:
                raise ValueError(f"column '{bad[0]}' not found in metadata")
            return {"status": "ok"}

        executor_mod._MODULE_FUNCTIONS[FAKE] = run_list
        try:
            ex, events = _run_plan({"covariate_columns": ["Age", "nope"]})
            assert "s1" in ex.completed_steps, ex.step_errors.get("s1")
            repairs = next(e for e in events
                           if e.event_type == "step_complete").payload["param_repairs"]
            assert repairs[0]["kind"] == "repair_filter"
            assert "Age" in repairs[0]["to"] and "nope" not in repairs[0]["to"]
        finally:
            executor_mod._MODULE_FUNCTIONS[FAKE] = run

    def test_data_absence_is_not_repaired(self, fake_module):
        run, _ = fake_module

        def run_absence(**kw):
            raise ValueError("cross-module step needs a metabolome table")
        executor_mod._MODULE_FUNCTIONS[FAKE] = run_absence
        try:
            ex, events = _run_plan({"group_column": "Group"})
            assert "s1" in ex.failed_steps
            err = next(e for e in events if e.event_type == "step_error")
            assert err.payload["repair_attempted"] is False
            assert "param_repairs" not in err.payload
        finally:
            executor_mod._MODULE_FUNCTIONS[FAKE] = run

    def test_failed_repair_disclosed_as_data_limitation(self, fake_module):
        run, _ = fake_module

        def run_always_bad(metadata_df=None, group_column=None,
                           reference_group=None, **kw):
            # the named level fails; the module's own default is missing too
            level = reference_group or "DAY365"
            raise ValueError(f"level '{level}' not found")
        executor_mod._MODULE_FUNCTIONS[FAKE] = run_always_bad
        try:
            ex, events = _run_plan({"group_column": "Group",
                                    "reference_group": "zzz"})
            assert "s1" in ex.failed_steps
            err = next(e for e in events if e.event_type == "step_error")
            assert err.payload["repair_attempted"] is True
            assert "data limitation" in err.payload["repair_note"]
        finally:
            executor_mod._MODULE_FUNCTIONS[FAKE] = run

    def test_case_level_and_site_stay_honest_failures(self, fake_module):
        """The retry changes only a reference level or a covariate list. A case
        level or a named site defines the comparison itself: dropped, the
        module would compare other groups (dysbiosis_index: another reference
        distribution) or other sites (gbdt_interaction: the first two sites in
        sorted order), which is another question answered and reported as the
        one that was asked. These fail honestly, like a grouping column."""
        run, calls = fake_module

        def run_case(metadata_df=None, case_group=None, site_a=None,
                     site_b=None, **kw):
            calls.append({"case_group": case_group, "site_a": site_a})
            for label, value in (("level", case_group), ("site", site_a),
                                 ("site", site_b)):
                if value is not None:
                    raise ValueError(f"{label} '{value}' not found")
            return {"status": "ok"}

        executor_mod._MODULE_FUNCTIONS[FAKE] = run_case
        try:
            for params in ({"case_group": "zzz"}, {"site_a": "plaque"},
                           {"site_b": "molars"}):
                calls.clear()
                ex, events = _run_plan(params)
                assert "s1" in ex.failed_steps, params
                assert len(calls) == 1, params  # no retry
                err = next(e for e in events if e.event_type == "step_error")
                assert err.payload["repair_attempted"] is False, params
                assert "param_repairs" not in err.payload, params
        finally:
            executor_mod._MODULE_FUNCTIONS[FAKE] = run

    def test_retry_touches_only_a_reference_level_or_a_covariate_list(self):
        """The two lists are the whole scope of the retry (the manuscript's
        "a reference level or a covariate list"); a grouping, outcome or
        treatment column, a case level or a site appears in neither."""
        assert WorkflowExecutor._SAFE_DEFAULT_PARAMS == ("reference_group",)
        assert set(WorkflowExecutor._SAFE_LIST_PARAMS) == {
            "covariate_columns", "fixed_effects", "covariates",
            "biological_covariates", "random_effects"}

    def test_no_blind_retry_when_error_names_nothing(self, fake_module):
        run, calls = fake_module

        def run_unnamed(metadata_df=None, group_column=None,
                        reference_group=None, **kw):
            calls.append({"reference_group": reference_group})
            if reference_group == "zzz":
                raise ValueError("something is not found somewhere")  # no entity
            return {"status": "ok"}
        executor_mod._MODULE_FUNCTIONS[FAKE] = run_unnamed
        try:
            ex, _ = _run_plan({"group_column": "Group",
                               "reference_group": "zzz"})
            assert "s1" in ex.failed_steps
            assert len(calls) == 1  # no retry
        finally:
            executor_mod._MODULE_FUNCTIONS[FAKE] = run


class TestUsageSummaryAndClip:

    def test_get_usage_summary_aggregates(self, tmp_path, monkeypatch):
        from app.services import llm_client

        log = tmp_path / "llm_usage.jsonl"
        rows = [
            {"tag": "plan_from_paper", "total_tokens": 8000, "elapsed_s": 9.0},
            {"tag": "plan_from_paper", "total_tokens": 4000, "elapsed_s": 3.0},
            {"tag": "write_paper_polish", "total_tokens": 1000, "elapsed_s": 2.0},
        ]
        log.write_text("\n".join(json.dumps(r) for r in rows))

        class S:
            LOG_DIR = str(tmp_path)
        monkeypatch.setattr(llm_client, "_USAGE_CACHE",
                            {"mtime": None, "summary": None})
        monkeypatch.setattr("app.config.settings", S(), raising=False)
        # the helper imports settings inside the function; patch LOG_DIR attr
        import app.config as cfg
        monkeypatch.setattr(cfg.settings, "LOG_DIR", str(tmp_path),
                            raising=False)
        summary = llm_client.get_usage_summary()
        assert summary["total_calls"] == 3
        assert summary["total_tokens"] == 13000
        assert summary["by_tag"]["plan_from_paper"]["avg_tokens"] == 6000
        assert summary["by_tag"]["write_paper_polish"]["calls"] == 1

    def test_clip_prompt_text(self):
        from app.services.llm_client import clip_prompt_text
        short = "x" * 100
        assert clip_prompt_text(short) == (short, False)
        long_text = "A" * 30_000
        clipped, did = clip_prompt_text(long_text, max_chars=1000)
        assert did is True
        assert "TRUNCATED" in clipped
        assert clipped.startswith("A") and clipped.endswith("A")

    def test_cost_estimate_shape(self):
        from app.api.routes.agent import _llm_cost_estimate
        est = _llm_cost_estimate()
        assert est["execute"] == 0
        assert "note" in est and "measured_from_n_calls" in est
