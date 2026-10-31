from aiogram import Router

from tgbot.handlers.base import router as base_router
from tgbot.handlers.callbacks import router as callbacks_router
from tgbot.handlers.ops import router as ops_router
from tgbot.handlers.queries import router as queries_router

main_router = Router(name="main_router")
main_router.include_router(base_router)
main_router.include_router(queries_router)
main_router.include_router(ops_router)
main_router.include_router(callbacks_router)

__all__ = ["main_router"]
