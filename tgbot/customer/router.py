"""Customer Telegram Bot Router (Giai đoạn sau - CHƯA BẬT BÂY GIỜ).

Khách nhập mã đơn + email -> Bot gọi POST /v1/invites -> Nhắn trạng thái khi có event.
Cần nguồn mã đơn hợp lệ (shop/thanh toán).
Module này được tách sẵn interface và TODO để bật sau không ảnh hưởng tới admin bot.
"""

from aiogram import Router

customer_router = Router(name="customer_router")

# TODO: Thêm handler cho khách tra cứu đơn hàng:
# @customer_router.message(Command("check"))
# async def check_order_status(message: Message):
#     ...

# TODO: Thêm handler cho khách kích hoạt đơn hàng:
# @customer_router.message(Command("activate"))
# async def activate_order(message: Message):
#     ...

