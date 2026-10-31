from datetime import UTC, datetime, timedelta

from aiogram import Router, types
from aiogram.filters import Command

from core.audit import record_audit
from core.database import SessionLocal
from core.models import TelegramLink, TelegramLinkCode, TelegramMute, User

router = Router(name="base_router")


@router.message(Command("start"))
@router.message(Command("help"))
async def cmd_help(message: types.Message, admin_role: str = "viewer"):
    lines = [
        "🤖 **VietHa Canva Admin Bot**",
        f"Vai trò hiện tại của bạn: **{admin_role.upper()}**\n",
        "**Lệnh tra cứu (Viewer / Operator / Owner):**",
        "• `/status` - Xem trạng thái hệ thống & ghế trống",
        "• `/stock [pool]` - Kiểm tra số ghế khả dụng",
        "• `/teams` - Danh sách Team Canva và tình trạng ghế",
        "• `/team <id>` - Chi tiết thành viên trong Team",
        "• `/order <order_code>` - Tra cứu chi tiết đơn hàng",
        "• `/expiring [ngày]` - Danh sách thành viên sắp hết hạn",
        "• `/mute <phút>` - Tắt thông báo cho bản thân",
        "• `/unmute` - Bật lại thông báo cho bản thân",
    ]

    if admin_role in ("operator", "owner"):
        lines.extend([
            "\n**Lệnh thao tác (Operator / Owner):**",
            "• `/find <email>` - Tìm đơn hàng / thành viên theo email",
            "• `/invite <email> [ngày] [mã_đơn]` - Tạo đơn mời Canva",
            "• `/extend <mã_đơn> <ngày>` - Gia hạn thành viên đơn",
            "• `/cancel <mã_đơn>` - Huỷ đơn đang chờ",
            "• `/kick <team_id> <email>` - Kick thành viên khỏi team",
            "• `/sweep` - Chạy quét & kick các thành viên đã hết hạn",
            "• `/scan [team_id|all]` - Quét đồng bộ team từ Canva",
            "• `/pause <team_id> [lý do]` - Tạm dừng nhận khách vào team",
            "• `/resume <team_id>` - Mở lại nhận khách vào team",
        ])

    await message.reply("\n".join(lines), parse_mode="Markdown")


@router.message(Command("link"))
async def cmd_link(message: types.Message):
    if not message.from_user:
        return
    parts = (message.text or "").strip().split()
    if len(parts) < 2:
        await message.reply("⚠️ Cú pháp: `/link <mã_6_số>`\n(Lấy mã liên kết tại giao diện Web Admin)", parse_mode="Markdown")
        return

    code_str = parts[1].strip()
    tg_user_id = message.from_user.id
    tg_username = message.from_user.username

    db = SessionLocal()
    try:
        now = datetime.now(UTC)
        link_code = db.query(TelegramLinkCode).filter(
            TelegramLinkCode.code == code_str,
            TelegramLinkCode.expires_at > now,
        ).first()

        if not link_code:
            await message.reply("❌ Mã liên kết không tồn tại hoặc đã hết hạn. Vui lòng lấy mã mới trên Web Admin.")
            return

        user = db.query(User).filter(User.id == link_code.user_id, User.is_active.is_(True)).first()

        if not user:
            await message.reply("❌ Tài khoản quản trị không hợp lệ hoặc đã bị khoá.")
            return

        # Check existing link for this telegram account
        existing_link = db.query(TelegramLink).filter(TelegramLink.telegram_user_id == tg_user_id).first()
        if existing_link:
            existing_link.user_id = user.id
            existing_link.telegram_username = tg_username
        else:
            new_link = TelegramLink(
                user_id=user.id,
                telegram_user_id=tg_user_id,
                telegram_username=tg_username,
                created_at=now,
            )
            db.add(new_link)

        # Delete used link code
        db.delete(link_code)
        db.commit()

        record_audit(
            db,
            action="telegram.link_account",
            channel="telegram",
            user_id=user.id,
            username=user.username,
            target=f"telegram_id:{tg_user_id}",
            result="success",
        )

        await message.reply(
            f"✅ **Liên kết thành công!**\nTài khoản: **{user.username}** (Vai trò: **{user.role}**)\n"
            f"Gõ `/help` để xem danh sách lệnh được cấp quyền.",
            parse_mode="Markdown",
        )
    finally:
        db.close()


@router.message(Command("mute"))
async def cmd_mute(message: types.Message):
    if not message.from_user:
        return
    parts = (message.text or "").strip().split()
    minutes = 60
    if len(parts) >= 2 and parts[1].isdigit():
        minutes = int(parts[1])

    tg_user_id = message.from_user.id
    db = SessionLocal()
    try:
        now = datetime.now(UTC)
        until = now + timedelta(minutes=minutes)

        mute = db.query(TelegramMute).filter(TelegramMute.telegram_user_id == tg_user_id).first()
        if mute:
            mute.muted_until = until
        else:
            db.add(TelegramMute(telegram_user_id=tg_user_id, muted_until=until))
        db.commit()

        await message.reply(f"🔇 Đã tắt thông báo tự động cho bạn trong **{minutes} phút**.", parse_mode="Markdown")
    finally:
        db.close()


@router.message(Command("unmute"))
async def cmd_unmute(message: types.Message):
    if not message.from_user:
        return
    tg_user_id = message.from_user.id
    db = SessionLocal()
    try:
        db.query(TelegramMute).filter(TelegramMute.telegram_user_id == tg_user_id).delete()
        db.commit()
        await message.reply("🔔 Đã bật lại thông báo tự động cho bạn.")
    finally:
        db.close()
