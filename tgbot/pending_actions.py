import time
import uuid
from typing import Any

PENDING_ACTIONS: dict[str, dict[str, Any]] = {}
EXPIRY_SECONDS = 120  # 2 minutes expiry


def create_pending_action(
    action: str,
    params: dict[str, Any],
    telegram_user_id: int,
    user_id: int | None,
    description: str,
) -> str:
    # Cleanup expired actions
    now = time.time()
    expired = [k for k, v in PENDING_ACTIONS.items() if v.get("expires_at", 0) < now]
    for k in expired:
        PENDING_ACTIONS.pop(k, None)

    action_id = uuid.uuid4().hex[:12]
    PENDING_ACTIONS[action_id] = {
        "action": action,
        "params": params,
        "telegram_user_id": telegram_user_id,
        "user_id": user_id,
        "description": description,
        "created_at": now,
        "expires_at": now + EXPIRY_SECONDS,
    }
    return action_id


def get_pending_action(action_id: str) -> dict[str, Any] | None:
    act = PENDING_ACTIONS.get(action_id)
    if not act:
        return None
    if act.get("expires_at", 0) < time.time():
        PENDING_ACTIONS.pop(action_id, None)
        return None
    return act


def remove_pending_action(action_id: str) -> None:
    PENDING_ACTIONS.pop(action_id, None)
