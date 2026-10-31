# Service API Requests (Đề xuất bổ sung tính năng từ `vhps-canva-service`)

Tài liệu này ghi nhận các yêu cầu mở rộng, bổ sung endpoint, lọc/phân trang phía máy chủ từ `vhps-canva-service` phục vụ cho Admin BFF và Telegram Bot.

---

## 1. Phân trang và Lọc phía Server cho Invites & Audit

- **Hiện tại**: `GET /v1/invites` hỗ trợ `status`, `pool`, `q`, `limit` (tối đa 200).
- **Đề xuất**: Bổ sung `offset` / `cursor` phân trang, lọc theo khoảng thời gian `created_at` / `joined_at` / `expires_at` để Admin WebUI hiển thị danh sách dài hiệu quả hơn.

## 2. Tìm kiếm nâng cao thành viên trong Team Roster

- **Hiện tại**: `GET /v1/teams/{team_id}/roster` trả toàn bộ roster của một team.
- **Đề xuất**: Hỗ trợ tìm kiếm theo email / name trên toàn bộ các team qua 1 endpoint duy nhất (ví dụ: `GET /v1/members/search?q=...`) giúp bot và WebUI tra cứu nhanh mà không cần duyệt từng team.

## 3. Thống kê tổng quan đơn hàng theo thời gian

- **Hiện tại**: Thống kê số lượng theo `GET /v1/health` (database stats) và tính theo `GET /v1/invites`.
- **Đề xuất**: Cung cấp endpoint tổng hợp thống kê số đơn theo ngày/tuần/tháng (ví dụ `GET /v1/stats/overview`).

