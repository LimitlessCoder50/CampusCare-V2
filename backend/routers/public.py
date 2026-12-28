from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, UploadFile, status

from backend.config import VALID_MATERIALS, VALID_REQUEST_TYPES
from backend.database import get_db, utc_now_iso
from backend.schemas import capitalize_name, sanitize_multiline, sanitize_single_line, sanitize_specialization
from backend.services.email_service import send_admin_pending_request_alert
from backend.services.events import publish_admin_event
from backend.services.storage import prepare_request_photo, store_request_photo_bytes
from backend.services.workflow import (
    calculate_time_duration,
    fetch_assignments_for_requests,
    find_auto_matched_personnel,
    format_work_request_row,
    generate_next_tracking_code,
    get_official_signatories,
    parse_request_types,
)

router = APIRouter(prefix="/api/public", tags=["Public"])


def _validate_time_str(val: str | None, field_label: str) -> str | None:
    if val is None or not val.strip():
        return None
    cleaned = val.strip()[:5]
    try:
        datetime.strptime(cleaned, "%H:%M")
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"{field_label} must be in HH:MM format.",
        ) from exc
    return cleaned


@router.get("/config")
def get_public_config() -> dict[str, Any]:
    return {
        "request_types": list(VALID_REQUEST_TYPES),
        "materials_options": list(VALID_MATERIALS),
        "signatories": get_official_signatories(),
    }


@router.post("/requests", status_code=status.HTTP_201_CREATED)
async def submit_work_request(
    background_tasks: BackgroundTasks,
    requesting_office: str = Form(...),
    requester_first_name: str = Form(...),
    requester_last_name: str = Form(...),
    request_type: list[str] = Form(...),
    location: str = Form(...),
    description_of_work: str = Form(...),
    date_start: str = Form(...),
    date_finish: str = Form(...),
    photo: UploadFile = File(...),
    requester_middle_name: str | None = Form(default=None),
    request_type_other: str | None = Form(default=None),
    time_start: str | None = Form(default=None),
    time_finish: str | None = Form(default=None),
    personnel_needed: str | None = Form(default=None),
    materials_availability: str | None = Form(default="Not Applicable"),
) -> dict[str, Any]:
    """
    Public Work Request submission endpoint (zero login, zero reporter email/OTP).
    Auto-generates Tracking Code, uploads photo, auto-matches active specialized personnel
    (without sending SMS yet), and queues background Gmail/Email alert to MESO Admin.
    """
    office_clean = sanitize_single_line(requesting_office)
    req_first = capitalize_name(requester_first_name)
    req_middle = capitalize_name(requester_middle_name) if (requester_middle_name or "").strip() else None
    req_last = capitalize_name(requester_last_name)
    valid_types_lower = {t.lower() for t in VALID_REQUEST_TYPES}
    raw_type_tokens: list[str] = []
    for entry in request_type:
        for part in str(entry or "").split(","):
            tok = sanitize_single_line(part)
            if tok:
                raw_type_tokens.append(tok)
    if any(tok.lower() not in valid_types_lower for tok in raw_type_tokens):
        raise HTTPException(status_code=422, detail="Select valid Type(s) of Request.")
    selected_types = parse_request_types(raw_type_tokens)
    has_others = "Others" in selected_types
    other_parts: list[str] = []
    if (request_type_other or "").strip():
        for part in str(request_type_other).split(","):
            cleaned_part = sanitize_specialization(part)
            if cleaned_part:
                other_parts.append(cleaned_part)
    other_clean = ", ".join(other_parts) if other_parts else None
    type_clean = ", ".join(selected_types)
    location_clean = sanitize_single_line(location)
    if location_clean:
        location_clean = location_clean[0].upper() + location_clean[1:]
    desc_clean = sanitize_multiline(description_of_work)

    if len(office_clean) < 2:
        raise HTTPException(status_code=422, detail="Requesting Office/Department is required.")
    if len(req_first) < 1:
        raise HTTPException(status_code=422, detail="Requester First Name is required.")
    if len(req_last) < 1:
        raise HTTPException(status_code=422, detail="Requester Last Name is required.")
    if not selected_types:
        raise HTTPException(status_code=422, detail="Select at least one Type of Request.")
    if has_others and not other_clean:
        raise HTTPException(status_code=422, detail="Please specify the Type of Request when 'Others' is selected.")
    if not has_others:
        other_clean = None
    if len(location_clean) < 2:
        raise HTTPException(status_code=422, detail="Location is required.")
    if len(desc_clean) < 5:
        raise HTTPException(status_code=422, detail="Please provide a clear Description of Work.")

    # Validate dates
    try:
        d_start = date.fromisoformat(date_start.strip())
        d_finish = date.fromisoformat(date_finish.strip())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Date Start and Date Finish must be valid dates (YYYY-MM-DD).") from exc

    if d_finish < d_start:
        raise HTTPException(status_code=422, detail="Date Finish cannot be earlier than Date Start.")

    # Validate optional times
    ts_clean = _validate_time_str(time_start, "Time Start")
    tf_clean = _validate_time_str(time_finish, "Time Finish")
    if ts_clean and tf_clean and d_start == d_finish and tf_clean <= ts_clean:
        raise HTTPException(status_code=422, detail="Time Finish must be later than Time Start for same-day requests.")

    # Validate optional personnel needed (defaults to 1 when omitted)
    parsed_personnel_needed: int = 1
    if personnel_needed is not None and personnel_needed.strip() != "":
        try:
            parsed_personnel_needed = int(personnel_needed.strip())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="No. of Personnel Needed must be a whole number.") from exc
        if parsed_personnel_needed < 1 or parsed_personnel_needed > 100:
            raise HTTPException(status_code=422, detail="No. of Personnel Needed must be between 1 and 100.")

    # Validate materials availability (defaults to Not Applicable)
    mat_clean = sanitize_single_line(materials_availability or "") or "Not Applicable"
    if mat_clean not in VALID_MATERIALS:
        raise HTTPException(status_code=422, detail="Select a valid Availability of Materials option.")

    time_duration = calculate_time_duration(d_start.isoformat(), d_finish.isoformat(), ts_clean, tf_clean)

    # Validate photo bytes upfront and run Storage upload + DB write concurrently for <2s submission
    raw_bytes, content_type, filename, photo_url = await prepare_request_photo(photo)

    req_id = str(uuid.uuid4())
    now = utc_now_iso()

    def _persist_request() -> dict[str, Any]:
        with get_db() as db:
            tracking_code = generate_next_tracking_code(db)
            db.execute(
                """
                INSERT INTO work_requests (
                    id, tracking_code, requesting_office,
                    requester_first_name, requester_middle_name, requester_last_name,
                    request_type, request_type_other, location, description_of_work,
                    date_start, date_finish, time_start, time_finish,
                    time_duration, personnel_needed, materials_availability, photo_url, status,
                    recommending_approval, campus_director_approval, created_at, updated_at
                )
                VALUES (
                    %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, %s, 'pending',
                    %s, %s, %s, %s
                )
                """,
                (
                    req_id,
                    tracking_code,
                    office_clean,
                    req_first,
                    req_middle,
                    req_last,
                    type_clean,
                    other_clean,
                    location_clean,
                    desc_clean,
                    d_start.isoformat(),
                    d_finish.isoformat(),
                    ts_clean,
                    tf_clean,
                    time_duration,
                    parsed_personnel_needed,
                    mat_clean,
                    photo_url,
                    False,
                    False,
                    now,
                    now,
                ),
            )

        return {
            "id": req_id,
            "tracking_code": tracking_code,
            "requesting_office": office_clean,
            "requester_first_name": req_first,
            "requester_middle_name": req_middle,
            "requester_last_name": req_last,
            "request_type": type_clean,
            "request_type_other": other_clean,
            "location": location_clean,
            "description_of_work": desc_clean,
            "date_start": d_start.isoformat(),
            "date_finish": d_finish.isoformat(),
            "time_start": ts_clean,
            "time_finish": tf_clean,
            "time_duration": time_duration,
            "personnel_needed": parsed_personnel_needed,
            "materials_availability": mat_clean,
            "photo_url": photo_url,
            "status": "pending",
            "recommending_approval": False,
            "campus_director_approval": False,
            "rejection_reason": None,
            "admin_notes": None,
            "completion_remarks": None,
            "completed_by_name": None,
            "dispatched_at": None,
            "completed_at": None,
            "created_at": now,
            "updated_at": now,
        }

    def _post_submit_tasks(row_snapshot: dict[str, Any]) -> None:
        """Runs right after HTTP response: auto-matches personnel in 1 bulk INSERT, then emails MESO Admin."""
        try:
            with get_db() as db:
                matched_staff = find_auto_matched_personnel(
                    db, type_clean, other_clean, limit=parsed_personnel_needed
                )
                if matched_staff:
                    placeholders = ", ".join("(%s, %s, %s, %s)" for _ in matched_staff)
                    assign_params: list[Any] = []
                    for person in matched_staff:
                        assign_params.extend([req_id, person["id"], True, now])
                    db.execute(
                        f"""
                        INSERT INTO work_request_assignments (work_request_id, personnel_id, is_auto_matched, assigned_at)
                        VALUES {placeholders}
                        """,
                        assign_params,
                    )
        finally:
            publish_admin_event(
                "work_request_created",
                id=req_id,
                tracking_code=row_snapshot["tracking_code"],
                office=row_snapshot["requesting_office"],
            )
            send_admin_pending_request_alert(row_snapshot)

    upload_task = asyncio.create_task(store_request_photo_bytes(raw_bytes, content_type, filename))
    db_task = asyncio.create_task(asyncio.to_thread(_persist_request))
    upload_res, db_res = await asyncio.gather(upload_task, db_task, return_exceptions=True)

    if isinstance(upload_res, Exception):
        if not isinstance(db_res, Exception):
            def _cleanup() -> None:
                with get_db() as db:
                    db.execute("DELETE FROM work_requests WHERE id = %s", (req_id,))
            await asyncio.to_thread(_cleanup)
        raise upload_res
    if isinstance(db_res, Exception):
        raise db_res

    created_row = db_res
    background_tasks.add_task(_post_submit_tasks, dict(created_row))

    return {
        "message": "Work request submitted successfully.",
        "request": format_work_request_row(created_row, assigned_personnel=[], public_view=True),
    }


@router.get("/track/{tracking_code}")
def track_work_request(tracking_code: str) -> dict[str, Any]:
    """
    Public Status Tracker lookup by Tracking Code (e.g. WR-2026-001).
    Never exposes maintenance personnel phone numbers or internal admin notes.
    """
    cleaned = tracking_code.strip().upper()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Please enter a Tracking Code.")

    with get_db(readonly=True) as db:
        row = db.fetch_one(
            """
            SELECT *
            FROM work_requests
            WHERE UPPER(tracking_code) = %s
            """,
            (cleaned,),
        )
        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No work request found matching tracking code '{cleaned}'.",
            )
        assignments_map = fetch_assignments_for_requests(db, [row["id"]], include_phone=False)

    return {
        "request": format_work_request_row(
            row,
            assigned_personnel=assignments_map.get(row["id"], []),
            public_view=True,
        )
    }
