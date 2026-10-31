from tgbot.notifications import format_event_notification
from tgbot.pending_actions import create_pending_action, get_pending_action, remove_pending_action


def test_pending_action_lifecycle():
    action_id = create_pending_action(
        action="invite",
        params={"email": "test@gmail.com", "days": 30},
        telegram_user_id=12345,
        user_id=1,
        description="Test Action",
    )
    assert action_id is not None

    act = get_pending_action(action_id)
    assert act is not None
    assert act["telegram_user_id"] == 12345
    assert act["params"]["email"] == "test@gmail.com"

    remove_pending_action(action_id)
    assert get_pending_action(action_id) is None


def test_event_notification_formatting():
    # 1. invite.joined
    text, kb = format_event_notification(
        "invite.joined",
        {
            "order_code": "ORD-001",
            "email": "customer@gmail.com",
            "team_ref": "Team Pro",
            "expires_at": "2026-12-01",
        },
    )
    assert "cu***r@gmail.com" in text
    assert "Team Pro" in text
    assert "ORD-001" in text
    assert kb is None

    # 2. invite.failed
    text, kb = format_event_notification(
        "invite.failed",
        {
            "order_code": "ORD-002",
            "email": "customer2@gmail.com",
            "detail": {"reason": "already_member"},
        },
    )
    assert "ORD-002" in text
    assert "thành viên trong team" in text
    assert kb is not None  # Has buttons for reinvite and resolve
