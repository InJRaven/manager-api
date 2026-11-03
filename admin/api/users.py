from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from admin.schemas import (
    ErrorResponse,
    ShopRef,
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
from core.models import Role, SessionModel, Shop, TelegramLink, User
from core.rbac import SUPER_ADMIN_ROLE, is_super_admin
from core.security import hash_password

router = APIRouter(prefix="/users", tags=["Users"])


def _bad_request(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message)


def _resolve_role_shop(db: Session, role: str, shop_id: int | None) -> tuple[str, int | None]:
    """The main admin has no shop; every other role must belong to an active shop."""
    if not db.query(Role.id).filter(Role.code == role).first():
        raise _bad_request("Vai trò không tồn tại")
    if role == SUPER_ADMIN_ROLE:
        return role, None
    if shop_id is None:
        raise _bad_request("Vui lòng chọn shop cho tài khoản này")
    shop = db.query(Shop).filter(Shop.id == shop_id).first()
    if not shop or not shop.is_active:
        raise _bad_request("Shop không tồn tại hoặc đã bị tắt")
    return role, shop_id


def _get_target(db: Session, current_user: User, user_id: int) -> User:
    """Only the main admin reaches users of every shop; anyone else stays in their own shop."""
    target = db.query(User).filter(User.id == user_id).first()
    if not target or (not is_super_admin(current_user) and target.shop_id != current_user.shop_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy người dùng")
    return target


def _scoped_role_shop(db: Session, current_user: User, role: str, shop_id: int | None) -> tuple[str, int | None]:
    if not is_super_admin(current_user):
        if role == SUPER_ADMIN_ROLE:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Chỉ Admin chính được cấp vai trò này")
        shop_id = current_user.shop_id
    return _resolve_role_shop(db, role, shop_id)


def _other_active_admins(db: Session, user_id: int) -> int:
    return (
        db.query(User)
        .filter(User.role == SUPER_ADMIN_ROLE, User.is_active.is_(True), User.id != user_id)
        .count()
    )


def _to_item(u: User, telegram_linked: bool) -> UserListItem:
    return UserListItem(
        id=u.id,
        username=u.username,
        role=u.role,
        shop=ShopRef(id=u.shop.id, code=u.shop.code, name=u.shop.name) if u.shop else None,
        is_active=u.is_active,
        totp_enabled=u.totp_enabled,
        created_at=u.created_at,
        last_login_at=u.last_login_at,
        telegram_linked=telegram_linked,
    )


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
    query = db.query(User)
    if not is_super_admin(current_user):
        query = query.filter(User.shop_id == current_user.shop_id)
    users = query.order_by(User.id.asc()).all()
    user_ids = [u.id for u in users]
    linked_set = {
        row[0]
        for row in db.query(TelegramLink.user_id)
        .filter(TelegramLink.user_id.in_(user_ids))
        .all()
    }

    items = [_to_item(u, u.id in linked_set) for u in users]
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

    role, shop_id = _scoped_role_shop(db, current_user, req.role, req.shop_id)

    user = User(
        username=req.username.strip(),
        password_hash=hash_password(req.password),
        role=role,
        shop_id=shop_id,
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
        payload={"role": user.role, "shop_id": user.shop_id},
        ip=get_client_ip(request),
        result="success",
    )

    return _to_item(user, False)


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
    target_user = _get_target(db, current_user, user_id)

    if target_user.id == current_user.id and req.is_active is False:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Không thể tự vô hiệu hoá tài khoản của chính mình")

    if "role" in req.model_fields_set or "shop_id" in req.model_fields_set:
        new_role = req.role if req.role is not None else target_user.role
        new_shop = req.shop_id if "shop_id" in req.model_fields_set else target_user.shop_id
        if target_user.id == current_user.id and new_role != current_user.role:
            raise _bad_request("Không thể tự đổi vai trò của chính mình")
        if (
            target_user.role == SUPER_ADMIN_ROLE
            and new_role != SUPER_ADMIN_ROLE
            and not _other_active_admins(db, target_user.id)
        ):
            raise _bad_request("Phải còn ít nhất một Admin chính")
        target_user.role, target_user.shop_id = _scoped_role_shop(db, current_user, new_role, new_shop)
        # Force a fresh login so the web UI reloads the new role/shop.
        db.query(SessionModel).filter(SessionModel.user_id == target_user.id).delete()

    if req.is_active is not None:
        if (
            req.is_active is False
            and target_user.role == SUPER_ADMIN_ROLE
            and not _other_active_admins(db, target_user.id)
        ):
            raise _bad_request("Phải còn ít nhất một Admin chính")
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
    return _to_item(target_user, link is not None)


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
    target_user = _get_target(db, current_user, user_id)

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

    target_user = _get_target(db, current_user, user_id)

    if target_user.role == SUPER_ADMIN_ROLE and not _other_active_admins(db, target_user.id):
        raise _bad_request("Phải còn ít nhất một Admin chính")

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
