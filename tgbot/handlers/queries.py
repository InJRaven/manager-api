from typing import Any

from aiogram import Router, types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.canva_client import CanvaServiceError, canva_client
from core.notifications import mask_email

router = Router(name="queries_router")


@router.message(Command("status"))
async def cmd_status(message: types.Message):
    try:
        health = await canva_client.get_health()
        db_stats = health.get("database", {})
        stock = health.get("stock", {})
        itoken = health.get("itoken_service", {})

        status_icon = "🟢" if health.get("status") == "ok" else "🔴"
        text = (
            f"{status_icon} **Trạng thái Canva Service: {health.get('status', 'unknown').upper()}**\n\n"
            f"• Ghế trống khả dụng: **{stock.get('available_seats', 0)}** (Revision: {stock.get('inventory_revision', 1)})\n"
            f"• Teams: **{db_stats.get('teams_sellable', 0)}** đang bán / **{db_stats.get('teams_total', 0)}** tổng\n"
            f"• Accounts: **{db_stats.get('accounts_healthy', 0)}** hoạt động / **{db_stats.get('accounts_total', 0)}** tổng\n"
            f"• Hàng đợi: **{db_stats.get('active_invites_queued', 0)}** chờ gửi, **{db_stats.get('active_invites_invited', 0)}** chờ khách vào\n"
            f"• I-Token Service: **{itoken.get('status', 'unknown')}**\n"
        )
        await message.reply(text, parse_mode="Markdown")
    except Exception as exc:
        await message.reply(f"❌ Không thể lấy thông tin sức khoẻ: {exc}")


@router.message(Command("stock"))
async def cmd_stock(message: types.Message):
    parts = (message.text or "").strip().split()
    pool = parts[1] if len(parts) >= 2 else "canva_default"
    try:
        stock = await canva_client.get_stock(pool=pool)
        available = stock.get("available", 0)
        icon = "🟢" if available > 5 else ("🟡" if available > 0 else "🔴")
        text = (
            f"{icon} **Tồn kho ghế Canva ({pool})**\n\n"
            f"• Ghế trống khả dụng: **{available}**\n"
            f"• Revision: `{stock.get('inventory_revision')}`\n"
            f"• Thời điểm: `{stock.get('as_of')}`"
        )
        await message.reply(text, parse_mode="Markdown")
    except CanvaServiceError as e:
        await message.reply(f"❌ {e.message}")
    except Exception as e:
        await message.reply(f"❌ Lỗi: {e}")


@router.message(Command("teams"))
async def cmd_teams(message: types.Message):
    try:
        teams = await canva_client.get_teams(include_inactive=True)
        if not teams:
            await message.reply("Hiện chưa có team nào trong hệ thống.")
            return

        lines = [f"📋 **Danh sách Team Canva ({len(teams)} team):**\n"]
        for t in teams:
            team_id = t.get("team_id") or t.get("id")
            name = t.get("team_name", "Không tên")
            capacity = t.get("capacity_detected", 50)
            allocated = t.get("allocated_count", 0)
            paused = t.get("ops_paused", False)
            status_str = "⏸️ Tạm dừng" if paused else "✅ Mở bán"
            lines.append(f"• ID `{team_id}`: **{name}** ({allocated}/{capacity} ghế) - {status_str}")

        lines.append("\n_Dùng `/team <id>` để xem chi tiết danh sách thành viên._")
        await message.reply("\n".join(lines), parse_mode="Markdown")
    except Exception as e:
        await message.reply(f"❌ Lỗi lấy danh sách team: {e}")


@router.message(Command("team"))
async def cmd_team(message: types.Message, admin_role: str = "viewer"):
    parts = (message.text or "").strip().split()
    if len(parts) < 2:
        await message.reply("⚠️ Cú pháp: `/team <team_id>`")
        return

    team_id = parts[1].strip()
    try:
        roster = await canva_client.get_roster(team_id)
        members = roster.get("members", []) if isinstance(roster, dict) else roster
        pending: list[Any] = roster.get("pending", []) if isinstance(roster, dict) else []


        text = (
            f"👥 **Chi tiết Team `{team_id}`**\n\n"
            f"• Thành viên chính thức: **{len(members)}**\n"
            f"• Lời mời đang chờ chấp nhận: **{len(pending)}**\n"
        )

        buttons = []
        if admin_role in ("operator", "owner"):
            buttons.append([
                InlineKeyboardButton(text="🔄 Quét Team", callback_data=f"act:scan:{team_id}"),
                InlineKeyboardButton(text="⏸️ Tạm dừng", callback_data=f"act:pause:{team_id}"),
            ])

        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None
        await message.reply(text, reply_markup=keyboard, parse_mode="Markdown")
    except CanvaServiceError as e:
        await message.reply(f"❌ {e.message}")
    except Exception as e:
        await message.reply(f"❌ Lỗi: {e}")


@router.message(Command("order"))
async def cmd_order(message: types.Message, admin_role: str = "viewer"):
    parts = (message.text or "").strip().split()
    if len(parts) < 2:
        await message.reply("⚠️ Cú pháp: `/order <mã_đơn>`")
        return

    order_code = parts[1].strip()
    try:
        inv = await canva_client.get_invite(order_code)
        raw_email = inv.get("email")
        show_email = raw_email if admin_role in ("operator", "owner") else mask_email(raw_email)
        status = inv.get("status", "unknown")
        joined_at = inv.get("joined_at") or "Chưa vào"
        expires_at = inv.get("membership_expires_at") or "Vĩnh viễn"
        sub_days = inv.get("subscription_days") or "Không giới hạn"

        text = (
            f"📦 **Chi tiết đơn hàng `{order_code}`**\n\n"
            f"• Trạng thái: **{status.upper()}**\n"
            f"• Email: `{show_email}`\n"
            f"• Hạn gói: **{sub_days} ngày**\n"
            f"• Tham gia lúc: `{joined_at}`\n"
            f"• Hết hạn lúc: `{expires_at}`\n"
        )

        buttons = []
        if admin_role in ("operator", "owner") and status in ("failed", "expired", "vanished", "invited"):
            buttons.append([
                InlineKeyboardButton(text="✉️ Mời lại", callback_data=f"act:reinvite:{order_code}"),
                InlineKeyboardButton(text="⏳ Gia hạn", callback_data=f"act:extend:{order_code}"),
                InlineKeyboardButton(text="❌ Huỷ đơn", callback_data=f"act:cancel:{order_code}"),
            ])

        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None
        await message.reply(text, reply_markup=keyboard, parse_mode="Markdown")
    except CanvaServiceError as e:
        await message.reply(f"❌ {e.message}")
    except Exception as e:
        await message.reply(f"❌ Lỗi: {e}")


@router.message(Command("find"))
async def cmd_find(message: types.Message, admin_role: str = "viewer"):
    if admin_role not in ("operator", "owner"):
        await message.reply("⛔ Bạn không có quyền tìm kiếm thành viên.")
        return

    parts = (message.text or "").strip().split()
    if len(parts) < 2:
        await message.reply("⚠️ Cú pháp: `/find <email>`")
        return

    q = parts[1].strip()
    try:
        invites = await canva_client.get_invites(q=q, reveal=True, limit=10)
        if not invites:
            await message.reply(f"Không tìm thấy đơn hàng nào khớp với email `{q}`.")
            return

        lines = [f"🔍 **Kết quả tìm kiếm cho `{q}` ({len(invites)} đơn):**\n"]
        for inv in invites:
            code = inv.get("order_code")
            st = inv.get("status")
            em = inv.get("email")
            lines.append(f"• Đơn `{code}`: `{em}` - **{st}**")

        lines.append("\n_Dùng `/order <mã_đơn>` để xem chi tiết và thao tác._")
        await message.reply("\n".join(lines), parse_mode="Markdown")
    except Exception as e:
        await message.reply(f"❌ Lỗi: {e}")


@router.message(Command("expiring"))
async def cmd_expiring(message: types.Message, admin_role: str = "viewer"):
    parts = (message.text or "").strip().split()
    days = 3
    if len(parts) >= 2 and parts[1].isdigit():
        days = int(parts[1])

    try:
        members = await canva_client.get_expiring_members(within_days=days)
        if not members:
            await message.reply(f"✅ Không có thành viên nào sắp hết hạn trong {days} ngày tới.")
            return

        lines = [f"⚠️ **Có {len(members)} thành viên sắp hết hạn ({days} ngày tới):**\n"]
        for m in members[:15]:
            em = m.get("email")
            em_show = em if admin_role in ("operator", "owner") else mask_email(em)
            rem = m.get("days_remaining", 0)
            team = m.get("team_id")
            lines.append(f"• `{em_show}` (Team `{team}`): còn **{rem} ngày**")

        if len(members) > 15:
            lines.append(f"\n_...và {len(members) - 15} thành viên khác._")

        buttons = []
        if admin_role in ("operator", "owner"):
            buttons.append([InlineKeyboardButton(text="🧹 Chạy Kick hết hạn ngay", callback_data="act:sweep:now")])

        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None
        await message.reply("\n".join(lines), reply_markup=keyboard, parse_mode="Markdown")
    except Exception as e:
        await message.reply(f"❌ Lỗi: {e}")
