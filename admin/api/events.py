import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from admin.schemas import CanvaEventItem, CanvaEventListResponse, ErrorResponse
from core.auth import require_permission
from core.database import get_db
from core.models import CanvaEvent, User
from core.scope import allowed_pools

router = APIRouter(prefix="/events", tags=["Events"])


def _event_pool(r: CanvaEvent) -> str | None:
    try:
        return json.loads(r.payload_json).get("pool")
    except Exception:
        return None


@router.get(
    "",
    response_model=CanvaEventListResponse,
    operation_id="events_list",
    responses={403: {"model": ErrorResponse}},
)
async def list_canva_events(
    type: str | None = Query(default=None),
    order_code: str | None = Query(default=None),
    after: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    current_user: User = Depends(require_permission("canva:read")),
    db: Session = Depends(get_db),
):
    query = db.query(CanvaEvent)
    if type:
        query = query.filter(CanvaEvent.type == type)
    if order_code:
        query = query.filter(CanvaEvent.order_code == order_code)
    if after > 0:
        query = query.filter(CanvaEvent.seq > after)

    allowed = allowed_pools(current_user)
    if allowed is None:
        total = query.count()
        records = query.order_by(CanvaEvent.seq.desc()).limit(limit).all()
    else:
        # The pool lives only in the JSON payload; filter the recent window in Python.
        window = query.order_by(CanvaEvent.seq.desc()).limit(2000).all()
        matching = [r for r in window if _event_pool(r) in allowed]
        total = len(matching)
        records = matching[:limit]

    items = []
    for r in records:
        try:
            payload = json.loads(r.payload_json)
        except Exception:
            payload = {}
        items.append(
            CanvaEventItem(
                id=r.id,
                event_id=r.event_id,
                seq=r.seq,
                type=r.type,
                order_code=r.order_code,
                email=r.email,
                team_ref=r.team_ref,
                payload=payload,
                at=r.at,
                received_at=r.received_at,
            )
        )

    return CanvaEventListResponse(items=items, total=total)
