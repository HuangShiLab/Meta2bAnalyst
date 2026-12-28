"""Every frame of the execution stream must be JSON the browser can parse.

A step's statistics can hold NaN (an ANOVA table leaves F and p empty on its
residual rows). json.dumps wrote it as a bare NaN token; the page's JSON.parse
rejects that and dropped the event, so the step never completed on screen and
its statistics and figure never appeared.
"""
import json
import math

import numpy as np

from app.agent.executor import ExecutionEvent
from app.api.routes.agent import _sse_line


def _strict(frame: str):
    """Parse like a browser: NaN and Infinity are not JSON."""
    def refuse(constant):
        raise ValueError(f"non-JSON constant {constant}")

    return json.loads(frame[len("data: "):], parse_constant=refuse)


class TestSseLine:
    def test_non_finite_numbers_go_out_as_null(self):
        frame = _sse_line({"event_type": "step_complete", "step_id": "s1", "payload": {
            "statistics": {"F": float("nan"), "p": np.float64("inf"), "r": np.float32("-inf"),
                           "table": [{"F": math.nan, "Pr(>F)": math.nan}]}}})
        assert frame.startswith("data: ") and frame.endswith("\n\n")
        event = _strict(frame)
        assert event["payload"]["statistics"] == {
            "F": None, "p": None, "r": None, "table": [{"F": None, "Pr(>F)": None}]}

    def test_numpy_scalars_become_json_numbers(self):
        event = _strict(_sse_line({"payload": {"n": np.int64(3), "flag": np.bool_(True), "arr": np.arange(2)}}))
        assert event["payload"] == {"n": 3, "flag": True, "arr": [0, 1]}

    def test_finite_payloads_are_unchanged(self):
        payload = {"module": "permanova", "summary": {"statistics": {"pvalue": 0.001, "n": 999}},
                   "plot": {"data": [{"x": [1.5, 2.5], "y": [0.1, 0.2]}]}}
        assert _strict(_sse_line({"event_type": "step_complete", "payload": payload}))["payload"] == payload

    def test_the_error_frame_is_strict_json_too(self):
        event = _strict(_sse_line({"event_type": "error", "payload": {"error": "No plan or query provided"}}))
        assert event == {"event_type": "error", "payload": {"error": "No plan or query provided"}}


def test_the_execution_stream_carries_strict_json(client, monkeypatch):
    import app.api.routes.agent as agent_routes

    class NaNStatisticsExecutor:
        def __init__(self, session_id):
            pass

        def set_session_data(self, *args):
            pass

        async def execute(self, plan):
            yield ExecutionEvent(event_type="plan_accepted", payload={"plan": {"n_steps": len(plan.steps)}})
            yield ExecutionEvent(event_type="step_complete", step_id="s1", payload={
                "module": "permanova_strata",
                "summary": {"statistics": {"aov_table": [{"term": "Group", "F": 3.9, "Pr(>F)": 1.0},
                                                          {"term": "Residual", "F": math.nan, "Pr(>F)": math.nan}]}}})
            yield ExecutionEvent(event_type="complete", payload={"results": {"s1": "completed"}})

    monkeypatch.setattr(agent_routes, "WorkflowExecutor", NaNStatisticsExecutor)
    monkeypatch.setattr(agent_routes, "_load_session_data", lambda session_id, db: (None, None, None))

    resp = client.post("/api/v1/agent/execute", json={
        "session_id": "any", "query": "strict frames",
        "plan": {"steps": [{"id": "s1", "module": "data_validator", "params": {}, "depends_on": []}]},
    })
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    frames = [line for line in resp.text.split("\n\n") if line.startswith("data: ")]
    assert len(frames) == 3
    events = [_strict(frame) for frame in frames]
    assert [e["event_type"] for e in events] == ["plan_accepted", "step_complete", "complete"]
    rows = events[1]["payload"]["summary"]["statistics"]["aov_table"]
    assert rows[0] == {"term": "Group", "F": 3.9, "Pr(>F)": 1.0}
    assert rows[1] == {"term": "Residual", "F": None, "Pr(>F)": None}
