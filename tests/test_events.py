import json
import time

from core.config import settings
from core.events import sign, store_canva_event
from core.models import CanvaEvent


def test_webhook_hmac_valid_signature(client, db_session):
    secret = "test-event-secret"
    settings.CANVA_EVENT_SECRET = secret

    ts = int(time.time())
    nonce = f"nonce-{ts}"
    payload = {
        "event_id": "evt-123456",
        "seq": 1,
        "type": "invite.joined",
        "order_code": "ORD-001",
        "email": "user@example.com",
        "team_ref": "team-01",
        "at": "2026-11-01T00:00:00Z",
    }
    body_bytes = json.dumps(payload).encode("utf-8")
    raw_target = "/internal/canva/events"
    signature = sign(secret, ts, nonce, "POST", raw_target, body_bytes)

    headers = {
        "X-Timestamp": str(ts),
        "X-Nonce": nonce,
        "X-Signature": signature,
        "Content-Type": "application/json",
    }
    resp = client.post(raw_target, content=body_bytes, headers=headers)
    assert resp.status_code == 200
    assert resp.json()["status"] == "accepted"

    # Verify event stored in DB
    ev = db_session.query(CanvaEvent).filter(CanvaEvent.event_id == "evt-123456").first()
    assert ev is not None
    assert ev.order_code == "ORD-001"
    assert ev.type == "invite.joined"


def test_webhook_hmac_wrong_signature(client, db_session):
    secret = "test-event-secret"
    settings.CANVA_EVENT_SECRET = secret

    ts = int(time.time())
    nonce = f"nonce-{ts}-bad"
    body_bytes = b'{"event_id": "evt-bad"}'
    raw_target = "/internal/canva/events"

    headers = {
        "X-Timestamp": str(ts),
        "X-Nonce": nonce,
        "X-Signature": "wrong-signature-hex",
        "Content-Type": "application/json",
    }
    resp = client.post(raw_target, content=body_bytes, headers=headers)
    assert resp.status_code == 401


def test_webhook_timestamp_drift_rejected(client, db_session):
    secret = "test-event-secret"
    settings.CANVA_EVENT_SECRET = secret

    ts = int(time.time()) - 400  # 400 seconds ago > 300s window
    nonce = f"nonce-{ts}"
    body_bytes = b'{"event_id": "evt-old"}'
    raw_target = "/internal/canva/events"
    signature = sign(secret, ts, nonce, "POST", raw_target, body_bytes)

    headers = {
        "X-Timestamp": str(ts),
        "X-Nonce": nonce,
        "X-Signature": signature,
        "Content-Type": "application/json",
    }
    resp = client.post(raw_target, content=body_bytes, headers=headers)
    assert resp.status_code == 401


def test_webhook_nonce_replay_rejected(client, db_session):
    secret = "test-event-secret"
    settings.CANVA_EVENT_SECRET = secret

    ts = int(time.time())
    nonce = "replay-nonce-001"
    payload = {"event_id": "evt-replay-1"}
    body_bytes = json.dumps(payload).encode("utf-8")
    raw_target = "/internal/canva/events"
    signature = sign(secret, ts, nonce, "POST", raw_target, body_bytes)

    headers = {
        "X-Timestamp": str(ts),
        "X-Nonce": nonce,
        "X-Signature": signature,
        "Content-Type": "application/json",
    }

    # First request: 200
    resp1 = client.post(raw_target, content=body_bytes, headers=headers)
    assert resp1.status_code == 200

    # Second request with SAME nonce: 401
    resp2 = client.post(raw_target, content=body_bytes, headers=headers)
    assert resp2.status_code == 401


def test_duplicate_event_id_idempotency(db_session):
    event_data = {
        "event_id": "evt-idempotent-1",
        "seq": 10,
        "type": "invite.joined",
        "order_code": "ORD-IDEMPOTENT",
        "email": "test@gmail.com",
    }
    is_new_1 = store_canva_event(db_session, event_data)
    assert is_new_1 is True

    # Second store of same event_id
    is_new_2 = store_canva_event(db_session, event_data)
    assert is_new_2 is False

    # Still only 1 record in DB
    count = db_session.query(CanvaEvent).filter(CanvaEvent.event_id == "evt-idempotent-1").count()
    assert count == 1
