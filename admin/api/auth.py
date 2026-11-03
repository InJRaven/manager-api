from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from admin.schemas import (
    ChangePasswordRequest,
    ErrorResponse,
    LoginRequest,
    LoginResponse,
    ShopRef,
    SuccessResponse,
    TwoFactorSetupResponse,
    TwoFactorVerifyRequest,
    UserProfileResponse,
)
from core.audit import record_audit
from core.auth import (
    CSRF_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    SESSION_LIFETIME_HOURS,
    get_client_ip,
    get_current_user,
)
from core.database import get_db
from core.models import Role, SessionModel, TelegramLink, User
from core.rbac import is_super_admin, user_permissions
from core.security import (
    check_brute_force,
    generate_csrf_token,
    generate_session_token,
    generate_totp_secret,
    get_totp_uri,
    hash_password,
    record_login_attempt,
    verify_password,
    verify_totp,
)

router = APIRouter(prefix="/auth", tags=["Auth"])


@router.post(
    "/login",
    response_model=LoginResponse,
    operation_id="auth_login",
    responses={
        401: {"model": ErrorResponse, "description": "Sai tài khoản hoặc mật khẩu"},
        429: {"model": ErrorResponse, "description": "Tài khoản tạm khoá do thử sai nhiều lần"},
    },
)
async def login(
    req: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    username = req.username.strip()

    # 1. Check brute force (5 failed attempts in 15 mins)
    if check_brute_force(db, username, ip, window_minutes=15, max_attempts=5):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Tài khoản hoặc IP của bạn tạm thời bị khóa 15 phút do nhập sai mật khẩu quá 5 lần",
        )

    # 2. Check user exists
    user = db.query(User).filter(User.username == username).first()
    if not user or not user.is_active or not verify_password(req.password, user.password_hash):
        record_login_attempt(db, username, ip, success=False)
        record_audit(
            db,
            action="auth.login_failed",
            channel="web",
            username=username,
            ip=ip,
            result="failure",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Tên đăng nhập hoặc mật khẩu không chính xác",
        )

    # 3. Check 2FA requirement
    if user.totp_enabled:
        if not req.totp_code:
            return LoginResponse(
                user_id=user.id,
                username=user.username,
                role=user.role,
                requires_2fa=True,
                message="Vui lòng nhập mã xác thực 2FA",
            )
        if not user.totp_secret or not verify_totp(user.totp_secret, req.totp_code):
            record_login_attempt(db, username, ip, success=False)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Mã 2FA không chính xác hoặc đã hết hạn",
            )

    # 4. Successful login
    record_login_attempt(db, username, ip, success=True)
    user.last_login_at = datetime.now(UTC)

    # Create server session
    session_id = generate_session_token()
    csrf_token = generate_csrf_token()
    expires_at = datetime.now(UTC) + timedelta(hours=SESSION_LIFETIME_HOURS)

    sess = SessionModel(
        id=session_id,
        user_id=user.id,
        expires_at=expires_at,
        user_agent=request.headers.get("user-agent"),
        ip=ip,
    )
    db.add(sess)
    db.commit()

    record_audit(
        db,
        action="auth.login",
        channel="web",
        user_id=user.id,
        username=user.username,
        ip=ip,
        result="success",
    )

    # Set cookies
    # Note: Secure flag is True by default for production Caddy TLS
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=session_id,
        httponly=True,
        samesite="lax",
        secure=True,
        path="/",
        max_age=SESSION_LIFETIME_HOURS * 3600,
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,  # Accessible by frontend to attach to X-CSRF-Token header
        samesite="lax",
        secure=True,
        path="/",
        max_age=SESSION_LIFETIME_HOURS * 3600,
    )

    return LoginResponse(
        user_id=user.id,
        username=user.username,
        role=user.role,
        requires_2fa=False,
        csrf_token=csrf_token,
        message="Đăng nhập thành công",
    )


@router.post(
    "/2fa",
    response_model=LoginResponse,
    operation_id="auth_verify_2fa_login",
)
async def verify_2fa_login(
    req: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Direct endpoint to submit 2FA after credentials check."""
    return await login(req, request, response, db)


@router.post(
    "/logout",
    response_model=SuccessResponse,
    operation_id="auth_logout",
)
async def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    admin_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
):
    if admin_session:
        sess = db.query(SessionModel).filter(SessionModel.id == admin_session).first()
        if sess:
            record_audit(
                db,
                action="auth.logout",
                channel="web",
                user_id=sess.user_id,
                ip=get_client_ip(request),
                result="success",
            )
            db.delete(sess)
            db.commit()

    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    response.delete_cookie(CSRF_COOKIE_NAME, path="/")
    return SuccessResponse(message="Đã đăng xuất thành công")


@router.get(
    "/me",
    response_model=UserProfileResponse,
    operation_id="auth_get_me",
)
async def get_me(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    perms = sorted(user_permissions(db, user))
    role = db.query(Role).filter(Role.code == user.role).first()
    link = db.query(TelegramLink).filter(TelegramLink.user_id == user.id).first()
    return UserProfileResponse(
        id=user.id,
        username=user.username,
        role=user.role,
        role_name=role.name if role else None,
        permissions=perms,
        shop=ShopRef(id=user.shop.id, code=user.shop.code, name=user.shop.name) if user.shop else None,
        is_super_admin=is_super_admin(user),
        totp_enabled=user.totp_enabled,
        is_active=user.is_active,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
        telegram_linked=link is not None,
        telegram_username=link.telegram_username if link else None,
    )


@router.post(
    "/2fa/setup",
    response_model=TwoFactorSetupResponse,
    operation_id="auth_2fa_setup",
)
async def setup_2fa(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    secret = generate_totp_secret()
    user.totp_secret = secret
    db.commit()

    uri = get_totp_uri(secret, user.username)
    return TwoFactorSetupResponse(secret=secret, otpauth_uri=uri)


@router.post(
    "/2fa/verify",
    response_model=SuccessResponse,
    operation_id="auth_2fa_verify",
)
async def verify_2fa_setup(
    req: TwoFactorVerifyRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not user.totp_secret:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Chưa khởi tạo 2FA secret, vui lòng gọi /2fa/setup trước",
        )

    if not verify_totp(user.totp_secret, req.code):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mã 2FA không chính xác, vui lòng thử lại",
        )

    user.totp_enabled = True
    db.commit()

    record_audit(
        db,
        action="auth.2fa_enabled",
        channel="web",
        user_id=user.id,
        username=user.username,
        result="success",
    )
    return SuccessResponse(message="Xác thực và bật 2FA thành công")


@router.post(
    "/change-password",
    response_model=SuccessResponse,
    operation_id="auth_change_password",
)
async def change_password(
    req: ChangePasswordRequest,
    request: Request,
    user: User = Depends(get_current_user),
    admin_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
    db: Session = Depends(get_db),
):
    if not verify_password(req.old_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mật khẩu hiện tại không chính xác",
        )

    user.password_hash = hash_password(req.new_password)

    # Invalidate all other sessions for this user
    if admin_session:
        db.query(SessionModel).filter(
            SessionModel.user_id == user.id,
            SessionModel.id != admin_session,
        ).delete()
    else:
        db.query(SessionModel).filter(SessionModel.user_id == user.id).delete()

    db.commit()

    record_audit(
        db,
        action="auth.change_password",
        channel="web",
        user_id=user.id,
        username=user.username,
        ip=get_client_ip(request),
        result="success",
    )
    return SuccessResponse(message="Đổi mật khẩu thành công. Các phiên đăng nhập khác đã được đăng xuất.")
