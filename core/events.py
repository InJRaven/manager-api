import asyncio
import hashlib
import hmac
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, quote

from sqlalchemy.orm import Session

from core.canva_client import canva_client
from core.database import SessionLocal
from core.models import CanvaEvent, EventCursor, Nonce

logger = logging.getLogger(__name__)

_SAFE = "-._~"


def canonical_target(raw_target: str) -> str:
    path, sep, query = raw_target.partition("?")
    if not sep:
        return path
    pairs = sorted(parse_qsl(query, keep_blank_values=True), key=lambda kv: (kv[0], kv[1]))
    return path + "?" + "&".join(f"{quote(k, safe=_SAFE)}={quote(v, safe=_SAFE)}" for k, v in pairs)


def sign(secret: str, ts: int, nonce: str, method: str, raw_target: str, body: bytes) -> str:
    msg = f"{ts}.{nonce}.{method.upper()}.{canonical_target(raw_target)}.{hashlib.sha256(body).hexdigest()}"
    return hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()


def verify_webhook_signature(
    secret: str,
    ts: int,
    nonce: str,
    method: str,
    raw_target: str,
    body: bytes,
    expected_sig: str,
) -> bool:
    expected = sign(secret, ts, nonce, method, raw_target, body)
    return hmac.compare_digest(expected, expected_sig)


class SSEBroadcaster:
    def __init__(self):
        self._listeners: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._listeners.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._listeners.discard(q)

    async def broadcast(self, data: dict[str, Any]) -> None:
        to_remove = set()
        for q in self._listeners:
            try:
                q.put_nowait(data)
            except asyncio.QueueFull:
                to_remove.add(q)
        for q in to_remove:
            self._listeners.discard(q)


broadcaster = SSEBroadcaster()


def store_canva_event(db: Session, event_data: dict[str, Any]) -> bool:
    """Store event idempotently. Returns True if newly stored, False if duplicate."""
    event_id = event_data.get("event_id")
    if not event_id:
        return False

    existing = db.query(CanvaEvent).filter(CanvaEvent.event_id == event_id).first()
    if existing:
        return False

    at_raw = event_data.get("at")
    if isinstance(at_raw, str):
        try:
            at_dt = datetime.fromisoformat(at_raw.replace("Z", "+00:00"))
        except Exception:
            at_dt = datetime.now(UTC)
    elif isinstance(at_raw, datetime):
        at_dt = at_raw
    else:
        at_dt = datetime.now(UTC)

    event = CanvaEvent(
        event_id=event_id,
        seq=event_data.get("seq", 0),
        type=event_data.get("type", "unknown"),
        order_code=event_data.get("order_code"),
        email=event_data.get("email"),
        team_ref=event_data.get("team_ref"),
        payload_json=json.dumps(event_data, ensure_ascii=False),
        at=at_dt,
        received_at=datetime.now(UTC),
        notified_at=None,
    )
    db.add(event)
    db.commit()
    return True


async def poll_canva_events_once() -> int:
    """Fallback polling routine to fetch missing events."""
    db: Session = SessionLocal()
    try:
        cursor = db.query(EventCursor).filter(EventCursor.id == 1).first()
        last_seq = int(cursor.last_seq) if cursor else 0
        total_fetched = 0

        while True:
            resp = await canva_client.get_events(after=last_seq, limit=100, ack_seq=last_seq)
            events = resp.get("events", [])
            if not events:
                break

            for ev in events:
                seq = ev.get("seq", 0)
                is_new = store_canva_event(db, ev)
                if is_new:
                    await broadcaster.broadcast(ev)
                if seq > last_seq:
                    last_seq = seq

            # Update cursor in DB
            if not cursor:
                cursor = EventCursor(id=1, last_seq=last_seq, updated_at=datetime.now(UTC))
                db.add(cursor)
            else:
                cursor.last_seq = last_seq
                cursor.updated_at = datetime.now(UTC)
            db.commit()

            total_fetched += len(events)
            if len(events) < 100:
                break

        return total_fetched
    except Exception as exc:
        logger.warning(f"Error while polling canva events: {exc}")
        return 0
    finally:
        db.close()


def cleanup_old_nonces(db: Session, max_age_seconds: int = 600) -> int:
    cutoff = datetime.now(UTC) - timedelta(seconds=max_age_seconds)
    count = db.query(Nonce).filter(Nonce.created_at < cutoff).delete()
    db.commit()
    return count
