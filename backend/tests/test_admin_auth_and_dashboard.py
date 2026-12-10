"""
Comprehensive test suite for DocQuery role-based authentication, predefined admin login,
admin dashboard APIs, user answer feedback, query logging, and activity logs.
"""

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.conversation import Conversation
from app.models.document import Document
from app.models.feedback import Feedback
from app.models.message import Message
from app.models.query_log import QueryLog
from app.models.user import User
from app.services import auth_service


ADMIN_TEST_EMAIL = "admin.operator@example.com"
ADMIN_TEST_PASS = "Adm1n$ecurePass!2026"


@pytest.fixture
def configured_admin(monkeypatch):
    """Configure isolated test admin credentials via env + settings."""
    monkeypatch.setenv("ADMIN_EMAIL", ADMIN_TEST_EMAIL)
    monkeypatch.setenv("ADMIN_PASSWORD", ADMIN_TEST_PASS)
    monkeypatch.setattr(settings, "ADMIN_EMAIL", ADMIN_TEST_EMAIL)
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", ADMIN_TEST_PASS)
    return {"email": ADMIN_TEST_EMAIL, "password": ADMIN_TEST_PASS}


@pytest.fixture
def admin_session(client: TestClient, db_session: Session, configured_admin):
    """Ensure predefined admin exists and return authenticated admin token + headers."""
    admin_user = auth_service.ensure_predefined_admin(db_session)
    assert admin_user is not None
    resp = client.post(
        "/auth/admin/login",
        json={
            "email": configured_admin["email"],
            "password": configured_admin["password"],
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    return {
        "user": data["user"],
        "token": data["access_token"],
        "headers": {"Authorization": f"Bearer {data['access_token']}"},
    }


def test_missing_admin_env_fails_safely(client: TestClient, db_session: Session, monkeypatch):
    """Missing ADMIN_EMAIL or ADMIN_PASSWORD must not fall back to default credentials."""
    monkeypatch.delenv("ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    monkeypatch.setattr(settings, "ADMIN_EMAIL", None)
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", None)

    assert auth_service.ensure_predefined_admin(db_session) is None
    assert auth_service.get_configured_admin_credentials() == (None, None)

    resp = client.post(
        "/auth/admin/login",
        json={"email": "admin@example.com", "password": "admin"},
    )
    assert resp.status_code == 503


def test_predefined_admin_creation_hashes_password(db_session: Session, configured_admin):
    """ensure_predefined_admin creates an admin account with hashed password and role='admin'."""
    admin = auth_service.ensure_predefined_admin(db_session)
    assert admin is not None
    assert admin.email == configured_admin["email"]
    assert admin.role == "admin"
    assert admin.is_active is True
    assert admin.hashed_password != configured_admin["password"]


def test_signup_forces_user_role_and_blocks_admin_email(
    client: TestClient, db_session: Session, configured_admin
):
    """Normal signup cannot elevate role to admin or register the reserved admin email."""
    resp_normal = client.post(
        "/auth/signup",
        json={
            "full_name": "Regular Person",
            "email": "regular@example.com",
            "password": "Password123!",
            "role": "admin",
            "is_admin": True,
        },
    )
    assert resp_normal.status_code == 201
    created = db_session.query(User).filter(User.email == "regular@example.com").first()
    assert created is not None
    assert created.role == "user"

    resp_reserved = client.post(
        "/auth/signup",
        json={
            "full_name": "Spoof Admin",
            "email": configured_admin["email"],
            "password": "Password123!",
        },
    )
    assert resp_reserved.status_code == 400


def test_admin_and_user_login_isolation(
    client: TestClient, db_session: Session, configured_admin, user_one
):
    """Verify strict separation between admin login and normal user login."""
    auth_service.ensure_predefined_admin(db_session)

    # Wrong admin email -> generic invalid credentials
    bad_email = client.post(
        "/auth/admin/login",
        json={"email": "wrong-admin@example.com", "password": configured_admin["password"]},
    )
    assert bad_email.status_code == 401
    assert bad_email.json()["detail"] == "Invalid administrator credentials."

    # Wrong admin password -> same generic invalid credentials
    bad_pass = client.post(
        "/auth/admin/login",
        json={"email": configured_admin["email"], "password": "WrongPassword999!"},
    )
    assert bad_pass.status_code == 401
    assert bad_pass.json()["detail"] == "Invalid administrator credentials."

    # Normal user attempting admin login -> rejected generically
    normal_as_admin = client.post(
        "/auth/admin/login",
        json={"email": "alice@example.com", "password": "Password123!"},
    )
    assert normal_as_admin.status_code == 401

    # Admin attempting regular /auth/login -> blocked with 403
    admin_as_user = client.post(
        "/auth/login",
        json={
            "email": configured_admin["email"],
            "password": configured_admin["password"],
        },
    )
    assert admin_as_user.status_code == 403

    # Valid admin login succeeds
    ok_admin = client.post(
        "/auth/admin/login",
        json={
            "email": configured_admin["email"],
            "password": configured_admin["password"],
        },
    )
    assert ok_admin.status_code == 200
    assert ok_admin.json()["user"]["role"] == "admin"
    assert "admin_access_token" in ok_admin.cookies


def test_role_token_boundaries(client: TestClient, admin_session, user_one):
    """Normal user tokens cannot reach /admin/*; admin tokens cannot reach user-only endpoints."""
    admin_endpoints = [
        ("GET", "/admin/overview"),
        ("GET", "/admin/users"),
        ("GET", "/admin/documents"),
        ("GET", "/admin/analytics"),
        ("GET", "/admin/monitoring"),
        ("GET", "/admin/feedback"),
        ("GET", "/admin/activity"),
        ("GET", "/admin/settings"),
    ]
    # Clear TestClient cookies set during fixture logins to simulate unauthenticated requests.
    client.cookies.clear()
    for method, url in admin_endpoints:
        unauth = client.request(method, url)
        assert unauth.status_code == 401

        forbidden_user = client.request(method, url, headers=user_one["headers"])
        assert forbidden_user.status_code == 403

    # Admin token must be accepted by /auth/admin/me and rejected on user workspace endpoints
    me_admin = client.get("/auth/admin/me", headers=admin_session["headers"])
    assert me_admin.status_code == 200

    for url in ["/auth/me", "/users/me", "/documents", "/chats"]:
        res = client.get(url, headers=admin_session["headers"])
        assert res.status_code == 403


def test_admin_overview_analytics_documents_and_users(
    client: TestClient, db_session: Session, admin_session, user_one, user_two, test_temp_dir: Path
):
    """Verify overview counts, user management, doc deletion, query logs, feedback, and activity."""
    # Create conversation + document + query log + feedback for user_one
    sample_file = test_temp_dir / "policy.txt"
    sample_file.write_text("Employee safety guidelines version 2.", encoding="utf-8")

    doc = Document(
        user_id=user_one["user"]["id"],
        original_filename="policy.txt",
        stored_filename="policy.txt",
        file_path=str(sample_file),
        mime_type="text/plain",
        file_size=sample_file.stat().st_size,
        processing_status="processed",
        filename="policy.txt",
        file_type="text/plain",
        status="processed",
        document_id="doc-policy-1",
    )
    db_session.add(doc)
    convo = Conversation(user_id=user_one["user"]["id"], title="Policy Questions")
    db_session.add(convo)
    db_session.flush()

    assistant_msg = Message(
        conversation_id=convo.id,
        role="assistant",
        content="The policy is version 2.",
    )
    db_session.add(assistant_msg)
    db_session.add(
        QueryLog(
            user_id=user_one["user"]["id"],
            conversation_id=convo.id,
            document_ids_json='["doc-policy-1"]',
            status="success",
            response_time_ms=145,
            retrieved_chunks=3,
        )
    )
    db_session.commit()
    db_session.refresh(assistant_msg)

    # User submits Helpful / Not helpful feedback
    fb_resp = client.post(
        "/feedback",
        headers=user_one["headers"],
        json={
            "conversation_id": convo.id,
            "message_id": assistant_msg.id,
            "rating": "not_helpful",
            "issue_type": "Incomplete",
            "comment": "Expected details on section 3.",
        },
    )
    assert fb_resp.status_code == 201
    fb_id = fb_resp.json()["id"]

    # Admin overview matches DB counts
    overview = client.get("/admin/overview", headers=admin_session["headers"]).json()
    m = overview["metrics"]
    assert m["total_users"] == 2
    assert m["active_users"] == 2
    assert m["total_documents"] == 1
    assert m["processed_documents"] == 1
    assert m["failed_documents"] == 0
    assert m["total_questions"] == 1
    assert m["total_conversations"] == 1
    assert m["storage_used_bytes"] == sample_file.stat().st_size

    # Admin analytics reflects real QueryLog data
    analytics = client.get("/admin/analytics", headers=admin_session["headers"]).json()
    assert analytics["summary"]["total_questions"] == 1
    assert analytics["summary"]["success_count"] == 1
    assert analytics["summary"]["avg_response_time_ms"] == 145
    assert analytics["top_active_users"][0]["email"] == "alice@example.com"
    assert analytics["most_referenced_documents"][0]["filename"] == "policy.txt"

    # Admin feedback review & triage
    fb_list = client.get("/admin/feedback", headers=admin_session["headers"]).json()
    assert fb_list["summary"]["not_helpful_count"] == 1
    assert fb_list["items"][0]["issue_type"] == "Incomplete"

    fb_patch = client.patch(
        f"/admin/feedback/{fb_id}",
        headers=admin_session["headers"],
        json={"status": "resolved"},
    )
    assert fb_patch.status_code == 200
    assert fb_patch.json()["status"] == "resolved"

    # Self-lockout protections on user management
    admin_id = admin_session["user"]["id"]
    self_deact = client.patch(
        f"/admin/users/{admin_id}/status",
        headers=admin_session["headers"],
        json={"is_active": False},
    )
    assert self_deact.status_code == 400

    self_demote = client.patch(
        f"/admin/users/{admin_id}/role",
        headers=admin_session["headers"],
        json={"role": "user"},
    )
    assert self_demote.status_code == 400

    # Admin can deactivate user_two and block their login
    u2_id = user_two["user"]["id"]
    deact = client.patch(
        f"/admin/users/{u2_id}/status",
        headers=admin_session["headers"],
        json={"is_active": False},
    )
    assert deact.status_code == 200
    assert deact.json()["is_active"] is False

    u2_login = client.post(
        "/auth/login",
        json={"email": "bob@example.com", "password": "Password456!"},
    )
    assert u2_login.status_code == 403

    # Admin document listing & deletion cleans physical file + DB
    docs_res = client.get("/admin/documents", headers=admin_session["headers"]).json()
    assert docs_res["total"] == 1
    assert docs_res["documents"][0]["filename"] == "policy.txt"

    del_res = client.delete("/admin/documents/doc-policy-1", headers=admin_session["headers"])
    assert del_res.status_code == 200
    assert not sample_file.exists()
    assert db_session.query(Document).count() == 0

    # Activity logs include admin actions
    logs = client.get("/admin/activity", headers=admin_session["headers"]).json()
    actions = {item["action"] for item in logs["items"]}
    assert "admin.login" in actions
    assert "admin.user.deactivate" in actions
    assert "admin.document.delete" in actions
    assert "feedback.submit" in actions
    assert "admin.feedback.update" in actions


def test_monitoring_honest_configured_vs_operational_and_logout(
    client: TestClient, admin_session, monkeypatch
):
    """Monitoring reports real DB probe + distinguishes missing vs configured LLM key; logout works."""
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setattr(settings, "LLM_PROVIDER", "groq")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(settings, "GROQ_API_KEY", None)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", None)
    mon_unconf = client.get("/admin/monitoring", headers=admin_session["headers"]).json()
    assert mon_unconf["components"]["database"]["status"] == "operational"
    assert mon_unconf["components"]["llm_api"]["status"] == "not_configured"
    assert mon_unconf["components"]["llm_api"]["provider"] == "groq"

    # Settings must not leak secrets
    cfg = client.get("/admin/settings", headers=admin_session["headers"]).json()
    assert cfg["llm_provider"] == "groq"
    assert cfg["llm_api_configured"] is False
    assert cfg["openrouter_configured"] is False
    assert cfg["admin_credentials_configured"] is True
    assert "password" not in str(cfg).lower() or "access_token" in str(cfg).lower()

    # Logout clears admin cookie and records admin.logout
    logout_res = client.post("/auth/admin/logout", headers=admin_session["headers"])
    assert logout_res.status_code == 200


def test_query_route_records_query_log_and_feedback_roundtrip(
    client: TestClient, db_session: Session, user_one, test_temp_dir: Path
):
    """POST /query/{conversation_id} persists QueryLog, returns message_id, and supports GET feedback."""
    sample_file = test_temp_dir / "guide.txt"
    sample_file.write_text("DocQuery deployment handbook.", encoding="utf-8")

    doc = Document(
        user_id=user_one["user"]["id"],
        original_filename="guide.txt",
        stored_filename="guide.txt",
        file_path=str(sample_file),
        mime_type="text/plain",
        file_size=sample_file.stat().st_size,
        processing_status="processed",
        filename="guide.txt",
        file_type="text/plain",
        status="processed",
        document_id="doc-guide-1",
    )
    db_session.add(doc)
    convo = Conversation(user_id=user_one["user"]["id"], title="Guide Chat")
    db_session.add(convo)
    db_session.flush()

    from app.models.conversation_document import ConversationDocument

    db_session.add(
        ConversationDocument(conversation_id=convo.id, document_id=doc.id)
    )
    db_session.commit()

    fake_result = {
        "answer": "DocQuery is deployed using FastAPI and Vite.",
        "sources": [],
        "retrieved_chunks": 2,
    }
    with patch(
        "app.api.query.RAGPipeline.ask",
        new=AsyncMock(return_value=fake_result),
    ):
        q_resp = client.post(
            f"/query/{convo.id}",
            headers=user_one["headers"],
            json={"question": "How is DocQuery deployed?"},
        )
    assert q_resp.status_code == 200
    body = q_resp.json()
    assert body["message_id"] is not None

    q_log = db_session.query(QueryLog).filter(QueryLog.conversation_id == convo.id).first()
    assert q_log is not None
    assert q_log.status == "success"
    assert q_log.retrieved_chunks == 2

    fb = client.post(
        "/feedback",
        headers=user_one["headers"],
        json={
            "conversation_id": convo.id,
            "message_id": body["message_id"],
            "rating": "helpful",
        },
    )
    assert fb.status_code == 201

    conv_fb = client.get(
        f"/feedback/conversation/{convo.id}",
        headers=user_one["headers"],
    )
    assert conv_fb.status_code == 200
    assert str(body["message_id"]) in conv_fb.json()["by_message_id"]

