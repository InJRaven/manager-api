import json
import logging
import time
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from core.config import settings
from core.database import get_db
from core.events import broadcaster, store_canva_event, verify_webhook_signature
from core.models import Nonce

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/canva", tags=["Internal"])


@router.post("/events")
async def receive_canva_event_webhook(
    request: Request,
    db: Session = Depends(get_db),
    x_timestamp: str | None = Header(default=None, alias="X-Timestamp"),
    x_nonce: str | None = Header(default=None, alias="X-Nonce"),
    x_signature: str | None = Header(default=None, alias="X-Signature"),
):
    if not x_timestamp or not x_nonce or not x_signature:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing HMAC security headers (X-Timestamp, X-Nonce, X-Signature)",
        )

    # 1. Verify timestamp drift (<= 300s)
    try:
        ts = int(x_timestamp)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid X-Timestamp header")

    now_ts = int(time.time())
    if abs(now_ts - ts) > 300:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Webhook timestamp outside acceptable 300s window",
        )

    # 2. Check nonce replay
    existing_nonce = db.query(Nonce).filter(Nonce.nonce == x_nonce).first()
    if existing_nonce:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Webhook nonce already seen",
        )

    # 3. Read raw body bytes
    body_bytes = await request.body()

    # 4. Verify signature
    # Reconstruct raw_target (path + query)
    raw_target = request.url.path
    if request.url.query:
        raw_target += f"?{request.url.query}"

    valid = verify_webhook_signature(
        secret=settings.CANVA_EVENT_SECRET,
        ts=ts,
        nonce=x_nonce,
        method=request.method,
        raw_target=raw_target,
        body=body_bytes,
        expected_sig=x_signature,
    )
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid HMAC signature",
        )

    # Record nonce
    db.add(Nonce(nonce=x_nonce, created_at=datetime.now(UTC)))
    db.commit()

    # 5. Parse and store event
    try:
        event_data = json.loads(body_bytes.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Malformed JSON event body: {exc}",
        )

    is_new = store_canva_event(db, event_data)
    if is_new:
        await broadcaster.broadcast(event_data)

    return {"status": "accepted", "event_id": event_data.get("event_id")}
