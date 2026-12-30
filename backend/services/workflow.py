from __future__ import annotations

import random
from datetime import date, datetime
import time
from typing import Any

from backend.config import SIGNATORIES, VALID_REQUEST_TYPES
from backend.database import DBConnection, format_person_name, get_db, parse_bool, parse_json_list


_REQUEST_TYPE_CANONICAL = {t.lower(): t for t in VALID_REQUEST_TYPES}
_SIGNATORIES_CACHE_TTL_SECONDS = 60.0
_signatories_cache: tuple[float, dict[str, dict[str, Any]]] | None = None

_DEFAULT_SIGNATORY_RECORDS: dict[str, dict[str, Any]] = {
    "recommending": {
        "role_key": "recommending",
        "prefix_title": None,
        "first_name": "Jude",
        "middle_name": "I.",
        "last_name": "Jabilles",
        "position_title": SIGNATORIES["recommending"]["full_title"],
    },
    "approved_by": {
        "role_key": "approved_by",
        "prefix_title": "Dr.",
        "first_name": "Maricel",
        "middle_name": "A.",
        "last_name": "Gomez",
        "position_title": SIGNATORIES["approved_by"]["full_title"],
    },
}


def format_signatory_name(
    prefix_title: str | None,
    first_name: str | None,
    middle_name: str | None,
    last_name: str | None,
) -> str:
    """Formats atomic signatory name parts with optional honorific/prefix."""
    parts = [p.strip() for p in (prefix_title, first_name, middle_name, last_name) if p and str(p).strip()]
    return " ".join(parts)


def _hydrate_signatory(row: dict[str, Any]) -> dict[str, Any]:
    prefix = (row.get("prefix_title") or "").strip() or None
    first = (row.get("first_name") or "").strip()
    middle = (row.get("middle_name") or "").strip() or None
    last = (row.get("last_name") or "").strip()
    pos = (row.get("position_title") or "").strip()
    return {
        "role_key": row["role_key"],
        "prefix_title": prefix,
        "first_name": first,
        "middle_name": middle,
        "last_name": last,
        "name": format_signatory_name(prefix, first, middle, last),
        "position_title": pos,
        "title": pos,
        "full_title": pos,
    }


def invalidate_signatories_cache() -> None:
    global _signatories_cache
    _signatories_cache = None


def get_official_signatories() -> dict[str, dict[str, Any]]:
    """Returns DB-backed official signatories (cached 60s), falling back to defaults."""
    global _signatories_cache
    now_mono = time.monotonic()
    if _signatories_cache and _signatories_cache[0] > now_mono:
        return {k: dict(v) for k, v in _signatories_cache[1].items()}

    result = {k: _hydrate_signatory(v) for k, v in _DEFAULT_SIGNATORY_RECORDS.items()}
    try:
        with get_db(readonly=True) as db:
            rows = db.fetch_all(
                "SELECT role_key, prefix_title, first_name, middle_name, last_name, position_title FROM official_signatories"
            )
        for row in rows:
            key = row.get("role_key")
            if key in result:
                result[key] = _hydrate_signatory(row)
    except Exception:
        pass

    _signatories_cache = (now_mono + _SIGNATORIES_CACHE_TTL_SECONDS, {k: dict(v) for k, v in result.items()})
    return result


def parse_request_types(raw: str | list[str] | None) -> list[str]:
    """Parses a comma-separated string or list into deduplicated canonical request types."""
    if not raw:
        return []
    items = raw if isinstance(raw, list) else [raw]
    found: set[str] = set()
    for item in items:
        for part in str(item or "").split(","):
            canon = _REQUEST_TYPE_CANONICAL.get(part.strip().lower())
            if canon:
                found.add(canon)
    return [t for t in VALID_REQUEST_TYPES if t in found]


def format_request_type_display(request_type: str | None, request_type_other: str | None = None) -> str:
    """Formats single or multiple request types, expanding 'Others' when specified."""
    types = parse_request_types(request_type)
    other = str(request_type_other or "").strip()
    if not types:
        return str(request_type or "").strip()
    return ", ".join(f"Others ({other})" if (t == "Others" and other) else t for t in types)


def calculate_time_duration(
    date_start_str: str,
    date_finish_str: str,
    time_start_str: str | None,
    time_finish_str: str | None,
) -> str | None:
    """
    Auto-calculates 'Time Duration of Project' when time_start and time_finish are provided.
    Returns None if either time is omitted.
    """
    if not time_start_str or not time_finish_str:
        return None
    ts = time_start_str.strip()
    tf = time_finish_str.strip()
    if not ts or not tf:
        return None

    try:
        d_start = date.fromisoformat(date_start_str)
        d_finish = date.fromisoformat(date_finish_str)
        t_start = datetime.strptime(ts[:5], "%H:%M").time()
        t_finish = datetime.strptime(tf[:5], "%H:%M").time()
    except ValueError:
        return None

    start_minutes = t_start.hour * 60 + t_start.minute
    finish_minutes = t_finish.hour * 60 + t_finish.minute

    def fmt_minutes(total_mins: int) -> str:
        hrs, mins = divmod(total_mins, 60)
        parts: list[str] = []
        if hrs:
            parts.append(f"{hrs} {'hr' if hrs == 1 else 'hrs'}")
        if mins:
            parts.append(f"{mins} {'min' if mins == 1 else 'mins'}")
        return " ".join(parts) if parts else "0 mins"

    if d_start == d_finish:
        if finish_minutes <= start_minutes:
            return None
        return fmt_minutes(finish_minutes - start_minutes)

    day_span = (d_finish - d_start).days + 1
    if finish_minutes > start_minutes:
        daily = fmt_minutes(finish_minutes - start_minutes)
        return f"{day_span} days ({daily}/day)"
    total_dt_start = datetime.combine(d_start, t_start)
    total_dt_finish = datetime.combine(d_finish, t_finish)
    total_mins = max(0, int((total_dt_finish - total_dt_start).total_seconds() // 60))
    return f"{day_span} days ({fmt_minutes(total_mins)} total)"


def generate_next_tracking_code(db: DBConnection) -> str:
    """
    Generates the next sequential tracking code for the current year, e.g. WR-2026-001.
    Uses a single-row ordered lookup instead of scanning every work request.
    """
    year = datetime.now().year
    prefix = f"WR-{year}-"
    row = db.fetch_one(
        """
        SELECT tracking_code
        FROM work_requests
        WHERE tracking_code LIKE %s
        ORDER BY LENGTH(tracking_code) DESC, tracking_code DESC
        LIMIT 1
        """,
        (f"{prefix}%",),
    )
    max_seq = 0
    if row:
        code = str(row.get("tracking_code") or "")
        tail = code[len(prefix):]
        if tail.isdigit():
            max_seq = int(tail)
    return f"{prefix}{max_seq + 1:03d}"


def find_auto_matched_personnel(
    db: DBConnection,
    request_type: str,
    request_type_other: str | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """
    Returns ACTIVE maintenance personnel whose specializations match any selected
    `request_type` (or custom `request_type_other` items when 'Others' is selected).
    Prioritizes available personnel (zero active `in_progress` jobs). If fewer available
    workers exist than `limit` (e.g. all matching workers are busy), randomly selects the
    remaining slots from busy matching personnel.
    """
    rows = db.fetch_all(
        """
        SELECT
            p.id, p.sort_order, p.first_name, p.middle_name, p.last_name,
            p.phone_number, p.specializations, p.status,
            SUM(CASE WHEN w.status = 'in_progress' THEN 1 ELSE 0 END) AS active_jobs
        FROM maintenance_personnel p
        LEFT JOIN work_request_assignments a ON a.personnel_id = p.id
        LEFT JOIN work_requests w ON w.id = a.work_request_id
        WHERE p.status = 'active'
        GROUP BY p.id, p.sort_order, p.first_name, p.middle_name, p.last_name,
                 p.phone_number, p.specializations, p.status
        ORDER BY p.sort_order ASC, p.last_name ASC, p.first_name ASC
        """
    )
    targets = {t.lower() for t in parse_request_types(request_type)}
    if request_type_other and request_type_other.strip():
        for part in request_type_other.split(","):
            cleaned = part.strip().lower()
            if cleaned:
                targets.add(cleaned)

    available: list[dict[str, Any]] = []
    busy: list[dict[str, Any]] = []
    for row in rows:
        specs = parse_json_list(row.get("specializations"))
        spec_lowers = {s.strip().lower() for s in specs}
        if targets & spec_lowers:
            row["specializations"] = specs
            row["active_jobs"] = int(row.get("active_jobs") or 0)
            row["display_name"] = format_person_name(row.get("first_name"), row.get("middle_name"), row.get("last_name"))
            if row["active_jobs"] == 0:
                available.append(row)
            else:
                busy.append(row)

    if busy:
        random.shuffle(busy)

    ordered = available + busy
    if limit is not None and limit > 0:
        return ordered[:limit]
    return ordered


def fetch_assignments_for_requests(
    db: DBConnection,
    request_ids: list[str],
    include_phone: bool = False,
) -> dict[str, list[dict[str, Any]]]:
    if not request_ids:
        return {}
    placeholders = ", ".join(["%s"] * len(request_ids))
    rows = db.fetch_all(
        f"""
        SELECT
            a.work_request_id,
            a.personnel_id,
            a.is_auto_matched,
            a.assigned_at,
            a.notified_at,
            p.sort_order,
            p.first_name,
            p.middle_name,
            p.last_name,
            p.phone_number,
            p.specializations,
            p.status AS personnel_status
        FROM work_request_assignments a
        JOIN maintenance_personnel p ON p.id = a.personnel_id
        WHERE a.work_request_id IN ({placeholders})
        ORDER BY p.sort_order ASC, p.last_name ASC, p.first_name ASC
        """,
        request_ids,
    )
    grouped: dict[str, list[dict[str, Any]]] = {rid: [] for rid in request_ids}
    for row in rows:
        item: dict[str, Any] = {
            "id": row["personnel_id"],
            "sort_order": row["sort_order"],
            "first_name": row["first_name"],
            "middle_name": row.get("middle_name"),
            "last_name": row["last_name"],
            "display_name": format_person_name(row.get("first_name"), row.get("middle_name"), row.get("last_name")),
            "specializations": parse_json_list(row.get("specializations")),
            "status": row["personnel_status"],
            "is_auto_matched": parse_bool(row.get("is_auto_matched")),
            "assigned_at": row.get("assigned_at"),
            "notified_at": row.get("notified_at"),
        }
        if include_phone:
            item["phone_number"] = row["phone_number"]
        grouped.setdefault(row["work_request_id"], []).append(item)
    return grouped


def format_work_request_row(
    row: dict[str, Any],
    assigned_personnel: list[dict[str, Any]] | None = None,
    public_view: bool = False,
) -> dict[str, Any]:
    """Formats a work_requests row consistently and enforces public privacy rules."""
    requester_display = format_person_name(
        row.get("requester_first_name"),
        row.get("requester_middle_name"),
        row.get("requester_last_name"),
    )
    out: dict[str, Any] = {
        "id": row["id"],
        "tracking_code": row["tracking_code"],
        "requesting_office": row["requesting_office"],
        "requester_first_name": row.get("requester_first_name"),
        "requester_middle_name": row.get("requester_middle_name"),
        "requester_last_name": row.get("requester_last_name"),
        "requested_by": requester_display,
        "request_type": row["request_type"],
        "request_types": parse_request_types(row.get("request_type")),
        "request_type_other": row.get("request_type_other"),
        "location": row["location"],
        "description_of_work": row["description_of_work"],
        "date_start": row["date_start"],
        "date_finish": row["date_finish"],
        "time_start": row.get("time_start"),
        "time_finish": row.get("time_finish"),
        "time_duration": row.get("time_duration"),
        "personnel_needed": row.get("personnel_needed"),
        "photo_url": row["photo_url"],
        "status": row["status"],
        "materials_availability": row.get("materials_availability"),
        "recommending_approval": parse_bool(row.get("recommending_approval")),
        "recommending_approved_at": row.get("recommending_approved_at"),
        "campus_director_approval": parse_bool(row.get("campus_director_approval")),
        "campus_director_approved_at": row.get("campus_director_approved_at"),
        "rejection_reason": row.get("rejection_reason"),
        "completion_remarks": row.get("completion_remarks"),
        "completion_photo_url": row.get("completion_photo_url"),
        "completed_by_name": row.get("completed_by_name"),
        "dispatched_at": row.get("dispatched_at"),
        "completed_at": row.get("completed_at"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }

    if public_view:
        out["hold_note"] = row.get("admin_notes") if row["status"] == "on_hold" else None
        safe_staff = [
            {
                "first_name": p["first_name"],
                "middle_name": p.get("middle_name"),
                "last_name": p["last_name"],
                "display_name": p["display_name"],
                "specializations": p.get("specializations", []),
            }
            for p in (assigned_personnel or [])
        ]
        out["assigned_personnel"] = safe_staff if row["status"] in ("in_progress", "on_hold", "completed") else []
    else:
        out["admin_notes"] = row.get("admin_notes")
        out["assigned_personnel"] = assigned_personnel or []

    return out


def _format_sms_date(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return "N/A"
    try:
        dt = date.fromisoformat(text[:10])
        return dt.strftime("%b %d, %Y").replace(" 0", " ")
    except ValueError:
        return text


def _format_sms_time(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        tm = datetime.strptime(text[:5], "%H:%M")
        return tm.strftime("%I:%M %p").lstrip("0")
    except ValueError:
        return text


def build_dispatch_sms(work_request: dict[str, Any], personnel_name: str) -> str:
    req_type = format_request_type_display(
        work_request.get("request_type"), work_request.get("request_type_other")
    )
    d_start = _format_sms_date(work_request.get("date_start"))
    d_finish = _format_sms_date(work_request.get("date_finish"))
    date_part = d_start if d_start == d_finish else f"{d_start} - {d_finish}"

    t_start = _format_sms_time(work_request.get("time_start"))
    t_finish = _format_sms_time(work_request.get("time_finish"))
    if t_start and t_finish:
        schedule = f"{date_part} | {t_start} - {t_finish}"
    elif t_start:
        schedule = f"{date_part} | {t_start}"
    else:
        schedule = f"{date_part} | Time not specified"

    raw_desc = " ".join(str(work_request.get("description_of_work") or "").split())
    desc = (raw_desc[:177] + "...") if len(raw_desc) > 180 else (raw_desc or "N/A")

    return (
        "EVSU-OC MESO Work Assignment\n\n"
        f"Tracking Code: {work_request['tracking_code']}\n"
        f"Work Type: {req_type}\n"
        f"Location: {work_request['location']}\n"
        f"Description: {desc}\n"
        f"Schedule: {schedule}\n\n"
        "Open CampusCare Personnel Portal to view details and mark completed."
    )
