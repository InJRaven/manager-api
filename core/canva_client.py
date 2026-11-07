from contextvars import ContextVar
from typing import Any, NoReturn

import httpx

from core.config import settings

ERROR_TRANSLATIONS: dict[str, str] = {
    "idempotency_conflict": "Xung đột idempotency: dữ liệu gửi lại không khớp, vui lòng tăng attempt",
    "order_closed": "Đơn hàng đã đóng, không thể thao tác tiếp",
    "email_active": "Email này đang có lời mời hoặc thành viên hoạt động trong hệ thống",
    "already_member": "Email này đã là thành viên trong team Canva",
    "already_joined": "Thành viên đã tham gia team, không thể huỷ đơn",
    "precondition_failed": "Điều kiện tiên quyết không thoả mãn",
    "not_found": "Không tìm thấy tài nguyên yêu cầu trên Canva Service",
    "no_capacity": "Tất cả các team hiện đã hết ghế trống",
    "max_attempts": "Đơn hàng đã vượt quá số lần thử tối đa",
    "worker_error": "Lỗi hệ thống worker xử lý",
    "session_error": "Cookie tài khoản Canva lỗi hoặc hết hạn",
    "manual_intervention": "Đơn hàng cần admin can thiệp thủ công",
    "order_busy": "Đơn hàng đang được xử lý, vui lòng thử lại sau giây lát",
    "unauthorized": "Không có quyền truy cập Canva Service (X-API-Key không đúng)",
    "reinvite_not_expired": "Chỉ mời lại được đơn đã hết hạn (expired)",
    "member_not_found": "Không tìm thấy thành viên này trong team (hãy quét lại roster)",
}

# Some service routes (e.g. direct team invite) return the admission error's
# free text as `detail` instead of a code; map it back to a stable code.
DETAIL_TEXT_CODES: tuple[tuple[str, str], ...] = (
    ("is already a live member", "already_member"),
    ("already has an active invite", "email_active"),
    ("is already closed", "order_closed"),
    ("already used with a different email/pool", "idempotency_conflict"),
    ("has no expired attempt", "reinvite_not_expired"),
    ("is already joined", "already_joined"),
)


# Username of the admin behind the current request; sent as X-Actor so the
# service can record who invited/kicked in its membership history.
current_actor: ContextVar[str | None] = ContextVar("canva_actor", default=None)


class CanvaServiceError(Exception):
    def __init__(self, status_code: int, code: str, message: str, detail: Any = None):
        self.status_code = status_code
        self.code = code
        self.message = message
        self.detail = detail
        super().__init__(f"[{status_code}] {code}: {message}")


class CanvaClient:
    def __init__(self, base_url: str | None = None, api_key: str | None = None):
        self.base_url = (base_url or settings.CANVA_API_URL).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.CANVA_API_SECRET

    def _headers(self, custom: dict[str, str] | None = None) -> dict[str, str]:
        headers = {}
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        actor = current_actor.get()
        if actor:
            headers["X-Actor"] = actor
        if custom:
            headers.update(custom)
        return headers

    def _handle_error(self, exc: httpx.HTTPStatusError) -> NoReturn:

        code = "upstream_error"
        raw_detail = None
        try:
            body = exc.response.json()
            if isinstance(body, dict):
                raw_detail = body.get("detail")
                if isinstance(raw_detail, str):
                    code = raw_detail
                elif isinstance(raw_detail, dict):
                    code = raw_detail.get("code", "upstream_error")
        except Exception:
            code = f"http_{exc.response.status_code}"

        if code not in ERROR_TRANSLATIONS:
            code = next((c for text, c in DETAIL_TEXT_CODES if text in code), code)

        message = ERROR_TRANSLATIONS.get(code, f"Lỗi từ Canva Service ({code})")
        raise CanvaServiceError(
            status_code=exc.response.status_code,
            code=code,
            message=message,
            detail=raw_detail or exc.response.text,
        ) from exc

    async def get_health(self, pool: str = "canva_default", check_itoken: bool = True) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{self.base_url}/health",
                params={"pool": pool, "check_itoken": str(check_itoken).lower()},
                headers=self._headers(),
            )
            resp.raise_for_status()
            return resp.json()

    async def get_stock(self, pool: str = "canva_default") -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/stock",
                    params={"pool": pool},
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def get_sessions(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/sessions",
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def import_session_form(
        self,
        raw_cookie: str,
        external_team_id: str | None = None,
        label: str | None = None,
        owner_email: str | None = None,
        owner_name: str | None = None,
        pool: str = "canva_default",
    ) -> dict[str, Any]:
        data = {
            "raw_cookie": raw_cookie,
            "pool": pool,
        }
        if external_team_id:
            data["external_team_id"] = external_team_id
        if label:
            data["label"] = label
        if owner_email:
            data["owner_email"] = owner_email
        if owner_name:
            data["owner_name"] = owner_name

        async with httpx.AsyncClient(timeout=120.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/sessions/import-form",
                    data=data,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def import_session(self, payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=120.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/sessions/import",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def pause_all_teams(self, account_id: int) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/sessions/{account_id}/pause-all-teams",
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def get_teams(
        self,
        pool: str | None = None,
        include_inactive: bool = True,
        include_roster: bool = False,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "include_inactive": str(include_inactive).lower(),
            "include_roster": str(include_roster).lower(),
        }
        if pool:
            params["pool"] = pool

        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/teams",
                    params=params,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def create_team(self, payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/teams",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def scan_all_teams(self) -> dict[str, Any]:
        # Scanning touches Canva live, timeout >= 120s
        async with httpx.AsyncClient(timeout=180.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/teams/scan-all",
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def scan_team(self, team_id: str | int) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=180.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/teams/{team_id}/scan",
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def get_roster(self, team_id: str | int) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/teams/{team_id}/roster",
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def pause_team(self, team_id: str | int, ops_paused: bool, reason: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"ops_paused": ops_paused}
        if reason:
            payload["reason"] = reason
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/teams/{team_id}/ops-pause",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def direct_invite(self, team_id: str | int, payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=45.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/teams/{team_id}/invite",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def delete_pending_invite(self, team_id: str | int, email: str) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/teams/{team_id}/pending/delete",
                    json={"email": email},
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def remove_member(
        self,
        team_id: str | int,
        user_id: str | None = None,
        email: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if user_id:
            payload["user_id"] = user_id
        if email:
            payload["email"] = email
        if reason:
            payload["reason"] = reason
        async with httpx.AsyncClient(timeout=45.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/teams/{team_id}/members/remove",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def update_member_joined_at(self, team_id: str | int, payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/teams/{team_id}/members/joined-at",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def update_member_customer(self, team_id: str | int, payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/teams/{team_id}/members/customer",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def update_member_expiration(self, team_id: str | int, payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/teams/{team_id}/members/expiration",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def get_expiring_members(
        self,
        within_days: int | None = None,
        expired_only: bool = False,
        team_id: str | int | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"expired_only": str(expired_only).lower()}
        if within_days is not None:
            params["within_days"] = within_days
        if team_id is not None:
            params["team_id"] = str(team_id)

        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/members/expiring",
                    params=params,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def sweep_expired_members(self) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=120.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/members/expire-sweep",
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def get_invites(
        self,
        status: str | None = None,
        pool: str | None = None,
        q: str | None = None,
        limit: int = 200,
        reveal: bool = False,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "limit": limit,
            "reveal": str(reveal).lower(),
        }
        if status:
            params["status"] = status
        if pool:
            params["pool"] = pool
        if q:
            params["q"] = q

        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/invites",
                    params=params,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def create_invite(self, payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=45.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/invites",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def get_invite(self, order_code: str) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/invites/{order_code}",
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def reinvite(self, order_code: str, payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=45.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/invites/{order_code}/reinvite",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def extend_invite(self, order_code: str, payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/invites/{order_code}/extend",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def cancel_invite(self, order_code: str, pool: str = "canva_default") -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/invites/{order_code}/cancel",
                    json={"pool": pool},
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def resolve_invite(self, order_code: str, resolution: str, note: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"resolution": resolution}
        if note:
            payload["note"] = note
        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/invites/{order_code}/resolve",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def get_events(self, after: int = 0, limit: int = 100, ack_seq: int | None = None) -> dict[str, Any]:
        headers = self._headers()
        if ack_seq is not None:
            headers["X-Canva-Ack-Seq"] = str(ack_seq)

        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                resp = await client.get(
                    f"{self.base_url}/events",
                    params={"after": after, "limit": limit},
                    headers=headers,
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def set_team_pool(self, team_id: str | int, pool: str) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/teams/{team_id}/pool", json={"pool": pool}, headers=self._headers()
                )
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def get_history(self, params: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                resp = await client.get(f"{self.base_url}/history", params=params, headers=self._headers())
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)

    async def delete_history(self, payload: dict[str, Any]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                resp = await client.post(f"{self.base_url}/history/delete", json=payload, headers=self._headers())
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                self._handle_error(e)


canva_client = CanvaClient()
