# CampusCare V2 — Engineering & Agent Guidelines (`AGENTS.md`)

This file defines the mandatory engineering principles, architecture rules, and scope guardrails for **CampusCare V2 (EVSU-OC MESO Work Request System)**. Every contributor and AI agent working on this repository must follow these rules strictly.

---

## 1. Strict Scope Guardrails (YAGNI & Zero Unrequested Features)

- **Build ONLY what is explicitly requested.** Never add unrequested screens, settings, tabs, buttons, background jobs, or speculative abstractions.
- **In Scope:** Public Work Request Form (`/`), Public Status Tracker (`/track`), MESO Admin Dashboard (`/admin`), Maintenance Personnel Portal (`/personnel`), Specialization-based Auto-Matching, Mailjet/SMTP Admin Alerts, Android SMS Gateway (Cloud/Local, SIM 2), Printable Official Form & Summary Reports, CSV Exports, and SSE live Admin updates.
- **Out of Scope (NEVER BUILD):** Reporter accounts/logins, Reporter Gmail/OTP, Supply Office, Budget Office, Inventory/Stockroom, Asset Registry, or Warranty Tracking.
- **Portal Isolation:** Keep `/`, `/personnel`, and `/admin` completely separated — never add cross-portal redirect links or buttons.

---

## 2. Core Engineering Principles

### KISS — Keep It Simple, Stupid
- Prefer straightforward, readable code over clever indirection.
- Keep the FastAPI monolith + Bootstrap 5 / Vanilla ES6 frontend lean and dependency-minimal; do not introduce frameworks, ORMs, or build chains when stdlib or existing modules solve the problem cleanly.

### DRY — Don't Repeat Yourself
- Maintain a single source of truth for validation, sanitization, OTP verification, auth session issuance, formatting, and UI widgets (`backend/security.py`, `backend/schemas.py`, `backend/services/`, `frontend/assets/js/api.js`).
- When two portals share behavior (e.g., 6-box OTP entry, password visibility toggles, name/date/duration formatting, clipboard copy), centralize it once in a shared module.

### YAGNI — You Aren't Gonna Need It
- Do not build generic plugin layers, unused config switches, speculative DB columns, or dead code paths "for later."
- Delete unused imports, obsolete helpers, and dead branches immediately.

### Rule of Three
- Tolerate small duplication once; on the **third** occurrence (or when two security/business-critical paths must never diverge, such as OTP verification or session issuance), extract a clean, well-named shared helper.

---

## 3. Design & Modularity Principles

### Separation of Concerns (SoC)
- **`backend/config.py`:** Environment loading and immutable domain constants only.
- **`backend/database.py`:** Connection pooling, DB adapter abstraction (PostgreSQL/SQLite), and shared record formatting helpers only — zero HTTP or business workflow logic.
- **`backend/schemas.py`:** Request validation and input sanitization/capitalization only.
- **`backend/security.py`:** Password hashing, OTP hashing, JWT tokens, cookies, and FastAPI auth dependencies only.
- **`backend/services/`:** Focused domain & external integration services (`workflow.py`, `storage.py`, `email_service.py`, `sms_service.py`, `events.py`) — no FastAPI router definitions.
- **`backend/routers/`:** Thin HTTP controllers (`public.py`, `admin.py`, `personnel.py`) delegating domain logic to services.
- **`frontend/assets/js/api.js`:** Shared API client, formatting, sanitization, and reusable UI helpers; page scripts (`admin.js`, `personnel.js`, `request-form.js`, `tracker.js`) handle page-specific view wiring only.

### Principle of Least Astonishment (PoLA)
- Endpoints, status codes, field names, and UI controls must behave exactly as a user or maintainer expects:
  - Atomic names (`first_name`, `middle_name`, `last_name`) everywhere — never collapse names into a single `full_name` column or single input field.
  - Missing required inputs highlight directly in red (`is-invalid`) without noisy redundant banners.
  - Phone number fields always display a fixed `+63` left prefix with a 10-digit max (`9XXXXXXXXX`) input.
  - Default `Availability of Materials` is always `Not Applicable`.
  - Never expose raw OTPs in logs or UI (mask as `******`), and never expose personnel phone numbers on `/track`.

---

## 4. SOLID Principles

- **S — Single Responsibility Principle (SRP):** Every module, function, and service owns one clear job. Avoid god-functions that mix HTTP parsing, raw SQL orchestration, external API calls, and response shaping in one unsegmented block.
- **O — Open-Closed Principle (OCP):** Extend behavior through configuration, lookup tables, and strategy dispatch (e.g., email providers Mailjet/SMTP/Simulated, SMS payload formats `standard`/`legacy`/`simple`, SSE event types) rather than sprawling `if/elif` chains scattered across routers.
- **L — Liskov Substitution Principle (LSP):** Interchangeable adapters (PostgreSQL vs. SQLite `DBConnection`, Supabase Storage vs. local fallback storage, Mailjet vs. SMTP email dispatch) must honor identical method contracts, return shapes, and error semantics.
- **I — Interface Segregation Principle (ISP):** Keep Pydantic schemas and service functions narrow and purpose-built (`ActivateRequestOTP`, `PersonnelMaterialsUpdateRequest`, `WorkRequestRejectRequest`) so callers never depend on fields or parameters they do not use.
- **D — Dependency Inversion Principle (DIP):** Routers depend on service interfaces and FastAPI `Depends(...)` auth/config abstractions rather than instantiating low-level `httpx`, `smtplib`, or `psycopg` drivers directly.

---

## 5. Architecture & Reliability Principles

- **Loose Coupling:** Communicate across portals and subsystems via clean service boundaries and the in-memory SSE event bus (`backend/services/events.py`) rather than tightly wiring routers to each other.
- **High Cohesion:** Group closely related logic together (e.g., all OTP issuance/verification/lockout mechanics in dedicated helpers; all tracking code & auto-matching rules in `backend/services/workflow.py`).
- **Fail Fast:**
  - Validate inputs, state transitions, permissions, and file signatures at the boundary (Pydantic schemas + early guard clauses) before doing DB writes or network calls.
  - Check provider response bodies (e.g., Mailjet `Messages[0].Status`, HTTP `2xx`) and surface clear, actionable HTTP error codes (`400`, `401`, `403`, `404`, `422`, `429`, `502`) immediately.
  - Never swallow errors silently on critical write paths; keep non-critical background alerts isolated in `BackgroundTasks` so core user actions never crash.
- **Boy Scout Rule:** Leave every touched file cleaner than you found it — remove dead code, tighten duplicated logic, fix stale cache-busting versions (`?v=2.xx`), and verify syntax/tests before finishing.

---

## 6. UI Copy & Visual Minimalism (No Filler Text)

- **No filler subtitles:** Do not add subtitles, taglines, or descriptive sentences beneath page headings, section headers, or modal titles.
- **Let labels speak for themselves:** Use clear, self-explanatory headings, field labels, button text, and placeholders instead of extra prose or `.form-text` helper paragraphs.
- **Keep instructions out of the main layout:** Do not clutter forms, dashboards, drawers, or login cards with instructional paragraphs or multi-sentence guidance blocks.
- **No redundant onboarding notes:** Avoid "How it works", "First time here?", or "Enter your ... to ..." onboarding blurbs when the form fields and button labels already make the action obvious.
- **Keep only actionable dynamic feedback:** Preserve concise error messages, status badges, and essential contextual info (e.g., OTP target email/phone, attempt limit, expiry timer, rejection reason, completion remarks).

---

## 7. Project Conventions Checklist

1. **Performance:** Keep Admin and Work Request actions `< 2s` (use `get_db(readonly=True)` for read-only queries, bulk `INSERT`s, `UPDATE ... RETURNING *`, persistent HTTP keep-alive clients, and SSE instead of polling).
2. **Database Migrations:** Any change to `schema.sql` MUST include a corresponding numbered SQL script in `migrations/`.
3. **Branding & Mobile UX:** Primary color is `#800000` (hover `#600000`). Keep Reporter and Personnel interfaces responsive and non-tech-savvy friendly.
4. **Secret Hygiene:** Never commit `.env` or print credentials, passwords, or service role keys.
5. **Verification:** Always verify modified Python files (`python3 -m py_compile`), JS files (`node --check`), and affected API flows in an isolated SQLite test DB before concluding a change.
