from datetime import datetime
from typing import Any

from pydantic import BaseModel, EmailStr, Field


# --- Error Response ---
class ErrorResponse(BaseModel):
    code: str
    message: str
    detail: Any | None = None


# --- Common Status Response ---
class SuccessResponse(BaseModel):
    success: bool = True
    message: str | None = None


# --- Auth Schemas ---
class LoginRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=6, max_length=128)
    totp_code: str | None = Field(default=None, max_length=10)
    # "Ghi nhớ đăng nhập": keep the session for 30 days (sliding) instead of 12 hours.
    remember: bool = False


class LoginResponse(BaseModel):
    user_id: int
    username: str
    role: str
    requires_2fa: bool = False
    csrf_token: str | None = None
    message: str = "Đăng nhập thành công"


class TwoFactorSetupResponse(BaseModel):
    secret: str
    otpauth_uri: str


class TwoFactorVerifyRequest(BaseModel):
    code: str = Field(..., min_length=6, max_length=8)


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., min_length=6)
    new_password: str = Field(..., min_length=8, max_length=128)


class ShopRef(BaseModel):
    id: int
    code: str
    name: str


class UserProfileResponse(BaseModel):
    id: int
    username: str
    role: str
    role_name: str | None = None
    permissions: list[str]
    # None for the main admin, who sees every shop.
    shop: ShopRef | None = None
    is_super_admin: bool = False
    totp_enabled: bool
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None = None
    telegram_linked: bool = False
    telegram_username: str | None = None


# --- Users Management Schemas ---
class UserCreateRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=8, max_length=128)
    role: str = Field(default="viewer")
    shop_id: int | None = None


class UserUpdateRequest(BaseModel):
    role: str | None = None
    shop_id: int | None = None
    is_active: bool | None = None


class UserResetPasswordRequest(BaseModel):
    new_password: str = Field(..., min_length=8, max_length=128)


class UserListItem(BaseModel):
    id: int
    username: str
    role: str
    shop: ShopRef | None = None
    is_active: bool
    totp_enabled: bool
    created_at: datetime
    last_login_at: datetime | None = None
    telegram_linked: bool = False


class UserListResponse(BaseModel):
    users: list[UserListItem]
    total: int


# --- Roles / Permissions / Shops ---
class PermissionItem(BaseModel):
    code: str
    name: str
    module: str


class RoleItem(BaseModel):
    code: str
    name: str
    description: str | None = None
    is_system: bool
    permissions: list[str]
    user_count: int = 0


class RoleCreateRequest(BaseModel):
    code: str = Field(..., pattern=r"^[a-z][a-z0-9_]{1,31}$")
    name: str = Field(..., min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=500)
    permissions: list[str] = Field(default_factory=list)


class RoleUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=500)
    permissions: list[str] | None = None


class ShopItem(BaseModel):
    id: int
    code: str
    name: str
    is_active: bool
    user_count: int = 0


class ShopCreateRequest(BaseModel):
    code: str = Field(..., pattern=r"^[A-Z][A-Z0-9_]{1,31}$")
    name: str = Field(..., min_length=1, max_length=128)


class ShopUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    is_active: bool | None = None


# --- Audit Log Schemas ---
class AuditLogItem(BaseModel):
    id: int
    user_id: int | None = None
    username: str | None = None
    channel: str
    action: str
    target: str | None = None
    payload_masked: str | None = None
    result: str
    ip: str | None = None
    created_at: datetime


class AuditListResponse(BaseModel):
    items: list[AuditLogItem]
    total: int
    page: int
    page_size: int


# --- Events Schemas ---
class CanvaEventItem(BaseModel):
    id: int
    event_id: str
    seq: int
    type: str
    order_code: str | None = None
    email: str | None = None
    team_ref: str | None = None
    payload: dict[str, Any]
    at: datetime
    received_at: datetime


class CanvaEventListResponse(BaseModel):
    items: list[CanvaEventItem]
    total: int


# --- Notification Settings Schemas ---
class NotificationSettingItem(BaseModel):
    event_type: str
    is_enabled: bool
    updated_at: datetime


class NotificationSettingsResponse(BaseModel):
    settings: list[NotificationSettingItem]


class NotificationSettingsUpdateRequest(BaseModel):
    settings: dict[str, bool]


# --- Telegram Link Code Schemas ---
class TelegramLinkCodeResponse(BaseModel):
    code: str
    expires_at: datetime
    expires_in_seconds: int


# --- Canva Proxy Models ---
class StockResponse(BaseModel):
    available: int
    as_of: datetime
    inventory_revision: int


class InviteCreateRequest(BaseModel):
    order_code: str
    email: EmailStr
    attempt: int = Field(ge=1)
    user_ref: str | None = None
    pool: str = "canva_default"
    run_immediately: bool = False
    role: str | None = Field(default=None, pattern=r"^[BC]$")  # B = Member, C = Designer
    subscription_days: int | None = Field(default=None, ge=0)
    duration_days: int | None = Field(default=None, ge=0)


class InviteCreateResponse(BaseModel):
    status: str
    service_accepted_at: datetime | None = None
    accepted_revision: int | None = None
    wait_reason: str | None = None
    subscription_days: int | None = None


class ReinviteRequest(BaseModel):
    email: EmailStr
    attempt: int = Field(ge=1)
    subscription_days: int | None = Field(default=None, ge=1)
    duration_days: int | None = Field(default=None, ge=1)


class OrderExtendRequest(BaseModel):
    subscription_days: int | None = Field(default=None, ge=0)
    duration_days: int | None = Field(default=None, ge=0)
    extend_days: int | None = Field(default=None, ge=1)
    expires_at: datetime | None = None
    from_joined_at: bool = True
    unlimited: bool = False


class TeamPoolUpdateRequest(BaseModel):
    pool: str = Field(..., min_length=1, max_length=64)


class HistoryDeleteRequest(BaseModel):
    ids: list[int] | None = Field(default=None, max_length=1000)
    all: bool = False


class CancelRequest(BaseModel):
    pool: str = "canva_default"


class ManualResolveRequest(BaseModel):
    resolution: str  # "joined" | "not_joined_expired"
    note: str | None = None


class OpsPauseRequest(BaseModel):
    ops_paused: bool
    reason: str | None = None


class TeamCreateRequest(BaseModel):
    account_id: int
    external_team_id: str
    team_name: str
    pool: str = "canva_default"
    capacity_detected: int = 50
    sheet_enabled: bool = True


class DirectTeamInviteRequest(BaseModel):
    email: EmailStr
    order_code: str | None = None
    role: str = Field(default="B", pattern=r"^[BC]$")
    subscription_days: int | None = Field(default=None, ge=0)
    duration_days: int | None = Field(default=None, ge=0)


class DeletePendingRequest(BaseModel):
    email: str


class RemoveMemberRequest(BaseModel):
    user_id: str | None = None
    email: str | None = None
    reason: str | None = Field(default=None, max_length=500)


class MemberCustomerUpdateRequest(BaseModel):
    email: str
    customer_name: str | None = Field(default=None, max_length=200)


class MemberJoinedAtUpdateRequest(BaseModel):
    email: str
    joined_at: datetime


class MemberExpirationUpdateRequest(BaseModel):
    email: str
    subscription_days: int | None = Field(default=None, ge=0)
    duration_days: int | None = Field(default=None, ge=0)
    extend_days: int | None = Field(default=None, ge=1)
    expires_at: datetime | None = None
    from_joined_at: bool = True
    unlimited: bool = False


class SessionImportJsonRequest(BaseModel):
    label: str | None = None
    raw_cookie: str
    external_team_id: str | None = None
    owner_email: str | None = None
    owner_name: str | None = None
    pool: str = "canva_default"
    auto_scan: bool = True
