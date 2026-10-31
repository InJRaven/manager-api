from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from admin.schemas import (
    ErrorResponse,
    SuccessResponse,
    UserCreateRequest,
    UserListItem,
    UserListResponse,
    UserResetPasswordRequest,
    UserUpdateRequest,
)
from core.audit import record_audit
from core.auth import get_client_ip, require_permission
from core.database import get_db
from core.models import SessionModel, TelegramLink, User
from core.security import hash_password

router = APIRouter(prefix="/users", tags=["Users"])


@router.get(
    "",
    response_model=UserListResponse,
    operation_id="users_list",
    responses={403: {"model": ErrorResponse}},
)
async def list_users(
    current_user: User = Depends(require_permission("users:manage")),
    db: Session = Depends(get_db),
):
    users = db.query(User).order_by(User.id.asc()).all()
    user_ids = [u.id for u in users]
    linked_set = {
        row[0]
        for row in db.query(TelegramLink.user_id)
        .filter(TelegramLink.user_id.in_(user_ids))
        .all()
    }

    items = [
        UserListItem(
            id=u.id,
            username=u.username,
            role=u.role,
            is_active=u.is_active,
            totp_enabled=u.totp_enabled,
            created_at=u.created_at,
            last_login_at=u.last_login_at,
            telegram_linked=u.id in linked_set,
        )
        for u in users
    ]
    return UserListResponse(users=items, total=len(items))


@router.post(
    "",
    response_model=UserListItem,
    operation_id="users_create",
    responses={400: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
)
async def create_user(
    req: UserCreateRequest,
    request: Request,
    current_user: User = Depends(require_permission("users:manage")),
    db: Session = Depends(get_db),
):
    existing = db.query(User).filter(User.username == req.username.strip()).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tên người dùng đã tồn tại trong hệ thống",
        )

    if req.role not in ("owner", "operator", "viewer"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Role không hợp lệ. Chọn: owner, operator, viewer",
        )

    user = User(
        username=req.username.strip(),
        password_hash=hash_password(req.password),
        role=req.role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    record_audit(
        db,
        action="users.create",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=user.username,
        payload={"role": user.role},
        ip=get_client_ip(request),
        result="success",
    )

    return UserListItem(
        id=user.id,
        username=user.username,
        role=user.role,
        is_active=user.is_active,
        totp_enabled=user.totp_enabled,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
        telegram_linked=False,
    )


@router.patch(
    "/{user_id}",
    response_model=UserListItem,
    operation_id="users_update",
    responses={400: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def update_user(
    user_id: int,
    req: UserUpdateRequest,
    request: Request,
    current_user: User = Depends(require_permission("users:manage")),
    db: Session = Depends(get_db),
):
    target_user = db.query(User).filter(User.id == user_id).first()
    if not target_user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy người dùng")

    if target_user.id == current_user.id and req.is_active is False:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Không thể tự vô hiệu hoá tài khoản của chính mình")

    if req.role is not None:
        if req.role not in ("owner", "operator", "viewer"):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Role không hợp lệ")
        target_user.role = req.role

    if req.is_active is not None:
        target_user.is_active = req.is_active
        if not target_user.is_active:
            # Terminate active sessions
            db.query(SessionModel).filter(SessionModel.user_id == target_user.id).delete()

    db.commit()
    db.refresh(target_user)

    record_audit(
        db,
        action="users.update",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=target_user.username,
        payload=req.model_dump(exclude_unset=True),
        ip=get_client_ip(request),
        result="success",
    )

    link = db.query(TelegramLink).filter(TelegramLink.user_id == target_user.id).first()
    return UserListItem(
        id=target_user.id,
        username=target_user.username,
        role=target_user.role,
        is_active=target_user.is_active,
        totp_enabled=target_user.totp_enabled,
        created_at=target_user.created_at,
        last_login_at=target_user.last_login_at,
        telegram_linked=link is not None,
    )


@router.post(
    "/{user_id}/reset-password",
    response_model=SuccessResponse,
    operation_id="users_reset_password",
    responses={403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def reset_password(
    user_id: int,
    req: UserResetPasswordRequest,
    request: Request,
    current_user: User = Depends(require_permission("users:manage")),
    db: Session = Depends(get_db),
):
    target_user = db.query(User).filter(User.id == user_id).first()
    if not target_user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy người dùng")

    target_user.password_hash = hash_password(req.new_password)
    # Log out user from all active sessions
    db.query(SessionModel).filter(SessionModel.user_id == target_user.id).delete()
    db.commit()

    record_audit(
        db,
        action="users.reset_password",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=target_user.username,
        ip=get_client_ip(request),
        result="success",
    )
    return SuccessResponse(message=f"Đã đặt lại mật khẩu cho tài khoản {target_user.username}")


@router.delete(
    "/{user_id}",
    response_model=SuccessResponse,
    operation_id="users_delete",
    responses={400: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def delete_user(
    user_id: int,
    request: Request,
    current_user: User = Depends(require_permission("users:manage")),
    db: Session = Depends(get_db),
):
    if user_id == current_user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Không thể xóa tài khoản của chính mình")

    target_user = db.query(User).filter(User.id == user_id).first()
    if not target_user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy người dùng")

    username = target_user.username
    db.delete(target_user)
    db.commit()

    record_audit(
        db,
        action="users.delete",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=username,
        ip=get_client_ip(request),
        result="success",
    )
    return SuccessResponse(message=f"Đã xóa người dùng {username}")
