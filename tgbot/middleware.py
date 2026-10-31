import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from core.config import settings
from core.database import SessionLocal
from core.models import TelegramLink, User

logger = logging.getLogger("tgbot.auth")


class AuthMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        from_user = None
        if isinstance(event, Message):
            from_user = event.from_user
            text = event.text or ""
            # Allow /link command to pass through without prior auth
            if text.startswith("/link"):
                return await handler(event, data)
        elif isinstance(event, CallbackQuery):
            from_user = event.from_user

        if not from_user:
            return None

        user_id = from_user.id
        db = SessionLocal()
        try:
            # Check bootstrap owner IDs from .env
            if user_id in settings.owner_telegram_ids:
                # Find or assign virtual owner role
                link = db.query(TelegramLink).filter(TelegramLink.telegram_user_id == user_id).first()
                if link:
                    user = db.query(User).filter(User.id == link.user_id, User.is_active.is_(True)).first()
                    data["admin_user"] = user
                    data["admin_role"] = user.role if user else "owner"
                else:
                    data["admin_user"] = None
                    data["admin_role"] = "owner"
                return await handler(event, data)

            # Check linked user in DB
            link = db.query(TelegramLink).filter(TelegramLink.telegram_user_id == user_id).first()
            if not link:
                logger.warning(
                    f"Ignored unauthorized message from Telegram user_id={user_id} (@{from_user.username})"
                )
                # Strangers: do NOT respond, silently ignore
                return None

            user = db.query(User).filter(User.id == link.user_id, User.is_active.is_(True)).first()
            if not user:
                logger.warning(f"Telegram user_id={user_id} linked to inactive/deleted user_id={link.user_id}")
                return None

            data["admin_user"] = user
            data["admin_role"] = user.role
            return await handler(event, data)
        finally:
            db.close()
