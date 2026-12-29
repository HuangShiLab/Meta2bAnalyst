"""The executor previews its own corrections.

``/agent/preview`` shows, before anything runs, what ``/agent/execute`` will change in a plan and
which steps it will refuse on this session. Until this endpoint the interface showed column
resolutions only for playbooks, while the executor's corrections for natural-language and
paper-derived plans were recorded in the run's events and never shown.
"""
import numpy as np
import pandas as pd
import pytest

from app.agent import executor as ex
from app.agent.executor import WorkflowExecutor
from app.agent.planner import ExecutionPlan, PlanStep
from app.models import Session as SessionModel, User      # noqa: F401  (registers the tables the test engine creates)


def _data():
    samples = [f"S{i}" for i in range(10)]
    micro = pd.DataFrame(np.random.poisson(10, (20, 10)), index=[f"Genus{i}" for i in range(20)], columns=samples)
    meta = pd.DataFrame({"Timepoint": ["T4"] * 5 + ["T5"] * 5, "Subject": [f"P{i // 2}" for i in range(10)]}, index=samples)
    return micro, None, meta


def _plan(*steps):
    return ExecutionPlan(query="preview", estimated_time="1 min", steps=list(steps))


def _alpha(step_id="s1", group="timepoint"):
    return PlanStep(id=step_id, module="microbiome_alpha", params={"group_column": group})


from sqlalchemy.orm import sessionmaker


class TestPreviewCorrections:

    @pytest.fixture(autouse=True)
    def _gate_reads_the_test_database(self, monkeypatch, test_engine):
        # The HTTP auth gate opens its own session, outside the get_db override the
        # client fixture installs; point it at the test database too.
        import app.main as app_main

        monkeypatch.setattr(app_main, "SessionLocal", sessionmaker(bind=test_engine))

    @pytest.mark.asyncio
    async def test_the_preview_names_the_correction_the_run_makes(self):
        micro, _, meta = _data()
        executor = WorkflowExecutor()
        executor.set_session_data(micro, None, meta)
        preview = await executor.preview_corrections(_plan(_alpha()))
        assert preview["n_steps"] == 1 and preview["n_refused"] == 0 and preview["n_with_corrections"] == 1
        step = preview["steps"][0]
        assert step["corrections"] == [{"parameter": "group_column", "from": "timepoint", "to": "Timepoint",
                                        "kind": step["corrections"][0]["kind"]}]
        assert step["corrections"][0]["kind"].startswith("column_")

        events = [e async for e in executor.execute(_plan(_alpha()))]
        made = next(e for e in events if e.event_type == "step_complete").payload["param_corrections"]
        assert made == step["corrections"]

    @pytest.mark.asyncio
    async def test_the_preview_runs_no_module_and_keeps_no_state(self, monkeypatch):
        micro, _, meta = _data()
        executor = WorkflowExecutor()
        executor.set_session_data(micro, None, meta)

        def _never(name):
            def _fn(**kwargs):
                raise AssertionError(f"the preview ran module {name}")
            return _fn
        monkeypatch.setattr(ex, "_get_module_function", _never)
        preview = await executor.preview_corrections(_plan(_alpha()))
        assert preview["n_refused"] == 0
        assert executor.state == {} and not executor.completed_steps and executor._step_norm_kwargs == {}

    @pytest.mark.asyncio
    async def test_the_preview_names_the_steps_the_session_will_refuse(self):
        micro, _, meta = _data()
        executor = WorkflowExecutor()
        executor.set_session_data(micro, None, meta)
        preview = await executor.preview_corrections(_plan(
            _alpha("s1", "obesity"),                                   # a grouping column the metadata lacks
            PlanStep(id="s2", module="metabolome_pca", params={}),    # a layer the session lacks
            PlanStep(id="s3", module="no_such_module", params={}),    # not a module
            _alpha("s4"),                                              # fine
        ))
        by_id = {s["step"]: s for s in preview["steps"]}
        assert "obesity" in by_id["s1"]["refusal"] and "Timepoint" in by_id["s1"]["refusal"]
        assert by_id["s2"]["refusal"] and "metabolome" in by_id["s2"]["refusal"].lower()
        assert by_id["s3"]["refusal"].startswith("ValueError")
        assert by_id["s4"]["refusal"] is None and by_id["s4"]["corrections"]
        assert preview["n_refused"] == 3 and preview["n_steps"] == 4
        assert "repair" in preview["not_previewed"]

    @pytest.mark.asyncio
    async def test_without_metadata_no_column_is_predicted(self):
        micro, _, _ = _data()
        executor = WorkflowExecutor()
        executor.set_session_data(micro, None, None)
        preview = await executor.preview_corrections(_plan(_alpha(group="obesity")))
        # nothing to resolve against: the module, not the preview, says what happens
        assert preview["steps"][0]["refusal"] is None and preview["steps"][0]["corrections"] == []

    @pytest.mark.asyncio
    async def test_the_run_refuses_what_the_preview_foresees_and_runs_no_module(self, monkeypatch):
        # until 2026-12-29 the run passed a grouping column the metadata lacks to the module, which ran
        # without its groups while the interface had said the step would be refused
        micro, _, meta = _data()
        executor = WorkflowExecutor()
        executor.set_session_data(micro, None, meta)
        preview = await executor.preview_corrections(_plan(_alpha("s1", "obesity")))
        foreseen = preview["steps"][0]["refusal"]
        assert "obesity" in foreseen

        def _never(name):
            def _fn(**kwargs):
                raise AssertionError(f"the run called module {name} for a step it was to refuse")
            return _fn
        monkeypatch.setattr(ex, "_get_module_function", _never)
        events = [e async for e in executor.execute(_plan(_alpha("s1", "obesity")))]
        err = next(e for e in events if e.event_type == "step_error")
        assert err.payload["error"] == foreseen
        assert err.payload["repair_attempted"] is False
        assert not any(e.event_type == "step_complete" for e in events)
        assert "s1" in executor.failed_steps

    @pytest.mark.asyncio
    async def test_a_step_whose_columns_the_session_holds_still_runs_after_the_check(self):
        micro, _, meta = _data()
        executor = WorkflowExecutor()
        executor.set_session_data(micro, None, meta)
        preview = await executor.preview_corrections(_plan(_alpha("s1")))
        assert preview["n_refused"] == 0
        events = [e async for e in executor.execute(_plan(_alpha("s1")))]
        assert any(e.event_type == "step_complete" for e in events), [e.event_type for e in events]

    def test_endpoint_previews_a_plan_for_its_session(self, monkeypatch, client, db_session):
        import io
        from app.config import settings
        from app.services.auth import hash_password

        monkeypatch.setattr(settings, "AUTH_REQUIRED", True)

        db_session.query(SessionModel).delete()
        db_session.query(User).delete()
        db_session.commit()
        user = User(username="preview_user", password_hash=hash_password("pw"), role="student")
        db_session.add(user)
        db_session.flush()
        sess = SessionModel(name="preview", user_id=user.id)
        db_session.add(sess)
        db_session.commit()
        sid = sess.id
        token = client.post("/api/v1/auth/login", json={"username": "preview_user", "password": "pw"}).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        feat = "sample,Genus1,Genus2\n" + "\n".join(f"S{i},{i + 1},{10 - i}" for i in range(6)) + "\n"
        meta = "sample,Timepoint\n" + "\n".join(f"S{i},{'T1' if i < 3 else 'T2'}" for i in range(6)) + "\n"
        for ftype, name, text in (("microbiome", "feat.csv", feat), ("metadata", "meta.csv", meta)):
            up = client.post(f"/api/v1/sessions/{sid}/upload", data={"file_type": ftype},
                             files={"file": (name, io.BytesIO(text.encode()), "text/csv")}, headers=headers)
            assert up.status_code in (200, 201, 202), up.text[:200]
        body = {"session_id": sid, "plan": {"steps": [{"id": "s1", "module": "microbiome_alpha", "depends_on": [],
                                                       "params": {"group_column": "timepoint"}},
                                                      {"id": "s2", "module": "metabolome_pca", "depends_on": [], "params": {}}]}}
        resp = client.post("/api/v1/agent/preview", json=body, headers=headers)
        assert resp.status_code == 200, resp.text[:300]
        got = resp.json()
        assert got["n_steps"] == 2 and got["n_refused"] == 1
        assert [c["to"] for c in got["steps"][0]["corrections"]] == ["Timepoint"]
        assert got["steps"][1]["refusal"]
        # without a token the preview is refused like every agent endpoint
        assert client.post("/api/v1/agent/preview", json=body).status_code == 401
