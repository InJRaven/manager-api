import uuid

from aiogram import Router, types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.models import User
from tgbot.pending_actions import create_pending_action

router = Router(name="ops_router")


def make_confirm_keyboard(action_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Xác nhận", callback_data=f"confirm:{action_id}"),
                InlineKeyboardButton(text="❌ Huỷ", callback_data=f"cancel:{action_id}"),
            ]
        ]
    )


def check_operator_role(admin_role: str) -> bool:
    return admin_role in ("operator", "owner")


@router.message(Command("invite"))
async def cmd_invite(message: types.Message, admin_user: User | None = None, admin_role: str = "viewer"):
    if not check_operator_role(admin_role):
        await message.reply("⛔ Bạn không có quyền tạo đơn mời.")
        return

    parts = (message.text or "").strip().split()
    if len(parts) < 2:
        await message.reply("⚠️ Cú pháp: `/invite <email> [số_ngày] [mã_đơn]`", parse_mode="Markdown")
        return

    email = parts[1].strip()
    sub_days = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else None
    order_code = parts[3].strip() if len(parts) >= 4 else f"TG-{uuid.uuid4().hex[:8].upper()}"

    desc = f"Tạo đơn mời Canva cho `{email}`, thời hạn: **{sub_days or 'vĩnh viễn'} ngày**, mã đơn: `{order_code}`"
    tg_user_id = message.from_user.id if message.from_user else 0
    u_id = admin_user.id if admin_user else None
    action_id = create_pending_action(
        action="invite",
        params={
            "email": email,
            "order_code": order_code,
            "subscription_days": sub_days,
            "pool": "canva_default",
            "attempt": 1,
            "run_immediately": True,
        },
        telegram_user_id=tg_user_id,
        user_id=u_id,
        description=desc,
    )

    await message.reply(
        f"❓ **Xác nhận thao tác:**\n{desc}?\n_(Hết hạn xác nhận sau 2 phút)_",
        reply_markup=make_confirm_keyboard(action_id),
        parse_mode="Markdown",
    )


@router.message(Command("extend"))
async def cmd_extend(message: types.Message, admin_user: User | None = None, admin_role: str = "viewer"):
    if not check_operator_role(admin_role):
        await message.reply("⛔ Bạn không có quyền gia hạn đơn.")
        return

    parts = (message.text or "").strip().split()
    if len(parts) < 3 or not parts[2].isdigit():
        await message.reply("⚠️ Cú pháp: `/extend <mã_đơn> <số_ngày_cộng_thêm>`", parse_mode="Markdown")
        return

    order_code = parts[1].strip()
    extend_days = int(parts[2])

    desc = f"Gia hạn đơn `{order_code}` thêm **{extend_days} ngày**"
    tg_user_id = message.from_user.id if message.from_user else 0
    u_id = admin_user.id if admin_user else None
    action_id = create_pending_action(
        action="extend",
        params={"order_code": order_code, "extend_days": extend_days},
        telegram_user_id=tg_user_id,
        user_id=u_id,
        description=desc,
    )

    await message.reply(
        f"❓ **Xác nhận thao tác:**\n{desc}?",
        reply_markup=make_confirm_keyboard(action_id),
        parse_mode="Markdown",
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: types.Message, admin_user: User | None = None, admin_role: str = "viewer"):
    if not check_operator_role(admin_role):
        await message.reply("⛔ Bạn không có quyền huỷ đơn.")
        return

    parts = (message.text or "").strip().split()
    if len(parts) < 2:
        await message.reply("⚠️ Cú pháp: `/cancel <mã_đơn>`", parse_mode="Markdown")
        return

    order_code = parts[1].strip()
    desc = f"Huỷ đơn hàng `{order_code}`"
    tg_user_id = message.from_user.id if message.from_user else 0
    u_id = admin_user.id if admin_user else None
    action_id = create_pending_action(
        action="cancel",
        params={"order_code": order_code, "pool": "canva_default"},
        telegram_user_id=tg_user_id,
        user_id=u_id,
        description=desc,
    )

    await message.reply(
        f"❓ **Xác nhận thao tác:**\n{desc}?",
        reply_markup=make_confirm_keyboard(action_id),
        parse_mode="Markdown",
    )


@router.message(Command("kick"))
async def cmd_kick(message: types.Message, admin_user: User | None = None, admin_role: str = "viewer"):
    if not check_operator_role(admin_role):
        await message.reply("⛔ Bạn không có quyền kick thành viên.")
        return

    parts = (message.text or "").strip().split()
    if len(parts) < 3:
        await message.reply("⚠️ Cú pháp: `/kick <team_id> <email>`", parse_mode="Markdown")
        return

    team_id = parts[1].strip()
    email = parts[2].strip()

    desc = f"Kick thành viên `{email}` khỏi Team `{team_id}`"
    tg_user_id = message.from_user.id if message.from_user else 0
    u_id = admin_user.id if admin_user else None
    action_id = create_pending_action(
        action="kick",
        params={"team_id": team_id, "email": email},
        telegram_user_id=tg_user_id,
        user_id=u_id,
        description=desc,
    )

    await message.reply(
        f"❓ **Xác nhận thao tác:**\n{desc}?",
        reply_markup=make_confirm_keyboard(action_id),
        parse_mode="Markdown",
    )


@router.message(Command("sweep"))
async def cmd_sweep(message: types.Message, admin_user: User | None = None, admin_role: str = "viewer"):
    if not check_operator_role(admin_role):
        await message.reply("⛔ Bạn không có quyền chạy kick hết hạn.")
        return

    desc = "Chạy quét và kick toàn bộ thành viên đã hết hạn trên các Team Canva"
    tg_user_id = message.from_user.id if message.from_user else 0
    u_id = admin_user.id if admin_user else None
    action_id = create_pending_action(
        action="sweep",
        params={},
        telegram_user_id=tg_user_id,
        user_id=u_id,
        description=desc,
    )

    await message.reply(
        f"❓ **Xác nhận thao tác:**\n{desc}?",
        reply_markup=make_confirm_keyboard(action_id),
        parse_mode="Markdown",
    )


@router.message(Command("scan"))
async def cmd_scan(message: types.Message, admin_user: User | None = None, admin_role: str = "viewer"):
    if not check_operator_role(admin_role):
        await message.reply("⛔ Bạn không có quyền quét team.")
        return

    parts = (message.text or "").strip().split()
    target = parts[1].strip() if len(parts) >= 2 else "all"

    desc = "Quét lại toàn bộ các Team Canva" if target == "all" else f"Quét Team `{target}`"
    tg_user_id = message.from_user.id if message.from_user else 0
    u_id = admin_user.id if admin_user else None
    action_id = create_pending_action(
        action="scan",
        params={"target": target},
        telegram_user_id=tg_user_id,
        user_id=u_id,
        description=desc,
    )

    await message.reply(
        f"❓ **Xác nhận thao tác:**\n{desc}?\n_(Quét thật trên Canva có thể mất từ vài giây đến 1-2 phút)_",
        reply_markup=make_confirm_keyboard(action_id),
        parse_mode="Markdown",
    )


@router.message(Command("pause"))
async def cmd_pause(message: types.Message, admin_user: User | None = None, admin_role: str = "viewer"):
    if not check_operator_role(admin_role):
        await message.reply("⛔ Bạn không có quyền tạm dừng team.")
        return

    parts = (message.text or "").strip().split(maxsplit=2)
    if len(parts) < 2:
        await message.reply("⚠️ Cú pháp: `/pause <team_id> [lý do]`", parse_mode="Markdown")
        return

    team_id = parts[1].strip()
    reason = parts[2].strip() if len(parts) >= 3 else "Tạm dừng qua Telegram Bot"

    desc = f"Tạm dừng nhận khách vào Team `{team_id}` (Lý do: {reason})"
    tg_user_id = message.from_user.id if message.from_user else 0
    u_id = admin_user.id if admin_user else None
    action_id = create_pending_action(
        action="pause",
        params={"team_id": team_id, "ops_paused": True, "reason": reason},
        telegram_user_id=tg_user_id,
        user_id=u_id,
        description=desc,
    )

    await message.reply(
        f"❓ **Xác nhận thao tác:**\n{desc}?",
        reply_markup=make_confirm_keyboard(action_id),
        parse_mode="Markdown",
    )


@router.message(Command("resume"))
async def cmd_resume(message: types.Message, admin_user: User | None = None, admin_role: str = "viewer"):
    if not check_operator_role(admin_role):
        await message.reply("⛔ Bạn không có quyền mở bán team.")
        return

    parts = (message.text or "").strip().split()
    if len(parts) < 2:
        await message.reply("⚠️ Cú pháp: `/resume <team_id>`", parse_mode="Markdown")
        return

    team_id = parts[1].strip()
    desc = f"Mở lại nhận khách vào Team `{team_id}`"
    tg_user_id = message.from_user.id if message.from_user else 0
    u_id = admin_user.id if admin_user else None
    action_id = create_pending_action(
        action="pause",
        params={"team_id": team_id, "ops_paused": False, "reason": "Mở lại qua Telegram Bot"},
        telegram_user_id=tg_user_id,
        user_id=u_id,
        description=desc,
    )

    await message.reply(
        f"❓ **Xác nhận thao tác:**\n{desc}?",
        reply_markup=make_confirm_keyboard(action_id),
        parse_mode="Markdown",
    )
