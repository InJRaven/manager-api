
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from admin.schemas import AuditListResponse, AuditLogItem, ErrorResponse
from core.auth import require_permission
from core.database import get_db
from core.models import AuditLog, User

router = APIRouter(prefix="/audit", tags=["Audit"])


@router.get(
    "",
    response_model=AuditListResponse,
    operation_id="audit_list",
    responses={403: {"model": ErrorResponse}},
)
async def list_audit_logs(
    user_id: int | None = Query(default=None),
    channel: str | None = Query(default=None),
    action: str | None = Query(default=None),
    result: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    current_user: User = Depends(require_permission("audit:read")),
    db: Session = Depends(get_db),
):
    query = db.query(AuditLog)
    if user_id is not None:
        query = query.filter(AuditLog.user_id == user_id)
    if channel:
        query = query.filter(AuditLog.channel == channel)
    if action:
        query = query.filter(AuditLog.action == action)
    if result:
        query = query.filter(AuditLog.result == result)

    total = query.count()
    offset = (page - 1) * page_size
    records = query.order_by(AuditLog.created_at.desc()).offset(offset).limit(page_size).all()

    items = [
        AuditLogItem(
            id=r.id,
            user_id=r.user_id,
            username=r.username,
            channel=r.channel,
            action=r.action,
            target=r.target,
            payload_masked=r.payload_masked,
            result=r.result,
            ip=r.ip,
            created_at=r.created_at,
        )
        for r in records
    ]
    return AuditListResponse(items=items, total=total, page=page, page_size=page_size)
