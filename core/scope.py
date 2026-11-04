"""Which Canva pools (and so which teams, orders and history) a user may see.

Each shop owns one pool per plan, named `<SHOP_CODE>_<KIND>` (e.g. TU_PRO,
HA_EDU); assigning a team to a shop means putting it in one of those pools,
and the service then only places that shop's orders in its teams. Pools not
owned by any shop (the original PRO / EDU) are "unassigned" and visible to the
main admin only. Out-of-scope teams and orders answer 404, as if absent.
"""

from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from core.canva_client import canva_client
from core.models import Shop, User
from core.rbac import is_super_admin

POOL_KINDS = ("PRO", "EDU")
UNASSIGNED_POOLS = POOL_KINDS


def shop_pool(shop_code: str, kind: str) -> str:
    return f"{shop_code}_{kind}"


def allowed_pools(user: User) -> set[str] | None:
    """None = no restriction (main admin)."""
    if is_super_admin(user):
        return None
    if user.shop is None or not user.shop.is_active:
        return set()
    return {shop_pool(user.shop.code, k) for k in POOL_KINDS}


def pool_options(db: Session, user: User) -> list[dict[str, Any]]:
    """Pools the user can pick (import, invite, filters), labelled by shop."""
    if is_super_admin(user):
        shops = db.query(Shop).filter(Shop.is_active.is_(True)).order_by(Shop.id).all()
    else:
        shops = [user.shop] if user.shop is not None and user.shop.is_active else []
    options = [
        {
            "pool": shop_pool(s.code, k),
            "kind": k,
            "shop_code": s.code,
            "shop_name": s.name,
            "label": f"{s.name} · {k}",
        }
        for s in shops
        for k in POOL_KINDS
    ]
    if is_super_admin(user):
        options += [
            {"pool": k, "kind": k, "shop_code": None, "shop_name": None, "label": f"Chưa gán shop · {k}"}
            for k in UNASSIGNED_POOLS
        ]
    return options


def _not_found(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)


def require_pool(user: User, pool: str | None) -> None:
    allowed = allowed_pools(user)
    if allowed is not None and pool not in allowed:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="pool_forbidden")


def require_known_pool(db: Session, user: User, pool: str) -> None:
    if pool not in {o["pool"] for o in pool_options(db, user)}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Pool / shop không hợp lệ")


async def scoped_teams(user: User) -> list[dict[str, Any]]:
    res = await canva_client.get_teams(pool=None, include_inactive=True, include_roster=False)
    teams = res["teams"] if isinstance(res, dict) else res
    allowed = allowed_pools(user)
    return teams if allowed is None else [t for t in teams if t.get("pool") in allowed]


async def require_team(user: User, team_id: str | int) -> None:
    if allowed_pools(user) is None:
        return
    if not any(str(t.get("id")) == str(team_id) for t in await scoped_teams(user)):
        raise _not_found("team_not_found")


async def require_order(user: User, order_code: str) -> None:
    allowed = allowed_pools(user)
    if allowed is None:
        return
    detail = await canva_client.get_invite(order_code)
    if detail.get("pool") not in allowed:
        raise _not_found("not_found")


def require_super_admin(user: User) -> None:
    if not is_super_admin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="permission_denied: requires main admin")
