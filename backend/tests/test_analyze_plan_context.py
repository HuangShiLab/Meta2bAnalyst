"""The one-shot analyze endpoint plans with the session's metadata table.

The plan endpoint gives the planner the session's metadata; the one-shot endpoint did not, so a plan made
through it fell back to the demo dataset's grouping default ('Visit') on any session whose metadata holds no
such column, the design-aware adjustments never fired, and the executor refused the step for naming a column
the session does not hold (the AGP 2018 case of the sample-data acceptance).
"""
import asyncio
from contextlib import suppress
from types import SimpleNamespace

import pandas as pd

from app.api.routes import agent as agent_routes
from app.api.routes import analysis as analysis_routes
from app.models import DataFile
from app.models import Session as SessionModel


class _Captured(Exception):
    pass


def test_one_shot_plan_receives_the_sessions_metadata(monkeypatch, db_session):
    seen = {}

    class Planner:
        async def plan(self, query, context=None):
            seen["context"] = dict(context or {})
            raise _Captured()

    db_session.add(SessionModel(id="s-oneshot", name="one-shot context"))
    db_session.add(DataFile(session_id="s-oneshot", file_type="metadata", file_path="/tmp/meta.tsv", original_name="meta.tsv"))
    db_session.commit()
    monkeypatch.setattr(agent_routes, "get_planner", lambda use_llm: Planner())
    monkeypatch.setattr(analysis_routes, "get_metadata_df",
                        lambda session_id, db: pd.DataFrame({"age_cat": ["30s", "40s"]}))
    request = agent_routes.AnalyzeRequest(query="alpha diversity", session_id="s-oneshot", use_llm=False, generate_report=False)
    http_request = SimpleNamespace(client=SimpleNamespace(host="testclient"), headers={}, state=SimpleNamespace(user=None))
    with suppress(Exception):     # what the route does after planning is not under test here
        asyncio.run(agent_routes.analyze_one_shot(request, http_request, db=db_session))
    metadata = seen["context"].get("metadata")
    assert isinstance(metadata, pd.DataFrame) and "age_cat" in metadata.columns
