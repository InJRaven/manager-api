import asyncio
import json
import logging
from datetime import UTC, datetime

import pytz
from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy.orm import Session

from core.canva_client import canva_client
from core.config import settings
from core.database import SessionLocal
from core.models import CanvaEvent, HealthState
from core.notifications import (
    FAILURE_REASONS_VI,
    get_recipients_for_event,
    mask_email,
)

logger = logging.getLogger("tgbot.notifications")


async def safe_send_message(bot: Bot, chat_id: int, text: str, reply_markup=None):
    try:
        await bot.send_message(chat_id=chat_id, text=text, reply_markup=reply_markup, parse_mode="Markdown")
        await asyncio.sleep(0.05)  # Telegram rate limit spacing
    except TelegramRetryAfter as e:
        logger.warning(f"Telegram rate limited, sleeping {e.retry_after}s")
        await asyncio.sleep(e.retry_after)
        await bot.send_message(chat_id=chat_id, text=text, reply_markup=reply_markup, parse_mode="Markdown")
    except Exception as e:
        logger.warning(f"Failed to send telegram message to {chat_id}: {e}")


def format_event_notification(event_type: str, payload: dict) -> tuple[str | None, InlineKeyboardMarkup | None]:
    order_code = payload.get("order_code") or "---"
    raw_email = payload.get("email")
    masked_em = mask_email(raw_email)
    team_ref = payload.get("team_ref") or "---"
    detail = payload.get("detail", {})

    if event_type == "invite.joined":
        exp = payload.get("expires_at")
        exp_str = f"hạn đến `{exp}`" if exp else "vĩnh viễn"
        text = f"✅ Khách `{masked_em}` đã vào team **{team_ref}**\nĐơn: `{order_code}` ({exp_str})"
        return text, None

    elif event_type == "invite.failed":
        reason_code = detail.get("reason", "unknown")
        reason_vi = FAILURE_REASONS_VI.get(reason_code, f"Lý do: {reason_code}")
        text = f"❌ Đơn `{order_code}` thất bại!\nEmail: `{masked_em}`\nLý do: **{reason_vi}**"
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="✉️ Mời lại", callback_data=f"act:reinvite:{order_code}"),
                    InlineKeyboardButton(text="✅ Đã xử lý (Joined)", callback_data=f"act:resolve:{order_code}:joined"),
                ]
            ]
        )
        return text, kb

    elif event_type in ("invite.expired", "invite.vanished"):
        kind = "hết hạn lời mời" if event_type == "invite.expired" else "biến mất khỏi team"
        text = f"⚠️ Đơn `{order_code}` ({masked_em}) đã {kind}."
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="✉️ Mời lại", callback_data=f"act:reinvite:{order_code}")]
            ]
        )
        return text, kb

    elif event_type == "invite.waiting_capacity":
        text = f"⚠️ Hết ghế trống! Đơn `{order_code}` đang chờ có team trống để gửi lời mời."
        return text, None

    elif event_type == "membership.closed":
        text = f"ℹ️ Thành viên `{masked_em}` đã bị kick do hết hạn gói (Team: **{team_ref}**)."
        return text, None

    elif event_type == "inventory.changed":
        avail = detail.get("available_seats", 0)
        if avail < settings.LOW_STOCK_THRESHOLD:
            text = f"🚨 **CẢNH BÁO TỒN KHO THẤP:** Số ghế Canva khả dụng chỉ còn **{avail} ghế**!"
            return text, None
        return None, None

    elif event_type == "admin.alert":
        msg = detail.get("message", "Cảnh báo từ hệ thống")
        text = f"🚨 **CẢNH BÁO QUẢN TRỊ:**\n{msg}"
        return text, None

    return None, None


async def process_unnotified_events(bot: Bot):
    db: Session = SessionLocal()
    try:
        unnotified = (
            db.query(CanvaEvent)
            .filter(CanvaEvent.notified_at.is_(None))
            .order_by(CanvaEvent.seq.asc())
            .limit(20)
            .all()
        )
        if not unnotified:
            return

        now = datetime.now(UTC)
        for ev in unnotified:
            try:
                payload = json.loads(ev.payload_json)
            except Exception:
                payload = {}

            recipients = get_recipients_for_event(db, ev.type)
            if recipients:
                text, keyboard = format_event_notification(ev.type, payload)
                if text:
                    for tg_id in recipients:
                        await safe_send_message(bot, tg_id, text, reply_markup=keyboard)

            ev.notified_at = now
            db.commit()

    except Exception as exc:
        logger.warning(f"Error processing unnotified events: {exc}")
    finally:
        db.close()


async def check_health_alert(bot: Bot):
    """Monitors /v1/health and alerts on state change."""
    db: Session = SessionLocal()
    try:
        health_row = db.query(HealthState).filter(HealthState.id == 1).first()
        if not health_row:
            health_row = HealthState(id=1, last_status="ok", last_checked_at=datetime.now(UTC))
            db.add(health_row)
            db.commit()

        curr_status = "ok"
        detail_msg = ""
        try:
            h = await canva_client.get_health(check_itoken=True)
            status_val = h.get("status")
            itoken_val = h.get("itoken_service", {}).get("status")
            if status_val != "ok" or (itoken_val and itoken_val not in ("ok", "skipped")):
                curr_status = "degraded"
                detail_msg = f"Status: {status_val}, I-Token: {itoken_val}"
        except Exception as e:
            curr_status = "unreachable"
            detail_msg = str(e)

        # Detect status change
        if curr_status != health_row.last_status:
            prev = health_row.last_status
            health_row.last_status = curr_status
            health_row.last_checked_at = datetime.now(UTC)
            health_row.last_alert_at = datetime.now(UTC)
            db.commit()

            owners = get_recipients_for_event(db, "admin.alert")
            if curr_status == "ok":
                alert_text = f"🟢 **HỆ THỐNG ĐÃ PHỤC HỒI:** Canva Service đã hoạt động bình thường trở lại (từ {prev})."
            else:
                alert_text = f"🚨 **CẢNH BÁO SỨC KHỎE HỆ THỐNG:** Canva Service chuyển sang trạng thái **{curr_status.upper()}**!\nChi tiết: `{detail_msg}`"

            for tg_id in owners:
                await safe_send_message(bot, tg_id, alert_text)
    except Exception as e:
        logger.warning(f"Error checking health state: {e}")
    finally:
        db.close()


async def daily_summary_job(bot: Bot):
    """Sends daily summary report at configured time (default 08:00 VN time)."""
    tz = pytz.timezone(settings.ADMIN_TIMEZONE)
    target_hour, target_min = map(int, settings.DAILY_SUMMARY_AT.split(":"))
    last_sent_date = None

    while True:
        try:
            now_local = datetime.now(tz)
            today_str = now_local.strftime("%Y-%m-%d")

            if (
                now_local.hour == target_hour
                and now_local.minute == target_min
                and last_sent_date != today_str
            ):
                db: Session = SessionLocal()
                try:
                    # Gather stats
                    stock = await canva_client.get_stock()
                    expiring = await canva_client.get_expiring_members(within_days=3)
                    health = await canva_client.get_health()
                    db_stats = health.get("database", {})

                    summary_text = (
                        f"📊 **BÁO CÁO TỔNG KẾT ĐẦU NGÀY ({now_local.strftime('%d/%m/%Y')})**\n\n"
                        f"• Ghế trống khả dụng: **{stock.get('available', 0)} ghế**\n"
                        f"• Teams mở bán: **{db_stats.get('teams_sellable', 0)}** / **{db_stats.get('teams_total', 0)}**\n"
                        f"• Đang chờ gửi mời: **{db_stats.get('active_invites_queued', 0)} đơn**\n"
                        f"• Đang chờ khách vào: **{db_stats.get('active_invites_invited', 0)} đơn**\n"
                        f"• Sắp hết hạn trong 3 ngày: **{len(expiring)} thành viên**\n"
                    )

                    recipients = get_recipients_for_event(db, "admin.alert")
                    for tg_id in recipients:
                        await safe_send_message(bot, tg_id, summary_text)

                    last_sent_date = today_str
                finally:
                    db.close()

        except Exception as e:
            logger.warning(f"Error in daily summary loop: {e}")

        await asyncio.sleep(30)


async def start_notification_worker(bot: Bot):
    logger.info("Starting Telegram notification background loops...")
    asyncio.create_task(daily_summary_job(bot))

    while True:
        try:
            await process_unnotified_events(bot)
            await check_health_alert(bot)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.warning(f"Error in notification worker: {e}")
        await asyncio.sleep(4)
