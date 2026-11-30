"""Executor numeric-outcome fallback tests (round 7).

plan-from-paper LLMs translate paper language ("the metabolite", "the
phenotype") into column names that do not exist in the session metadata.
The executor must fall back to a numeric outcome column -- disclosed via
param_corrections -- instead of failing the whole step.
"""
import numpy as np
import pandas as pd
import pytest

from app.agent.executor import WorkflowExecutor
from app.agent.planner import ExecutionPlan, PlanStep


def _make_data():
    rng = np.random.default_rng(7)
    n = 24
    samples = [f"S{i}" for i in range(n)]
    mb = pd.DataFrame(rng.poisson(10, (30, n)).astype(float),
                      index=[f"g__Genus{i}" for i in range(30)], columns=samples)
    met = pd.DataFrame(rng.lognormal(5, 0.5, (20, n)).astype(float),
                       index=[f"Met{i}" for i in range(20)], columns=samples)
    phenotype = 1.0 * mb.loc["g__Genus0"].values + rng.normal(0, 1, n)
    md = pd.DataFrame({
        "Host_ID": [f"H{i % 12}" for i in range(n)],
        "Group": ["High"] * 12 + ["Low"] * 12,
        "time_num": [0.0] * 12 + [14.0] * 12,
        "phenotype": phenotype,
    }, index=samples)
    return mb, met, md


async def _run(module, params, data):
    """Full-step run (used by the honesty test where the module's own error
    IS the assertion)."""
    mb, met, md = data
    ex = WorkflowExecutor(session_id="param-fallback")
    ex.set_session_data(mb, met, md)
    plan = ExecutionPlan(query="x", steps=[
        PlanStep(id="s1", module=module, params=params, depends_on=[])])
    events = [ev async for ev in ex.execute(plan)]
    last = [e for e in events if e.step_id == "s1"][-1]
    corrections = (last.payload or {}).get("param_corrections") or []
    return last, corrections


@pytest.fixture
def session_data():
    return _make_data()


def _normalize(module, params, data):
    """Unit-level: run only the parameter normalization (deterministic)."""
    mb, met, md = data
    ex = WorkflowExecutor(session_id="param-fallback")
    ex.set_session_data(mb, met, md)
    step = PlanStep(id="s1", module=module, params=dict(params), depends_on=[])
    kwargs = dict(step.params)
    if md is not None:
        kwargs["metadata_df"] = md
    if met is not None:
        kwargs["df2"] = met
    kwargs["df"] = mb
    corrections = ex._normalize_step_params(step, kwargs)
    return kwargs, corrections


def test_hallucinated_outcome_column_falls_back(session_data):
    kwargs, corr = _normalize(
        "bidirectional_mediation",
        {"outcome_column": "metabolite", "n_bootstrap": 50},  # LLM-invented name
        session_data)
    assert kwargs["outcome_column"] == "phenotype"
    fb = [c for c in corr if c["kind"] == "numeric_fallback"
          and c["parameter"] == "outcome_column"]
    assert fb and fb[0]["to"] == "phenotype", corr


def test_hallucinated_target_column_prefers_role_match(session_data):
    # "time_num" is numeric too; the fallback must pick the ROLE-matching
    # numeric column (phenotype), not just the first numeric one.
    kwargs, corr = _normalize(
        "gbdt_interaction",
        {"target_column": "the metabolite trait"},
        session_data)
    assert kwargs["target_column"] == "phenotype"
    fb = [c for c in corr if c["kind"] == "numeric_fallback"
          and c["parameter"] == "target_column"]
    assert fb and fb[0]["to"] == "phenotype", corr


def test_no_numeric_column_stays_honest(session_data):
    mb, met, _md = session_data
    md_categorical = pd.DataFrame({
        "Group": ["High"] * 12 + ["Low"] * 12,
        "Site": ["gut"] * 12 + ["oral"] * 12,
    }, index=_md.index)
    kwargs, corr = _normalize(
        "bidirectional_mediation",
        {"outcome_column": "metabolite"},
        (mb, met, md_categorical))
    # no numeric column exists: the invented name must survive untouched so
    # the module's own "column not found" error is the honest outcome
    assert kwargs["outcome_column"] == "metabolite"
    assert not [c for c in corr if c["parameter"] == "outcome_column"]
