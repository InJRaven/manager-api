from datetime import UTC, datetime

from sqlalchemy.orm import Session

from core.models import NotificationSetting, TelegramLink, TelegramMute, User

DEFAULT_EVENT_SETTINGS = {
    "invite.joined": True,
    "invite.failed": True,
    "invite.expired": True,
    "invite.vanished": True,
    "invite.waiting_capacity": True,
    "membership.closed": True,
    "inventory.changed": True,
    "admin.alert": True,
    "invite.sent": False,
    "invite.cancelled": False,
}

FAILURE_REASONS_VI = {
    "already_member": "Email này đã là thành viên trong team Canva",
    "email_active": "Email này đang có lời mời hoặc thành viên hoạt động",
    "max_attempts": "Đã vượt quá số lần thử tối đa cho phép",
    "worker_error": "Lỗi worker xử lý nội bộ",
    "session_error": "Tài khoản / Cookie Canva lỗi",
    "manual_intervention": "Cần admin can thiệp xử lý thủ công",
    "order_busy": "Đơn hàng đang bận xử lý",
    "no_capacity": "Tất cả các team hiện đã hết ghế trống",
}


def mask_email(email: str | None) -> str:
    if not email or "@" not in email:
        return email or "---"
    name, domain = email.split("@", 1)
    if len(name) <= 2:
        masked_name = name[0] + "***"
    else:
        masked_name = name[:2] + "***" + name[-1]
    return f"{masked_name}@{domain}"


def init_default_notification_settings(db: Session) -> None:
    now = datetime.now(UTC)
    for event_type, enabled in DEFAULT_EVENT_SETTINGS.items():
        existing = db.query(NotificationSetting).filter(NotificationSetting.event_type == event_type).first()
        if not existing:
            db.add(NotificationSetting(event_type=event_type, is_enabled=enabled, updated_at=now))
    db.commit()


def is_event_type_enabled(db: Session, event_type: str) -> bool:
    setting = db.query(NotificationSetting).filter(NotificationSetting.event_type == event_type).first()
    if setting is not None:
        return bool(setting.is_enabled)
    return bool(DEFAULT_EVENT_SETTINGS.get(event_type, True))



def is_telegram_user_muted(db: Session, telegram_user_id: int) -> bool:
    now = datetime.now(UTC)
    mute = db.query(TelegramMute).filter(
        TelegramMute.telegram_user_id == telegram_user_id,
        TelegramMute.muted_until > now,
    ).first()
    return mute is not None


def get_recipients_for_event(db: Session, event_type: str) -> list[int]:
    """Returns list of telegram_user_ids who should receive this event notification."""
    now = datetime.now(UTC)

    # If event is disabled globally, nobody receives it (except admin.alert to owners)
    if not is_event_type_enabled(db, event_type) and event_type != "admin.alert":
        return []

    # Get all linked users with their roles
    query = (
        db.query(TelegramLink.telegram_user_id, User.role)
        .join(User, TelegramLink.user_id == User.id)
        .filter(User.is_active.is_(True))
    )
    rows = query.all()

    # Get active mutes
    muted_rows = (
        db.query(TelegramMute.telegram_user_id)
        .filter(TelegramMute.muted_until > now)
        .all()
    )
    muted_ids = {row[0] for row in muted_rows}


    recipients = []
    for tg_id, role in rows:
        if tg_id in muted_ids:
            continue
        if event_type == "admin.alert":
            if role == "owner":
                recipients.append(tg_id)
        else:
            recipients.append(tg_id)

    return recipients
