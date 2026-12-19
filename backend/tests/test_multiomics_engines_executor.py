"""The integration engines through the production executor.

Lives apart from ``test_multiomics_engines`` because it needs the executor
bindings and registry entries for ``diablo`` / ``spls`` / ``mofa``, which are
added by the protocol wave; the engine tests themselves run on the services.
"""
import json

import pytest

from tests.test_multiomics_engines import _layers


@pytest.mark.asyncio
async def test_executor_diablo_spls_mofa_complete():
    from app.agent.executor import WorkflowExecutor
    from app.agent.planner import ExecutionPlan, PlanStep

    mb, mt, md = _layers()
    ex = WorkflowExecutor(session_id="engines-diablo")
    ex.set_session_data(mb, mt, md)
    plan = ExecutionPlan(query="diablo", estimated_time="", steps=[
        PlanStep(id="s1", module="diablo", params={"group_column": "Group", "n_components": 2,
                                                    "keep_x": "8", "keep_y": 6, "tune": "false"}),
        PlanStep(id="s2", module="spls", params={"n_components": 2, "keep_x": [8], "keep_y": [6]}),
        PlanStep(id="s3", module="mofa", params={"n_factors": 3, "group_column": "Group"}),
    ])
    results = {}
    async for _ in ex.execute(plan):
        pass
    for sid in ("s1", "s2", "s3"):
        assert sid in ex.completed_steps, ex.step_errors.get(sid)
        results[sid] = ex.get_result(sid)
