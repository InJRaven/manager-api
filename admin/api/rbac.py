from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from admin.schemas import (
    ErrorResponse,
    PermissionItem,
    RoleCreateRequest,
    RoleItem,
    RoleUpdateRequest,
    ShopCreateRequest,
    ShopItem,
    ShopUpdateRequest,
    SuccessResponse,
)
from core.audit import record_audit
from core.auth import get_client_ip, require_permission, require_super_admin
from core.database import get_db
from core.models import Permission, Role, RolePermission, Shop, User
from core.rbac import SUPER_ADMIN_ROLE, is_super_admin, role_permissions

router = APIRouter(tags=["Roles & Shops"])


def _audit(db: Session, request: Request, user: User, action: str, target: str, payload: dict | None = None):
    record_audit(
        db,
        action=action,
        channel="web",
        user_id=user.id,
        username=user.username,
        target=target,
        payload=payload,
        ip=get_client_ip(request),
        result="success",
    )


def _permission_ids(db: Session, codes: list[str]) -> list[int]:
    found = dict(db.query(Permission.code, Permission.id).filter(Permission.code.in_(codes)).all())
    unknown = sorted(set(codes) - set(found))
    if unknown:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Quyền không tồn tại: {', '.join(unknown)}")
    return list(found.values())


def _role_item(db: Session, role: Role, user_counts: dict[str, int]) -> RoleItem:
    return RoleItem(
        code=role.code,
        name=role.name,
        description=role.description,
        is_system=role.is_system,
        permissions=sorted(role_permissions(db, role.code)),
        user_count=user_counts.get(role.code, 0),
    )


def _get_role(db: Session, code: str) -> Role:
    role = db.query(Role).filter(Role.code == code).first()
    if not role:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy vai trò")
    return role


@router.get("/permissions", response_model=list[PermissionItem], operation_id="permissions_list")
async def list_permissions(
    current_user: User = Depends(require_permission("users:manage")),
    db: Session = Depends(get_db),
):
    perms = db.query(Permission).order_by(Permission.module, Permission.code).all()
    return [PermissionItem(code=p.code, name=p.name, module=p.module) for p in perms]


@router.get("/roles", response_model=list[RoleItem], operation_id="roles_list")
async def list_roles(
    current_user: User = Depends(require_permission("users:manage")),
    db: Session = Depends(get_db),
):
    user_counts = dict(db.query(User.role, func.count(User.id)).group_by(User.role).all())
    roles = db.query(Role).order_by(Role.id).all()
    # Shop-level managers cannot hand out the main admin role, so do not offer it.
    if not is_super_admin(current_user):
        roles = [r for r in roles if r.code != SUPER_ADMIN_ROLE]
    return [_role_item(db, r, user_counts) for r in roles]


@router.post(
    "/roles",
    response_model=RoleItem,
    operation_id="roles_create",
    responses={400: {"model": ErrorResponse}},
)
async def create_role(
    req: RoleCreateRequest,
    request: Request,
    current_user: User = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    if db.query(Role.id).filter(Role.code == req.code).first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Mã vai trò đã tồn tại")
    role = Role(code=req.code, name=req.name, description=req.description, is_system=False)
    db.add(role)
    db.flush()
    db.add_all(RolePermission(role_id=role.id, permission_id=pid) for pid in _permission_ids(db, req.permissions))
    db.commit()
    _audit(db, request, current_user, "roles.create", role.code, {"permissions": req.permissions})
    return _role_item(db, role, {})


@router.patch(
    "/roles/{code}",
    response_model=RoleItem,
    operation_id="roles_update",
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def update_role(
    code: str,
    req: RoleUpdateRequest,
    request: Request,
    current_user: User = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    role = _get_role(db, code)
    if req.name is not None:
        role.name = req.name
    if "description" in req.model_fields_set:
        role.description = req.description
    if req.permissions is not None:
        if role.code == SUPER_ADMIN_ROLE:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Admin chính luôn có toàn bộ quyền")
        ids = _permission_ids(db, req.permissions)
        db.query(RolePermission).filter(RolePermission.role_id == role.id).delete()
        db.add_all(RolePermission(role_id=role.id, permission_id=pid) for pid in ids)
    db.commit()
    _audit(db, request, current_user, "roles.update", role.code, req.model_dump(exclude_unset=True))
    user_counts = dict(db.query(User.role, func.count(User.id)).filter(User.role == role.code).group_by(User.role).all())
    return _role_item(db, role, user_counts)


@router.delete(
    "/roles/{code}",
    response_model=SuccessResponse,
    operation_id="roles_delete",
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def delete_role(
    code: str,
    request: Request,
    current_user: User = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    role = _get_role(db, code)
    if role.is_system:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Không thể xoá vai trò hệ thống")
    if db.query(User.id).filter(User.role == role.code).first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Vai trò đang được gán cho tài khoản")
    db.delete(role)
    db.commit()
    _audit(db, request, current_user, "roles.delete", code)
    return SuccessResponse(message=f"Đã xoá vai trò {code}")


def _shop_items(db: Session, shops: list[Shop]) -> list[ShopItem]:
    counts = dict(db.query(User.shop_id, func.count(User.id)).group_by(User.shop_id).all())
    return [
        ShopItem(id=s.id, code=s.code, name=s.name, is_active=s.is_active, user_count=counts.get(s.id, 0))
        for s in shops
    ]


@router.get("/shops", response_model=list[ShopItem], operation_id="shops_list")
async def list_shops(
    current_user: User = Depends(require_permission("users:manage")),
    db: Session = Depends(get_db),
):
    query = db.query(Shop)
    if not is_super_admin(current_user):
        query = query.filter(Shop.id == current_user.shop_id)
    return _shop_items(db, query.order_by(Shop.id).all())


@router.post(
    "/shops",
    response_model=ShopItem,
    operation_id="shops_create",
    responses={400: {"model": ErrorResponse}},
)
async def create_shop(
    req: ShopCreateRequest,
    request: Request,
    current_user: User = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    if db.query(Shop.id).filter(Shop.code == req.code).first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Mã shop đã tồn tại")
    shop = Shop(code=req.code, name=req.name)
    db.add(shop)
    db.commit()
    _audit(db, request, current_user, "shops.create", shop.code, {"name": shop.name})
    return _shop_items(db, [shop])[0]


@router.patch(
    "/shops/{shop_id}",
    response_model=ShopItem,
    operation_id="shops_update",
    responses={404: {"model": ErrorResponse}},
)
async def update_shop(
    shop_id: int,
    req: ShopUpdateRequest,
    request: Request,
    current_user: User = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    shop = db.query(Shop).filter(Shop.id == shop_id).first()
    if not shop:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy shop")
    if req.name is not None:
        shop.name = req.name
    if req.is_active is not None:
        shop.is_active = req.is_active
    db.commit()
    _audit(db, request, current_user, "shops.update", shop.code, req.model_dump(exclude_unset=True))
    return _shop_items(db, [shop])[0]
