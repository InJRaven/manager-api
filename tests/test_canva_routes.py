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
        # Shop users may only read their own pools.
        assert client.get("/api/canva/stock?pool=HA_PRO").status_code == 403
        resp = client.get("/api/canva/stock?pool=TU_PRO")
        assert resp.status_code == 200
        assert resp.json()["available"] == 12


def test_canva_invites_email_masking(client, seed_users, db_session):
    viewer = seed_users["viewer"]
    sess_id, _ = create_user_session(db_session, viewer)
    client.cookies.set("admin_session", sess_id)

    with patch("core.canva_client.canva_client.get_invites", new_callable=AsyncMock) as mock_invites:
        mock_invites.return_value = {
            "invites": [{"id": 1, "order_code": "ORD1", "email": "a***@gmail.com", "status": "invited"}]
        }
        # Viewer requests reveal=True, but should be forced reveal=False; one call per shop pool.
        resp = client.get("/api/canva/invites?reveal=true")
        assert resp.status_code == 200
        assert [c.kwargs for c in mock_invites.call_args_list] == [
            {"status": None, "pool": p, "q": None, "limit": 200, "reveal": False}
            for p in ("TU_EDU", "TU_PRO")
        ]


def test_canva_invites_operator_allowed_reveal(client, seed_users, db_session):
    operator = seed_users["operator"]
    sess_id, _ = create_user_session(db_session, operator)
    client.cookies.set("admin_session", sess_id)

    with patch("core.canva_client.canva_client.get_invites", new_callable=AsyncMock) as mock_invites:
        mock_invites.return_value = {
            "invites": [{"id": 1, "order_code": "ORD1", "email": "real@gmail.com", "status": "invited"}]
        }
        resp = client.get("/api/canva/invites?reveal=true&pool=TU_PRO")
        assert resp.status_code == 200
        mock_invites.assert_called_once_with(
            status=None, pool="TU_PRO", q=None, limit=200, reveal=True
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
                "pool": "TU_PRO",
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
                "pool": "TU_PRO",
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
                "pool": "TU_PRO",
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
        resp = client.get("/api/canva/history?action=kicked&pool=TU_PRO&pool=HA_PRO&limit=20")
    assert resp.status_code == 200, resp.text
    # Pools outside the viewer's shop are dropped.
    assert seen["params"] == {"action": "kicked", "pool": ["TU_PRO"], "limit": 20, "offset": 0}
    assert seen["actor"] == "viewer"


def test_remove_member_forwards_reason(client, seed_users, db_session):
    operator = seed_users["operator"]
    sess_id, csrf = create_user_session(db_session, operator)
    client.cookies.set("admin_session", sess_id)
    client.cookies.set("csrf_token", csrf)

    with (
        patch("core.canva_client.canva_client.get_teams", new_callable=AsyncMock) as mock_teams,
        patch("core.canva_client.canva_client.remove_member", new_callable=AsyncMock) as mock_remove,
    ):
        mock_teams.return_value = {"teams": [{"id": 7, "pool": "TU_PRO"}]}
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


TEAMS = {
    "teams": [
        {"id": 1, "pool": "TU_PRO", "team_name": "Tu team"},
        {"id": 2, "pool": "HA_PRO", "team_name": "Ha team"},
        {"id": 3, "pool": "PRO", "team_name": "Unassigned"},
    ]
}


def _login(client, db_session, user):
    sess_id, csrf = create_user_session(db_session, user)
    client.cookies.set("admin_session", sess_id)
    client.cookies.set("csrf_token", csrf)
    return {"X-CSRF-Token": csrf}


def test_shop_user_only_sees_and_touches_own_teams(client, seed_users, db_session):
    headers = _login(client, db_session, seed_users["operator"])  # shop TU
    with (
        patch("core.canva_client.canva_client.get_teams", new_callable=AsyncMock, return_value=TEAMS),
        patch("core.canva_client.canva_client.get_roster", new_callable=AsyncMock, return_value={"members": []}),
        patch("core.canva_client.canva_client.scan_team", new_callable=AsyncMock, return_value={}) as mock_scan,
        patch("core.canva_client.canva_client.scan_all_teams", new_callable=AsyncMock) as mock_scan_all,
    ):
        names = [t["team_name"] for t in client.get("/api/canva/teams").json()["teams"]]
        assert names == ["Tu team"]
        assert client.get("/api/canva/teams/1/roster").status_code == 200
        assert client.get("/api/canva/teams/2/roster").status_code == 404
        assert client.get("/api/canva/teams/3/roster").status_code == 404

        resp = client.post("/api/canva/teams/scan-all", headers=headers)
        assert resp.json() == {"status": "ok", "scanned": 1}
        mock_scan.assert_called_once_with(1)
        mock_scan_all.assert_not_called()


def test_main_admin_sees_all_and_assigns_team_to_shop(client, seed_users, db_session):
    headers = _login(client, db_session, seed_users["owner"])
    with patch("core.canva_client.canva_client.get_teams", new_callable=AsyncMock, return_value=TEAMS):
        assert len(client.get("/api/canva/teams").json()["teams"]) == 3

    pools = {p["pool"]: p for p in client.get("/api/canva/pools").json()["pools"]}
    assert set(pools) == {"TU_PRO", "TU_EDU", "HA_PRO", "HA_EDU", "PRO", "EDU"}
    assert pools["HA_EDU"]["shop_name"] == "Sếp Hà"
    assert pools["PRO"]["shop_code"] is None

    with patch("core.canva_client.canva_client.set_team_pool", new_callable=AsyncMock) as mock_set:
        mock_set.return_value = {"team_id": 3, "pool": "HA_PRO", "previous_pool": "PRO", "moved": True}
        resp = client.post("/api/canva/teams/3/pool", json={"pool": "HA_PRO"}, headers=headers)
        assert resp.status_code == 200, resp.text
        mock_set.assert_called_once_with("3", "HA_PRO")
        assert client.post("/api/canva/teams/3/pool", json={"pool": "XX_PRO"}, headers=headers).status_code == 400

    headers = _login(client, db_session, seed_users["operator"])
    assert client.post("/api/canva/teams/1/pool", json={"pool": "TU_EDU"}, headers=headers).status_code == 403
    assert [p["pool"] for p in client.get("/api/canva/pools").json()["pools"]] == ["TU_PRO", "TU_EDU"]


def test_shop_user_cannot_reach_other_shop_orders(client, seed_users, db_session):
    headers = _login(client, db_session, seed_users["operator"])
    with (
        patch("core.canva_client.canva_client.get_invite", new_callable=AsyncMock) as mock_get,
        patch("core.canva_client.canva_client.cancel_invite", new_callable=AsyncMock) as mock_cancel,
    ):
        mock_get.return_value = {"order_code": "ORD-HA", "pool": "HA_PRO"}
        assert client.get("/api/canva/invites/ORD-HA").status_code == 404
        resp = client.post("/api/canva/invites/ORD-HA/cancel", json={"pool": "HA_PRO"}, headers=headers)
        assert resp.status_code == 404
        mock_cancel.assert_not_called()

        resp = client.post(
            "/api/canva/invites",
            json={"order_code": "X1", "email": "c@example.com", "attempt": 1, "pool": "HA_PRO"},
            headers=headers,
        )
        assert resp.status_code == 403


def test_events_are_filtered_by_shop_pool(client, seed_users, db_session):
    import json
    from datetime import UTC, datetime

    from core.models import CanvaEvent

    for seq, pool in enumerate(["TU_PRO", "HA_PRO", "PRO"], start=1):
        db_session.add(
            CanvaEvent(
                event_id=f"e{seq}",
                seq=seq,
                type="invite.sent",
                order_code=f"O{seq}",
                payload_json=json.dumps({"pool": pool}),
                at=datetime.now(UTC),
            )
        )
    db_session.commit()

    _login(client, db_session, seed_users["viewer"])
    body = client.get("/api/events").json()
    assert body["total"] == 1
    assert [i["order_code"] for i in body["items"]] == ["O1"]

    _login(client, db_session, seed_users["owner"])
    assert client.get("/api/events").json()["total"] == 3
