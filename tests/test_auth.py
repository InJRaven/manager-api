from core.models import AuditLog, SessionModel
from tests.conftest import create_user_session


def test_healthz(client):
    resp = client.get("/api/healthz")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["service"] == "vhps-canva-admin-api"


def test_login_success(client, seed_users, db_session):
    resp = client.post(
        "/api/auth/login",
        json={"username": "owner", "password": "Password123!"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["username"] == "owner"
    assert data["requires_2fa"] is False
    assert "admin_session" in resp.cookies
    assert "csrf_token" in resp.cookies

    # Verify audit log
    audit = db_session.query(AuditLog).filter(AuditLog.action == "auth.login").first()
    assert audit is not None
    assert audit.username == "owner"
    assert audit.result == "success"


def test_login_wrong_password(client, seed_users):
    resp = client.post(
        "/api/auth/login",
        json={"username": "owner", "password": "WrongPassword"},
    )
    assert resp.status_code == 401
    assert "detail" in resp.json() or "message" in resp.json()


def test_brute_force_lock(client, seed_users):
    for _ in range(5):
        client.post(
            "/api/auth/login",
            json={"username": "owner", "password": "WrongPassword"},
        )

    # 6th attempt should be blocked with 429
    resp = client.post(
        "/api/auth/login",
        json={"username": "owner", "password": "Password123!"},
    )
    assert resp.status_code == 429
    data = resp.json()
    assert "khóa" in data.get("message", "").lower() or "khóa" in data.get("detail", "").lower()


def test_csrf_protection_on_mutating_request(client, seed_users, shops, db_session):
    owner = seed_users["owner"]
    sess_id, csrf_token = create_user_session(db_session, owner)

    # 1. Mutating request with session but WITHOUT CSRF header -> 403
    client.cookies.set("admin_session", sess_id)
    resp = client.post(
        "/api/users",
        json={"username": "newuser", "password": "Password123!", "role": "viewer"},
    )
    assert resp.status_code == 403

    # 2. Mutating request with session AND matching CSRF header -> 200
    client.cookies.set("csrf_token", csrf_token)
    resp = client.post(
        "/api/users",
        json={"username": "newuser", "password": "Password123!", "role": "viewer", "shop_id": shops["TU"].id},
        headers={"X-CSRF-Token": csrf_token},
    )
    assert resp.status_code == 200
    assert resp.json()["username"] == "newuser"


def test_role_permissions_viewer_denied_write(client, seed_users, db_session):
    viewer = seed_users["viewer"]
    sess_id, csrf_token = create_user_session(db_session, viewer)

    client.cookies.set("admin_session", sess_id)
    client.cookies.set("csrf_token", csrf_token)

    # Viewer trying to manage users -> 403
    resp = client.post(
        "/api/users",
        json={"username": "testuser", "password": "Password123!", "role": "viewer"},
        headers={"X-CSRF-Token": csrf_token},
    )
    assert resp.status_code == 403


def test_logout(client, seed_users, db_session):
    owner = seed_users["owner"]
    sess_id, csrf_token = create_user_session(db_session, owner)

    client.cookies.set("admin_session", sess_id)
    client.cookies.set("csrf_token", csrf_token)

    resp = client.post(
        "/api/auth/logout",
        headers={"X-CSRF-Token": csrf_token},
    )
    assert resp.status_code == 200

    # Session deleted from DB
    sess = db_session.query(SessionModel).filter(SessionModel.id == sess_id).first()
    assert sess is None



def test_remember_me_keeps_30_day_sliding_session(client, seed_users, db_session):
    from datetime import UTC, datetime, timedelta

    from core.models import SessionModel

    resp = client.post(
        "/api/auth/login", json={"username": "viewer", "password": "Password123!", "remember": True}
    )
    assert resp.status_code == 200, resp.text
    cookie = resp.headers.get_list("set-cookie")
    assert any("admin_session=" in c and "Max-Age=2592000" in c for c in cookie)
    sess = db_session.query(SessionModel).one()
    assert sess.persistent is True

    # Any authenticated call slides both the DB session and the cookie. (Secure
    # cookies are not resent over the test client's http://, so set it by hand.)
    sess.expires_at = datetime.now(UTC) + timedelta(days=1)
    db_session.commit()
    client.cookies.set("admin_session", sess.id)
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert any("admin_session=" in c and "Max-Age=2592000" in c for c in me.headers.get_list("set-cookie"))
    db_session.refresh(sess)
    expires = sess.expires_at if sess.expires_at.tzinfo else sess.expires_at.replace(tzinfo=UTC)
    assert expires > datetime.now(UTC) + timedelta(days=29)


def test_login_without_remember_keeps_12_hours(client, seed_users, db_session):
    resp = client.post("/api/auth/login", json={"username": "viewer", "password": "Password123!"})
    assert resp.status_code == 200
    assert any("Max-Age=43200" in c for c in resp.headers.get_list("set-cookie"))
