"""Contract tests for workflow template CRUD (/api/v1/workflows)."""
import os
import tempfile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError

from app.main import app
from app.models import User, WorkflowTemplate, migrate_workflow_template_ownership
from app.api.routes import workflows

VALID_PLAN = {
    "query": "test workflow",
    "steps": [
        {"id": "s1", "module": "data_validator", "params": {}, "depends_on": []},
        {"id": "s2", "module": "microbiome_pcoa", "params": {}, "depends_on": ["s1"]},
    ],
}


class TestWorkflowTemplates:
    def test_save_and_get_roundtrip(self, client):
        resp = client.post(
            "/api/v1/workflows",
            json={"name": "pcoa-demo", "description": "demo", "plan": VALID_PLAN,
                  "layout": [{"id": "s1", "x": 300, "y": 80}]},
        )
        assert resp.status_code == 200
        saved = resp.json()
        assert saved["n_steps"] == 2

        got = client.get(f"/api/v1/workflows/{saved['id']}")
        assert got.status_code == 200
        detail = got.json()
        assert detail["plan"]["steps"][1]["module"] == "microbiome_pcoa"
        assert detail["layout"][0]["x"] == 300

    def test_save_overwrites_by_name(self, client):
        client.post("/api/v1/workflows", json={"name": "dup", "plan": VALID_PLAN})
        bigger = {**VALID_PLAN, "steps": VALID_PLAN["steps"] + [
            {"id": "s3", "module": "permanova", "params": {}, "depends_on": ["s2"]}
        ]}
        client.post("/api/v1/workflows", json={"name": "dup", "plan": bigger})

        rows = client.get("/api/v1/workflows").json()
        dups = [r for r in rows if r["name"] == "dup"]
        assert len(dups) == 1
        assert dups[0]["n_steps"] == 3

    def test_save_rejects_unknown_module(self, client):
        bad = {"steps": [{"id": "s1", "module": "no_such_module_xyz", "depends_on": []}]}
        resp = client.post("/api/v1/workflows", json={"name": "bad", "plan": bad})
        assert resp.status_code == 422
        assert "no_such_module_xyz" in resp.json()["detail"]

    def test_save_rejects_dangling_dependency(self, client):
        bad = {"steps": [{"id": "s1", "module": "permanova", "depends_on": ["ghost"]}]}
        resp = client.post("/api/v1/workflows", json={"name": "dangling", "plan": bad})
        assert resp.status_code == 422
        assert "dangling" in resp.json()["detail"]

    def test_save_rejects_empty_plan(self, client):
        resp = client.post("/api/v1/workflows", json={"name": "empty", "plan": {"steps": []}})
        assert resp.status_code == 422

    def test_delete_and_missing(self, client):
        saved = client.post("/api/v1/workflows", json={"name": "to-delete", "plan": VALID_PLAN}).json()
        assert client.delete(f"/api/v1/workflows/{saved['id']}").status_code == 200
        assert client.get(f"/api/v1/workflows/{saved['id']}").status_code == 404
        assert client.delete(f"/api/v1/workflows/{saved['id']}").status_code == 404


class TestWorkflowOwnership:
    """A saved workflow belongs to the account that saved it. Before this,
    templates had no owner and names were unique across the whole database:
    any signed-in account could read, overwrite and delete any other's."""

    ALICE = User(id=9001, username="alice", role="student")
    BOB = User(id=9002, username="bob", role="student")
    ADMIN = User(id=9003, username="admin", role="admin")

    @pytest.fixture(autouse=True)
    def _clean_rows(self, db_session):
        db_session.query(WorkflowTemplate).delete()
        db_session.commit()
        yield
        db_session.query(WorkflowTemplate).delete()
        db_session.commit()

    def _as(self, user):
        app.dependency_overrides[workflows.get_request_user] = lambda: user

    def test_another_accounts_template_is_invisible(self, client):
        self._as(self.ALICE)
        saved = client.post("/api/v1/workflows", json={"name": "alpha", "plan": VALID_PLAN}).json()
        assert saved["shared"] is False

        self._as(self.BOB)
        assert [t["name"] for t in client.get("/api/v1/workflows").json()] == []
        assert client.get(f"/api/v1/workflows/{saved['id']}").status_code == 404
        assert client.delete(f"/api/v1/workflows/{saved['id']}").status_code == 404

    def test_the_owner_still_reads_and_deletes_it(self, client):
        self._as(self.ALICE)
        saved = client.post("/api/v1/workflows", json={"name": "alpha", "plan": VALID_PLAN}).json()
        assert client.get(f"/api/v1/workflows/{saved['id']}").status_code == 200
        assert client.delete(f"/api/v1/workflows/{saved['id']}").status_code == 200

    def test_the_same_name_in_two_accounts_is_two_templates(self, client):
        self._as(self.ALICE)
        a = client.post("/api/v1/workflows", json={"name": "pipeline", "plan": VALID_PLAN}).json()
        self._as(self.BOB)
        b = client.post("/api/v1/workflows", json={"name": "pipeline", "plan": VALID_PLAN}).json()
        assert a["id"] != b["id"]

        # Alice resaves her pipeline with a third step: Bob's is untouched.
        self._as(self.ALICE)
        client.post("/api/v1/workflows", json={"name": "pipeline", "plan": self._plan(3)})
        mine = [t for t in client.get("/api/v1/workflows").json() if t["name"] == "pipeline"]
        assert [(t["id"], t["n_steps"]) for t in mine] == [(a["id"], 3)]
        self._as(self.BOB)
        assert client.get(f"/api/v1/workflows/{b['id']}").json()["n_steps"] == 2

    def test_shared_templates_are_listed_for_everyone_but_only_an_admin_removes_them(self, client, db_session):
        db_session.add(WorkflowTemplate(name="classic", plan=VALID_PLAN))  # saved before templates had owners
        db_session.commit()

        for user in (self.ALICE, self.BOB):
            self._as(user)
            rows = client.get("/api/v1/workflows").json()
            assert [(t["name"], t["shared"]) for t in rows] == [("classic", True)]

        self._as(self.BOB)
        shared_id = client.get("/api/v1/workflows").json()[0]["id"]
        assert client.delete(f"/api/v1/workflows/{shared_id}").status_code == 403

        self._as(self.ADMIN)
        assert client.delete(f"/api/v1/workflows/{shared_id}").status_code == 200

    def test_saving_over_a_shared_name_makes_an_own_copy(self, client, db_session):
        db_session.add(WorkflowTemplate(name="classic", plan=VALID_PLAN))
        db_session.commit()

        self._as(self.ALICE)
        mine = client.post("/api/v1/workflows", json={"name": "classic", "plan": self._plan(3)}).json()
        assert mine["shared"] is False
        rows = sorted((t["shared"], t["n_steps"]) for t in client.get("/api/v1/workflows").json())
        assert rows == [(False, 3), (True, 2)]
        assert db_session.query(WorkflowTemplate).count() == 2

    def test_an_admin_sees_every_template(self, client):
        self._as(self.ALICE)
        client.post("/api/v1/workflows", json={"name": "alpha", "plan": VALID_PLAN})
        self._as(self.ADMIN)
        assert [t["name"] for t in client.get("/api/v1/workflows").json()] == ["alpha"]

    @staticmethod
    def _plan(n_steps):
        steps = VALID_PLAN["steps"]
        if n_steps == 3:
            steps = steps + [{"id": "s3", "module": "permanova", "params": {}, "depends_on": ["s2"]}]
        return {"query": "test workflow", "steps": steps}


class TestOwnershipMigration:
    def _legacy_engine(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        engine = create_engine(f"sqlite:///{path}")
        with engine.connect() as conn:
            conn.exec_driver_sql(
                """CREATE TABLE workflow_templates (
                    id VARCHAR(36) PRIMARY KEY,
                    name VARCHAR(255) NOT NULL UNIQUE,
                    description TEXT,
                    plan JSON NOT NULL,
                    layout JSON,
                    created_at DATETIME,
                    updated_at DATETIME)"""
            )
            conn.exec_driver_sql(
                "INSERT INTO workflow_templates (id, name, description, plan, layout) "
                "VALUES ('legacy-1', 'old pipeline', 'kept', '{\"steps\": [{\"id\": \"s1\"}]}', NULL)"
            )
            conn.commit()
        return engine, path

    def test_legacy_table_is_rebuilt_and_its_rows_kept(self):
        engine, path = self._legacy_engine()
        try:
            with engine.connect() as conn:
                assert migrate_workflow_template_ownership(conn) is True
                conn.commit()
                # idempotent: the second start finds the column and does nothing
                assert migrate_workflow_template_ownership(conn) is False

                cols = [r[1] for r in conn.exec_driver_sql("PRAGMA table_info(workflow_templates)")]
                assert "user_id" in cols
                row = conn.exec_driver_sql(
                    "SELECT id, name, description, plan, user_id FROM workflow_templates"
                ).fetchone()
                assert tuple(row) == ("legacy-1", "old pipeline", "kept", '{"steps": [{"id": "s1"}]}', None)
                # the global UNIQUE(name) is gone: two accounts may share a name
                conn.exec_driver_sql(
                    "INSERT INTO workflow_templates (id, name, plan, user_id) VALUES ('a', 'old pipeline', '{}', 1)"
                )
                conn.exec_driver_sql(
                    "INSERT INTO workflow_templates (id, name, plan, user_id) VALUES ('b', 'old pipeline', '{}', 2)"
                )
                conn.commit()
                with pytest.raises(IntegrityError):
                    conn.exec_driver_sql(
                        "INSERT INTO workflow_templates (id, name, plan, user_id) VALUES ('c', 'old pipeline', '{}', 1)"
                    )
        finally:
            engine.dispose()
            os.unlink(path)
