"""Roles, permissions and shops stored in the database.

The catalog below is seeded at startup (idempotent). Role -> permission grants
for system roles are only seeded when the role is first created, so edits made
by the main admin through the API survive restarts. The main admin role
(`owner`) always has every permission, including ones added later. Editing
roles and shops is reserved to the main admin and is not a grantable
permission, so a shop can never widen its own access.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.models import Permission, Role, RolePermission, Shop, User

SUPER_ADMIN_ROLE = "owner"

# code -> (name, module)
PERMISSIONS: dict[str, tuple[str, str]] = {
    "dashboard:read": ("Xem tổng quan", "system"),
    "users:manage": ("Quản lý tài khoản", "system"),
    "notifications:manage": ("Cài đặt thông báo", "system"),
    "audit:read": ("Xem nhật ký thao tác", "system"),
    "canva:read": ("Xem Canva", "canva"),
    "canva:email_reveal": ("Xem email đầy đủ", "canva"),
    "canva:invite_mutate": ("Tạo / huỷ / mời lại đơn", "canva"),
    "canva:member_mutate": ("Sửa / kick thành viên", "canva"),
    "canva:team_mutate": ("Quét / tạm dừng team", "canva"),
    "canva:admin_mutate": ("Nạp tài khoản Canva, tạo team", "canva"),
    "canva:history_read": ("Xem lịch sử kick / mời", "canva"),
    "canva:history_delete": ("Xoá lịch sử kick / mời", "canva"),
    "family:read": ("Xem YouTube / Gemini", "family"),
    "family:mutate": ("Thêm / sửa family, member, gia hạn", "family"),
    "family:secret": ("Lưu / xem Pass, 2FA", "family"),
}

# code -> (name, description, default permissions)
SYSTEM_ROLES: dict[str, tuple[str, str, set[str]]] = {
    SUPER_ADMIN_ROLE: (
        "Admin chính",
        "Thấy mọi shop, phân quyền và quản lý tài khoản.",
        set(PERMISSIONS),
    ),
    "shop_owner": (
        "Chủ shop",
        "Toàn quyền trong shop của mình.",
        {
            "dashboard:read",
            "audit:read",
            "canva:read",
            "canva:email_reveal",
            "canva:invite_mutate",
            "canva:member_mutate",
            "canva:team_mutate",
            "canva:history_read",
            "family:read",
            "family:mutate",
            "family:secret",
        },
    ),
    "operator": (
        "Nhân viên",
        "Xử lý đơn và thành viên trong shop.",
        {
            "dashboard:read",
            "canva:read",
            "canva:email_reveal",
            "canva:invite_mutate",
            "canva:member_mutate",
            "canva:team_mutate",
            "canva:history_read",
            "family:read",
            "family:mutate",
        },
    ),
    "viewer": (
        "Chỉ xem",
        "Chỉ xem dữ liệu của shop.",
        {"dashboard:read", "canva:read", "canva:history_read", "family:read"},
    ),
}

DEFAULT_SHOPS: dict[str, str] = {
    "TU": "Sếp Tú",
    "HA": "Sếp Hà",
}


def seed_rbac(db: Session) -> None:
    """Insert missing permissions, system roles (with default grants) and shops."""
    perms = {p.code: p for p in db.scalars(select(Permission))}
    for code, (name, module) in PERMISSIONS.items():
        if code not in perms:
            perms[code] = Permission(code=code, name=name, module=module)
            db.add(perms[code])
    db.flush()

    roles = {r.code: r for r in db.scalars(select(Role))}
    for code, (name, description, grants) in SYSTEM_ROLES.items():
        if code in roles:
            continue
        role = Role(code=code, name=name, description=description, is_system=True)
        db.add(role)
        db.flush()
        db.add_all(RolePermission(role_id=role.id, permission_id=perms[p].id) for p in sorted(grants))

    existing_shops = set(db.scalars(select(Shop.code)))
    for code, name in DEFAULT_SHOPS.items():
        if code not in existing_shops:
            db.add(Shop(code=code, name=name))
    db.commit()


def role_permissions(db: Session, role_code: str) -> set[str]:
    if role_code == SUPER_ADMIN_ROLE:
        return set(db.scalars(select(Permission.code)))
    return set(
        db.scalars(
            select(Permission.code)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .join(Role, Role.id == RolePermission.role_id)
            .where(Role.code == role_code)
        )
    )


def user_permissions(db: Session, user: User) -> set[str]:
    return role_permissions(db, user.role)


def is_super_admin(user: User) -> bool:
    return user.role == SUPER_ADMIN_ROLE
