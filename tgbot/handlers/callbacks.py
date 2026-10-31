import logging

from aiogram import F, Router, types

from core.audit import record_audit
from core.canva_client import CanvaServiceError, canva_client
from core.database import SessionLocal
from core.models import User
from tgbot.handlers.ops import make_confirm_keyboard
from tgbot.pending_actions import (
    create_pending_action,
    get_pending_action,
    remove_pending_action,
)

logger = logging.getLogger("tgbot.callbacks")
router = Router(name="callbacks_router")


async def safe_edit_text(callback: types.CallbackQuery, text: str):
    if isinstance(callback.message, types.Message):
        await callback.message.edit_text(text, parse_mode="Markdown")


@router.callback_query(F.data.startswith("cancel:"))
async def on_cancel_action(callback: types.CallbackQuery):
    if not callback.data:
        return
    action_id = callback.data.split(":", 1)[1]
    act = get_pending_action(action_id)
    if act and act["telegram_user_id"] != callback.from_user.id:
        await callback.answer("Bạn không phải người tạo yêu cầu này!", show_alert=True)
        return

    remove_pending_action(action_id)
    await callback.answer("Đã huỷ thao tác")
    await safe_edit_text(callback, "❌ **Thao tác đã bị huỷ.**")


@router.callback_query(F.data.startswith("confirm:"))
async def on_confirm_action(callback: types.CallbackQuery, admin_user: User | None = None):
    if not callback.data:
        return
    action_id = callback.data.split(":", 1)[1]
    act = get_pending_action(action_id)

    if not act:
        await callback.answer("Thao tác đã hết hạn hoặc không tồn tại!", show_alert=True)
        await safe_edit_text(callback, "⚠️ **Yêu cầu đã hết hạn (quá 2 phút). Vui lòng thực hiện lại lệnh.**")
        return

    if act["telegram_user_id"] != callback.from_user.id:
        await callback.answer("Bạn không phải người tạo yêu cầu này!", show_alert=True)
        return

    remove_pending_action(action_id)
    action = act["action"]
    params = act["params"]
    user_id = act.get("user_id")

    await callback.answer("Đang xử lý...")
    await safe_edit_text(callback, "⏳ **Đang xử lý yêu cầu...**")

    db = SessionLocal()
    try:
        if action == "invite":
            res = await canva_client.create_invite(params)
            record_audit(
                db,
                action="canva.invite_create",
                channel="telegram",
                user_id=user_id,
                username=callback.from_user.username,
                target=f"order:{params.get('order_code')}, email:{params.get('email')}",
                payload=params,
                result="success",
            )
            msg = (
                f"✅ **Tạo đơn mời thành công!**\n"
                f"• Mã đơn: `{params.get('order_code')}`\n"
                f"• Trạng thái: **{res.get('status', 'unknown').upper()}**\n"
                f"• Email: `{params.get('email')}`"
            )

        elif action == "extend":
            res = await canva_client.extend_invite(params["order_code"], {"extend_days": params["extend_days"]})
            record_audit(
                db,
                action="canva.invite_extend",
                channel="telegram",
                user_id=user_id,
                username=callback.from_user.username,
                target=f"order:{params.get('order_code')}",
                payload=params,
                result="success",
            )
            msg = f"✅ **Gia hạn thành công đơn `{params['order_code']}` thêm {params['extend_days']} ngày!**"

        elif action == "cancel":
            res = await canva_client.cancel_invite(params["order_code"], pool=params.get("pool", "canva_default"))
            record_audit(
                db,
                action="canva.invite_cancel",
                channel="telegram",
                user_id=user_id,
                username=callback.from_user.username,
                target=f"order:{params.get('order_code')}",
                result="success",
            )
            msg = f"✅ **Đã huỷ đơn hàng `{params['order_code']}` thành công!**"

        elif action == "kick":
            res = await canva_client.remove_member(params["team_id"], email=params["email"])
            record_audit(
                db,
                action="canva.member_remove",
                channel="telegram",
                user_id=user_id,
                username=callback.from_user.username,
                target=f"team:{params.get('team_id')}, email:{params.get('email')}",
                result="success",
            )
            msg = f"✅ **Đã kick `{params['email']}` khỏi Team `{params['team_id']}`!**"

        elif action == "sweep":
            res = await canva_client.sweep_expired_members()
            record_audit(
                db,
                action="canva.expire_sweep",
                channel="telegram",
                user_id=user_id,
                username=callback.from_user.username,
                result="success",
            )
            msg = "✅ **Đã chạy quét và dọn dẹp các thành viên hết hạn thành công!**"

        elif action == "scan":
            target = params.get("target", "all")
            if target == "all":
                res = await canva_client.scan_all_teams()
            else:
                res = await canva_client.scan_team(target)
            record_audit(
                db,
                action="canva.scan",
                channel="telegram",
                user_id=user_id,
                username=callback.from_user.username,
                target=f"target:{target}",
                result="success",
            )
            msg = f"✅ **Đã quét đồng bộ xong ({target})!**"

        elif action == "pause":
            res = await canva_client.pause_team(params["team_id"], ops_paused=params["ops_paused"], reason=params.get("reason"))
            act_name = "canva.team_pause" if params["ops_paused"] else "canva.team_resume"
            record_audit(
                db,
                action=act_name,
                channel="telegram",
                user_id=user_id,
                username=callback.from_user.username,
                target=f"team:{params.get('team_id')}",
                result="success",
            )
            state_str = "tạm dừng" if params["ops_paused"] else "mở bán"
            msg = f"✅ **Đã {state_str} nhận khách cho Team `{params['team_id']}`!**"

        elif action == "reinvite":
            inv = await canva_client.get_invite(params["order_code"])
            email = inv.get("email")
            attempt = (inv.get("attempt") or 1) + 1
            res = await canva_client.reinvite(params["order_code"], {"email": email, "attempt": attempt})
            record_audit(
                db,
                action="canva.invite_reinvite",
                channel="telegram",
                user_id=user_id,
                username=callback.from_user.username,
                target=f"order:{params['order_code']}",
                result="success",
            )
            msg = f"✅ **Đã gửi lại lời mời cho đơn `{params['order_code']}`!**"

        elif action == "resolve":
            res = await canva_client.resolve_invite(params["order_code"], resolution=params["resolution"], note="Resolved via Telegram Bot")
            record_audit(
                db,
                action="canva.invite_resolve",
                channel="telegram",
                user_id=user_id,
                username=callback.from_user.username,
                target=f"order:{params['order_code']}",
                result="success",
            )
            msg = f"✅ **Đã đánh dấu xử lý ({params['resolution']}) đơn `{params['order_code']}`!**"

        else:
            msg = "❓ Thao tác không xác định"

        await safe_edit_text(callback, msg)

    except CanvaServiceError as e:
        record_audit(
            db,
            action=f"canva.{action}",
            channel="telegram",
            user_id=user_id,
            username=callback.from_user.username,
            payload=params,
            result="failure",
        )
        await safe_edit_text(callback, f"❌ **Thất bại:** {e.message}")
    except Exception as e:
        logger.exception("Error executing confirmed action")
        await safe_edit_text(callback, f"❌ **Lỗi:** {e}")
    finally:
        db.close()


# Shortcut buttons handler (from order detail or notification alerts)
@router.callback_query(F.data.startswith("act:"))
async def on_action_shortcut(callback: types.CallbackQuery, admin_user: User | None = None, admin_role: str = "viewer"):
    if admin_role not in ("operator", "owner"):
        await callback.answer("Bạn không có quyền thực hiện thao tác này!", show_alert=True)
        return

    if not callback.data:
        return
    parts = callback.data.split(":")
    if len(parts) < 3:
        await callback.answer("Dữ liệu nút không hợp lệ")
        return

    action_type = parts[1]
    target = parts[2]
    user_id = int(admin_user.id) if admin_user else None

    if action_type == "reinvite":
        desc = f"Gửi lại lời mời cho đơn hàng `{target}`"
        action_id = create_pending_action(
            action="reinvite",
            params={"order_code": target},
            telegram_user_id=callback.from_user.id,
            user_id=user_id,
            description=desc,
        )
    elif action_type == "resolve":
        resolution = parts[3] if len(parts) > 3 else "joined"
        desc = f"Đánh dấu đơn `{target}` là **{resolution}**"
        action_id = create_pending_action(
            action="resolve",
            params={"order_code": target, "resolution": resolution},
            telegram_user_id=callback.from_user.id,
            user_id=user_id,
            description=desc,
        )
    elif action_type == "extend":
        desc = f"Gia hạn đơn `{target}` thêm **30 ngày**"
        action_id = create_pending_action(
            action="extend",
            params={"order_code": target, "extend_days": 30},
            telegram_user_id=callback.from_user.id,
            user_id=user_id,
            description=desc,
        )
    elif action_type == "cancel":
        desc = f"Huỷ đơn hàng `{target}`"
        action_id = create_pending_action(
            action="cancel",
            params={"order_code": target, "pool": "canva_default"},
            telegram_user_id=callback.from_user.id,
            user_id=user_id,
            description=desc,
        )
    elif action_type == "scan":
        desc = f"Quét Team `{target}`"
        action_id = create_pending_action(
            action="scan",
            params={"target": target},
            telegram_user_id=callback.from_user.id,
            user_id=user_id,
            description=desc,
        )
    elif action_type == "pause":
        desc = f"Tạm dừng Team `{target}`"
        action_id = create_pending_action(
            action="pause",
            params={"team_id": target, "ops_paused": True, "reason": "Tạm dừng qua nút bấm"},
            telegram_user_id=callback.from_user.id,
            user_id=user_id,
            description=desc,
        )
    elif action_type == "sweep":
        desc = "Chạy quét dọn dẹp các thành viên hết hạn"
        action_id = create_pending_action(
            action="sweep",
            params={},
            telegram_user_id=callback.from_user.id,
            user_id=user_id,
            description=desc,
        )
    else:
        await callback.answer("Hành động chưa được hỗ trợ")
        return

    if isinstance(callback.message, types.Message):
        await callback.message.reply(
            f"❓ **Xác nhận thao tác:**\n{desc}?",
            reply_markup=make_confirm_keyboard(action_id),
            parse_mode="Markdown",
        )
    await callback.answer()
