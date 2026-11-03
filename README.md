# `vhps-canva-admin-api` (Admin BFF + Telegram Bot)

Lớp Backend for Frontend (BFF) và Telegram Bot quản trị viên đứng trước `vhps-canva-service` cho hệ thống quản lý Canva của VietHa Premium Shop.

---

## 1. Tổng quan kiến trúc

- **`api` (Admin BFF - FastAPI :8000)**:
  - Xác thực người dùng, bảo vệ phiên đăng nhập (Server-side Session, Cookie HttpOnly, CSRF double-submit, chống Brute-force, 2FA TOTP).
  - Phân quyền theo vai trò (`owner`, `operator`, `viewer`).
  - Ghi Audit log chi tiết cho mọi thao tác ghi dữ liệu.
  - Whitelist và chuyển tiếp có kiểm soát tới `vhps-canva-service` (`/v1/*`).
  - Nhận sự kiện từ Worker qua Webhook HMAC (`/internal/canva/events`) và Polling dự phòng.
  - Đẩy sự kiện thời gian thực qua Server-Sent Events (SSE `/api/stream`).
  - Phục vụ OpenAPI schema `/api/openapi.json` cho frontend (`vhps-canva-admin-web`).
- **`tgbot` (Telegram Admin Bot - aiogram 3)**:
  - Bot cho quản trị viên qua Telegram bằng Long-polling.
  - Phân quyền theo tài khoản quản trị liên kết (qua mã `/link 123456`).
  - Hỗ trợ đầy đủ lệnh tra cứu, điều hành, quét team, mời lại, kick, gia hạn,...
  - Mọi lệnh ghi đều có nút bấm inline **Xác nhận / Huỷ** (hết hạn 2 phút).
  - Tự động gửi thông báo thời gian thực khi có sự kiện (khách vào team, đơn lỗi, hết hạn, cảnh báo ghế thấp, cảnh báo sức khỏe hệ thống).
  - Báo cáo tổng kết tự động vào lúc 08:00 mỗi sáng.

---

## 2. Cấu trúc thư mục

```
vhps-canva-admin-api/
├── admin/            BFF FastAPI application (auth, users, canva routes, audit, events, internal, cli)
├── core/             Shared core (config, database, models, security, auth, audit, canva_client, events, notifications)
├── tgbot/            Telegram Bot (handlers, middleware, notifications, pending_actions, customer stub)
├── alembic/          Alembic migrations
├── tests/            Pytest test suite
├── docs/             SERVICE_API_REQUESTS.md
├── Dockerfile        Container build
├── docker-compose.yml
├── .env.example
└── README.md
```

---

## 3. Hướng dẫn triển khai trên Mini PC Windows

### Bước 1: Sao chép mã nguồn và chuẩn bị thư mục
Đặt repo tại:
```
E:\vhps\canva\vhps-canva-admin-api\
```

### Bước 2: Cấu hình file `.env`
Sao chép `.env.example` thành `.env`:
```bash
cp .env.example .env
```
Điền các giá trị thực tế:
- `ADMIN_ENV`: `prod` (hoặc `dev` nếu muốn bật Swagger UI tại `/api/docs`).
- `ADMIN_SESSION_SECRET`: Chuỗi ngẫu nhiên bảo mật (tối thiểu 32 ký tự).
- `CANVA_API_URL`: `http://vhps-canva-api:8080/v1` (URL trong mạng Docker `web`).
- `CANVA_API_SECRET`: Khóa API bí mật của `vhps-canva-service`.
- `CANVA_EVENT_SECRET`: Khóa HMAC bí mật dùng để ký và xác thực webhook sự kiện.
- `TELEGRAM_BOT_TOKEN`: Token bot Telegram lấy từ `@BotFather`.
- `TELEGRAM_OWNER_IDS`: Telegram ID của Owner (dùng để bootstrap ban đầu).
- `DATABASE_URL`: PostgreSQL dùng chung, ví dụ `postgresql+psycopg://vhps:<mật khẩu>@vhps-postgres:5432/vhps`. Để trống thì dùng SQLite ở `ADMIN_DB_PATH`.

### Phân quyền (lưu trong database)

| Bảng | Nội dung |
|---|---|
| `shops` | Shop (mặc định `TU` – Sếp Tú, `HA` – Sếp Hà) |
| `roles` | `owner` (Admin chính, thấy mọi shop), `shop_owner` (Chủ shop), `operator` (Nhân viên), `viewer` (Chỉ xem) + vai trò tự tạo |
| `permissions` | Danh mục quyền (`canva:*`, `family:*`, `users:manage`…) |
| `role_permissions` | Vai trò nào có quyền gì |

- Mọi tài khoản trừ Admin chính phải thuộc đúng một shop (`users.shop_id`).
- `/api/auth/me` trả `permissions`, `shop`, `is_super_admin`; family-hub và web dùng danh sách quyền này.
- Sửa vai trò/quyền (`/api/roles`) và shop (`/api/shops`) chỉ Admin chính làm được. Quyền đổi có hiệu lực ngay ở request kế tiếp.
- Người có `users:manage` nhưng không phải Admin chính chỉ thấy và tạo tài khoản trong shop của mình.

### Bước 3: Khởi tạo tài khoản Owner đầu tiên qua CLI
Trước khi khởi chạy hoặc từ container, tạo tài khoản Owner:
```bash
python -m admin.cli create-user --role owner
# Tài khoản thuộc shop:
python -m admin.cli create-user -u sep_tu --role shop_owner --shop TU
```
Nhập username và password khi được hỏi.

Chuyển dữ liệu từ SQLite cũ sang PostgreSQL (chạy một lần, sau khi điền `DATABASE_URL`):
```bash
python -m admin.cli copy-from-sqlite data/admin.db
```

### Bước 4: Khởi động với Docker Compose
Đảm bảo mạng Docker `web` đã tồn tại:
```bash
docker network create web
```
Khởi chạy dịch vụ:
```bash
docker compose up -d --build
```

### Bước 5: Kiểm tra sức khỏe (Smoke Test)
Kiểm tra endpoint healthz:
```bash
curl -fsS http://localhost:8000/api/healthz
```
Kết quả trả về:
```json
{"status":"ok","service":"vhps-canva-admin-api","database":"ok","timestamp":"..."}
```

---

## 4. Kết nối mạng & Đấu nối

### 4.1 Kết nối từ `vhps-canva-service`
Trong `.env` của `vhps-canva-service`, cấu hình webhook:
```env
BOT_INTERNAL_URL=http://vhps-canva-admin-api:8000/internal/canva/events
```
Khởi động lại service:
```bash
docker compose up -d
```

### 4.2 Cấu hình Caddy Reverse Proxy
Trong `E:\vhps\infra\Caddyfile`:
```caddy
http://canva-admin.viethapremium.site {
    encode gzip
    @internal path /internal/*
    respond @internal 404
    handle /api/* {
        reverse_proxy vhps-canva-admin-api:8000 {
            header_up X-Forwarded-For {http.request.header.CF-Connecting-IP}
            flush_interval -1
        }
    }
    handle {
        reverse_proxy vhps-canva-admin-web:80
    }
}
```

---

## 5. Danh sách lệnh Telegram Bot

| Lệnh | Ý nghĩa | Quyền tối thiểu |
|---|---|---|
| `/start`, `/help` | Xem hướng dẫn lệnh | Viewer |
| `/status` | Xem sức khỏe hệ thống & tồn kho ghế | Viewer |
| `/stock [pool]` | Kiểm tra ghế khả dụng | Viewer |
| `/teams` | Danh sách team, số ghế, trạng thái mở bán | Viewer |
| `/team <id>` | Xem chi tiết roster và thành viên | Viewer |
| `/order <order_code>` | Tra cứu chi tiết đơn hàng | Viewer |
| `/expiring [ngày]` | Xem danh sách thành viên sắp hết hạn | Viewer |
| `/mute <phút>`, `/unmute` | Tắt / Bật thông báo tự động | Viewer |
| `/find <email>` | Tìm đơn hàng / thành viên theo email | Operator |
| `/invite <email> [ngày] [order_code]` | Tạo đơn mời tham gia Canva | Operator |
| `/extend <order_code> <ngày>` | Gia hạn thêm ngày dùng | Operator |
| `/cancel <order_code>` | Huỷ đơn hàng | Operator |
| `/kick <team_id> <email>` | Kick thành viên khỏi team | Operator |
| `/sweep` | Quét & kick toàn bộ thành viên hết hạn | Operator |
| `/scan [team_id\|all]` | Quét đồng bộ team thật từ Canva | Operator |
| `/pause <team_id>`, `/resume <team_id>` | Tạm dừng / Mở lại nhận khách vào team | Operator |

