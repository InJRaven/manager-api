from unittest.mock import AsyncMock, patch

from core.canva_client import CanvaServiceError
from core.models import AuditLog
from tests.conftest import create_user_session


def test_canva_health_and_stock(client, seed_users, db_session):
    viewer = seed_users["viewer"]
    sess_id, csrf_token = create_user_session(db_session, viewer)
    client.cookies.set("admin_session", sess_id)

    with patch("core.canva_client.canva_client.get_stock", new_callable=AsyncMock) as mock_stock:
        mock_stock.return_value = {
            "available": 12,
            "as_of": "2026-11-01T00:00:00Z",
            "inventory_revision": 42,
        }
        resp = client.get("/api/canva/stock")
        assert resp.status_code == 200
        assert resp.json()["available"] == 12


def test_canva_invites_email_masking(client, seed_users, db_session):
    viewer = seed_users["viewer"]
    sess_id, _ = create_user_session(db_session, viewer)
    client.cookies.set("admin_session", sess_id)

    with patch("core.canva_client.canva_client.get_invites", new_callable=AsyncMock) as mock_invites:
        mock_invites.return_value = [
            {"order_code": "ORD1", "email": "a***@gmail.com", "status": "invited"}
        ]
        # Viewer requests reveal=True, but should be forced reveal=False
        resp = client.get("/api/canva/invites?reveal=true")
        assert resp.status_code == 200
        mock_invites.assert_called_once_with(
            status=None, pool=None, q=None, limit=200, reveal=False
        )


def test_canva_invites_operator_allowed_reveal(client, seed_users, db_session):
    operator = seed_users["operator"]
    sess_id, _ = create_user_session(db_session, operator)
    client.cookies.set("admin_session", sess_id)

    with patch("core.canva_client.canva_client.get_invites", new_callable=AsyncMock) as mock_invites:
        mock_invites.return_value = [
            {"order_code": "ORD1", "email": "real@gmail.com", "status": "invited"}
        ]
        resp = client.get("/api/canva/invites?reveal=true")
        assert resp.status_code == 200
        mock_invites.assert_called_once_with(
            status=None, pool=None, q=None, limit=200, reveal=True
        )


def test_canva_invite_create_success(client, seed_users, db_session):
    operator = seed_users["operator"]
    sess_id, csrf_token = create_user_session(db_session, operator)
    client.cookies.set("admin_session", sess_id)
    client.cookies.set("csrf_token", csrf_token)

    with patch("core.canva_client.canva_client.create_invite", new_callable=AsyncMock) as mock_create:
        mock_create.return_value = {
            "status": "queued",
            "service_accepted_at": "2026-11-01T00:00:00Z",
            "accepted_revision": 1,
            "wait_reason": None,
            "subscription_days": 30,
        }
        resp = client.post(
            "/api/canva/invites",
            json={
                "order_code": "ORD-123",
                "email": "customer@gmail.com",
                "attempt": 1,
                "subscription_days": 30,
            },
            headers={"X-CSRF-Token": csrf_token},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "queued"

    # Verify audit log
    audit = db_session.query(AuditLog).filter(AuditLog.action == "canva.invite_create").first()
    assert audit is not None
    assert audit.username == "operator"


def test_canva_service_409_error_translation(client, seed_users, db_session):
    operator = seed_users["operator"]
    sess_id, csrf_token = create_user_session(db_session, operator)
    client.cookies.set("admin_session", sess_id)
    client.cookies.set("csrf_token", csrf_token)

    with patch("core.canva_client.canva_client.create_invite", new_callable=AsyncMock) as mock_create:
        mock_create.side_effect = CanvaServiceError(
            status_code=409,
            code="email_active",
            message="Email này đang có lời mời hoặc thành viên hoạt động trong hệ thống",
            detail="email_active",
        )
        resp = client.post(
            "/api/canva/invites",
            json={
                "order_code": "ORD-123",
                "email": "customer@gmail.com",
                "attempt": 1,
            },
            headers={"X-CSRF-Token": csrf_token},
        )
        assert resp.status_code == 409
        data = resp.json()
        assert data["code"] == "email_active"
        assert "hoạt động" in data["message"]


def test_session_import_masks_cookie_in_audit(client, seed_users, db_session):
    owner = seed_users["owner"]
    sess_id, csrf_token = create_user_session(db_session, owner)
    client.cookies.set("admin_session", sess_id)
    client.cookies.set("csrf_token", csrf_token)

    with patch("core.canva_client.canva_client.import_session_form", new_callable=AsyncMock) as mock_import:
        mock_import.return_value = {"status": "ok", "account_id": 10}
        resp = client.post(
            "/api/canva/sessions/import-form",
            data={
                "raw_cookie": "secret_cookie_value_super_confidential",
                "label": "Test Account",
                "pool": "canva_default",
            },
            headers={"X-CSRF-Token": csrf_token},
        )
        assert resp.status_code == 200

    # Ensure cookie was NEVER saved in audit log
    audit = db_session.query(AuditLog).filter(AuditLog.action == "canva.session_import").first()
    assert audit is not None
    assert "secret_cookie_value_super_confidential" not in audit.payload_masked
    assert "[MASKED]" in audit.payload_masked


def test_history_forwards_filters_and_sends_actor(client, seed_users, db_session):
    viewer = seed_users["viewer"]
    sess_id, _ = create_user_session(db_session, viewer)
    client.cookies.set("admin_session", sess_id)

    from core.canva_client import canva_client

    seen = {}

    async def fake_history(params):
        # Headers built inside the request carry the logged-in username.
        seen["params"] = params
        seen["actor"] = canva_client._headers().get("X-Actor")
        return {"items": [], "total": 0, "limit": 20, "offset": 0}

    with patch("core.canva_client.canva_client.get_history", side_effect=fake_history):
        resp = client.get("/api/canva/history?action=kicked&pool=PRO&pool=EDU&limit=20")
    assert resp.status_code == 200, resp.text
    assert seen["params"] == {"action": "kicked", "pool": ["PRO", "EDU"], "limit": 20, "offset": 0}
    assert seen["actor"] == "viewer"


def test_remove_member_forwards_reason(client, seed_users, db_session):
    operator = seed_users["operator"]
    sess_id, csrf = create_user_session(db_session, operator)
    client.cookies.set("admin_session", sess_id)
    client.cookies.set("csrf_token", csrf)

    with patch("core.canva_client.canva_client.remove_member", new_callable=AsyncMock) as mock_remove:
        mock_remove.return_value = {"status": "ok"}
        resp = client.post(
            "/api/canva/teams/7/members/remove",
            json={"email": "a@example.com", "reason": "Hết hạn không gia hạn"},
            headers={"X-CSRF-Token": csrf},
        )
    assert resp.status_code == 200, resp.text
    mock_remove.assert_called_once_with("7", user_id=None, email="a@example.com", reason="Hết hạn không gia hạn")


def test_history_delete_is_main_admin_by_default(client, seed_users, db_session):
    operator = seed_users["operator"]
    sess_id, csrf = create_user_session(db_session, operator)
    client.cookies.set("admin_session", sess_id)
    client.cookies.set("csrf_token", csrf)
    resp = client.post("/api/canva/history/delete", json={"all": True}, headers={"X-CSRF-Token": csrf})
    assert resp.status_code == 403

    owner = seed_users["owner"]
    sess_id, csrf = create_user_session(db_session, owner)
    client.cookies.set("admin_session", sess_id)
    client.cookies.set("csrf_token", csrf)
    with patch("core.canva_client.canva_client.delete_history", new_callable=AsyncMock) as mock_del:
        mock_del.return_value = {"status": "ok", "deleted": 3}
        resp = client.post("/api/canva/history/delete", json={"all": True}, headers={"X-CSRF-Token": csrf})
    assert resp.status_code == 200, resp.text
    mock_del.assert_called_once_with({"all": True})
    assert db_session.query(AuditLog).filter(AuditLog.action == "canva.history_delete").count() == 1
