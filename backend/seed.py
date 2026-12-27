from __future__ import annotations

import logging
import uuid
from datetime import date, timedelta

from backend.config import UPLOADS_DIR, settings
from backend.database import get_db, utc_now_iso
from backend.security import hash_password

logger = logging.getLogger("campuscare.seed")

# 13 Pre-Seeded EVSU-OC MESO Maintenance Personnel slots (atomic first/middle/last names).
# Replace placeholder names/numbers via the Admin Maintenance Personnel Directory or schema.sql.
SEED_PERSONNEL = [
    (1,  "MESO", None, "Personnel 01", "09170000001", ["Electrical"]),
    (2,  "MESO", None, "Personnel 02", "09170000002", ["Electrical", "Repair and Maintenance"]),
    (3,  "MESO", None, "Personnel 03", "09170000003", ["Electrical"]),
    (4,  "MESO", None, "Personnel 04", "09170000004", ["Plumbing"]),
    (5,  "MESO", None, "Personnel 05", "09170000005", ["Plumbing", "Repair and Maintenance"]),
    (6,  "MESO", None, "Personnel 06", "09170000006", ["Plumbing"]),
    (7,  "MESO", None, "Personnel 07", "09170000007", ["Repair and Maintenance"]),
    (8,  "MESO", None, "Personnel 08", "09170000008", ["Repair and Maintenance"]),
    (9,  "MESO", None, "Personnel 09", "09170000009", ["Repair and Maintenance", "Electrical"]),
    (10, "MESO", None, "Personnel 10", "09170000010", ["Repair and Maintenance", "Plumbing"]),
    (11, "MESO", None, "Personnel 11", "09170000011", ["Others", "Repair and Maintenance"]),
    (12, "MESO", None, "Personnel 12", "09170000012", ["Others"]),
    (13, "MESO", None, "Personnel 13", "09170000013", ["Others", "Electrical"]),
]

import struct
import zlib


def _make_demo_png_bytes(width: int = 480, height: int = 300) -> bytes:
    """Generates a clean institutional architectural sample site photo PNG using pure stdlib."""
    rows = bytearray()
    for y in range(height):
        rows.append(0)  # PNG filter type 0
        for x in range(width):
            # Subtle blueprint-style grid with EVSU maroon header stripe & central inspection frame
            if y < 44:
                r, g, b = 122, 18, 36  # EVSU maroon banner
            elif 44 <= y < 48:
                r, g, b = 184, 134, 11  # EVSU gold accent rule
            elif 72 <= y <= 248 and 48 <= x <= 432:
                # Inner photo card area representing a tiled campus facility wall / fixture
                if (x in (48, 49, 431, 432)) or (y in (72, 73, 247, 248)):
                    r, g, b = 180, 190, 204
                elif (x - 48) % 48 == 0 or (y - 72) % 44 == 0:
                    r, g, b = 224, 230, 238
                elif 120 <= y <= 198 and 180 <= x <= 300:
                    # Stylized wall fixture / breaker box silhouette
                    if (x in (180, 181, 299, 300)) or (y in (120, 121, 197, 198)):
                        r, g, b = 82, 93, 109
                    elif 144 <= y <= 174 and 216 <= x <= 264:
                        r, g, b = 122, 18, 36
                    else:
                        r, g, b = 212, 220, 230
                else:
                    r, g, b = 244, 246, 250
            else:
                r, g, b = 235, 239, 245
            rows.extend((r, g, b))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack("!IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(rows), level=6)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _ensure_demo_photo(filename: str) -> str:
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    path = UPLOADS_DIR / filename
    if not path.exists() or path.stat().st_size < 500:
        path.write_bytes(_make_demo_png_bytes())
    return f"/uploads/{filename}"


def seed_initial_data() -> None:
    """
    Idempotently seeds:
    1. Default MESO Admin account (from .env).
    2. 13 EVSU-OC MESO Maintenance Personnel slots (when table is empty).
    3. Sample demo work requests ONLY in local SQLite development mode when empty.
    """
    now = utc_now_iso()

    with get_db() as db:
        # 1. Seed default MESO Super Admin
        existing_admin = db.fetch_one(
            "SELECT id FROM admin_users WHERE email = %s",
            (settings.ADMIN_DEFAULT_EMAIL,),
        )
        if not existing_admin:
            db.execute(
                """
                INSERT INTO admin_users (
                    id, first_name, middle_name, last_name, email,
                    password_hash, role, is_active, must_complete_setup, created_at, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, 'super_admin', %s, %s, %s, %s)
                """,
                (
                    str(uuid.uuid4()),
                    settings.ADMIN_DEFAULT_FIRST_NAME,
                    settings.ADMIN_DEFAULT_MIDDLE_NAME,
                    settings.ADMIN_DEFAULT_LAST_NAME,
                    settings.ADMIN_DEFAULT_EMAIL,
                    hash_password(settings.ADMIN_DEFAULT_PASSWORD),
                    True,
                    False,
                    now,
                    now,
                ),
            )
            logger.info("Seeded default MESO Super Admin account: %s", settings.ADMIN_DEFAULT_EMAIL)

        # Ensure at least one active admin is promoted to super_admin
        has_super = db.fetch_one("SELECT id FROM admin_users WHERE role = 'super_admin' LIMIT 1")
        if not has_super:
            earliest = db.fetch_one(
                "SELECT id FROM admin_users WHERE is_active = TRUE ORDER BY created_at ASC LIMIT 1"
            )
            if earliest:
                db.execute(
                    "UPDATE admin_users SET role = 'super_admin', updated_at = %s WHERE id = %s",
                    (now, earliest["id"]),
                )

        # 1b. Seed default Official Form Signatories if missing
        default_signatories = [
            ("recommending", None, "Jude", "I.", "Jabilles", "Head, Maintenance and Engineering Services Office (MESO)"),
            ("approved_by", "Dr.", "Maricel", "A.", "Gomez", "Campus Director, EVSU-Ormoc Campus"),
        ]
        for role_key, prefix_title, first_name, middle_name, last_name, position_title in default_signatories:
            if not db.fetch_one("SELECT role_key FROM official_signatories WHERE role_key = %s", (role_key,)):
                db.execute(
                    """
                    INSERT INTO official_signatories (
                        role_key, prefix_title, first_name, middle_name, last_name, position_title, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (role_key, prefix_title, first_name, middle_name, last_name, position_title, now),
                )

        # 2. Seed 13 EVSU-OC MESO Personnel if directory is empty
        count_row = db.fetch_one("SELECT COUNT(*) AS cnt FROM maintenance_personnel")
        personnel_count = int(count_row["cnt"]) if count_row else 0
        seeded_personnel_ids: dict[int, str] = {}

        if personnel_count == 0:
            demo_pw_hash = hash_password("Meso@2026!") if (not settings.is_postgres and not settings.is_production) else None
            for sort_order, first_name, middle_name, last_name, phone, specs in SEED_PERSONNEL:
                pid = str(uuid.uuid4())
                seeded_personnel_ids[sort_order] = pid
                is_demo_active = (not settings.is_postgres and not settings.is_production and sort_order <= 8)
                p_status = "active" if is_demo_active else "pending_activation"
                p_hash = demo_pw_hash if is_demo_active else None
                p_act = now if is_demo_active else None
                db.execute(
                    """
                    INSERT INTO maintenance_personnel (
                        id, sort_order, first_name, middle_name, last_name, phone_number, specializations,
                        status, password_hash, activated_at, created_at, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (pid, sort_order, first_name, middle_name, last_name, phone, specs, p_status, p_hash, p_act, now, now),
                )
            logger.info("Seeded 13 EVSU-OC MESO maintenance personnel records.")

        # 3. Seed realistic EVSU-OC sample tickets ONLY in local SQLite dev demo when empty
        if not settings.is_postgres and not settings.is_production:
            wr_count_row = db.fetch_one("SELECT COUNT(*) AS cnt FROM work_requests")
            if wr_count_row and int(wr_count_row["cnt"]) == 0:
                if not seeded_personnel_ids:
                    rows = db.fetch_all("SELECT id, sort_order FROM maintenance_personnel ORDER BY sort_order ASC")
                    seeded_personnel_ids = {int(r["sort_order"]): r["id"] for r in rows}

                today = date.today()
                year = today.year
                sample_photo = _ensure_demo_photo("demo_evsu_sample.png")

                # Ticket 1: Pending (Electrical)
                wr1_id = str(uuid.uuid4())
                db.execute(
                    """
                    INSERT INTO work_requests (
                        id, tracking_code, requesting_office,
                        requester_first_name, requester_middle_name, requester_last_name,
                        request_type, request_type_other, location, description_of_work,
                        date_start, date_finish, time_start, time_finish,
                        time_duration, personnel_needed, photo_url, status,
                        recommending_approval, campus_director_approval, created_at, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'pending', %s, %s, %s, %s)
                    """,
                    (
                        wr1_id,
                        f"WR-{year}-001",
                        "College of Engineering & Technology (IT Dept.)",
                        "Marco",
                        "L.",
                        "Villanueva",
                        "Electrical",
                        None,
                        "IT Building, Computer Laboratory 2",
                        "Two ceiling fluorescent fixtures flickering and one convenience outlet near workstation row B has no power.",
                        today.isoformat(),
                        (today + timedelta(days=1)).isoformat(),
                        "08:30",
                        "11:30",
                        "2 days (3 hrs/day)",
                        2,
                        sample_photo,
                        False,
                        False,
                        now,
                        now,
                    ),
                )
                for slot in (1, 2, 3):
                    if slot in seeded_personnel_ids:
                        db.execute(
                            """
                            INSERT INTO work_request_assignments (work_request_id, personnel_id, is_auto_matched, assigned_at)
                            VALUES (%s, %s, %s, %s)
                            """,
                            (wr1_id, seeded_personnel_ids[slot], True, now),
                        )

                # Ticket 2: In Progress (Plumbing)
                wr2_id = str(uuid.uuid4())
                db.execute(
                    """
                    INSERT INTO work_requests (
                        id, tracking_code, requesting_office,
                        requester_first_name, requester_middle_name, requester_last_name,
                        request_type, request_type_other, location, description_of_work,
                        date_start, date_finish, time_start, time_finish,
                        time_duration, personnel_needed, photo_url, status, materials_availability,
                        recommending_approval, recommending_approved_at,
                        campus_director_approval, campus_director_approved_at,
                        dispatched_at, created_at, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'in_progress', 'Available', %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        wr2_id,
                        f"WR-{year}-002",
                        "Office of Student Affairs and Services (OSAS)",
                        "Ma. Elena",
                        "R.",
                        "Santos",
                        "Plumbing",
                        None,
                        "Admin Building, Ground Floor Comfort Room",
                        "Leaking PVC supply elbow under the second lavatory sink causing water pooling on the tile floor.",
                        today.isoformat(),
                        today.isoformat(),
                        "09:00",
                        "12:00",
                        "3 hrs",
                        2,
                        sample_photo,
                        True,
                        now,
                        True,
                        now,
                        now,
                        now,
                        now,
                    ),
                )
                for slot in (4, 5):
                    if slot in seeded_personnel_ids:
                        db.execute(
                            """
                            INSERT INTO work_request_assignments (work_request_id, personnel_id, is_auto_matched, assigned_at, notified_at)
                            VALUES (%s, %s, %s, %s, %s)
                            """,
                            (wr2_id, seeded_personnel_ids[slot], True, now, now),
                        )

                # Ticket 3: Completed (Repair and Maintenance)
                wr3_id = str(uuid.uuid4())
                yesterday = today - timedelta(days=1)
                db.execute(
                    """
                    INSERT INTO work_requests (
                        id, tracking_code, requesting_office,
                        requester_first_name, requester_middle_name, requester_last_name,
                        request_type, request_type_other, location, description_of_work,
                        date_start, date_finish, time_start, time_finish,
                        time_duration, personnel_needed, photo_url, status, materials_availability,
                        recommending_approval, recommending_approved_at,
                        campus_director_approval, campus_director_approved_at,
                        dispatched_at, completed_at, completion_remarks, completed_by_name,
                        created_at, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'completed', 'Available', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        wr3_id,
                        f"WR-{year}-003",
                        "Campus Library",
                        "Clarissa",
                        "D.",
                        "Reyes",
                        "Repair and Maintenance",
                        None,
                        "Main Library, Reading Hall Entrance",
                        "Door closer arm detached from upper wooden jamb; double door swings freely without latching.",
                        yesterday.isoformat(),
                        yesterday.isoformat(),
                        "13:30",
                        "15:00",
                        "1 hr 30 mins",
                        2,
                        sample_photo,
                        True,
                        now,
                        True,
                        now,
                        now,
                        now,
                        "Replaced worn hinge screws, re-anchored hydraulic door closer arm, and tested latching tension.",
                        "Personnel 07 Maintenance",
                        now,
                        now,
                    ),
                )
                for slot in (7, 8):
                    if slot in seeded_personnel_ids:
                        db.execute(
                            """
                            INSERT INTO work_request_assignments (work_request_id, personnel_id, is_auto_matched, assigned_at, notified_at)
                            VALUES (%s, %s, %s, %s, %s)
                            """,
                            (wr3_id, seeded_personnel_ids[slot], True, now, now),
                        )
                logger.info("Seeded 3 sample EVSU-OC demo work requests for local SQLite preview.")
