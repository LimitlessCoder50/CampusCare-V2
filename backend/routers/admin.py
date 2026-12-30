from __future__ import annotations

import asyncio
import csv
import io
import re
import uuid
from datetime import datetime, timedelta
from typing import Any, AsyncGenerator

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse

from backend.config import (
    OTP_EXPIRE_SECONDS,
    OTP_MAX_ATTEMPTS,
    OTP_RESEND_COOLDOWN_SECONDS,
    VALID_REQUEST_TYPES,
    VALID_STATUSES,
    settings,
)
from backend.database import DBConnection, format_person_name, get_db, parse_bool, parse_json_list, parse_utc_datetime, utc_now, utc_now_iso
from backend.schemas import (
    AdminCompleteSetupRequest,
    AdminCreateRequest,
    AdminForgotPasswordOtpRequest,
    AdminForgotPasswordResetRequest,
    AdminForgotPasswordVerifyRequest,
    AdminLoginRequest,
    AdminOtpVerifyRequest,
    AdminPasswordResetConfirmRequest,
    AdminPasswordResetOtpRequest,
    AdminProfileUpdateRequest,
    AdminStatusUpdateRequest,
    AdminTestSmsRequest,
    OfficialSignatoriesUpdateRequest,
    PersonnelCreateRequest,
    PersonnelUpdateRequest,
    WorkRequestDispatchRequest,
    WorkRequestHoldRequest,
    WorkRequestRejectRequest,
    WorkRequestTriageUpdate,
    sanitize_multiline,
)
from backend.security import (
    ADMIN_COOKIE_NAME,
    clear_auth_cookie,
    create_jwt_token,
    decode_jwt_token,
    enforce_otp_resend_cooldown,
    evaluate_otp_attempt,
    generate_otp_code,
    generate_temp_password,
    get_current_admin,
    get_current_admin_allow_setup,
    hash_otp,
    hash_password,
    invalidate_auth_cache,
    require_super_admin,
    set_auth_cookie,
    verify_password,
)
from backend.services.email_service import send_admin_invite_email, send_admin_otp_email
from backend.services.events import admin_event_bus
from backend.services.sms_service import send_sms
from backend.services.storage import prepare_request_photo, store_request_photo_bytes
from backend.services.workflow import (
    build_dispatch_sms,
    fetch_assignments_for_requests,
    format_work_request_row,
    get_official_signatories,
    invalidate_signatories_cache,
    parse_request_types,
)

router = APIRouter(prefix="/api/admin", tags=["MESO Admin"])


# -----------------------------------------------------------------------------
# Shared DRY Helpers
# -----------------------------------------------------------------------------
def _get_system_info() -> dict[str, Any]:
    email_mode = (
        "mailjet"
        if (settings.MAILJET_API_KEY and settings.MAILJET_API_SECRET)
        else ("smtp" if (settings.SMTP_HOST and settings.SMTP_USERNAME and settings.SMTP_PASSWORD) else "simulated")
    )
    return {
        "db_mode": "supabase_postgres" if settings.is_postgres else "local_sqlite_demo",
        "storage_mode": "supabase_storage" if settings.uses_supabase_storage else "local_uploads",
        "email_mode": email_mode,
        "sms_mode": "android_gateway" if settings.SMS_GATEWAY_URL else "simulated",
        "signatories": get_official_signatories(),
    }


def _get_request_or_404(db: DBConnection, request_id: str) -> dict[str, Any]:
    row = db.fetch_one("SELECT * FROM work_requests WHERE id = %s", (request_id,))
    if not row:
        raise HTTPException(status_code=404, detail="Work request not found.")
    return row


def _fetch_hydrated_request(db: DBConnection, request_id: str) -> dict[str, Any]:
    row = _get_request_or_404(db, request_id)
    assignments = fetch_assignments_for_requests(db, [request_id], include_phone=True)
    return format_work_request_row(row, assignments.get(request_id, []), public_view=False)


def _get_personnel_or_404(db: DBConnection, personnel_id: str) -> dict[str, Any]:
    row = db.fetch_one("SELECT * FROM maintenance_personnel WHERE id = %s", (personnel_id,))
    if not row:
        raise HTTPException(status_code=404, detail="Personnel record not found.")
    return row


def _resolve_approval_ts(flag: bool, existing_ts: Any, now: str) -> Any:
    return (existing_ts or now) if flag else None


def _safe_csv_cell(val: Any) -> str:
    text = "" if val is None else str(val)
    return ("'" + text) if (text and text[0] in ("=", "+", "-", "@", "\t", "\r")) else text


def _attach_person_display_name(row: dict[str, Any]) -> dict[str, Any]:
    row["display_name"] = format_person_name(row.get("first_name"), row.get("middle_name"), row.get("last_name"))
    return row


def _send_dispatch_sms_batch(work_request: dict[str, Any], recipients: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        send_sms(
            recipient_phone=p["phone_number"],
            message=build_dispatch_sms(work_request, p["display_name"]),
            purpose="dispatch",
            work_request_id=work_request["id"],
            personnel_id=p["id"],
            recipient_name=p["display_name"],
        )
        for p in recipients
    ]


def _sync_assignments(
    db: DBConnection,
    work_request_id: str,
    assigned_personnel_ids: list[str],
    now: str,
    mark_notified: bool = False,
) -> list[dict[str, Any]]:
    deduped_ids = list(dict.fromkeys(pid.strip() for pid in assigned_personnel_ids if pid.strip()))
    existing_rows = db.fetch_all(
        "SELECT personnel_id, is_auto_matched, notified_at FROM work_request_assignments WHERE work_request_id = %s",
        (work_request_id,),
    )
    existing_meta = {r["personnel_id"]: r for r in existing_rows}

    selected_people: list[dict[str, Any]] = []
    if deduped_ids:
        placeholders = ", ".join(["%s"] * len(deduped_ids))
        found = db.fetch_all(
            f"""
            SELECT id, sort_order, first_name, middle_name, last_name, phone_number, specializations, status
            FROM maintenance_personnel
            WHERE id IN ({placeholders})
            ORDER BY sort_order ASC, last_name ASC, first_name ASC
            """,
            deduped_ids,
        )
        found_map = {p["id"]: _attach_person_display_name(p) for p in found}
        if any(pid not in found_map for pid in deduped_ids):
            raise HTTPException(status_code=400, detail="One or more selected personnel records do not exist.")
        for pid in deduped_ids:
            person = found_map[pid]
            if person["status"] == "inactive":
                raise HTTPException(status_code=400, detail=f"Cannot assign inactive personnel: {person['display_name']}.")
            selected_people.append(person)

    db.execute("DELETE FROM work_request_assignments WHERE work_request_id = %s", (work_request_id,))
    hydrated_assignments: list[dict[str, Any]] = []
    if selected_people:
        # Single bulk INSERT instead of N roundtrips (huge speedup over remote Supabase)
        value_tuples: list[str] = []
        bulk_params: list[Any] = []
        for person in selected_people:
            prev = existing_meta.get(person["id"])
            was_auto = parse_bool(prev["is_auto_matched"]) if prev else False
            notified_at = now if mark_notified else (prev.get("notified_at") if prev else None)
            value_tuples.append("(%s, %s, %s, %s, %s)")
            bulk_params.extend([work_request_id, person["id"], was_auto, now, notified_at])
            hydrated_assignments.append(
                {
                    "id": person["id"],
                    "sort_order": person["sort_order"],
                    "first_name": person["first_name"],
                    "middle_name": person.get("middle_name"),
                    "last_name": person["last_name"],
                    "display_name": person["display_name"],
                    "phone_number": person["phone_number"],
                    "specializations": parse_json_list(person.get("specializations")),
                    "status": person["status"],
                    "is_auto_matched": was_auto,
                    "assigned_at": now,
                    "notified_at": notified_at,
                }
            )
        db.execute(
            f"""
            INSERT INTO work_request_assignments (work_request_id, personnel_id, is_auto_matched, assigned_at, notified_at)
            VALUES {', '.join(value_tuples)}
            """,
            bulk_params,
        )
    return selected_people, hydrated_assignments


def _build_request_filter(
    *,
    status_filter: str | None = None,
    request_type: str | None = None,
    office: str | None = None,
    search: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if status_filter and status_filter in VALID_STATUSES:
        clauses.append("status = %s")
        params.append(status_filter)
    if request_type and request_type in VALID_REQUEST_TYPES:
        clauses.append("(', ' || request_type || ', ') LIKE %s")
        params.append(f"%, {request_type}, %")
    if office and office.strip():
        clauses.append("LOWER(requesting_office) LIKE %s")
        params.append(f"%{office.strip().lower()}%")
    if search and search.strip():
        q = f"%{search.strip().lower()}%"
        clauses.append(
            "(LOWER(tracking_code) LIKE %s OR LOWER(requesting_office) LIKE %s "
            "OR LOWER(requester_first_name) LIKE %s OR LOWER(requester_last_name) LIKE %s "
            "OR LOWER(location) LIKE %s OR LOWER(description_of_work) LIKE %s)"
        )
        params.extend([q, q, q, q, q, q])
    if date_from and date_from.strip():
        clauses.append("date_start >= %s")
        params.append(date_from.strip())
    if date_to and date_to.strip():
        clauses.append("date_start <= %s")
        params.append(date_to.strip())
    return (f"WHERE {' AND '.join(clauses)}" if clauses else ""), params


# -----------------------------------------------------------------------------
# Authentication
# -----------------------------------------------------------------------------
def _issue_admin_session(admin: dict[str, Any], response: Response) -> dict[str, Any]:
    """DRY helper: sets the HttpOnly admin JWT cookie and returns the admin profile dict."""
    token = create_jwt_token(subject_id=admin["id"], role="meso_admin")
    set_auth_cookie(response, ADMIN_COOKIE_NAME, token)
    return {
        "id": admin["id"],
        "first_name": admin["first_name"],
        "middle_name": admin.get("middle_name"),
        "last_name": admin["last_name"],
        "display_name": format_person_name(admin.get("first_name"), admin.get("middle_name"), admin.get("last_name")),
        "email": admin["email"],
        "role": admin.get("role", "meso_admin"),
        "must_complete_setup": parse_bool(admin.get("must_complete_setup")),
    }


@router.post("/login")
def admin_login(payload: AdminLoginRequest, response: Response) -> dict[str, Any]:
    with get_db(readonly=True) as db:
        active_admins = db.fetch_all(
            "SELECT id, first_name, middle_name, last_name, email, password_hash, role, is_active, must_complete_setup FROM admin_users WHERE is_active = TRUE"
        )

    matched_admin = next((a for a in active_admins if str(a.get("email") or "").lower() == payload.email), None)
    if matched_admin:
        if verify_password(payload.password, matched_admin.get("password_hash")):
            return {
                "admin": _issue_admin_session(matched_admin, response),
                "system": _get_system_info(),
                "session_timeout_minutes": settings.JWT_EXPIRE_MINUTES,
            }
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"message": "Invalid password.", "fields": ["password"]},
        )

    password_matches_any = any(verify_password(payload.password, a.get("password_hash")) for a in active_admins)
    if password_matches_any:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"message": "Invalid email address.", "fields": ["email"]},
        )
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"message": "Invalid email address and password.", "fields": ["email", "password"]},
    )


@router.post("/logout")
def admin_logout(response: Response) -> dict[str, str]:
    clear_auth_cookie(response, ADMIN_COOKIE_NAME)
    invalidate_auth_cache("meso_admin")
    return {"message": "Signed out."}


def _find_active_admin_for_recovery(email: str) -> dict[str, Any]:
    with get_db(readonly=True) as db:
        row = db.fetch_one(
            "SELECT id, first_name, middle_name, last_name, email, is_active FROM admin_users WHERE LOWER(email) = %s",
            (email,),
        )
    if not row or not parse_bool(row.get("is_active")):
        raise HTTPException(status_code=404, detail="This Gmail account is not registered in the system.")
    return _attach_person_display_name(row)


@router.post("/forgot-password/request-otp")
def forgot_password_request_otp(payload: AdminForgotPasswordOtpRequest) -> dict[str, Any]:
    """Sends a 6-digit password recovery OTP (max 3 retries) to the registered MESO Admin Gmail."""
    admin = _find_active_admin_for_recovery(payload.email)
    return _issue_admin_otp(admin, purpose="password_reset")


@router.post("/forgot-password/verify-otp")
def forgot_password_verify_otp(payload: AdminForgotPasswordVerifyRequest) -> dict[str, Any]:
    """Verifies the 6-digit recovery OTP (max 3 retries) and returns a short-lived password reset token."""
    admin = _find_active_admin_for_recovery(payload.email)
    _verify_and_consume_admin_otp(admin["id"], purpose="password_reset", otp_code=payload.otp_code)
    token = create_jwt_token(subject_id=admin["id"], role="admin_forgot_reset", expires_minutes=10)
    return {
        "message": "OTP verified. Create your new password.",
        "reset_token": token,
        "email": admin["email"],
    }


@router.post("/forgot-password/reset")
def forgot_password_complete_reset(
    payload: AdminForgotPasswordResetRequest,
    response: Response,
) -> dict[str, Any]:
    """Saves the new MESO Admin password after OTP verification and automatically signs the admin in."""
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=422, detail="Passwords do not match.")

    token_data = decode_jwt_token(payload.reset_token)
    if token_data.get("role") != "admin_forgot_reset":
        raise HTTPException(status_code=401, detail="Invalid or expired password reset session.")

    admin_id = str(token_data.get("sub") or "")
    now = utc_now_iso()
    with get_db() as db:
        row = db.fetch_one(
            "SELECT id, first_name, middle_name, last_name, email, role, is_active, must_complete_setup FROM admin_users WHERE id = %s",
            (admin_id,),
        )
        if not row or not parse_bool(row.get("is_active")):
            raise HTTPException(status_code=404, detail="Admin account not found.")
        db.execute(
            "UPDATE admin_users SET password_hash = %s, updated_at = %s WHERE id = %s",
            (hash_password(payload.new_password), now, admin_id),
        )
    invalidate_auth_cache("meso_admin", admin_id)
    return {
        "message": "Password changed successfully. Signed in to MESO Admin Dashboard.",
        "admin": _issue_admin_session(row, response),
        "session_timeout_minutes": settings.JWT_EXPIRE_MINUTES,
    }


@router.get("/me")
def admin_me(admin: dict[str, Any] = Depends(get_current_admin_allow_setup)) -> dict[str, Any]:
    return {
        "admin": admin,
        "system": _get_system_info(),
        "session_timeout_minutes": settings.JWT_EXPIRE_MINUTES,
    }


@router.post("/complete-setup")
def admin_complete_setup(
    payload: AdminCompleteSetupRequest,
    response: Response,
    admin: dict[str, Any] = Depends(get_current_admin_allow_setup),
) -> dict[str, Any]:
    """Completes first-time onboarding for a newly invited admin (sets atomic name + new password)."""
    if not admin.get("must_complete_setup"):
        raise HTTPException(status_code=400, detail="Account setup has already been completed.")
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=422, detail="Passwords do not match.")

    now = utc_now_iso()
    with get_db() as db:
        row = db.fetch_one(
            "SELECT id, password_hash, role, is_active, must_complete_setup FROM admin_users WHERE id = %s",
            (admin["id"],),
        )
        if not row or not parse_bool(row.get("is_active")):
            raise HTTPException(status_code=401, detail="Admin account is inactive or no longer exists.")
        if verify_password(payload.new_password, row.get("password_hash")):
            raise HTTPException(status_code=422, detail="New password must be different from your temporary password.")

        db.execute(
            """
            UPDATE admin_users
            SET first_name = %s,
                middle_name = %s,
                last_name = %s,
                password_hash = %s,
                must_complete_setup = %s,
                updated_at = %s
            WHERE id = %s
            """,
            (
                payload.first_name,
                payload.middle_name,
                payload.last_name,
                hash_password(payload.new_password),
                False,
                now,
                admin["id"],
            ),
        )
        updated = db.fetch_one(
            "SELECT id, first_name, middle_name, last_name, email, role, is_active, must_complete_setup FROM admin_users WHERE id = %s",
            (admin["id"],),
        )

    invalidate_auth_cache("meso_admin", admin["id"])
    assert updated is not None
    return {
        "message": "Account setup complete. Welcome to CampusCare MESO Admin.",
        "admin": _issue_admin_session(updated, response),
        "system": _get_system_info(),
        "session_timeout_minutes": settings.JWT_EXPIRE_MINUTES,
    }


# -----------------------------------------------------------------------------
# Super Admin — Admin Account Management (Add, Disable/Enable, Resend Invite)
# -----------------------------------------------------------------------------
def _format_admin_account_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "first_name": row.get("first_name") or "",
        "middle_name": row.get("middle_name"),
        "last_name": row.get("last_name") or "",
        "display_name": format_person_name(row.get("first_name"), row.get("middle_name"), row.get("last_name")),
        "email": row["email"],
        "role": row.get("role") or "meso_admin",
        "is_active": parse_bool(row.get("is_active")),
        "must_complete_setup": parse_bool(row.get("must_complete_setup")),
        "created_at": row.get("created_at"),
    }


@router.get("/admins")
def list_admin_accounts(
    _super: dict[str, Any] = Depends(require_super_admin),
) -> dict[str, Any]:
    with get_db(readonly=True) as db:
        rows = db.fetch_all(
            """
            SELECT id, first_name, middle_name, last_name, email, role, is_active, must_complete_setup, created_at
            FROM admin_users
            WHERE role <> 'super_admin'
            ORDER BY created_at ASC
            """
        )
    return {"admins": [_format_admin_account_row(r) for r in rows]}


@router.post("/admins", status_code=status.HTTP_201_CREATED)
def create_admin_account(
    payload: AdminCreateRequest,
    super_admin: dict[str, Any] = Depends(require_super_admin),
) -> dict[str, Any]:
    """Super Admin creates a new MESO Admin account and emails a login link + temporary password."""
    new_id = str(uuid.uuid4())
    temp_password = generate_temp_password()
    now = utc_now_iso()

    with get_db() as db:
        existing = db.fetch_one("SELECT id FROM admin_users WHERE LOWER(email) = %s", (payload.email,))
        if existing:
            raise HTTPException(status_code=409, detail="An admin account with this email already exists.")

        db.execute(
            """
            INSERT INTO admin_users (
                id, first_name, middle_name, last_name, email,
                password_hash, role, is_active, must_complete_setup, created_at, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, 'meso_admin', %s, %s, %s, %s)
            """,
            (new_id, "", None, "", payload.email, hash_password(temp_password), True, True, now, now),
        )
        created = db.fetch_one(
            "SELECT id, first_name, middle_name, last_name, email, role, is_active, must_complete_setup, created_at FROM admin_users WHERE id = %s",
            (new_id,),
        )

    email_result = send_admin_invite_email(
        recipient_email=payload.email,
        temp_password=temp_password,
        invited_by_name=super_admin.get("display_name") or None,
    )
    if email_result["status"] == "failed":
        with get_db() as db:
            db.execute("DELETE FROM admin_users WHERE id = %s", (new_id,))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to send invitation email. Verify your Mailjet or Gmail SMTP settings and try again.",
        )

    assert created is not None
    return {
        "message": f"Invitation sent to {payload.email}.",
        "admin": _format_admin_account_row(created),
        "email_status": email_result["status"],
    }


@router.patch("/admins/{target_id}/status")
def update_admin_account_status(
    target_id: str,
    payload: AdminStatusUpdateRequest,
    super_admin: dict[str, Any] = Depends(require_super_admin),
) -> dict[str, Any]:
    """Super Admin enables or disables an admin account (prevents self-lockout)."""
    if target_id == super_admin["id"] and not payload.is_active:
        raise HTTPException(status_code=400, detail="You cannot disable your own Super Admin account.")

    now = utc_now_iso()
    with get_db() as db:
        target = db.fetch_one(
            "SELECT id, first_name, middle_name, last_name, email, role, is_active, must_complete_setup, created_at FROM admin_users WHERE id = %s",
            (target_id,),
        )
        if not target:
            raise HTTPException(status_code=404, detail="Admin account not found.")

        if target.get("role") == "super_admin" and not payload.is_active:
            active_supers = db.fetch_one(
                "SELECT COUNT(*) AS cnt FROM admin_users WHERE role = 'super_admin' AND is_active = TRUE"
            )
            if int((active_supers or {}).get("cnt") or 0) <= 1:
                raise HTTPException(status_code=400, detail="Cannot disable the last active Super Admin account.")

        db.execute(
            "UPDATE admin_users SET is_active = %s, updated_at = %s WHERE id = %s",
            (payload.is_active, now, target_id),
        )
        updated = db.fetch_one(
            "SELECT id, first_name, middle_name, last_name, email, role, is_active, must_complete_setup, created_at FROM admin_users WHERE id = %s",
            (target_id,),
        )

    invalidate_auth_cache("meso_admin", target_id)
    assert updated is not None
    return {
        "message": f"Admin account {'enabled' if payload.is_active else 'disabled'}.",
        "admin": _format_admin_account_row(updated),
    }


@router.post("/admins/{target_id}/resend-invite")
def resend_admin_invite(
    target_id: str,
    super_admin: dict[str, Any] = Depends(require_super_admin),
) -> dict[str, Any]:
    """Generates a fresh temporary password and re-emails the invitation for an admin still pending setup."""
    temp_password = generate_temp_password()
    now = utc_now_iso()

    with get_db() as db:
        target = db.fetch_one(
            "SELECT id, email, is_active, must_complete_setup FROM admin_users WHERE id = %s",
            (target_id,),
        )
        if not target:
            raise HTTPException(status_code=404, detail="Admin account not found.")
        if not parse_bool(target.get("is_active")):
            raise HTTPException(status_code=400, detail="Re-enable this admin account before resending an invite.")
        if not parse_bool(target.get("must_complete_setup")):
            raise HTTPException(status_code=400, detail="This admin has already completed account setup.")

        email_result = send_admin_invite_email(
            recipient_email=target["email"],
            temp_password=temp_password,
            invited_by_name=super_admin.get("display_name") or None,
        )
        if email_result["status"] == "failed":
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to resend invitation email. Verify your Mailjet or Gmail SMTP settings.",
            )

        db.execute(
            "UPDATE admin_users SET password_hash = %s, updated_at = %s WHERE id = %s",
            (hash_password(temp_password), now, target_id),
        )

    invalidate_auth_cache("meso_admin", target_id)
    return {
        "message": f"New invitation sent to {target['email']}.",
        "email_status": email_result["status"],
    }


@router.get("/events")
async def admin_live_events(
    request: Request,
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> StreamingResponse:
    """
    Server-Sent Events (SSE) push stream for real-time MESO Admin updates.
    Holds zero database connections while idle; wakes instantly when a work request
    is submitted or completed by personnel.
    """
    token = request.cookies.get(ADMIN_COOKIE_NAME) or ""
    token_exp = int(decode_jwt_token(token).get("exp") or 0)
    q = admin_event_bus.subscribe()

    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            yield ": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                if token_exp and utc_now().timestamp() >= token_exp:
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=25.0)
                except asyncio.TimeoutError:
                    if token_exp and utc_now().timestamp() >= token_exp:
                        break
                    yield ": keepalive\n\n"
                    continue
                if msg is None:
                    break
                yield f"data: {msg}\n\n"
        finally:
            admin_event_bus.unsubscribe(q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# -----------------------------------------------------------------------------
# Admin Profile Settings & DRY Gmail OTP Verification (Max 3 Retries)
# -----------------------------------------------------------------------------
def _issue_admin_otp(admin: dict[str, Any], purpose: str) -> dict[str, Any]:
    """DRY helper: issues a 6-digit OTP (max 3 attempts) to the admin's currently registered email."""
    now = utc_now()
    now_iso = now.isoformat()
    with get_db() as db:
        latest = db.fetch_one(
            """
            SELECT id, attempts, max_attempts, expires_at, consumed_at, created_at
            FROM admin_otps
            WHERE admin_id = %s AND purpose = %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (admin["id"], purpose),
        )
        enforce_otp_resend_cooldown(latest, now)

        otp_code = generate_otp_code()
        expires_at = (now + timedelta(seconds=OTP_EXPIRE_SECONDS)).isoformat()
        db.execute(
            """
            INSERT INTO admin_otps (id, admin_id, email, purpose, otp_hash, expires_at, attempts, max_attempts, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, 0, %s, %s)
            """,
            (str(uuid.uuid4()), admin["id"], admin["email"], purpose, hash_otp(otp_code), expires_at, OTP_MAX_ATTEMPTS, now_iso),
        )

    email_result = send_admin_otp_email(admin["display_name"], admin["email"], otp_code, purpose=purpose)
    if email_result["status"] == "failed":
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to send OTP email. Verify your Mailjet or Gmail SMTP settings in .env.",
        )

    return {
        "message": f"A 6-digit OTP has been sent to {admin['email']}.",
        "email": admin["email"],
        "purpose": purpose,
        "expires_in_seconds": OTP_EXPIRE_SECONDS,
        "max_attempts": OTP_MAX_ATTEMPTS,
        "cooldown_seconds": OTP_RESEND_COOLDOWN_SECONDS,
        "email_status": email_result["status"],
    }


def _verify_and_consume_admin_otp(
    admin_id: str,
    purpose: str,
    otp_code: str,
    on_verified: Any = None,
) -> None:
    """
    DRY helper: validates OTP, commits failed attempt increments safely outside exceptions,
    enforces max 3 retries, and consumes the OTP atomically with optional `on_verified(db, now_iso)`.
    """
    now = utc_now()
    now_iso = now.isoformat()
    error_detail: str | None = None

    with get_db() as db:
        otp_row = db.fetch_one(
            """
            SELECT *
            FROM admin_otps
            WHERE admin_id = %s AND purpose = %s AND consumed_at IS NULL
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (admin_id, purpose),
        )
        is_valid, new_attempts, error_detail = evaluate_otp_attempt(otp_row, otp_code, now)
        if not is_valid:
            if new_attempts is not None and otp_row:
                db.execute("UPDATE admin_otps SET attempts = %s WHERE id = %s", (new_attempts, otp_row["id"]))
        else:
            assert otp_row is not None
            if callable(on_verified):
                on_verified(db, now_iso)
            db.execute("UPDATE admin_otps SET consumed_at = %s WHERE id = %s", (now_iso, otp_row["id"]))

    if error_detail:
        raise HTTPException(status_code=400, detail=error_detail)


@router.put("/profile")
def update_admin_profile(
    payload: AdminProfileUpdateRequest,
    admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    now = utc_now_iso()
    email_changed = payload.email != admin["email"]

    if email_changed:
        if not payload.email_change_token:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Verify your current email via OTP before changing your email address.",
            )
        token_data = decode_jwt_token(payload.email_change_token)
        if token_data.get("role") != "admin_email_change" or str(token_data.get("sub")) != str(admin["id"]):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Email verification session expired or invalid. Please verify via OTP again.",
            )

    with get_db() as db:
        if email_changed:
            clash = db.fetch_one(
                "SELECT id FROM admin_users WHERE LOWER(email) = %s AND id <> %s",
                (payload.email, admin["id"]),
            )
            if clash:
                raise HTTPException(status_code=409, detail="Email address is already used by another admin account.")
        db.execute(
            "UPDATE admin_users SET first_name = %s, middle_name = %s, last_name = %s, email = %s, updated_at = %s WHERE id = %s",
            (payload.first_name, payload.middle_name, payload.last_name, payload.email, now, admin["id"]),
        )
        updated = db.fetch_one(
            "SELECT id, first_name, middle_name, last_name, email, role, is_active, created_at FROM admin_users WHERE id = %s",
            (admin["id"],),
        )
    invalidate_auth_cache("meso_admin", admin["id"])
    assert updated is not None
    updated["is_active"] = parse_bool(updated.get("is_active"))
    _attach_person_display_name(updated)
    return {"message": "Profile updated successfully.", "admin": updated}


@router.post("/profile/email-change/request-otp")
def request_admin_email_change_otp(
    admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    return _issue_admin_otp(admin, purpose="email_change")


@router.post("/profile/email-change/verify-otp")
def verify_admin_email_change_otp(
    payload: AdminOtpVerifyRequest,
    admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    _verify_and_consume_admin_otp(admin["id"], purpose="email_change", otp_code=payload.otp_code)
    token = create_jwt_token(subject_id=admin["id"], role="admin_email_change", expires_minutes=10)
    return {
        "message": "Email verified. You can now enter your new email address and save.",
        "email_change_token": token,
    }


def _verify_admin_current_password(admin_id: str, current_password: str) -> None:
    with get_db(readonly=True) as db:
        row = db.fetch_one("SELECT password_hash FROM admin_users WHERE id = %s", (admin_id,))
    if not row or not verify_password(current_password, row.get("password_hash")):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")


@router.post("/profile/password-reset/request-otp")
def request_admin_password_reset_otp(
    payload: AdminPasswordResetOtpRequest,
    admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    _verify_admin_current_password(admin["id"], payload.current_password)
    return _issue_admin_otp(admin, purpose="password_reset")


@router.post("/profile/password-reset/confirm")
def confirm_admin_password_reset(
    payload: AdminPasswordResetConfirmRequest,
    admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, str]:
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=422, detail="Passwords do not match.")

    _verify_admin_current_password(admin["id"], payload.current_password)
    pw_hash = hash_password(payload.new_password)
    _verify_and_consume_admin_otp(
        admin["id"],
        purpose="password_reset",
        otp_code=payload.otp_code,
        on_verified=lambda db, now_iso: db.execute(
            "UPDATE admin_users SET password_hash = %s, updated_at = %s WHERE id = %s",
            (pw_hash, now_iso, admin["id"]),
        ),
    )
    invalidate_auth_cache("meso_admin", admin["id"])
    return {"message": "Password updated successfully."}


@router.get("/signatories")
def admin_get_signatories(
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    return {"signatories": get_official_signatories()}


@router.put("/signatories")
def admin_update_signatories(
    payload: OfficialSignatoriesUpdateRequest,
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    now = utc_now_iso()
    entries = (
        ("recommending", payload.recommending),
        ("approved_by", payload.approved_by),
    )
    with get_db() as db:
        for role_key, entry in entries:
            existing = db.fetch_one(
                "SELECT role_key FROM official_signatories WHERE role_key = %s",
                (role_key,),
            )
            if existing:
                db.execute(
                    """
                    UPDATE official_signatories
                    SET prefix_title = %s,
                        first_name = %s,
                        middle_name = %s,
                        last_name = %s,
                        position_title = %s,
                        updated_at = %s
                    WHERE role_key = %s
                    """,
                    (
                        entry.prefix_title,
                        entry.first_name,
                        entry.middle_name,
                        entry.last_name,
                        entry.position_title,
                        now,
                        role_key,
                    ),
                )
            else:
                db.execute(
                    """
                    INSERT INTO official_signatories (
                        role_key, prefix_title, first_name, middle_name, last_name, position_title, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        role_key,
                        entry.prefix_title,
                        entry.first_name,
                        entry.middle_name,
                        entry.last_name,
                        entry.position_title,
                        now,
                    ),
                )
    invalidate_signatories_cache()
    return {
        "message": "Official signatories updated successfully.",
        "signatories": get_official_signatories(),
    }


@router.post("/sms/test")
def send_test_sms(
    payload: AdminTestSmsRequest,
    admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    """Sends a test SMS via the local Android SMS Gateway and logs it in `sms_logs`."""
    default_msg = (
        "EVSU-OC MESO CampusCare V2: Test message confirming your local Android SMS Gateway is working."
    )
    final_msg = payload.message or default_msg
    result = send_sms(
        recipient_phone=payload.phone_number,
        message=final_msg,
        purpose="test",
        recipient_name=admin["display_name"],
    )
    if result["status"] == "failed":
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to send test SMS via the Android SMS Gateway. Check SMS_GATEWAY_URL and device connectivity.",
        )

    status_note = (
        "Test SMS sent successfully via Android SMS Gateway."
        if result["status"] == "sent"
        else "Test SMS logged in simulated mode (SMS_GATEWAY_URL is not configured)."
    )
    return {
        "message": status_note,
        "status": result["status"],
        "recipient_phone": payload.phone_number,
        "sent_message": final_msg,
    }


# -----------------------------------------------------------------------------
# Work Requests Queue & Triage
# -----------------------------------------------------------------------------
@router.get("/requests")
def list_work_requests(
    status_filter: str | None = Query(default=None, alias="status"),
    request_type: str | None = Query(default=None),
    office: str | None = Query(default=None),
    search: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    where_sql, params = _build_request_filter(
        status_filter=status_filter,
        request_type=request_type,
        office=office,
        search=search,
        date_from=date_from,
        date_to=date_to,
    )
    with get_db(readonly=True) as db:
        rows = db.fetch_all(
            f"""
            SELECT * FROM work_requests
            {where_sql}
            ORDER BY
                CASE status
                    WHEN 'pending' THEN 1
                    WHEN 'in_progress' THEN 2
                    WHEN 'on_hold' THEN 3
                    WHEN 'completed' THEN 4
                    WHEN 'rejected' THEN 5
                    ELSE 6
                END,
                created_at DESC
            """,
            params,
        )
        assignments_map = fetch_assignments_for_requests(db, [r["id"] for r in rows], include_phone=True)

    items = [format_work_request_row(r, assignments_map.get(r["id"], []), public_view=False) for r in rows]
    return {"requests": items, "total": len(items)}


@router.get("/requests/{request_id}")
def get_work_request_detail(
    request_id: str,
    include_roster: bool = Query(default=True),
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    with get_db(readonly=True) as db:
        req = _fetch_hydrated_request(db, request_id)
        roster: list[dict[str, Any]] = []
        if include_roster:
            roster = db.fetch_all(
                """
                SELECT
                    p.id, p.sort_order, p.first_name, p.middle_name, p.last_name,
                    p.phone_number, p.specializations, p.status,
                    SUM(CASE WHEN w.status = 'in_progress' THEN 1 ELSE 0 END) AS active_jobs
                FROM maintenance_personnel p
                LEFT JOIN work_request_assignments a ON a.personnel_id = p.id
                LEFT JOIN work_requests w ON w.id = a.work_request_id
                GROUP BY p.id, p.sort_order, p.first_name, p.middle_name, p.last_name,
                         p.phone_number, p.specializations, p.status
                ORDER BY p.sort_order ASC, p.last_name ASC, p.first_name ASC
                """
            )
            for p in roster:
                p["specializations"] = parse_json_list(p.get("specializations"))
                p["active_jobs"] = int(p.get("active_jobs") or 0)
                _attach_person_display_name(p)

    return {"request": req, "personnel_roster": roster, "signatories": get_official_signatories()}


@router.put("/requests/{request_id}")
def update_work_request_triage(
    request_id: str,
    payload: WorkRequestTriageUpdate,
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    now = utc_now_iso()
    with get_db() as db:
        row = _get_request_or_404(db, request_id)
        updates: list[str] = ["updated_at = %s"]
        params: list[Any] = [now]

        if payload.personnel_needed is not None:
            updates.append("personnel_needed = %s")
            params.append(payload.personnel_needed)
        if payload.materials_availability is not None:
            updates.append("materials_availability = %s")
            params.append(payload.materials_availability)
        if payload.admin_notes is not None:
            updates.append("admin_notes = %s")
            params.append(payload.admin_notes.strip() or None)
        if payload.recommending_approval is not None:
            updates.extend(["recommending_approval = %s", "recommending_approved_at = %s"])
            params.extend([payload.recommending_approval, _resolve_approval_ts(payload.recommending_approval, row.get("recommending_approved_at"), now)])
        if payload.campus_director_approval is not None:
            updates.extend(["campus_director_approval = %s", "campus_director_approved_at = %s"])
            params.extend([payload.campus_director_approval, _resolve_approval_ts(payload.campus_director_approval, row.get("campus_director_approved_at"), now)])

        params.append(request_id)
        updated_row = db.fetch_one(f"UPDATE work_requests SET {', '.join(updates)} WHERE id = %s RETURNING *", params)
        if payload.assigned_personnel_ids is not None:
            _, hydrated_staff = _sync_assignments(db, request_id, payload.assigned_personnel_ids, now, mark_notified=False)
            req = format_work_request_row(updated_row or row, hydrated_staff, public_view=False)
        else:
            assignments = fetch_assignments_for_requests(db, [request_id], include_phone=True)
            req = format_work_request_row(updated_row or row, assignments.get(request_id, []), public_view=False)
    return {"message": "Triage details saved.", "request": req}


@router.post("/requests/{request_id}/dispatch")
def approve_and_dispatch_request(
    request_id: str,
    payload: WorkRequestDispatchRequest,
    background_tasks: BackgroundTasks,
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    now = utc_now_iso()
    with get_db() as db:
        row = _get_request_or_404(db, request_id)
        if row["status"] in ("completed", "rejected"):
            raise HTTPException(status_code=400, detail=f"Cannot dispatch a work request that is already {row['status']}.")

        selected_people, hydrated_staff = _sync_assignments(
            db, request_id, payload.assigned_personnel_ids, now, mark_notified=True
        )
        if not selected_people:
            raise HTTPException(status_code=400, detail="Assign at least one maintenance personnel before dispatching.")

        final_needed = (
            payload.personnel_needed
            if payload.personnel_needed is not None
            else (row.get("personnel_needed") or len(selected_people))
        )
        if final_needed and len(selected_people) != final_needed:
            detail = (
                f"{len(selected_people)} personnel selected, but only {final_needed} are needed."
                if len(selected_people) > final_needed
                else f"Only {len(selected_people)} personnel selected, but {final_needed} are needed."
            )
            raise HTTPException(status_code=400, detail=detail)

        rec_flag = payload.recommending_approval if payload.recommending_approval is not None else parse_bool(row.get("recommending_approval"))
        dir_flag = payload.campus_director_approval if payload.campus_director_approval is not None else parse_bool(row.get("campus_director_approval"))

        updated_row = db.fetch_one(
            """
            UPDATE work_requests
            SET status = 'in_progress',
                personnel_needed = %s,
                materials_availability = %s,
                recommending_approval = %s,
                recommending_approved_at = %s,
                campus_director_approval = %s,
                campus_director_approved_at = %s,
                admin_notes = %s,
                rejection_reason = NULL,
                dispatched_at = %s,
                updated_at = %s
            WHERE id = %s
            RETURNING *
            """,
            (
                final_needed,
                payload.materials_availability or row.get("materials_availability") or "Not Applicable",
                rec_flag,
                _resolve_approval_ts(rec_flag, row.get("recommending_approved_at"), now),
                dir_flag,
                _resolve_approval_ts(dir_flag, row.get("campus_director_approved_at"), now),
                payload.admin_notes.strip() if payload.admin_notes is not None else row.get("admin_notes"),
                row.get("dispatched_at") or now,
                now,
                request_id,
            ),
        )
        req = format_work_request_row(updated_row or row, hydrated_staff, public_view=False)

    sms_results: list[dict[str, Any]] = []
    if settings.SMS_GATEWAY_URL:
        background_tasks.add_task(_send_dispatch_sms_batch, dict(req), selected_people)
        sms_summary = f"Dispatch SMS queued for {len(selected_people)} personnel."
    else:
        sms_results = _send_dispatch_sms_batch(dict(req), selected_people)
        sms_summary = f"Dispatched to {len(selected_people)} personnel (local demo mode)."

    return {
        "message": f"Work request {req['tracking_code']} approved. {sms_summary}",
        "request": req,
        "sms_dispatched_count": len(selected_people),
        "sms_results": sms_results,
    }


@router.post("/requests/{request_id}/reject")
def reject_work_request(
    request_id: str,
    payload: WorkRequestRejectRequest,
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    now = utc_now_iso()
    with get_db() as db:
        row = _get_request_or_404(db, request_id)
        if row["status"] == "completed":
            raise HTTPException(status_code=400, detail="Cannot reject a completed work request.")
        updated_row = db.fetch_one(
            "UPDATE work_requests SET status = 'rejected', rejection_reason = %s, updated_at = %s WHERE id = %s RETURNING *",
            (payload.rejection_reason, now, request_id),
        )
        assignments = fetch_assignments_for_requests(db, [request_id], include_phone=True)
        req = format_work_request_row(updated_row or row, assignments.get(request_id, []), public_view=False)
    return {"message": f"Work request {req['tracking_code']} has been rejected.", "request": req}


@router.post("/requests/{request_id}/hold")
def hold_work_request(
    request_id: str,
    payload: WorkRequestHoldRequest,
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    now = utc_now_iso()
    with get_db() as db:
        row = _get_request_or_404(db, request_id)
        if row["status"] in ("completed", "rejected"):
            raise HTTPException(status_code=400, detail=f"Cannot place a {row['status']} request on hold.")
        hydrated_staff: list[dict[str, Any]] | None = None
        if payload.assigned_personnel_ids is not None:
            _, hydrated_staff = _sync_assignments(db, request_id, payload.assigned_personnel_ids, now, mark_notified=False)
        updated_row = db.fetch_one(
            """
            UPDATE work_requests
            SET status = 'on_hold',
                materials_availability = %s,
                personnel_needed = COALESCE(%s, personnel_needed),
                admin_notes = %s,
                updated_at = %s
            WHERE id = %s
            RETURNING *
            """,
            (
                payload.materials_availability or row.get("materials_availability") or "Not Available",
                payload.personnel_needed,
                payload.admin_notes.strip() if payload.admin_notes is not None else (row.get("admin_notes") or "Placed on hold pending materials availability."),
                now,
                request_id,
            ),
        )
        if hydrated_staff is None:
            hydrated_staff = fetch_assignments_for_requests(db, [request_id], include_phone=True).get(request_id, [])
        req = format_work_request_row(updated_row or row, hydrated_staff, public_view=False)
    return {"message": f"Work request {req['tracking_code']} placed on hold.", "request": req}


@router.post("/requests/{request_id}/complete")
async def admin_complete_work_request(
    request_id: str,
    photo: UploadFile = File(...),
    completion_remarks: str | None = Form(default=None),
    admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    with get_db(readonly=True) as db:
        row = _get_request_or_404(db, request_id)
        if row["status"] == "rejected":
            raise HTTPException(status_code=400, detail="Cannot mark a rejected work request as completed.")

    cleaned_remarks = sanitize_multiline(completion_remarks or "")[:1000] or "Work completed."
    raw_bytes, content_type, filename, completion_photo_url = await prepare_request_photo(photo)
    await store_request_photo_bytes(raw_bytes, content_type, filename)

    now = utc_now_iso()
    with get_db() as db:
        updated_row = db.fetch_one(
            """
            UPDATE work_requests
            SET status = 'completed',
                completed_at = %s,
                completion_remarks = %s,
                completion_photo_url = %s,
                completed_by_name = %s,
                updated_at = %s
            WHERE id = %s
            RETURNING *
            """,
            (now, cleaned_remarks, completion_photo_url, f"{admin['display_name']} (MESO Admin)", now, request_id),
        )
        assignments = fetch_assignments_for_requests(db, [request_id], include_phone=True)
        req = format_work_request_row(updated_row or row, assignments.get(request_id, []), public_view=False)
    return {"message": f"Work request {req['tracking_code']} marked as completed.", "request": req}


# -----------------------------------------------------------------------------
# Maintenance Personnel Directory (CRUD)
# -----------------------------------------------------------------------------
@router.get("/personnel")
def list_personnel(_admin: dict[str, Any] = Depends(get_current_admin)) -> dict[str, Any]:
    with get_db(readonly=True) as db:
        rows = db.fetch_all(
            """
            SELECT
                p.id, p.sort_order, p.first_name, p.middle_name, p.last_name,
                p.phone_number, p.specializations,
                p.status, p.activated_at, p.created_at, p.updated_at,
                SUM(CASE WHEN w.status = 'in_progress' THEN 1 ELSE 0 END) AS active_jobs,
                SUM(CASE WHEN w.status = 'completed' THEN 1 ELSE 0 END) AS completed_jobs
            FROM maintenance_personnel p
            LEFT JOIN work_request_assignments a ON a.personnel_id = p.id
            LEFT JOIN work_requests w ON w.id = a.work_request_id
            GROUP BY p.id, p.sort_order, p.first_name, p.middle_name, p.last_name,
                     p.phone_number, p.specializations,
                     p.status, p.activated_at, p.created_at, p.updated_at
            ORDER BY p.sort_order ASC, p.last_name ASC, p.first_name ASC
            """
        )
    for row in rows:
        row["specializations"] = parse_json_list(row.get("specializations"))
        row["active_jobs"] = int(row.get("active_jobs") or 0)
        row["completed_jobs"] = int(row.get("completed_jobs") or 0)
        _attach_person_display_name(row)
    return {"personnel": rows, "total": len(rows)}


@router.post("/personnel", status_code=status.HTTP_201_CREATED)
def create_personnel(
    payload: PersonnelCreateRequest,
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    now = utc_now_iso()
    pid = str(uuid.uuid4())
    with get_db() as db:
        if db.fetch_one("SELECT id FROM maintenance_personnel WHERE phone_number = %s", (payload.phone_number,)):
            raise HTTPException(status_code=409, detail=f"Phone number {payload.phone_number} is already registered.")
        sort_order = payload.sort_order
        if sort_order == 100:
            max_row = db.fetch_one("SELECT MAX(sort_order) AS mx FROM maintenance_personnel")
            sort_order = (int(max_row["mx"]) + 1) if (max_row and max_row["mx"] is not None) else 1

        db.execute(
            """
            INSERT INTO maintenance_personnel (
                id, sort_order, first_name, middle_name, last_name, phone_number, specializations,
                status, password_hash, activated_at, created_at, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending_activation', NULL, NULL, %s, %s)
            """,
            (pid, sort_order, payload.first_name, payload.middle_name, payload.last_name, payload.phone_number, payload.specializations, now, now),
        )
        created = db.fetch_one(
            "SELECT id, sort_order, first_name, middle_name, last_name, phone_number, specializations, status, activated_at, created_at, updated_at FROM maintenance_personnel WHERE id = %s",
            (pid,),
        )
    assert created is not None
    created["specializations"] = parse_json_list(created.get("specializations"))
    _attach_person_display_name(created)
    return {"message": "Personnel record created (pending OTP activation).", "personnel": created}


@router.put("/personnel/{personnel_id}")
def update_personnel(
    personnel_id: str,
    payload: PersonnelUpdateRequest,
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    now = utc_now_iso()
    with get_db() as db:
        current = _get_personnel_or_404(db, personnel_id)
        updates: list[str] = ["updated_at = %s"]
        params: list[Any] = [now]

        if payload.first_name is not None:
            updates.append("first_name = %s")
            params.append(payload.first_name)
        if "middle_name" in payload.model_fields_set:
            updates.append("middle_name = %s")
            params.append(payload.middle_name)
        if payload.last_name is not None:
            updates.append("last_name = %s")
            params.append(payload.last_name)
        if payload.phone_number is not None and payload.phone_number != current["phone_number"]:
            if db.fetch_one("SELECT id FROM maintenance_personnel WHERE phone_number = %s AND id <> %s", (payload.phone_number, personnel_id)):
                raise HTTPException(status_code=409, detail="Phone number is already used by another staff member.")
            updates.append("phone_number = %s")
            params.append(payload.phone_number)
        if payload.specializations is not None:
            updates.append("specializations = %s")
            params.append(payload.specializations)
        if payload.sort_order is not None:
            updates.append("sort_order = %s")
            params.append(payload.sort_order)
        if payload.status is not None:
            if current.get("status") == "pending_activation" or not current.get("password_hash"):
                raise HTTPException(
                    status_code=400,
                    detail="Account status can only be toggled after the personnel completes activation.",
                )
            updates.append("status = %s")
            params.append(payload.status)

        params.append(personnel_id)
        db.execute(f"UPDATE maintenance_personnel SET {', '.join(updates)} WHERE id = %s", params)
        updated = db.fetch_one(
            "SELECT id, sort_order, first_name, middle_name, last_name, phone_number, specializations, status, activated_at, created_at, updated_at FROM maintenance_personnel WHERE id = %s",
            (personnel_id,),
        )
    invalidate_auth_cache("personnel", personnel_id)
    assert updated is not None
    updated["specializations"] = parse_json_list(updated.get("specializations"))
    _attach_person_display_name(updated)
    return {"message": "Personnel record updated.", "personnel": updated}


@router.post("/personnel/{personnel_id}/reset-activation")
def reset_personnel_activation(
    personnel_id: str,
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    now = utc_now_iso()
    with get_db() as db:
        row = _get_personnel_or_404(db, personnel_id)
        db.execute(
            "UPDATE maintenance_personnel SET status = 'pending_activation', password_hash = NULL, activated_at = NULL, updated_at = %s WHERE id = %s",
            (now, personnel_id),
        )
    invalidate_auth_cache("personnel", personnel_id)
    name = format_person_name(row.get("first_name"), row.get("middle_name"), row.get("last_name"))
    return {"message": f"{name} reset to pending activation. They can now activate via SMS OTP."}


@router.delete("/personnel/{personnel_id}")
def delete_personnel(
    personnel_id: str,
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, str]:
    with get_db() as db:
        row = _get_personnel_or_404(db, personnel_id)
        assigned = db.fetch_one("SELECT COUNT(*) AS cnt FROM work_request_assignments WHERE personnel_id = %s", (personnel_id,))
        if assigned and int(assigned["cnt"]) > 0:
            raise HTTPException(
                status_code=409,
                detail="This staff member is linked to existing work requests. Set their status to 'inactive' instead.",
            )
        db.execute("DELETE FROM maintenance_personnel WHERE id = %s", (personnel_id,))
    invalidate_auth_cache("personnel", personnel_id)
    name = format_person_name(row.get("first_name"), row.get("middle_name"), row.get("last_name"))
    return {"message": f"Deleted personnel record: {name}."}


# -----------------------------------------------------------------------------
# Overview & Summary Reports + CSV Export
# -----------------------------------------------------------------------------
@router.get("/reports/summary")
def get_summary_report(
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    request_type: str | None = Query(default=None),
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    where_sql, params = _build_request_filter(
        date_from=date_from,
        date_to=date_to,
        status_filter=status_filter,
        request_type=request_type,
    )
    with get_db(readonly=True) as db:
        rows = db.fetch_all(
            f"""
            SELECT id, tracking_code, requesting_office,
                   requester_first_name, requester_middle_name, requester_last_name,
                   request_type, request_type_other, location, date_start, date_finish, time_duration, status,
                   materials_availability, created_at, completed_at
            FROM work_requests
            {where_sql}
            ORDER BY created_at DESC
            """,
            params,
        )
        personnel_counts = db.fetch_all("SELECT status, COUNT(*) AS cnt FROM maintenance_personnel GROUP BY status")

    for r in rows:
        r["requested_by"] = format_person_name(
            r.get("requester_first_name"), r.get("requester_middle_name"), r.get("requester_last_name")
        )

    status_counts = {s: 0 for s in VALID_STATUSES}
    type_counts = {t: 0 for t in VALID_REQUEST_TYPES}
    office_counts: dict[str, int] = {}
    materials_counts: dict[str, int] = {"Available": 0, "Not Available": 0, "Not Applicable": 0, "Unset": 0}
    turnaround_hours: list[float] = []

    for r in rows:
        st, rt, off = r["status"], r["request_type"], r["requesting_office"]
        if st in status_counts:
            status_counts[st] += 1
        for t in parse_request_types(rt):
            if t in type_counts:
                type_counts[t] += 1
        office_counts[off] = office_counts.get(off, 0) + 1
        mat = r.get("materials_availability") or "Unset"
        materials_counts[mat] = materials_counts.get(mat, 0) + 1

        if st == "completed" and r.get("created_at") and r.get("completed_at"):
            try:
                c_at = parse_utc_datetime(r["created_at"])
                f_at = parse_utc_datetime(r["completed_at"])
                turnaround_hours.append(max(0.0, (f_at - c_at).total_seconds() / 3600.0))
            except ValueError:
                pass

    p_summary = {"active": 0, "pending_activation": 0, "inactive": 0, "total": 0}
    for pr in personnel_counts:
        cnt = int(pr["cnt"])
        if pr["status"] in p_summary:
            p_summary[pr["status"]] = cnt
        p_summary["total"] += cnt

    total = len(rows)
    return {
        "filters": {
            "date_from": date_from,
            "date_to": date_to,
            "status": status_filter,
            "request_type": request_type,
        },
        "generated_at": utc_now_iso(),
        "kpis": {
            "total": total,
            **status_counts,
            "completion_rate": round((status_counts["completed"] / total) * 100, 1) if total else 0.0,
            "avg_turnaround_hours": round(sum(turnaround_hours) / len(turnaround_hours), 1) if turnaround_hours else None,
        },
        "personnel_summary": p_summary,
        "by_department": [{"department": d, "count": c} for d, c in sorted(office_counts.items(), key=lambda x: (-x[1], x[0]))],
        "by_type": [{"request_type": t, "count": type_counts[t]} for t in VALID_REQUEST_TYPES],
        "by_status": [{"status": s, "count": status_counts[s]} for s in VALID_STATUSES],
        "by_materials": materials_counts,
        "recent_requests": rows[:50],
        "signatories": get_official_signatories(),
    }


@router.get("/reports/export.csv")
def export_requests_csv(
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    request_type: str | None = Query(default=None),
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> StreamingResponse:
    where_sql, params = _build_request_filter(
        date_from=date_from, date_to=date_to, status_filter=status_filter, request_type=request_type
    )
    with get_db() as db:
        rows = db.fetch_all(f"SELECT * FROM work_requests {where_sql} ORDER BY created_at DESC", params)
        assignments_map = fetch_assignments_for_requests(db, [r["id"] for r in rows], include_phone=False)

    sigs = get_official_signatories()
    buffer = io.StringIO()
    buffer.write("\ufeff")
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "Tracking Code", "Status", "Requesting Office/Department", "Requested By",
            "Type of Request", "Other Type Specify", "Location", "Description of Work",
            "Date Start", "Date Finish", "Time Start", "Time Finish", "Time Duration",
            "No. of Personnel Needed", "Assigned Personnel", "Availability of Materials",
            f"Recommending Approval ({sigs['recommending']['name']})",
            f"Approved By ({sigs['approved_by']['name']})",
            "Submitted At", "Dispatched At", "Completed At", "Completed By",
            "Completion Remarks", "Rejection Reason",
        ]
    )
    for r in rows:
        assigned_names = "; ".join(p["display_name"] for p in assignments_map.get(r["id"], []))
        requester_name = format_person_name(
            r.get("requester_first_name"), r.get("requester_middle_name"), r.get("requester_last_name")
        )
        writer.writerow(
            [
                _safe_csv_cell(r["tracking_code"]),
                _safe_csv_cell(r["status"]),
                _safe_csv_cell(r["requesting_office"]),
                _safe_csv_cell(requester_name),
                _safe_csv_cell(r["request_type"]),
                _safe_csv_cell(r.get("request_type_other") or ""),
                _safe_csv_cell(r["location"]),
                _safe_csv_cell(r["description_of_work"]),
                _safe_csv_cell(r["date_start"]),
                _safe_csv_cell(r["date_finish"]),
                _safe_csv_cell(r.get("time_start") or ""),
                _safe_csv_cell(r.get("time_finish") or ""),
                _safe_csv_cell(r.get("time_duration") or ""),
                _safe_csv_cell(r.get("personnel_needed") or ""),
                _safe_csv_cell(assigned_names),
                _safe_csv_cell(r.get("materials_availability") or ""),
                "Yes" if parse_bool(r.get("recommending_approval")) else "No",
                "Yes" if parse_bool(r.get("campus_director_approval")) else "No",
                _safe_csv_cell(r["created_at"]),
                _safe_csv_cell(r.get("dispatched_at") or ""),
                _safe_csv_cell(r.get("completed_at") or ""),
                _safe_csv_cell(r.get("completed_by_name") or ""),
                _safe_csv_cell(r.get("completion_remarks") or ""),
                _safe_csv_cell(r.get("rejection_reason") or ""),
            ]
        )

    filename = f"evsu-oc-meso-work-requests-{datetime.now().strftime('%Y%m%d')}.csv"
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# -----------------------------------------------------------------------------
# SMS & Email Gateway Logs (Combined single-roundtrip + individual endpoints)
# -----------------------------------------------------------------------------
def _query_sms_logs(db: DBConnection, limit: int) -> list[dict[str, Any]]:
    rows = db.fetch_all(
        """
        SELECT s.*, w.tracking_code
        FROM sms_logs s
        LEFT JOIN work_requests w ON w.id = s.work_request_id
        ORDER BY s.created_at DESC
        LIMIT %s
        """,
        (limit,),
    )
    for row in rows:
        if row.get("recipient_name"):
            row["recipient_name"] = re.sub(r"^Test\s*\((.+)\)$", r"\1", str(row["recipient_name"]), flags=re.IGNORECASE)
        if row.get("message_body"):
            row["message_body"] = re.sub(r"(OTP:\s*)\d{6}", r"\1******", str(row["message_body"]))
        if row.get("purpose") == "otp" and row.get("gateway_response"):
            row["gateway_response"] = re.sub(r"(OTP:\s*)\d{6}", r"\1******", str(row["gateway_response"]))
    return rows


def _query_email_logs(db: DBConnection, limit: int) -> list[dict[str, Any]]:
    return db.fetch_all(
        """
        SELECT e.*, w.tracking_code
        FROM email_logs e
        LEFT JOIN work_requests w ON w.id = e.work_request_id
        ORDER BY e.created_at DESC
        LIMIT %s
        """,
        (limit,),
    )


@router.get("/logs")
def get_all_logs(
    limit: int = Query(default=100, ge=1, le=500),
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    """Single-roundtrip endpoint returning both SMS and Email gateway logs."""
    with get_db(readonly=True) as db:
        sms_rows = _query_sms_logs(db, limit)
        email_rows = _query_email_logs(db, limit)
    return {"sms_logs": sms_rows, "email_logs": email_rows}


@router.get("/logs/sms")
def get_sms_logs(
    limit: int = Query(default=100, ge=1, le=500),
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    with get_db() as db:
        rows = _query_sms_logs(db, limit)
    return {"logs": rows, "total": len(rows)}


@router.get("/logs/email")
def get_email_logs(
    limit: int = Query(default=100, ge=1, le=500),
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> dict[str, Any]:
    with get_db(readonly=True) as db:
        rows = _query_email_logs(db, limit)
    return {"logs": rows, "total": len(rows)}


@router.get("/logs/export.csv")
def export_gateway_logs_csv(
    limit: int = Query(default=1000, ge=1, le=5000),
    _admin: dict[str, Any] = Depends(get_current_admin),
) -> StreamingResponse:
    """Exports combined Android SMS Gateway and Admin Email Alert logs as UTF-8 BOM CSV (OTPs masked)."""
    with get_db(readonly=True) as db:
        sms_rows = _query_sms_logs(db, limit)
        email_rows = _query_email_logs(db, limit)

    combined: list[dict[str, Any]] = []
    for s in sms_rows:
        combined.append(
            {
                "created_at": s.get("created_at") or "",
                "channel": "SMS",
                "type": str(s.get("purpose") or "").upper(),
                "recipient_name": s.get("recipient_name") or "",
                "recipient_contact": s.get("recipient_phone") or "",
                "tracking_code": s.get("tracking_code") or "",
                "status": s.get("status") or "",
                "content": s.get("message_body") or "",
            }
        )
    for e in email_rows:
        combined.append(
            {
                "created_at": e.get("created_at") or "",
                "channel": "Email",
                "type": str(e.get("provider") or "").upper(),
                "recipient_name": "MESO Admin",
                "recipient_contact": e.get("recipient_email") or "",
                "tracking_code": e.get("tracking_code") or "",
                "status": e.get("status") or "",
                "content": e.get("subject") or "",
            }
        )
    combined.sort(key=lambda x: str(x["created_at"]), reverse=True)

    buffer = io.StringIO()
    buffer.write("\ufeff")
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "Timestamp",
            "Channel",
            "Purpose / Provider",
            "Recipient Name",
            "Recipient Contact",
            "Ticket",
            "Status",
            "Message / Subject",
        ]
    )
    for row in combined:
        writer.writerow(
            [
                _safe_csv_cell(row["created_at"]),
                _safe_csv_cell(row["channel"]),
                _safe_csv_cell(row["type"]),
                _safe_csv_cell(row["recipient_name"]),
                _safe_csv_cell(row["recipient_contact"]),
                _safe_csv_cell(row["tracking_code"]),
                _safe_csv_cell(row["status"]),
                _safe_csv_cell(row["content"]),
            ]
        )

    filename = f"evsu-oc-meso-gateway-logs-{datetime.now().strftime('%Y%m%d')}.csv"
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
