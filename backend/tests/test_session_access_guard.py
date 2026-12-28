"""The auth gate's session rule also holds where the gate cannot see the
session: the agent endpoints carry the session id in their body."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.models import Session as SessionModel
from app.models import User
from app.services.auth import guard_session_access
from app.services.auth import hash_password


@pytest.fixture
def auth_on(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_REQUIRED", True)


@pytest.fixture
def private_session(db_session):
    """A session that belongs to alice and is not shared."""
    db_session.query(SessionModel).delete()
    db_session.query(User).delete()
    db_session.commit()
    alice = User(username="alice", password_hash=hash_password("pw"), role="student")
    bob = User(username="bob", password_hash=hash_password("pw"), role="student")
    db_session.add_all([alice, bob])
    db_session.flush()
    sess = SessionModel(name="alice's data", user_id=alice.id)
    db_session.add(sess)
    db_session.commit()
    return SimpleNamespace(alice=alice, bob=bob, session=sess)


def _request(user):
    return SimpleNamespace(state=SimpleNamespace(user=user))


class TestGuardRule:
    def test_another_accounts_private_session_is_refused(self, auth_on, db_session, private_session):
        with pytest.raises(HTTPException) as denied:
            guard_session_access(_request(private_session.bob), db_session, private_session.session.id)
        assert denied.value.status_code == 403

    def test_a_guest_cannot_use_a_private_session(self, auth_on, db_session, private_session):
        with pytest.raises(HTTPException) as denied:
            guard_session_access(_request(None), db_session, private_session.session.id)
        assert denied.value.status_code == 401

    def test_owner_admin_and_shared_sessions_pass(self, auth_on, db_session, private_session):
        sess = private_session.session
        guard_session_access(_request(private_session.alice), db_session, sess.id)
        admin = User(username="root", password_hash="x", role="admin")
        guard_session_access(_request(admin), db_session, sess.id)
        # an ownerless session is shared with every signed-in account
        sess.user_id = None
        db_session.commit()
        guard_session_access(_request(private_session.bob), db_session, sess.id)

    def test_unknown_ids_and_auth_off_are_left_to_the_route(self, auth_on, db_session, private_session):
        guard_session_access(_request(None), db_session, "no-such-session")
        settings.AUTH_REQUIRED = False
        try:
            guard_session_access(_request(None), db_session, private_session.session.id)
        finally:
            settings.AUTH_REQUIRED = True


class TestGuardThroughTheAgentRoutes:
    """Two signed-in accounts and a guest, through the real auth gate."""

    @pytest.fixture(autouse=True)
    def _gate_reads_the_test_database(self, monkeypatch, test_engine):
        # The gate opens its own session, outside the get_db override the
        # client fixture installs; point it at the test database too.
        import app.main as app_main

        monkeypatch.setattr(app_main, "SessionLocal", sessionmaker(bind=test_engine))

    def _token(self, client, username):
        resp = client.post("/api/v1/auth/login", json={"username": username, "password": "pw"})
        assert resp.status_code == 200
        return resp.json()["token"]

    def test_plan_execute_analyze_and_recommend_are_scoped_to_the_owner(self, auth_on, client, db_session, private_session):
        alice = {"Authorization": f"Bearer {self._token(client, 'alice')}"}
        bob = {"Authorization": f"Bearer {self._token(client, 'bob')}"}
        sid = private_session.session.id

        for path, body in [
            ("/api/v1/agent/plan", {"query": "alpha diversity by group", "session_id": sid, "use_llm": False}),
            ("/api/v1/agent/analyze", {"query": "alpha diversity", "session_id": sid, "use_llm": False}),
            ("/api/v1/agent/execute", {"query": "alpha diversity", "session_id": sid,
                                       "plan": {"steps": [{"id": "s1", "module": "microbiome_alpha",
                                                           "params": {}, "depends_on": []}]}}),
            ("/api/v1/agent/recommend", {"session_id": sid, "research_question": "which taxa differ?"}),
            ("/api/v1/agent/preview", {"session_id": sid,
                                       "plan": {"steps": [{"id": "s1", "module": "microbiome_alpha",
                                                           "params": {}, "depends_on": []}]}}),
        ]:
            assert client.post(path, json=body, headers=bob).status_code == 403, path
            assert client.post(path, json=body).status_code == 401, path
            # The owner gets past the gate: the empty session then fails in the route's own way (404/422), never 401/403.
            own = client.post(path, json=body, headers=alice)
            assert own.status_code not in (401, 403), (path, own.status_code, own.text[:200])
