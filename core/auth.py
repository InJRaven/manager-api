from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from fastapi import Cookie, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy.orm import Session, object_session

from core.database import get_db
from core.models import SessionModel, User
from core.rbac import is_super_admin, user_permissions

SESSION_COOKIE_NAME = "admin_session"
CSRF_COOKIE_NAME = "csrf_token"
CSRF_HEADER_NAME = "X-CSRF-Token"
SESSION_LIFETIME_HOURS = 12
REMEMBER_LIFETIME_DAYS = 30


def session_lifetime(persistent: bool) -> timedelta:
    return timedelta(days=REMEMBER_LIFETIME_DAYS) if persistent else timedelta(hours=SESSION_LIFETIME_HOURS)


def set_session_cookies(response: Response, session_id: str, csrf_token: str | None, lifetime: timedelta) -> None:
    """Session cookie (HttpOnly) + double-submit CSRF cookie, both expiring with the session."""
    max_age = int(lifetime.total_seconds())
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=session_id,
        httponly=True,
        samesite="lax",
        secure=True,
        path="/",
        max_age=max_age,
    )
    if csrf_token:
        response.set_cookie(
            key=CSRF_COOKIE_NAME,
            value=csrf_token,
            httponly=False,  # read by the frontend for the X-CSRF-Token header
            samesite="lax",
            secure=True,
            path="/",
            max_age=max_age,
        )


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client:
        return request.client.host
    return "127.0.0.1"


def get_current_user(
    request: Request,
    response: Response,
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
    if user.shop is not None and not user.shop.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="shop_inactive",
        )

    # Sliding expiry: extend the session and the browser cookies together, so an
    # active user is never logged out by a cookie that expired on its own.
    lifetime = session_lifetime(sess.persistent)
    sess.expires_at = now + lifetime
    db.commit()
    set_session_cookies(response, admin_session, csrf_token_cookie, lifetime)

    return user


def require_permission(permission: str) -> Callable[[User], User]:
    def dependency(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
        if permission not in user_permissions(db, user):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"permission_denied: requires {permission}",
            )
        return user

    return dependency


def require_super_admin(user: User = Depends(get_current_user)) -> User:
    if not is_super_admin(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="permission_denied: requires main admin",
        )
    return user


def check_user_permission(user: User, permission: str) -> bool:
    db = object_session(user)
    return db is not None and permission in user_permissions(db, user)
