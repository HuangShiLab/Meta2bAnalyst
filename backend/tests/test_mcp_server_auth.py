"""The MCP endpoint sits outside /api/, so the platform's auth gate never sees
it; it carries its own. Before that it was open to anyone who could reach the
site, and every tool ran as administrator."""
import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

import app.database as database
import app.mcp_server as mcp_server
from app.config import settings
from app.models import User
from app.services.auth import create_token, hash_password


@pytest.fixture
def app_db(monkeypatch, test_engine):
    # The MCP server reaches accounts through the application's session factory
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=test_engine))


@pytest.fixture
def auth_on(monkeypatch, app_db):
    monkeypatch.setattr(settings, "AUTH_REQUIRED", True)
    monkeypatch.setattr(settings, "MCP_ACCESS_TOKEN", "deploy-secret")


@pytest.fixture
def student(db_session):
    db_session.query(User).delete()
    db_session.commit()
    user = User(username="stu", password_hash=hash_password("pw"), role="student")
    db_session.add(user)
    db_session.commit()
    return user


class TestAdmission:
    def test_no_token_is_refused(self, auth_on):
        with pytest.raises(HTTPException) as denied:
            mcp_server._admit(None)
        assert denied.value.status_code == 401
        assert "Authorization" in denied.value.detail

    def test_deployment_token_runs_as_the_service_identity(self, auth_on):
        assert mcp_server._admit("deploy-secret") is None

    def test_a_users_own_token_is_passed_through(self, auth_on, student):
        token = create_token(student)
        assert mcp_server._admit(token) == token

    def test_unknown_expired_or_disabled_accounts_are_refused(self, auth_on, student, db_session):
        with pytest.raises(HTTPException):
            mcp_server._admit("not-a-token")
        token = create_token(student)
        # A token outlives the account's good standing only until it is used.
        student.is_active = False
        db_session.commit()
        with pytest.raises(HTTPException):
            mcp_server._admit(token)

    def test_without_a_deployment_token_only_user_tokens_enter(self, auth_on, monkeypatch):
        monkeypatch.setattr(settings, "MCP_ACCESS_TOKEN", "")
        with pytest.raises(HTTPException):
            mcp_server._admit("deploy-secret")


class TestLoopbackIdentity:
    @pytest.mark.asyncio
    async def test_tools_call_the_api_as_the_calling_account(self):
        reset = mcp_server._caller_token.set("caller-token")
        try:
            async with mcp_server._client() as c:
                assert c.headers["Authorization"] == "Bearer caller-token"
        finally:
            mcp_server._caller_token.reset(reset)

    @pytest.mark.asyncio
    async def test_without_a_caller_the_service_identity_is_used(self, app_db):
        async with mcp_server._client() as c:
            assert c.headers["Authorization"].startswith("Bearer ")
            assert c.headers["Authorization"] != "Bearer None"


def _scope(token=None):
    headers = [(b"authorization", f"Bearer {token}".encode())] if token else []
    return {"type": "http", "headers": headers, "method": "POST", "path": "/mcp/"}


async def _pass_through(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"entered"})


async def _drive(middleware, scope):
    messages = []

    async def send(message):
        messages.append(message)

    await middleware(scope, None, send)
    return messages


class TestMiddleware:
    @pytest.mark.asyncio
    async def test_without_a_token_the_request_is_refused_before_the_tools(self, auth_on):
        messages = await _drive(mcp_server.MCPAuthMiddleware(_pass_through), _scope())
        assert messages[0]["status"] == 401
        assert b"Authorization" in messages[1]["body"]

    @pytest.mark.asyncio
    async def test_with_the_deployment_token_it_enters_as_the_service_identity(self, auth_on):
        seen = {}

        async def app(scope, receive, send):
            seen["caller"] = mcp_server._caller_token.get()
            await _pass_through(scope, receive, send)

        messages = await _drive(mcp_server.MCPAuthMiddleware(app), _scope("deploy-secret"))
        assert messages[0]["status"] == 200
        assert seen["caller"] is None
        assert mcp_server._caller_token.get() is None  # reset after the request

    @pytest.mark.asyncio
    async def test_with_a_users_token_it_enters_as_that_user(self, auth_on, student):
        seen = {}

        async def app(scope, receive, send):
            seen["caller"] = mcp_server._caller_token.get()
            await _pass_through(scope, receive, send)

        token = create_token(student)
        messages = await _drive(mcp_server.MCPAuthMiddleware(app), _scope(token))
        assert messages[0]["status"] == 200
        assert seen["caller"] == token

    @pytest.mark.asyncio
    async def test_with_accounts_off_everything_passes(self, monkeypatch):
        monkeypatch.setattr(settings, "AUTH_REQUIRED", False)
        messages = await _drive(mcp_server.MCPAuthMiddleware(_pass_through), _scope())
        assert messages[0]["status"] == 200

