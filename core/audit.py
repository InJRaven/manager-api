import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from core.models import AuditLog


def mask_sensitive_payload(payload: Any) -> str | None:
    if payload is None:
        return None
    if isinstance(payload, (str, int, float, bool)):
        text = str(payload)
        if len(text) > 500:
            text = text[:500] + "...[truncated]"
        return text

    if isinstance(payload, dict):
        masked: dict[str, Any] = {}
        for k, v in payload.items():
            k_lower = str(k).lower()
            if any(s in k_lower for s in ("cookie", "token", "password", "secret", "totp", "raw_cookie")):
                masked[k] = "[MASKED]"
            elif isinstance(v, dict):
                masked[k] = mask_sensitive_payload(v)
            else:
                masked[k] = v
        try:
            return json.dumps(masked, ensure_ascii=False)
        except Exception:
            return str(masked)

    try:
        return json.dumps(payload, ensure_ascii=False)
    except Exception:
        return str(payload)


def record_audit(
    db: Session,
    action: str,
    channel: str = "web",  # web | telegram | system
    user_id: int | None = None,
    username: str | None = None,
    target: str | None = None,
    payload: Any = None,
    result: str = "success",  # success | failure
    ip: str | None = None,
) -> AuditLog:
    entry = AuditLog(
        user_id=user_id,
        username=username,
        channel=channel,
        action=action,
        target=target,
        payload_masked=mask_sensitive_payload(payload),
        result=result,
        ip=ip,
        created_at=datetime.now(UTC),
    )
    db.add(entry)
    db.commit()
    return entry
