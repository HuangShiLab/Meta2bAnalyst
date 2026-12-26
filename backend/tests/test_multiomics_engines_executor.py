"""The integration engines through the production executor.

Lives apart from ``test_multiomics_engines`` because it needs the executor
bindings and registry entries for ``diablo`` / ``spls`` / ``mofa``, which are
added by the protocol wave; the engine tests themselves run on the services.

sPLS has no approximation, so the plan below only completes where R mixOmics
is installed; the CI runner has no R, and there the same plan exercises the
other two outcomes instead.
"""
import json

import pytest

from tests.test_multiomics_engines import HAS_MIXOMICS, _layers, needs_mixomics


def _three_engine_plan():
    from app.agent.planner import ExecutionPlan, PlanStep

    return ExecutionPlan(query="diablo", estimated_time="", steps=[
        PlanStep(id="s1", module="diablo", params={"group_column": "Group", "n_components": 2,
                                                    "keep_x": "8", "keep_y": 6, "tune": "false"}),
        PlanStep(id="s2", module="spls", params={"n_components": 2, "keep_x": [8], "keep_y": [6]}),
        PlanStep(id="s3", module="mofa", params={"n_factors": 3, "group_column": "Group"}),
    ])


@needs_mixomics
@pytest.mark.asyncio
async def test_executor_diablo_spls_mofa_complete():
    from app.agent.executor import WorkflowExecutor

    mb, mt, md = _layers()
    ex = WorkflowExecutor(session_id="engines-diablo")
    ex.set_session_data(mb, mt, md)
    async for _ in ex.execute(_three_engine_plan()):
        pass
    results = {}
    for sid in ("s1", "s2", "s3"):
        assert sid in ex.completed_steps, ex.step_errors.get(sid)
        results[sid] = ex.get_result(sid)


@pytest.mark.skipif(HAS_MIXOMICS, reason="covers the path taken where R mixOmics is absent")
@pytest.mark.asyncio
async def test_executor_without_mixomics_spls_fails_and_the_others_say_what_ran():
    """The CI runner has no R. DIABLO and MOFA fall back to their disclosed
    approximations and complete; sPLS has none, so its step fails with the
    reason instead of running something else under the name."""
    from app.agent.executor import WorkflowExecutor

    mb, mt, md = _layers()
    ex = WorkflowExecutor(session_id="engines-no-mixomics")
    ex.set_session_data(mb, mt, md)
    async for _ in ex.execute(_three_engine_plan()):
        pass
    assert "s1" in ex.completed_steps, ex.step_errors.get("s1")
    assert "s3" in ex.completed_steps, ex.step_errors.get("s3")
    assert "s2" in ex.failed_steps and "s2" not in ex.completed_steps
    assert "mixOmics" in ex.step_errors["s2"]
    assert str(ex.get_result("s1").get("engine", "")).startswith("python-approx::")
