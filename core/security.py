import secrets
from datetime import UTC, datetime, timedelta

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy.orm import Session

from core.models import LoginAttempt

ph = PasswordHasher()


def hash_password(password: str) -> str:
    return ph.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return ph.verify(hashed, password)
    except VerifyMismatchError:
        return False


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def get_totp_uri(secret: str, username: str, issuer_name: str = "VietHa Canva Admin") -> str:
    totp = pyotp.TOTP(secret)
    return totp.provisioning_uri(name=username, issuer_name=issuer_name)


def verify_totp(secret: str, code: str) -> bool:
    totp = pyotp.TOTP(secret)
    return totp.verify(code.strip(), valid_window=1)


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def generate_link_code() -> str:
    # 6-digit numeric string
    return f"{secrets.randbelow(1000000):06d}"


def check_brute_force(db: Session, username: str, ip: str, window_minutes: int = 15, max_attempts: int = 5) -> bool:
    """Returns True if the user or IP is blocked due to too many failed attempts."""
    since = datetime.now(UTC) - timedelta(minutes=window_minutes)

    count = (
        db.query(LoginAttempt)
        .filter(
            LoginAttempt.attempted_at >= since,
            LoginAttempt.success.is_(False),
            (LoginAttempt.username == username) | (LoginAttempt.ip == ip),
        )
        .count()
    )
    return count >= max_attempts


def record_login_attempt(db: Session, username: str, ip: str, success: bool) -> None:
    attempt = LoginAttempt(
        username=username,
        ip=ip,
        success=success,
        attempted_at=datetime.now(UTC),
    )
    db.add(attempt)
    db.commit()
