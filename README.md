# CampusCare V2 — EVSU-OC MESO Work Request System

CampusCare V2 digitizes the official **Eastern Visayas State University – Ormoc Campus (EVSU-OC) Maintenance and Engineering Services Office (MESO) Work Request Form**.

## Core Capabilities (In Scope)
- **Public Work Request Form (`/`)** — Zero login, zero reporter email/OTP, mobile rear-camera capture (`accept="image/*" capture="environment"`), live auto-calculated project duration, instant Tracking Code (`WR-YYYY-NNN`), specialization-based personnel auto-matching (pre-selected without sending SMS yet), and non-blocking background Gmail/Email alert to MESO Admin.
- **Public Status Tracker (`/track`)** — Lookup by Tracking Code showing status progression, target schedule, signatory status, completion timestamp, remarks, or rejection reason without ever exposing personnel phone numbers.
- **MESO Admin Dashboard (`/admin`)** — Live KPIs, department/type/status breakdowns, CSV & printable summary exports, Work Request Triage Drawer (site photo inspection, editable auto-matched personnel checklist, materials availability, signatory toggles for **Jude I. Jabilles** and **Dr. Maricel A. Gomez**, Approve & Dispatch with Android SMS Gateway, Hold, Reject, Complete), Maintenance Personnel Directory CRUD (pre-seeded with 13 EVSU-OC MESO slots), and SMS & Email Gateway Logs.
- **Printable Official Form (`/admin/print-form.html?id=...`)** — `@media print` soft copy of the EVSU-OC MESO Work Request Form with EVSU seal & Bagong Pilipinas logo placeholders, printed checkboxes, 13-person grid, red notice line, signatory blocks, and optional Page 2 site photo attachment.
- **Maintenance Personnel Portal (`/personnel`)** — Mobile-friendly login and **One-Time SMS OTP Activation** flow (6-digit OTP, 5-minute expiry, 60-second resend cooldown, strong password policy, automatic login), strictly read-only specialization display, assigned `in_progress` job cards, and **Add Remark + Mark Completed** action.

## Quick Local Demo (Zero External Setup)

1. Install dependencies (if not already installed):
   ```bash
   pip install -r requirements.txt
   ```
2. Start the FastAPI monolith on `0.0.0.0:8000`:
   ```bash
   python3 -m backend.main
   ```
   When `DATABASE_URL` and `SUPABASE_*` are left blank, CampusCare V2 automatically runs in local demo mode using embedded SQLite (`backend/campuscare_demo.db`), local photo uploads (`backend/uploads/`), and simulated SMS/Email gateway logs (all visible in **Admin -> SMS & Email Logs** and server stdout).

### Separate Portal Access Links
Each role has its own direct URL with no cross-portal redirect links in the UI:
- **Public Work Request Form:** `http://localhost:8000/` (with `Track Request` at `http://localhost:8000/track`)
- **Maintenance Personnel Portal:** `http://localhost:8000/personnel`
- **MESO Admin Dashboard:** `http://localhost:8000/admin`

### Default Demo Credentials
- **MESO Admin (`/admin`):**
  - Email: `meso.admin@evsu.edu.ph`
  - Password: `Admin@2026!`
- **Maintenance Personnel (`/personnel`):**
  - Active demo accounts (Slots 1–8): e.g. `09170000001` or `09170000004` / Password: `Meso@2026!`
  - Pending OTP activation accounts (Slots 9–13): e.g. `09170000009` — click **Activate Account**, request the 6-digit OTP, read the simulated OTP from server logs or Admin -> SMS Logs, verify, and set a strong password.

## Connecting Supabase, Mailjet/SMTP & Local Android SMS Gateway

1. Open your Supabase project's **SQL Editor** and run [`schema.sql`](./schema.sql). This creates all tables, indexes, triggers, the `work-request-photos` Storage bucket, and the 13 EVSU-OC MESO personnel slots.
2. Copy `.env.example` to `.env` and set:
   - `DATABASE_URL` (Supabase PostgreSQL connection string)
   - `SUPABASE_URL` & `SUPABASE_SERVICE_ROLE_KEY` (for server-side photo upload to Supabase Storage)
   - `JWT_SECRET_KEY` (strong random secret)
   - `MAILJET_API_KEY` + `MAILJET_API_SECRET` (or `SMTP_HOST` / `SMTP_USERNAME` / `SMTP_PASSWORD` for Gmail App Password)
   - `SMS_GATEWAY_URL` + auth keys for your local LAN Android SMS Gateway app
3. Update the 13 seeded personnel names and mobile numbers directly in `schema.sql` or from **Admin Dashboard -> Maintenance Personnel Directory**.
