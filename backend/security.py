from __future__ import annotations

import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from fastapi import Depends, HTTPException, Request, Response, status
from passlib.context import CryptContext

from backend.config import OTP_LENGTH, OTP_MAX_ATTEMPTS, OTP_RESEND_COOLDOWN_SECONDS, settings
from backend.database import format_person_name, get_db, parse_bool, parse_json_list, parse_utc_datetime

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

ADMIN_COOKIE_NAME = "cc_admin_token"
PERSONNEL_COOKIE_NAME = "cc_personnel_token"

# Short-TTL in-memory cache so authenticated requests skip an extra remote DB auth roundtrip
_AUTH_CACHE_TTL_SECONDS = 60.0
_auth_cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}


def invalidate_auth_cache(role: str, user_id: str | None = None) -> None:
    if user_id is None:
        for key in [k for k in _auth_cache if k[0] == role]:
            _auth_cache.pop(key, None)
    else:
        _auth_cache.pop((role, str(user_id)), None)


def hash_password(plain_password: str) -> str:
    return pwd_context.hash(plain_password)


def verify_password(plain_password: str, password_hash: str | None) -> bool:
    if not password_hash:
        return False
    try:
        return pwd_context.verify(plain_password, password_hash)
    except Exception:
        return False


def validate_strong_password(password: str) -> tuple[bool, str]:
    """
    Personnel password policy:
    Minimum 8 characters, must include letters, numbers, and special characters.
    """
    if len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if not re.search(r"[A-Za-z]", password):
        return False, "Password must include at least one letter."
    if not re.search(r"[0-9]", password):
        return False, "Password must include at least one number."
    if not re.search(r"[^A-Za-z0-9\s]", password):
        return False, "Password must include at least one special character (e.g. !@#$%)."
    return True, ""


def normalize_phone(raw: str) -> str:
    """
    Normalizes Philippine mobile numbers into canonical 09XXXXXXXXX format.
    Accepts 0917-123-4567, +639171234567, 639171234567, 9171234567, etc.
    """
    cleaned = re.sub(r"[\s\-\(\)\.]+", "", (raw or "").strip())
    if cleaned.startswith("+63") and len(cleaned) == 13 and cleaned[3:].isdigit():
        return "0" + cleaned[3:]
    if cleaned.startswith("63") and len(cleaned) == 12 and cleaned[2:].isdigit():
        return "0" + cleaned[2:]
    if cleaned.startswith("9") and len(cleaned) == 10 and cleaned.isdigit():
        return "0" + cleaned
    if cleaned.startswith("09") and len(cleaned) == 11 and cleaned.isdigit():
        return cleaned
    return cleaned


def is_valid_phone(phone: str) -> bool:
    norm = normalize_phone(phone)
    return bool(re.fullmatch(r"09\d{9}", norm) or re.fullmatch(r"\+?\d{10,15}", norm))


def format_sms_phone(phone: str) -> str:
    """Convert canonical 09XXXXXXXXX to +639XXXXXXXXX for SMS gateway delivery."""
    norm = normalize_phone(phone)
    if re.fullmatch(r"09\d{9}", norm):
        return "+63" + norm[1:]
    return norm


def generate_otp_code() -> str:
    upper = 10**OTP_LENGTH
    return f"{secrets.randbelow(upper):0{OTP_LENGTH}d}"


def generate_temp_password(length: int = 12) -> str:
    """Generates a cryptographically random temporary password meeting complexity rules."""
    upper = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    lower = "abcdefghijkmnopqrstuvwxyz"
    digits = "23456789"
    special = "!@#$%&*"
    all_chars = upper + lower + digits + special
    chars = [
        secrets.choice(upper),
        secrets.choice(lower),
        secrets.choice(digits),
        secrets.choice(special),
        *[secrets.choice(all_chars) for _ in range(max(length - 4, 8))],
    ]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def hash_otp(otp_code: str) -> str:
    return pwd_context.hash(otp_code)


def verify_otp_hash(otp_code: str, otp_hash: str) -> bool:
    return verify_password(otp_code, otp_hash)


def enforce_otp_resend_cooldown(
    latest_otp: dict[str, Any] | None,
    now: datetime,
    *,
    cooldown_seconds: int = OTP_RESEND_COOLDOWN_SECONDS,
    max_attempts: int = OTP_MAX_ATTEMPTS,
) -> None:
    """
    DRY + Fail-Fast OTP resend guard shared by Admin and Personnel portals.
    Allows immediate resend if the latest code is already locked out or expired;
    otherwise raises HTTP 429 with Retry-After.
    """
    if not latest_otp or latest_otp.get("consumed_at"):
        return
    effective_max = min(int(latest_otp.get("max_attempts") or max_attempts), max_attempts)
    locked_or_expired = (
        int(latest_otp.get("attempts") or 0) >= effective_max
        or now > parse_utc_datetime(latest_otp["expires_at"])
    )
    if locked_or_expired:
        return
    elapsed = (now - parse_utc_datetime(latest_otp["created_at"])).total_seconds()
    if elapsed < cooldown_seconds:
        retry_after = max(1, int(cooldown_seconds - elapsed))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Please wait {retry_after} seconds before requesting another OTP.",
            headers={"Retry-After": str(retry_after)},
        )


def evaluate_otp_attempt(
    otp_row: dict[str, Any] | None,
    otp_code: str,
    now: datetime,
    *,
    max_attempts: int = OTP_MAX_ATTEMPTS,
) -> tuple[bool, int | None, str | None]:
    """
    Pure DRY OTP verifier shared by Admin and Personnel portals.
    Returns (is_valid, new_attempt_count_if_wrong, error_detail).
    Callers persist `new_attempt_count_if_wrong` BEFORE raising HTTPException so
    database rollbacks never erase failed attempt counts.
    """
    if not otp_row:
        return False, None, "No active OTP found. Please resend a new verification code."

    effective_max = min(int(otp_row.get("max_attempts") or max_attempts), max_attempts)
    attempts = int(otp_row.get("attempts") or 0)

    if now > parse_utc_datetime(otp_row["expires_at"]):
        return False, None, "OTP has expired (5-minute limit). Please resend a new verification code."
    if attempts >= effective_max:
        return False, None, f"Maximum OTP retries ({effective_max}) exceeded. Please resend a new verification code."
    if not verify_otp_hash(otp_code, otp_row["otp_hash"]):
        new_attempts = attempts + 1
        remaining = max(0, effective_max - new_attempts)
        msg = (
            f"Maximum OTP retries ({effective_max}) exceeded. Please resend a new verification code."
            if remaining == 0
            else f"Incorrect OTP code. {remaining} attempt(s) remaining."
        )
        return False, new_attempts, msg
    return True, None, None


def create_jwt_token(
    subject_id: str,
    role: str,
    expires_minutes: int | None = None,
    extra: dict[str, Any] | None = None,
) -> str:
    exp_mins = expires_minutes if expires_minutes is not None else settings.JWT_EXPIRE_MINUTES
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(subject_id),
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=exp_mins)).timestamp()),
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_jwt_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired. Please sign in again.",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication session.",
        ) from exc


def set_auth_cookie(response: Response, cookie_name: str, token: str) -> None:
    response.set_cookie(
        key=cookie_name,
        value=token,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
        max_age=settings.JWT_EXPIRE_MINUTES * 60,
        path="/",
    )


def clear_auth_cookie(response: Response, cookie_name: str) -> None:
    response.delete_cookie(
        key=cookie_name,
        path="/",
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
    )


def _refresh_sliding_session(
    request: Request,
    response: Response,
    cookie_name: str,
    subject_id: str,
    role: str,
) -> None:
    """
    Extends the HttpOnly JWT cookie by JWT_EXPIRE_MINUTES (90 min) on active user requests.
    Passive background requests (SSE stream or X-CC-Passive: 1) never reset the inactivity timer.
    """
    if request.headers.get("x-cc-passive") == "1" or request.url.path.endswith("/events"):
        return
    fresh_token = create_jwt_token(subject_id=subject_id, role=role)
    set_auth_cookie(response, cookie_name, fresh_token)


def get_current_admin_allow_setup(request: Request, response: Response) -> dict[str, Any]:
    """Authenticates any active admin, including newly invited admins pending first-time setup."""
    token = request.cookies.get(ADMIN_COOKIE_NAME)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="MESO Admin authentication required.",
        )
    payload = decode_jwt_token(token)
    if payload.get("role") != "meso_admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="MESO Admin privileges required.",
        )

    admin_id = str(payload.get("sub") or "")
    cached = _auth_cache.get(("meso_admin", admin_id))
    now_mono = time.monotonic()
    if cached and cached[0] > now_mono:
        _refresh_sliding_session(request, response, ADMIN_COOKIE_NAME, admin_id, "meso_admin")
        return dict(cached[1])

    with get_db(readonly=True) as db:
        admin = db.fetch_one(
            """
            SELECT id, first_name, middle_name, last_name, email, role, is_active, must_complete_setup, created_at
            FROM admin_users
            WHERE id = %s
            """,
            (admin_id,),
        )
    if not admin or not parse_bool(admin.get("is_active")):
        _auth_cache.pop(("meso_admin", admin_id), None)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin account is inactive or no longer exists.",
        )
    admin["is_active"] = True
    admin["must_complete_setup"] = parse_bool(admin.get("must_complete_setup"))
    admin["display_name"] = format_person_name(admin.get("first_name"), admin.get("middle_name"), admin.get("last_name"))
    _auth_cache[("meso_admin", admin_id)] = (now_mono + _AUTH_CACHE_TTL_SECONDS, dict(admin))
    _refresh_sliding_session(request, response, ADMIN_COOKIE_NAME, admin_id, "meso_admin")
    return admin


def get_current_admin(
    admin: dict[str, Any] = Depends(get_current_admin_allow_setup),
) -> dict[str, Any]:
    """Enforces that newly invited admins complete account setup before accessing dashboard APIs."""
    if admin.get("must_complete_setup"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Complete your account setup before accessing the MESO Admin dashboard.",
        )
    return admin


def require_super_admin(
    admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    """Restricts admin account management endpoints to Super Admin users only."""
    if admin.get("role") != "super_admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Super Admin privileges required.",
        )
    return admin


def get_current_personnel(request: Request, response: Response) -> dict[str, Any]:
    token = request.cookies.get(PERSONNEL_COOKIE_NAME)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Maintenance personnel authentication required.",
        )
    payload = decode_jwt_token(token)
    if payload.get("role") != "personnel":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Maintenance personnel account required.",
        )

    personnel_id = str(payload.get("sub") or "")
    cached = _auth_cache.get(("personnel", personnel_id))
    now_mono = time.monotonic()
    if cached and cached[0] > now_mono:
        _refresh_sliding_session(request, response, PERSONNEL_COOKIE_NAME, personnel_id, "personnel")
        return dict(cached[1])

    with get_db(readonly=True) as db:
        person = db.fetch_one(
            """
            SELECT id, sort_order, first_name, middle_name, last_name, phone_number, specializations, status, activated_at, created_at
            FROM maintenance_personnel
            WHERE id = %s
            """,
            (personnel_id,),
        )
    if not person or person.get("status") != "active":
        _auth_cache.pop(("personnel", personnel_id), None)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Personnel account is not active.",
        )
    person["specializations"] = parse_json_list(person.get("specializations"))
    person["display_name"] = format_person_name(person.get("first_name"), person.get("middle_name"), person.get("last_name"))
    _auth_cache[("personnel", personnel_id)] = (now_mono + _AUTH_CACHE_TTL_SECONDS, dict(person))
    _refresh_sliding_session(request, response, PERSONNEL_COOKIE_NAME, personnel_id, "personnel")
    return person
