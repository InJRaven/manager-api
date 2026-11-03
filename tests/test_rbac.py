from core.models import Permission, Role, RolePermission, User
from core.security import hash_password
from tests.conftest import create_user_session


def _login(client, db_session, user):
    sess_id, csrf = create_user_session(db_session, user)
    client.cookies.set("admin_session", sess_id)
    client.cookies.set("csrf_token", csrf)
    return {"X-CSRF-Token": csrf}


def _user(db_session, username, role, shop=None):
    u = User(
        username=username,
        password_hash=hash_password("Password123!"),
        role=role,
        shop_id=shop.id if shop else None,
        is_active=True,
    )
    db_session.add(u)
    db_session.commit()
    return u


def test_me_returns_db_permissions_and_shop(client, seed_users, shops, db_session):
    _login(client, db_session, seed_users["viewer"])
    me = client.get("/api/auth/me").json()
    assert me["shop"]["code"] == "TU"
    assert me["is_super_admin"] is False
    assert "canva:read" in me["permissions"]
    assert "users:manage" not in me["permissions"]

    _login(client, db_session, seed_users["owner"])
    me = client.get("/api/auth/me").json()
    assert me["shop"] is None
    assert me["is_super_admin"] is True
    assert set(me["permissions"]) == {p.code for p in db_session.query(Permission)}


def test_permission_change_applies_without_relogin(client, seed_users, db_session):
    headers = _login(client, db_session, seed_users["owner"])
    resp = client.patch("/api/roles/viewer", json={"permissions": ["dashboard:read"]}, headers=headers)
    assert resp.status_code == 200, resp.text

    _login(client, db_session, seed_users["viewer"])
    assert client.get("/api/auth/me").json()["permissions"] == ["dashboard:read"]
    role = db_session.query(Role).filter(Role.code == "viewer").one()
    assert db_session.query(RolePermission).filter(RolePermission.role_id == role.id).count() == 1


def test_role_and_shop_editing_is_main_admin_only(client, seed_users, shops, db_session):
    # Even a shop owner granted users:manage cannot widen roles or touch shops.
    boss = _user(db_session, "sep_tu", "shop_owner", shops["TU"])
    role = db_session.query(Role).filter(Role.code == "shop_owner").one()
    perm = db_session.query(Permission).filter(Permission.code == "users:manage").one()
    db_session.add(RolePermission(role_id=role.id, permission_id=perm.id))
    db_session.commit()

    headers = _login(client, db_session, boss)
    assert client.patch("/api/roles/shop_owner", json={"permissions": []}, headers=headers).status_code == 403
    assert client.post("/api/shops", json={"code": "XX", "name": "X"}, headers=headers).status_code == 403
    assert "owner" not in [r["code"] for r in client.get("/api/roles").json()]


def test_shop_manager_only_sees_and_creates_users_in_own_shop(client, seed_users, shops, db_session):
    boss = _user(db_session, "sep_ha", "shop_owner", shops["HA"])
    _user(db_session, "nv_ha", "operator", shops["HA"])
    role = db_session.query(Role).filter(Role.code == "shop_owner").one()
    perm = db_session.query(Permission).filter(Permission.code == "users:manage").one()
    db_session.add(RolePermission(role_id=role.id, permission_id=perm.id))
    db_session.commit()

    headers = _login(client, db_session, boss)
    names = {u["username"] for u in client.get("/api/users").json()["users"]}
    assert names == {"sep_ha", "nv_ha"}

    # shop_id from the request is ignored: the user lands in the manager's shop.
    resp = client.post(
        "/api/users",
        json={"username": "nv_moi", "password": "Password123!", "role": "viewer", "shop_id": shops["TU"].id},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["shop"]["code"] == "HA"

    # Cannot hand out the main admin role or reach another shop's user.
    resp = client.post(
        "/api/users",
        json={"username": "hacker", "password": "Password123!", "role": "owner"},
        headers=headers,
    )
    assert resp.status_code == 403
    tu_viewer = seed_users["viewer"]
    assert client.patch(f"/api/users/{tu_viewer.id}", json={"is_active": False}, headers=headers).status_code == 404


def test_user_shop_rules(client, seed_users, shops, db_session):
    headers = _login(client, db_session, seed_users["owner"])
    base = {"password": "Password123!"}

    resp = client.post("/api/users", json={**base, "username": "noshop", "role": "operator"}, headers=headers)
    assert resp.status_code == 400

    resp = client.post(
        "/api/users",
        json={**base, "username": "admin2", "role": "owner", "shop_id": shops["TU"].id},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["shop"] is None  # main admin never belongs to a shop

    resp = client.post("/api/users", json={**base, "username": "ghostuser", "role": "ghost"}, headers=headers)
    assert resp.status_code == 400


def test_last_main_admin_is_protected(client, seed_users, shops, db_session):
    other = _user(db_session, "admin2", "owner")
    headers = _login(client, db_session, other)
    owner = seed_users["owner"]

    # Demoting one of two admins is fine...
    resp = client.patch(
        f"/api/users/{owner.id}", json={"role": "shop_owner", "shop_id": shops["TU"].id}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    # ...but you cannot change your own role, so the last admin stays.
    assert client.patch(f"/api/users/{other.id}", json={"role": "viewer"}, headers=headers).status_code == 400


def test_inactive_shop_blocks_its_users(client, seed_users, shops, db_session):
    headers = _login(client, db_session, seed_users["owner"])
    assert client.patch(f"/api/shops/{shops['TU'].id}", json={"is_active": False}, headers=headers).status_code == 200

    _login(client, db_session, seed_users["viewer"])
    resp = client.get("/api/auth/me")
    assert resp.status_code == 401
