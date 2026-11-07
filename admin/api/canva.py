from fastapi import APIRouter, Depends, Form, Query, Request
from sqlalchemy.orm import Session

from admin.schemas import (
    CancelRequest,
    DeletePendingRequest,
    DirectTeamInviteRequest,
    ErrorResponse,
    HistoryDeleteRequest,
    InviteCreateRequest,
    InviteCreateResponse,
    ManualResolveRequest,
    MemberCustomerUpdateRequest,
    MemberJoinedAtUpdateRequest,
    MemberExpirationUpdateRequest,
    OpsPauseRequest,
    OrderExtendRequest,
    ReinviteRequest,
    RemoveMemberRequest,
    SessionImportJsonRequest,
    StockResponse,
    TeamCreateRequest,
    TeamPoolUpdateRequest,
)
from core.audit import record_audit
from core.auth import check_user_permission, get_client_ip, get_current_user, require_permission
from core.canva_client import canva_client, current_actor
from core.database import get_db
from core.models import User
from core.scope import (
    allowed_pools,
    pool_options,
    require_known_pool,
    require_order,
    require_pool,
    require_super_admin,
    require_team,
    scoped_teams,
)


async def _set_actor(user: User = Depends(get_current_user)) -> None:
    # Async on purpose: a sync dependency runs in a worker thread and its
    # ContextVar change would not reach the endpoint.
    current_actor.set(user.username)


router = APIRouter(prefix="/canva", tags=["Canva"], dependencies=[Depends(_set_actor)])


# --- Health & Stock ---
@router.get(
    "/health",
    operation_id="canva_get_health",
    responses={403: {"model": ErrorResponse}},
)
async def get_canva_health(
    pool: str = "canva_default",
    check_itoken: bool = True,
    current_user: User = Depends(require_permission("canva:read")),
):
    require_pool(current_user, pool)
    return await canva_client.get_health(pool=pool, check_itoken=check_itoken)


@router.get(
    "/stock",
    response_model=StockResponse,
    operation_id="canva_get_stock",
    responses={403: {"model": ErrorResponse}},
)
async def get_canva_stock(
    pool: str = "canva_default",
    current_user: User = Depends(require_permission("canva:read")),
):
    require_pool(current_user, pool)
    return await canva_client.get_stock(pool=pool)


@router.get(
    "/pools",
    operation_id="canva_get_pools",
    responses={403: {"model": ErrorResponse}},
)
async def get_canva_pools(
    current_user: User = Depends(require_permission("canva:read")),
    db: Session = Depends(get_db),
):
    """Pools the user may use, labelled by shop (Sếp Tú · PRO ...). Main admin also
    gets the unassigned PRO / EDU pools."""
    return {"pools": pool_options(db, current_user)}


# --- Sessions (Canva Accounts) ---
@router.get(
    "/sessions",
    operation_id="canva_get_sessions",
    responses={403: {"model": ErrorResponse}},
)
async def get_canva_sessions(
    current_user: User = Depends(require_permission("canva:admin_mutate")),
):
    return await canva_client.get_sessions()


@router.post(
    "/sessions/import-form",
    operation_id="canva_import_session_form",
    responses={400: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
)
async def import_session_form(
    request: Request,
    raw_cookie: str = Form(...),
    external_team_id: str | None = Form(None),
    label: str | None = Form(None),
    owner_email: str | None = Form(None),
    owner_name: str | None = Form(None),
    pool: str = Form("canva_default"),
    current_user: User = Depends(require_permission("canva:admin_mutate")),
    db: Session = Depends(get_db),
):
    require_known_pool(db, current_user, pool)
    result = await canva_client.import_session_form(
        raw_cookie=raw_cookie,
        external_team_id=external_team_id,
        label=label,
        owner_email=owner_email,
        owner_name=owner_name,
        pool=pool,
    )
    # Mask raw cookie: only audit that cookie was imported
    record_audit(
        db,
        action="canva.session_import",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=label or owner_email or external_team_id,
        payload={"label": label, "pool": pool, "external_team_id": external_team_id, "cookie": "[MASKED]"},
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.post(
    "/sessions/import",
    operation_id="canva_import_session_json",
    responses={400: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
)
async def import_session_json(
    req: SessionImportJsonRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:admin_mutate")),
    db: Session = Depends(get_db),
):
    require_known_pool(db, current_user, req.pool)
    result = await canva_client.import_session(req.model_dump(mode="json", exclude_none=True))
    record_audit(
        db,
        action="canva.session_import",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=req.label or req.owner_email or req.external_team_id,
        payload={"label": req.label, "pool": req.pool, "external_team_id": req.external_team_id, "cookie": "[MASKED]"},
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.post(
    "/sessions/{account_id}/pause-all-teams",
    operation_id="canva_pause_all_teams",
    responses={403: {"model": ErrorResponse}},
)
async def pause_all_teams(
    account_id: int,
    request: Request,
    current_user: User = Depends(require_permission("canva:team_mutate")),
    db: Session = Depends(get_db),
):
    # An account's teams can belong to several shops.
    require_super_admin(current_user)
    result = await canva_client.pause_all_teams(account_id)
    record_audit(
        db,
        action="canva.account_pause_all_teams",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=f"account:{account_id}",
        ip=get_client_ip(request),
        result="success",
    )
    return result


# --- Teams & Members ---
@router.get(
    "/teams",
    operation_id="canva_get_teams",
    responses={403: {"model": ErrorResponse}},
)
async def get_canva_teams(
    pool: str | None = Query(default=None),
    include_inactive: bool = Query(default=True),
    include_roster: bool = Query(default=False),
    current_user: User = Depends(require_permission("canva:read")),
):
    if pool:
        require_pool(current_user, pool)
    result = await canva_client.get_teams(
        pool=pool,
        include_inactive=include_inactive,
        include_roster=include_roster,
    )
    allowed = allowed_pools(current_user)
    if allowed is not None and isinstance(result, dict):
        result = {**result, "teams": [t for t in result.get("teams", []) if t.get("pool") in allowed]}
    return result


@router.post(
    "/teams",
    operation_id="canva_create_team",
    responses={400: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
)
async def create_canva_team(
    req: TeamCreateRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:admin_mutate")),
    db: Session = Depends(get_db),
):
    require_known_pool(db, current_user, req.pool)
    result = await canva_client.create_team(req.model_dump(mode="json", exclude_none=True))
    record_audit(
        db,
        action="canva.team_create",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=req.team_name,
        payload=req.model_dump(mode="json", exclude_none=True),
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.post(
    "/teams/scan-all",
    operation_id="canva_scan_all_teams",
    responses={403: {"model": ErrorResponse}},
)
async def scan_all_teams(
    request: Request,
    current_user: User = Depends(require_permission("canva:team_mutate")),
    db: Session = Depends(get_db),
):
    if allowed_pools(current_user) is None:
        result = await canva_client.scan_all_teams()
    else:
        # Shop users only rescan their own teams.
        teams = await scoped_teams(current_user)
        for t in teams:
            await canva_client.scan_team(t["id"])
        result = {"status": "ok", "scanned": len(teams)}
    record_audit(
        db,
        action="canva.scan_all",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.post(
    "/teams/{team_id}/scan",
    operation_id="canva_scan_team",
    responses={403: {"model": ErrorResponse}},
)
async def scan_team(
    team_id: str,
    request: Request,
    current_user: User = Depends(require_permission("canva:team_mutate")),
    db: Session = Depends(get_db),
):
    await require_team(current_user, team_id)
    result = await canva_client.scan_team(team_id)
    record_audit(
        db,
        action="canva.team_scan",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=f"team:{team_id}",
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.get(
    "/teams/{team_id}/roster",
    operation_id="canva_get_team_roster",
    responses={403: {"model": ErrorResponse}},
)
async def get_team_roster(
    team_id: str,
    current_user: User = Depends(require_permission("canva:read")),
):
    await require_team(current_user, team_id)
    return await canva_client.get_roster(team_id)


@router.post(
    "/teams/{team_id}/pool",
    operation_id="canva_set_team_pool",
    responses={400: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
async def set_team_pool(
    team_id: str,
    req: TeamPoolUpdateRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:team_mutate")),
    db: Session = Depends(get_db),
):
    """Gán team cho shop (= chuyển sang pool của shop). Chỉ Admin chính."""
    require_super_admin(current_user)
    require_known_pool(db, current_user, req.pool)
    result = await canva_client.set_team_pool(team_id, req.pool)
    record_audit(
        db,
        action="canva.team_pool",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=f"team:{team_id}",
        payload={"pool": req.pool, "previous_pool": result.get("previous_pool")},
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.post(
    "/teams/{team_id}/ops-pause",
    operation_id="canva_pause_team",
    responses={403: {"model": ErrorResponse}},
)
async def pause_team(
    team_id: str,
    req: OpsPauseRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:team_mutate")),
    db: Session = Depends(get_db),
):
    await require_team(current_user, team_id)
    result = await canva_client.pause_team(team_id, ops_paused=req.ops_paused, reason=req.reason)
    action_name = "canva.team_pause" if req.ops_paused else "canva.team_resume"
    record_audit(
        db,
        action=action_name,
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=f"team:{team_id}",
        payload=req.model_dump(mode="json", exclude_none=True),
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.post(
    "/teams/{team_id}/invite",
    operation_id="canva_direct_team_invite",
    responses={403: {"model": ErrorResponse}},
)
async def direct_team_invite(
    team_id: str,
    req: DirectTeamInviteRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:invite_mutate")),
    db: Session = Depends(get_db),
):
    await require_team(current_user, team_id)
    result = await canva_client.direct_invite(team_id, req.model_dump(mode="json", exclude_none=True))
    record_audit(
        db,
        action="canva.direct_invite",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=f"team:{team_id}, email:{req.email}",
        payload=req.model_dump(mode="json", exclude_none=True),
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.post(
    "/teams/{team_id}/pending/delete",
    operation_id="canva_delete_pending_invite",
    responses={403: {"model": ErrorResponse}},
)
async def delete_pending_invite(
    team_id: str,
    req: DeletePendingRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:member_mutate")),
    db: Session = Depends(get_db),
):
    await require_team(current_user, team_id)
    result = await canva_client.delete_pending_invite(team_id, req.email)
    record_audit(
        db,
        action="canva.pending_delete",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=f"team:{team_id}, email:{req.email}",
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.post(
    "/teams/{team_id}/members/remove",
    operation_id="canva_remove_member",
    responses={403: {"model": ErrorResponse}},
)
async def remove_member(
    team_id: str,
    req: RemoveMemberRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:member_mutate")),
    db: Session = Depends(get_db),
):
    await require_team(current_user, team_id)
    result = await canva_client.remove_member(team_id, user_id=req.user_id, email=req.email, reason=req.reason)
    record_audit(
        db,
        action="canva.member_remove",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=f"team:{team_id}, user:{req.user_id or req.email}",
        payload=req.model_dump(mode="json", exclude_none=True),
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.get(
    "/history",
    operation_id="canva_membership_history",
    responses={403: {"model": ErrorResponse}},
)
async def membership_history(
    team_id: int | None = Query(default=None),
    email: str | None = Query(default=None),
    action: str | None = Query(default=None),
    pool: list[str] | None = Query(default=None),
    since: str | None = Query(default=None),
    until: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(require_permission("canva:history_read")),
):
    """Lịch sử mời / vào team / kick / tự rời: chủ team (email + tên), thành viên
    (email, tên Canva, tên khách), lý do và người thao tác."""
    allowed = allowed_pools(current_user)
    if allowed is not None:
        if team_id is not None:
            await require_team(current_user, team_id)
        pool = sorted(set(pool) & allowed) if pool else sorted(allowed)
        if not pool:
            return {"items": [], "total": 0, "limit": limit, "offset": offset}
    params = {
        "team_id": team_id,
        "email": email,
        "action": action,
        "pool": pool,
        "since": since,
        "until": until,
        "limit": limit,
        "offset": offset,
    }
    return await canva_client.get_history({k: v for k, v in params.items() if v is not None})


@router.post(
    "/history/delete",
    operation_id="canva_membership_history_delete",
    responses={403: {"model": ErrorResponse}},
)
async def delete_membership_history(
    req: HistoryDeleteRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:history_delete")),
    db: Session = Depends(get_db),
):
    # History of every shop lives in one table; only the main admin deletes.
    require_super_admin(current_user)
    result = await canva_client.delete_history(req.model_dump(mode="json", exclude_none=True))
    record_audit(
        db,
        action="canva.history_delete",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target="all" if req.all else f"{len(req.ids or [])} rows",
        payload={"all": req.all, "ids": req.ids, "deleted": result.get("deleted")},
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.post(
    "/teams/{team_id}/members/customer",
    operation_id="canva_update_member_customer",
    responses={403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def update_member_customer(
    team_id: str,
    req: MemberCustomerUpdateRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:member_mutate")),
    db: Session = Depends(get_db),
):
    """Admin-facing customer name for a seat; stored in the service DB only, not on Canva."""
    await require_team(current_user, team_id)
    payload = req.model_dump(mode="json")
    result = await canva_client.update_member_customer(team_id, payload)
    record_audit(
        db,
        action="canva.member_customer",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=f"team:{team_id}, email:{req.email}",
        payload=payload,
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.post(
    "/teams/{team_id}/members/joined-at",
    operation_id="canva_update_member_joined_at",
    responses={400: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def update_member_joined_at(
    team_id: str,
    req: MemberJoinedAtUpdateRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:member_mutate")),
    db: Session = Depends(get_db),
):
    """Real join date checked by an admin; derived expiries follow it."""
    await require_team(current_user, team_id)
    payload = req.model_dump(mode="json")
    result = await canva_client.update_member_joined_at(team_id, payload)
    record_audit(
        db,
        action="canva.member_joined_at",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=f"team:{team_id}, email:{req.email}",
        payload=payload,
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.post(
    "/teams/{team_id}/members/expiration",
    operation_id="canva_update_member_expiration",
    responses={403: {"model": ErrorResponse}},
)
async def update_member_expiration(
    team_id: str,
    req: MemberExpirationUpdateRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:member_mutate")),
    db: Session = Depends(get_db),
):
    await require_team(current_user, team_id)
    result = await canva_client.update_member_expiration(team_id, req.model_dump(mode="json", exclude_none=True))
    record_audit(
        db,
        action="canva.member_expiration",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=f"team:{team_id}, email:{req.email}",
        payload=req.model_dump(mode="json", exclude_none=True),
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.get(
    "/members/expiring",
    operation_id="canva_get_expiring_members",
    responses={403: {"model": ErrorResponse}},
)
async def get_expiring_members(
    within_days: int | None = Query(default=None),
    expired_only: bool = Query(default=False),
    team_id: str | None = Query(default=None),
    current_user: User = Depends(require_permission("canva:read")),
):
    if team_id is not None:
        await require_team(current_user, team_id)
    result = await canva_client.get_expiring_members(
        within_days=within_days,
        expired_only=expired_only,
        team_id=team_id,
    )
    allowed = allowed_pools(current_user)
    if allowed is not None and isinstance(result, dict):
        members = [m for m in result.get("members", []) if m.get("pool") in allowed]
        result = {**result, "members": members, "count": len(members)}
    return result


@router.post(
    "/members/expire-sweep",
    operation_id="canva_sweep_expired_members",
    responses={403: {"model": ErrorResponse}},
)
async def sweep_expired_members(
    request: Request,
    current_user: User = Depends(require_permission("canva:member_mutate")),
    db: Session = Depends(get_db),
):
    require_super_admin(current_user)
    result = await canva_client.sweep_expired_members()
    record_audit(
        db,
        action="canva.expire_sweep",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        ip=get_client_ip(request),
        result="success",
    )
    return result


# --- Invites (Orders) ---
@router.get(
    "/invites",
    operation_id="canva_get_invites",
    responses={403: {"model": ErrorResponse}},
)
async def get_canva_invites(
    status: str | None = Query(default=None),
    pool: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=200),
    reveal: bool = Query(default=False),
    current_user: User = Depends(require_permission("canva:read")),
):
    # Enforce permission check for email reveal
    can_reveal = check_user_permission(current_user, "canva:email_reveal")
    effective_reveal = reveal and can_reveal
    allowed = allowed_pools(current_user)
    if allowed is None:
        return await canva_client.get_invites(status=status, pool=pool, q=q, limit=limit, reveal=effective_reveal)
    if pool:
        require_pool(current_user, pool)
    # One call per pool of the shop, merged newest first.
    invites: list = []
    for p in [pool] if pool else sorted(allowed):
        res = await canva_client.get_invites(status=status, pool=p, q=q, limit=limit, reveal=effective_reveal)
        invites += res.get("invites", []) if isinstance(res, dict) else res
    invites.sort(key=lambda i: i.get("id") or 0, reverse=True)
    return {"invites": invites[:limit]}


@router.post(
    "/invites",
    response_model=InviteCreateResponse,
    operation_id="canva_create_invite",
    responses={400: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
async def create_invite(
    req: InviteCreateRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:invite_mutate")),
    db: Session = Depends(get_db),
):
    require_pool(current_user, req.pool)
    result = await canva_client.create_invite(req.model_dump(mode="json", exclude_none=True))
    record_audit(
        db,
        action="canva.invite_create",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=f"order:{req.order_code}, email:{req.email}",
        payload=req.model_dump(mode="json", exclude_none=True),
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.get(
    "/invites/{order_code}",
    operation_id="canva_get_invite_detail",
    responses={403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def get_invite_detail(
    order_code: str,
    current_user: User = Depends(require_permission("canva:read")),
):
    await require_order(current_user, order_code)
    return await canva_client.get_invite(order_code)


@router.post(
    "/invites/{order_code}/reinvite",
    response_model=InviteCreateResponse,
    operation_id="canva_reinvite",
    responses={403: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
async def reinvite(
    order_code: str,
    req: ReinviteRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:invite_mutate")),
    db: Session = Depends(get_db),
):
    await require_order(current_user, order_code)
    result = await canva_client.reinvite(order_code, req.model_dump(mode="json", exclude_none=True))
    record_audit(
        db,
        action="canva.invite_reinvite",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=f"order:{order_code}, email:{req.email}",
        payload=req.model_dump(mode="json", exclude_none=True),
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.post(
    "/invites/{order_code}/extend",
    operation_id="canva_extend_invite",
    responses={403: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
async def extend_invite(
    order_code: str,
    req: OrderExtendRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:invite_mutate")),
    db: Session = Depends(get_db),
):
    await require_order(current_user, order_code)
    result = await canva_client.extend_invite(order_code, req.model_dump(mode="json", exclude_none=True))
    record_audit(
        db,
        action="canva.invite_extend",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=f"order:{order_code}",
        payload=req.model_dump(mode="json", exclude_none=True),
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.post(
    "/invites/{order_code}/cancel",
    operation_id="canva_cancel_invite",
    responses={403: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
async def cancel_invite(
    order_code: str,
    req: CancelRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:invite_mutate")),
    db: Session = Depends(get_db),
):
    await require_order(current_user, order_code)
    require_pool(current_user, req.pool)
    result = await canva_client.cancel_invite(order_code, pool=req.pool)
    record_audit(
        db,
        action="canva.invite_cancel",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=f"order:{order_code}",
        payload=req.model_dump(mode="json", exclude_none=True),
        ip=get_client_ip(request),
        result="success",
    )
    return result


@router.post(
    "/invites/{order_code}/resolve",
    operation_id="canva_resolve_invite",
    responses={403: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
async def resolve_invite(
    order_code: str,
    req: ManualResolveRequest,
    request: Request,
    current_user: User = Depends(require_permission("canva:invite_mutate")),
    db: Session = Depends(get_db),
):
    await require_order(current_user, order_code)
    result = await canva_client.resolve_invite(order_code, resolution=req.resolution, note=req.note)
    record_audit(
        db,
        action="canva.invite_resolve",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        target=f"order:{order_code}",
        payload=req.model_dump(mode="json", exclude_none=True),
        ip=get_client_ip(request),
        result="success",
    )
    return result
