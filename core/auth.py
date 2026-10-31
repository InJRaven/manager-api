from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from fastapi import Cookie, Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from core.database import get_db
from core.models import SessionModel, User

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "owner": {
        "dashboard:read",
        "canva:read",
        "canva:email_reveal",
        "canva:invite_mutate",
        "canva:member_mutate",
        "canva:team_mutate",
        "canva:admin_mutate",
        "users:manage",
        "notifications:manage",
        "audit:read",
    },
    "operator": {
        "dashboard:read",
        "canva:read",
        "canva:email_reveal",
        "canva:invite_mutate",
        "canva:member_mutate",
        "canva:team_mutate",
    },
    "viewer": {
        "dashboard:read",
        "canva:read",
    },
}

SESSION_COOKIE_NAME = "admin_session"
CSRF_COOKIE_NAME = "csrf_token"
CSRF_HEADER_NAME = "X-CSRF-Token"
SESSION_LIFETIME_HOURS = 12


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client:
        return request.client.host
    return "127.0.0.1"


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
    admin_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
    csrf_token_cookie: str | None = Cookie(default=None, alias=CSRF_COOKIE_NAME),
    x_csrf_token: str | None = Header(default=None, alias=CSRF_HEADER_NAME),
) -> User:
    if not admin_session:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="unauthenticated",
        )

    now = datetime.now(UTC)
    sess = (
        db.query(SessionModel)
        .filter(SessionModel.id == admin_session, SessionModel.expires_at > now)
        .first()
    )
    if not sess:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="session_expired_or_invalid",
        )

    # Double-submit CSRF check for state-mutating requests
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        if not csrf_token_cookie or not x_csrf_token or csrf_token_cookie != x_csrf_token:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="csrf_token_invalid",
            )

    user = db.query(User).filter(User.id == sess.user_id, User.is_active.is_(True)).first()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="user_inactive_or_deleted",
        )

    # Sliding expiry: extend by 12 hours
    sess.expires_at = now + timedelta(hours=SESSION_LIFETIME_HOURS)
    db.commit()

    return user


def require_permission(permission: str) -> Callable[[User], User]:
    def dependency(user: User = Depends(get_current_user)) -> User:
        user_perms = ROLE_PERMISSIONS.get(user.role, set())
        if permission not in user_perms:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"permission_denied: requires {permission}",
            )
        return user

    return dependency


def check_user_permission(user: User, permission: str) -> bool:
    user_perms = ROLE_PERMISSIONS.get(user.role, set())
    return permission in user_perms
