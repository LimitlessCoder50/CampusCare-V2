from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from backend.config import (
    OTP_EXPIRE_SECONDS,
    OTP_MAX_ATTEMPTS,
    OTP_RESEND_COOLDOWN_SECONDS,
)
from backend.database import format_person_name, get_db, parse_json_list, utc_now, utc_now_iso
from backend.schemas import (
    ActivateRequestOTP,
    ActivateSetPassword,
    ActivateVerifyOTP,
    PersonnelLoginRequest,
    PersonnelMaterialsUpdateRequest,
    WorkRequestCompleteRequest,
)
from backend.security import (
    PERSONNEL_COOKIE_NAME,
    clear_auth_cookie,
    create_jwt_token,
    decode_jwt_token,
    generate_otp_code,
    get_current_personnel,
    hash_otp,
    hash_password,
    invalidate_auth_cache,
    set_auth_cookie,
    verify_otp_hash,
    verify_password,
)
from backend.services.events import publish_admin_event
from backend.services.sms_service import send_sms
from backend.services.workflow import fetch_assignments_for_requests, format_work_request_row

router = APIRouter(prefix="/api/personnel", tags=["Maintenance Personnel"])


def _parse_iso_utc(raw: Any) -> datetime:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))


# -----------------------------------------------------------------------------
# DRY Personnel SMS OTP Helpers (Shared by Activation & Forgot Password)
# -----------------------------------------------------------------------------
def _lookup_personnel_by_phone(phone_number: str) -> dict[str, Any] | None:
    with get_db(readonly=True) as db:
        return db.fetch_one(
            """
            SELECT id, first_name, middle_name, last_name, phone_number, specializations, status
            FROM maintenance_personnel
            WHERE phone_number = %s
            """,
            (phone_number,),
        )


def _issue_personnel_otp(person: dict[str, Any], label: str) -> dict[str, Any]:
    """Issues a 6-digit SMS OTP (5-min expiry, max 3 retries, 60s cooldown) for a personnel record."""
    now = utc_now()
    now_iso = now.isoformat()

    with get_db() as db:
        # Enforce 60-second resend cooldown (bypass if latest OTP is already locked out or expired)
        latest_otp = db.fetch_one(
            """
            SELECT id, attempts, max_attempts, expires_at, consumed_at, created_at
            FROM personnel_otps
            WHERE personnel_id = %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (person["id"],),
        )
        if latest_otp and not latest_otp.get("consumed_at"):
            max_tries = min(int(latest_otp.get("max_attempts") or OTP_MAX_ATTEMPTS), OTP_MAX_ATTEMPTS)
            locked_or_expired = (
                int(latest_otp.get("attempts") or 0) >= max_tries
                or now > _parse_iso_utc(latest_otp["expires_at"])
            )
            if not locked_or_expired:
                last_sent = _parse_iso_utc(latest_otp["created_at"])
                elapsed = (now - last_sent).total_seconds()
                if elapsed < OTP_RESEND_COOLDOWN_SECONDS:
                    retry_after = max(1, int(OTP_RESEND_COOLDOWN_SECONDS - elapsed))
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail=f"Please wait {retry_after} seconds before requesting another OTP.",
                        headers={"Retry-After": str(retry_after)},
                    )

        otp_code = generate_otp_code()
        expires_at = (now + timedelta(seconds=OTP_EXPIRE_SECONDS)).isoformat()
        otp_id = str(uuid.uuid4())

        db.execute(
            """
            INSERT INTO personnel_otps (
                id, personnel_id, phone_number, otp_hash, expires_at, attempts, max_attempts, created_at
            )
            VALUES (%s, %s, %s, %s, %s, 0, %s, %s)
            """,
            (
                otp_id,
                person["id"],
                person["phone_number"],
                hash_otp(otp_code),
                expires_at,
                OTP_MAX_ATTEMPTS,
                now_iso,
            ),
        )

    sms_text = (
        f"EVSU-OC MESO CampusCare {label} OTP: {otp_code}. "
        f"Valid for 5 minutes. Do not share this code with anyone."
    )
    masked_text = (
        f"EVSU-OC MESO CampusCare {label} OTP: ******. "
        "Valid for 5 minutes. Do not share this code with anyone."
    )
    person_display = format_person_name(person.get("first_name"), person.get("middle_name"), person.get("last_name"))
    sms_result = send_sms(
        recipient_phone=person["phone_number"],
        message=sms_text,
        purpose="otp",
        personnel_id=person["id"],
        recipient_name=person_display,
        masked_log_message=masked_text,
    )

    if sms_result["status"] == "failed":
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to deliver OTP via the local Android SMS Gateway. Please check gateway connectivity or try again.",
        )

    return {
        "message": f"A 6-digit OTP has been sent to {person['phone_number']}.",
        "personnel_name": person_display,
        "phone_number": person["phone_number"],
        "expires_in_seconds": OTP_EXPIRE_SECONDS,
        "cooldown_seconds": OTP_RESEND_COOLDOWN_SECONDS,
        "sms_status": sms_result["status"],
    }


def _verify_personnel_otp(person: dict[str, Any], otp_code: str, token_role: str) -> dict[str, Any]:
    """Verifies a personnel 6-digit OTP (5-min expiry, max 3 retries) and returns a signed short-lived token."""
    now = utc_now()
    now_iso = now.isoformat()

    with get_db() as db:
        otp_row = db.fetch_one(
            """
            SELECT *
            FROM personnel_otps
            WHERE personnel_id = %s AND consumed_at IS NULL
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (person["id"],),
        )
        if not otp_row:
            raise HTTPException(status_code=400, detail="No active OTP found. Please request a new OTP.")

        expires_at = _parse_iso_utc(otp_row["expires_at"])
        if now > expires_at:
            raise HTTPException(status_code=400, detail="OTP has expired (5-minute limit). Please request a new code.")

        attempts = int(otp_row.get("attempts") or 0)
        max_attempts = min(int(otp_row.get("max_attempts") or OTP_MAX_ATTEMPTS), OTP_MAX_ATTEMPTS)
        if attempts >= max_attempts:
            raise HTTPException(
                status_code=400,
                detail=f"Maximum OTP retries ({max_attempts}) exceeded. Please resend a new verification code.",
            )

        if not verify_otp_hash(otp_code, otp_row["otp_hash"]):
            new_attempts = attempts + 1
            db.execute(
                "UPDATE personnel_otps SET attempts = %s WHERE id = %s",
                (new_attempts, otp_row["id"]),
            )
            remaining = max(0, max_attempts - new_attempts)
            otp_error = (
                f"Maximum OTP retries ({max_attempts}) exceeded. Please resend a new verification code."
                if remaining == 0
                else f"Incorrect OTP code. {remaining} attempt(s) remaining."
            )
        else:
            otp_error = None
            db.execute(
                "UPDATE personnel_otps SET verified_at = %s WHERE id = %s",
                (now_iso, otp_row["id"]),
            )

    if otp_error:
        raise HTTPException(status_code=400, detail=otp_error)

    signed_token = create_jwt_token(
        subject_id=person["id"],
        role=token_role,
        expires_minutes=10,
        extra={"otp_id": otp_row["id"]},
    )

    return {
        "message": "OTP verified. Set your new password below.",
        "activation_token": signed_token,
        "personnel": {
            "first_name": person["first_name"],
            "middle_name": person.get("middle_name"),
            "last_name": person["last_name"],
            "display_name": format_person_name(person.get("first_name"), person.get("middle_name"), person.get("last_name")),
            "phone_number": person["phone_number"],
            "specializations": parse_json_list(person.get("specializations")),
        },
    }


def _complete_personnel_password_save(
    payload: ActivateSetPassword,
    response: Response,
    expected_role: str,
    expected_status: str,
    success_message: str,
) -> dict[str, Any]:
    """Saves the new password, marks OTP consumed, and automatically logs the personnel in."""
    if payload.password != payload.confirm_password:
        raise HTTPException(status_code=422, detail="Passwords do not match.")

    token_data = decode_jwt_token(payload.activation_token)
    if token_data.get("role") != expected_role:
        raise HTTPException(status_code=401, detail="Invalid or expired verification session.")

    personnel_id = token_data.get("sub")
    otp_id = token_data.get("otp_id")
    now = utc_now_iso()

    with get_db() as db:
        person = db.fetch_one(
            """
            SELECT id, sort_order, first_name, middle_name, last_name, phone_number, specializations, status, activated_at
            FROM maintenance_personnel
            WHERE id = %s
            """,
            (personnel_id,),
        )
        if not person or person["status"] != expected_status:
            raise HTTPException(status_code=400, detail="Account is not eligible for this action.")

        otp_row = db.fetch_one(
            """
            SELECT id, verified_at, consumed_at
            FROM personnel_otps
            WHERE id = %s AND personnel_id = %s
            """,
            (otp_id, personnel_id),
        )
        if not otp_row or not otp_row.get("verified_at") or otp_row.get("consumed_at"):
            raise HTTPException(status_code=400, detail="OTP verification session expired or already used.")

        pw_hash = hash_password(payload.password)
        activated_at = person.get("activated_at") or now
        db.execute(
            """
            UPDATE maintenance_personnel
            SET password_hash = %s,
                status = 'active',
                activated_at = %s,
                updated_at = %s
            WHERE id = %s
            """,
            (pw_hash, activated_at, now, personnel_id),
        )
        db.execute(
            "UPDATE personnel_otps SET consumed_at = %s WHERE id = %s",
            (now, otp_id),
        )

    invalidate_auth_cache("personnel", person["id"])
    session_token = create_jwt_token(subject_id=person["id"], role="personnel")
    set_auth_cookie(response, PERSONNEL_COOKIE_NAME, session_token)
    display_name = format_person_name(person.get("first_name"), person.get("middle_name"), person.get("last_name"))
    if expected_status == "pending_activation":
        publish_admin_event("personnel_activated", personnel_name=display_name)

    return {
        "message": success_message,
        "personnel": {
            "id": person["id"],
            "first_name": person["first_name"],
            "middle_name": person.get("middle_name"),
            "last_name": person["last_name"],
            "display_name": display_name,
            "phone_number": person["phone_number"],
            "specializations": parse_json_list(person.get("specializations")),
            "status": "active",
            "activated_at": activated_at,
        },
    }


# -----------------------------------------------------------------------------
# One-Time Phone + SMS OTP Account Activation Flow
# -----------------------------------------------------------------------------
@router.post("/activate/request-otp")
def request_activation_otp(payload: ActivateRequestOTP) -> dict[str, Any]:
    """Step 1 of Personnel Activation: verifies phone is pending_activation and sends 6-digit SMS OTP."""
    person = _lookup_personnel_by_phone(payload.phone_number)
    if not person:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="This phone number is not registered in the system. Contact the MESO Office.",
        )
    if person["status"] == "active":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This account is already activated. Please sign in with your phone number and password.",
        )
    if person["status"] != "pending_activation":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account is currently inactive. Contact the MESO Office.",
        )
    return _issue_personnel_otp(person, label="Activation")


@router.post("/activate/verify-otp")
def verify_activation_otp(payload: ActivateVerifyOTP) -> dict[str, Any]:
    """Step 2 of Personnel Activation: verifies the 6-digit OTP (max 3 retries, 5-min expiry)."""
    person = _lookup_personnel_by_phone(payload.phone_number)
    if not person or person["status"] != "pending_activation":
        raise HTTPException(status_code=400, detail="Account is not eligible for OTP activation.")
    return _verify_personnel_otp(person, payload.otp_code, token_role="personnel_activation")


@router.post("/activate/set-password")
def complete_activation_set_password(
    payload: ActivateSetPassword,
    response: Response,
) -> dict[str, Any]:
    """Step 3 of Personnel Activation: saves password, activates account, and auto-logs in."""
    return _complete_personnel_password_save(
        payload,
        response,
        expected_role="personnel_activation",
        expected_status="pending_activation",
        success_message="Account activated! Welcome to the MESO Maintenance Dashboard.",
    )


# -----------------------------------------------------------------------------
# Forgot Password via Registered Phone + SMS OTP Flow
# -----------------------------------------------------------------------------
@router.post("/forgot-password/request-otp")
def personnel_forgot_password_request_otp(payload: ActivateRequestOTP) -> dict[str, Any]:
    """Step 1 of Personnel Forgot Password: verifies phone is registered and active, then sends 6-digit SMS OTP."""
    person = _lookup_personnel_by_phone(payload.phone_number)
    if not person:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="This phone number is not registered in the system.",
        )
    if person["status"] == "pending_activation":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This account is not activated yet. Please use Activate Account instead.",
        )
    if person["status"] != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account is currently inactive. Contact the MESO Office.",
        )
    return _issue_personnel_otp(person, label="Password Reset")


@router.post("/forgot-password/verify-otp")
def personnel_forgot_password_verify_otp(payload: ActivateVerifyOTP) -> dict[str, Any]:
    """Step 2 of Personnel Forgot Password: verifies the 6-digit SMS OTP (max 3 retries, 5-min expiry)."""
    person = _lookup_personnel_by_phone(payload.phone_number)
    if not person or person["status"] != "active":
        raise HTTPException(status_code=400, detail="Account is not eligible for password reset.")
    return _verify_personnel_otp(person, payload.otp_code, token_role="personnel_password_reset")


@router.post("/forgot-password/reset")
def personnel_forgot_password_reset(
    payload: ActivateSetPassword,
    response: Response,
) -> dict[str, Any]:
    """Step 3 of Personnel Forgot Password: saves the new password and automatically logs the personnel in."""
    return _complete_personnel_password_save(
        payload,
        response,
        expected_role="personnel_password_reset",
        expected_status="active",
        success_message="Password changed! Signed in to your Maintenance Dashboard.",
    )


# -----------------------------------------------------------------------------
# Standard Login / Session
# -----------------------------------------------------------------------------
@router.post("/login")
def personnel_login(payload: PersonnelLoginRequest, response: Response) -> dict[str, Any]:
    with get_db() as db:
        person = db.fetch_one(
            """
            SELECT id, sort_order, first_name, middle_name, last_name, phone_number, specializations, status, password_hash, activated_at
            FROM maintenance_personnel
            WHERE phone_number = %s
            """,
            (payload.phone_number,),
        )

    if not person:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid phone number or password.",
        )
    if person["status"] == "pending_activation":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is pending activation. Click 'Activate Account' to verify your phone via OTP.",
        )
    if person["status"] != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account is inactive. Please contact MESO Admin.",
        )
    if not verify_password(payload.password, person.get("password_hash")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid phone number or password.",
        )

    token = create_jwt_token(subject_id=person["id"], role="personnel")
    set_auth_cookie(response, PERSONNEL_COOKIE_NAME, token)
    return {
        "personnel": {
            "id": person["id"],
            "first_name": person["first_name"],
            "middle_name": person.get("middle_name"),
            "last_name": person["last_name"],
            "display_name": format_person_name(person.get("first_name"), person.get("middle_name"), person.get("last_name")),
            "phone_number": person["phone_number"],
            "specializations": parse_json_list(person.get("specializations")),
            "status": person["status"],
            "activated_at": person.get("activated_at"),
        }
    }


@router.post("/logout")
def personnel_logout(response: Response) -> dict[str, str]:
    clear_auth_cookie(response, PERSONNEL_COOKIE_NAME)
    return {"message": "Signed out."}


@router.get("/me")
def personnel_me(person: dict[str, Any] = Depends(get_current_personnel)) -> dict[str, Any]:
    """Returns profile with read-only specializations (never editable by personnel)."""
    return {"personnel": person}


# -----------------------------------------------------------------------------
# Assigned Jobs & Completion
# -----------------------------------------------------------------------------
@router.get("/jobs")
def list_assigned_jobs(
    status_filter: str | None = Query(default=None, alias="status"),
    person: dict[str, Any] = Depends(get_current_personnel),
) -> dict[str, Any]:
    """
    Lists dispatched jobs assigned to the logged-in personnel.
    Only shows dispatched statuses ('in_progress', 'on_hold', 'completed') — never un-dispatched
    'pending' pre-matches or 'rejected' tickets.
    """
    allowed = ("in_progress", "on_hold", "completed")
    clauses = ["a.personnel_id = %s", "w.status IN ('in_progress', 'on_hold', 'completed')"]
    params: list[Any] = [person["id"]]

    if status_filter in allowed:
        clauses.append("w.status = %s")
        params.append(status_filter)

    with get_db() as db:
        rows = db.fetch_all(
            f"""
            SELECT w.*
            FROM work_requests w
            JOIN work_request_assignments a ON a.work_request_id = w.id
            WHERE {' AND '.join(clauses)}
            ORDER BY
                CASE w.status WHEN 'in_progress' THEN 1 WHEN 'on_hold' THEN 2 ELSE 3 END,
                w.date_start ASC,
                w.created_at DESC
            """,
            params,
        )
        counts_rows = db.fetch_all(
            """
            SELECT w.status, COUNT(*) AS cnt
            FROM work_requests w
            JOIN work_request_assignments a ON a.work_request_id = w.id
            WHERE a.personnel_id = %s AND w.status IN ('in_progress', 'on_hold', 'completed')
            GROUP BY w.status
            """,
            (person["id"],),
        )
        req_ids = [r["id"] for r in rows]
        assignments_map = fetch_assignments_for_requests(db, req_ids, include_phone=False)

    counts = {"in_progress": 0, "on_hold": 0, "completed": 0}
    for cr in counts_rows:
        if cr["status"] in counts:
            counts[cr["status"]] = int(cr["cnt"])

    jobs = [
        format_work_request_row(r, assigned_personnel=assignments_map.get(r["id"], []), public_view=False)
        for r in rows
    ]
    return {"jobs": jobs, "counts": counts}


@router.post("/jobs/{request_id}/complete")
def personnel_complete_job(
    request_id: str,
    payload: WorkRequestCompleteRequest,
    person: dict[str, Any] = Depends(get_current_personnel),
) -> dict[str, Any]:
    """Assigned Maintenance Personnel adds completion remarks and marks ticket Completed."""
    now = utc_now_iso()
    with get_db() as db:
        assignment = db.fetch_one(
            """
            SELECT a.work_request_id, w.status, w.tracking_code
            FROM work_request_assignments a
            JOIN work_requests w ON w.id = a.work_request_id
            WHERE a.work_request_id = %s AND a.personnel_id = %s
            """,
            (request_id, person["id"]),
        )
        if not assignment:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not assigned to this work request.",
            )
        if assignment["status"] != "in_progress":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Only in-progress jobs can be marked completed (current status: {assignment['status']}).",
            )

        db.execute(
            """
            UPDATE work_requests
            SET status = 'completed',
                completed_at = %s,
                completion_remarks = %s,
                completed_by_name = %s,
                updated_at = %s
            WHERE id = %s
            """,
            (now, payload.completion_remarks, person["display_name"], now, request_id),
        )
        updated = db.fetch_one("SELECT * FROM work_requests WHERE id = %s", (request_id,))
        assignments_map = fetch_assignments_for_requests(db, [request_id], include_phone=False)

    assert updated is not None
    publish_admin_event(
        "work_request_completed",
        id=request_id,
        tracking_code=updated["tracking_code"],
        by=person["display_name"],
    )
    return {
        "message": f"Job {updated['tracking_code']} marked as completed.",
        "job": format_work_request_row(updated, assignments_map.get(request_id, []), public_view=False),
    }


@router.patch("/jobs/{request_id}/materials")
def personnel_update_materials(
    request_id: str,
    payload: PersonnelMaterialsUpdateRequest,
    person: dict[str, Any] = Depends(get_current_personnel),
) -> dict[str, Any]:
    """
    Allows assigned Maintenance Personnel to toggle materials between 'Available' and 'Not Available'.
    Disallowed when MESO Admin set materials_availability to 'Not Applicable' (or blank).
    Automatically puts the request 'on_hold' when 'Not Available', and resumes 'in_progress' when 'Available'.
    """
    now = utc_now_iso()
    with get_db() as db:
        row = db.fetch_one(
            """
            SELECT w.*
            FROM work_request_assignments a
            JOIN work_requests w ON w.id = a.work_request_id
            WHERE a.work_request_id = %s AND a.personnel_id = %s
            """,
            (request_id, person["id"]),
        )
        if not row:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not assigned to this work request.",
            )
        if row["status"] not in ("in_progress", "on_hold"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot change materials on a {row['status']} work request.",
            )
        current_mat = (row.get("materials_availability") or "Not Applicable").strip()
        if current_mat == "Not Applicable":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Materials availability is set to Not Applicable by MESO Admin and cannot be changed.",
            )

        new_mat = payload.materials_availability
        if new_mat == "Not Available":
            new_status = "on_hold"
            new_notes = f"Materials marked Not Available by {person['display_name']}."
        else:
            new_status = "in_progress"
            new_notes = row.get("admin_notes")
            if new_notes and new_notes.startswith("Materials marked Not Available by "):
                new_notes = None

        updated = db.fetch_one(
            """
            UPDATE work_requests
            SET materials_availability = %s,
                status = %s,
                admin_notes = %s,
                updated_at = %s
            WHERE id = %s
            RETURNING *
            """,
            (new_mat, new_status, new_notes, now, request_id),
        )
        assignments_map = fetch_assignments_for_requests(db, [request_id], include_phone=False)

    final_row = updated or row
    publish_admin_event(
        "work_request_materials_updated",
        id=request_id,
        tracking_code=final_row["tracking_code"],
        materials=new_mat,
        status=new_status,
        by=person["display_name"],
    )
    msg = (
        f"Materials set to Not Available. {final_row['tracking_code']} moved to On Hold."
        if new_mat == "Not Available"
        else f"Materials set to Available. {final_row['tracking_code']} is active."
    )
    return {
        "message": msg,
        "job": format_work_request_row(final_row, assignments_map.get(request_id, []), public_view=False),
    }
