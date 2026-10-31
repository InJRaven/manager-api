import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand, BotCommandScopeDefault

from core.config import settings
from core.database import init_db
from tgbot.handlers import main_router
from tgbot.middleware import AuthMiddleware
from tgbot.notifications import start_notification_worker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("tgbot")


async def setup_commands(bot: Bot):
    commands = [
        BotCommand(command="help", description="Xem hướng dẫn sử dụng"),
        BotCommand(command="status", description="Trạng thái hệ thống & ghế trống"),
        BotCommand(command="stock", description="Kiểm tra tồn kho ghế khả dụng"),
        BotCommand(command="teams", description="Danh sách Teams & số ghế"),
        BotCommand(command="order", description="Tra cứu chi tiết đơn hàng"),
        BotCommand(command="find", description="Tìm kiếm đơn theo email"),
        BotCommand(command="invite", description="Tạo đơn mời Canva mới"),
        BotCommand(command="expiring", description="Thành viên sắp hết hạn"),
        BotCommand(command="sweep", description="Kick các thành viên hết hạn"),
        BotCommand(command="scan", description="Quét đồng bộ dữ liệu từ Canva"),
        BotCommand(command="mute", description="Tắt thông báo cá nhân"),
        BotCommand(command="unmute", description="Bật lại thông báo cá nhân"),
    ]
    try:
        await bot.set_my_commands(commands, scope=BotCommandScopeDefault())
    except Exception as e:
        logger.warning(f"Could not register telegram bot commands: {e}")


async def main():
    if not settings.TELEGRAM_BOT_TOKEN:
        logger.error("TELEGRAM_BOT_TOKEN is not set in environment! Cannot start telegram bot.")
        sys.exit(1)

    logger.info("Initializing database...")
    init_db()

    bot = Bot(token=settings.TELEGRAM_BOT_TOKEN)
    dp = Dispatcher()

    # Register middleware
    auth_middleware = AuthMiddleware()
    dp.message.outer_middleware(auth_middleware)
    dp.callback_query.outer_middleware(auth_middleware)

    # Register handlers
    dp.include_router(main_router)

    # Register default commands
    await setup_commands(bot)

    # Start notification background worker
    worker_task = asyncio.create_task(start_notification_worker(bot))

    logger.info("Starting Telegram Bot long-polling...")
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        worker_task.cancel()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped.")
