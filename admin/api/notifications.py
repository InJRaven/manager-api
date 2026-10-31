from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from admin.schemas import (
    ErrorResponse,
    NotificationSettingItem,
    NotificationSettingsResponse,
    NotificationSettingsUpdateRequest,
    SuccessResponse,
)
from core.audit import record_audit
from core.auth import require_permission
from core.database import get_db
from core.models import NotificationSetting, User

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get(
    "/settings",
    response_model=NotificationSettingsResponse,
    operation_id="notifications_get_settings",
    responses={403: {"model": ErrorResponse}},
)
async def get_notification_settings(
    current_user: User = Depends(require_permission("notifications:manage")),
    db: Session = Depends(get_db),
):
    rows = db.query(NotificationSetting).order_by(NotificationSetting.event_type.asc()).all()
    items = [
        NotificationSettingItem(
            event_type=r.event_type,
            is_enabled=r.is_enabled,
            updated_at=r.updated_at,
        )
        for r in rows
    ]
    return NotificationSettingsResponse(settings=items)


@router.put(
    "/settings",
    response_model=SuccessResponse,
    operation_id="notifications_update_settings",
    responses={403: {"model": ErrorResponse}},
)
async def update_notification_settings(
    req: NotificationSettingsUpdateRequest,
    current_user: User = Depends(require_permission("notifications:manage")),
    db: Session = Depends(get_db),
):
    now = datetime.now(UTC)
    for event_type, enabled in req.settings.items():
        setting = db.query(NotificationSetting).filter(NotificationSetting.event_type == event_type).first()
        if setting:
            setting.is_enabled = enabled
            setting.updated_at = now
        else:
            db.add(NotificationSetting(event_type=event_type, is_enabled=enabled, updated_at=now))
    db.commit()

    record_audit(
        db,
        action="notifications.update_settings",
        channel="web",
        user_id=current_user.id,
        username=current_user.username,
        payload=req.settings,
        result="success",
    )
    return SuccessResponse(message="Cập nhật cấu hình thông báo thành công")
