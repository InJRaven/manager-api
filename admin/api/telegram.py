from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from admin.schemas import ErrorResponse, TelegramLinkCodeResponse
from core.auth import get_current_user
from core.database import get_db
from core.models import TelegramLinkCode, User
from core.security import generate_link_code

router = APIRouter(prefix="/telegram", tags=["Telegram"])

LINK_CODE_LIFETIME_MINUTES = 10


@router.post(
    "/link-code",
    response_model=TelegramLinkCodeResponse,
    operation_id="telegram_create_link_code",
    responses={401: {"model": ErrorResponse}},
)
async def create_telegram_link_code(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=LINK_CODE_LIFETIME_MINUTES)

    # Invalidate previous codes for this user
    db.query(TelegramLinkCode).filter(TelegramLinkCode.user_id == current_user.id).delete()

    # Generate unique 6-digit code
    code = generate_link_code()
    link_code = TelegramLinkCode(
        code=code,
        user_id=current_user.id,
        expires_at=expires_at,
        created_at=now,
    )
    db.add(link_code)
    db.commit()

    return TelegramLinkCodeResponse(
        code=code,
        expires_at=expires_at,
        expires_in_seconds=LINK_CODE_LIFETIME_MINUTES * 60,
    )
