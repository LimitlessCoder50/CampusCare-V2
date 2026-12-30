-- =============================================================================
-- CampusCare V2 — EVSU-OC MESO Work Request System
-- Supabase PostgreSQL Database Schema (schema.sql)
-- =============================================================================
-- Run this script in the Supabase SQL Editor.
-- It creates all required tables, constraints, indexes, triggers, storage
-- bucket configuration, and initial seed records for MESO Admin and the
-- 13 EVSU-OC MESO Maintenance Personnel slots.
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- -----------------------------------------------------------------------------
-- 1. Utility Trigger Function for updated_at timestamps
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- -----------------------------------------------------------------------------
-- 2. MESO Admin Users
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS admin_users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    first_name TEXT NOT NULL,
    middle_name TEXT,
    last_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'meso_admin',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    must_complete_setup BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

DROP TRIGGER IF EXISTS trg_admin_users_updated_at ON admin_users;
CREATE TRIGGER trg_admin_users_updated_at
    BEFORE UPDATE ON admin_users
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- -----------------------------------------------------------------------------
-- 2b. Admin Password Reset OTPs (Sent via Gmail / Mailjet / SMTP, max 3 retries)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS admin_otps (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    admin_id UUID NOT NULL REFERENCES admin_users(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT 'password_reset'
        CHECK (purpose IN ('password_reset', 'email_change')),
    otp_hash TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    consumed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_admin_otps_lookup
    ON admin_otps(admin_id, purpose, created_at DESC);

-- -----------------------------------------------------------------------------
-- 3. Maintenance Personnel Directory (EVSU-OC MESO Staff)
--    Status starts as 'pending_activation' when created by Admin.
--    Specializations are Admin-managed (strictly read-only for Personnel).
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS maintenance_personnel (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    sort_order INTEGER NOT NULL DEFAULT 100,
    first_name TEXT NOT NULL,
    middle_name TEXT,
    last_name TEXT NOT NULL,
    phone_number TEXT NOT NULL UNIQUE,
    specializations JSONB NOT NULL DEFAULT '[]'::jsonb,
    status TEXT NOT NULL DEFAULT 'pending_activation'
        CHECK (status IN ('pending_activation', 'active', 'inactive')),
    password_hash TEXT,
    activated_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_personnel_status ON maintenance_personnel(status);
CREATE INDEX IF NOT EXISTS idx_personnel_sort_order ON maintenance_personnel(sort_order, last_name, first_name);
CREATE INDEX IF NOT EXISTS idx_personnel_specializations ON maintenance_personnel USING GIN (specializations);

DROP TRIGGER IF EXISTS trg_maintenance_personnel_updated_at ON maintenance_personnel;
CREATE TRIGGER trg_maintenance_personnel_updated_at
    BEFORE UPDATE ON maintenance_personnel
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- -----------------------------------------------------------------------------
-- 4. One-Time SMS OTP Records for Personnel Account Activation
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS personnel_otps (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    personnel_id UUID NOT NULL REFERENCES maintenance_personnel(id) ON DELETE CASCADE,
    phone_number TEXT NOT NULL,
    otp_hash TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    verified_at TIMESTAMPTZ,
    consumed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_personnel_otps_lookup
    ON personnel_otps(personnel_id, created_at DESC);

-- -----------------------------------------------------------------------------
-- 5. Work Requests (Modeled directly after Official EVSU-OC MESO Form)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS work_requests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tracking_code TEXT NOT NULL UNIQUE,

    -- Reporter-submitted fields (Public Form)
    requesting_office TEXT NOT NULL,
    requester_first_name TEXT NOT NULL,
    requester_middle_name TEXT,
    requester_last_name TEXT NOT NULL,
    request_type TEXT NOT NULL
        CHECK (char_length(trim(request_type)) > 0),
    request_type_other TEXT,
    location TEXT NOT NULL,
    description_of_work TEXT NOT NULL,
    date_start DATE NOT NULL,
    date_finish DATE NOT NULL,
    time_start TEXT,
    time_finish TEXT,
    time_duration TEXT,
    personnel_needed INTEGER CHECK (personnel_needed IS NULL OR personnel_needed >= 1),
    photo_url TEXT NOT NULL,

    -- MESO Admin Triage & Official Signatory fields
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'in_progress', 'on_hold', 'completed', 'rejected')),
    materials_availability TEXT
        CHECK (materials_availability IS NULL OR materials_availability IN ('Available', 'Not Available', 'Not Applicable')),
    recommending_approval BOOLEAN NOT NULL DEFAULT FALSE,
    recommending_approved_at TIMESTAMPTZ,
    campus_director_approval BOOLEAN NOT NULL DEFAULT FALSE,
    campus_director_approved_at TIMESTAMPTZ,
    rejection_reason TEXT,
    admin_notes TEXT,

    -- Execution & Completion fields
    dispatched_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    completion_remarks TEXT,
    completion_photo_url TEXT,
    completed_by_name TEXT,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT chk_date_range CHECK (date_finish >= date_start)
);

CREATE INDEX IF NOT EXISTS idx_work_requests_status ON work_requests(status);
CREATE INDEX IF NOT EXISTS idx_work_requests_created_at ON work_requests(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_work_requests_tracking ON work_requests(tracking_code);
CREATE INDEX IF NOT EXISTS idx_work_requests_office ON work_requests(requesting_office);
CREATE INDEX IF NOT EXISTS idx_work_requests_type ON work_requests(request_type);

DROP TRIGGER IF EXISTS trg_work_requests_updated_at ON work_requests;
CREATE TRIGGER trg_work_requests_updated_at
    BEFORE UPDATE ON work_requests
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- -----------------------------------------------------------------------------
-- 6. Work Request <-> Personnel Assignments (Auto-Matched & Admin-Edited)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS work_request_assignments (
    work_request_id UUID NOT NULL REFERENCES work_requests(id) ON DELETE CASCADE,
    personnel_id UUID NOT NULL REFERENCES maintenance_personnel(id) ON DELETE CASCADE,
    is_auto_matched BOOLEAN NOT NULL DEFAULT FALSE,
    assigned_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    notified_at TIMESTAMPTZ,
    PRIMARY KEY (work_request_id, personnel_id)
);

CREATE INDEX IF NOT EXISTS idx_assignments_personnel
    ON work_request_assignments(personnel_id);

-- -----------------------------------------------------------------------------
-- 7. SMS Gateway Logs (OTPs & Job Dispatches)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sms_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    work_request_id UUID REFERENCES work_requests(id) ON DELETE SET NULL,
    personnel_id UUID REFERENCES maintenance_personnel(id) ON DELETE SET NULL,
    recipient_name TEXT,
    recipient_phone TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN ('otp', 'dispatch', 'test')),
    message_body TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('sent', 'failed', 'simulated')),
    gateway_status_code INTEGER,
    gateway_response TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_sms_logs_created_at ON sms_logs(created_at DESC);

-- -----------------------------------------------------------------------------
-- 8. Email Alert Logs (Admin Notifications on Pending Requests)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS email_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    work_request_id UUID REFERENCES work_requests(id) ON DELETE SET NULL,
    recipient_email TEXT NOT NULL,
    subject TEXT NOT NULL,
    provider TEXT NOT NULL CHECK (provider IN ('mailjet', 'smtp', 'simulated')),
    status TEXT NOT NULL CHECK (status IN ('sent', 'failed', 'simulated')),
    provider_response TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_email_logs_created_at ON email_logs(created_at DESC);

-- -----------------------------------------------------------------------------
-- 8b. Official Form Signatories (Recommending Approval & Approved By)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS official_signatories (
    role_key TEXT PRIMARY KEY
        CHECK (role_key IN ('recommending', 'approved_by')),
    prefix_title TEXT,
    first_name TEXT NOT NULL,
    middle_name TEXT,
    last_name TEXT NOT NULL,
    position_title TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

DROP TRIGGER IF EXISTS trg_official_signatories_updated_at ON official_signatories;
CREATE TRIGGER trg_official_signatories_updated_at
    BEFORE UPDATE ON official_signatories
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

INSERT INTO official_signatories (role_key, prefix_title, first_name, middle_name, last_name, position_title)
VALUES
    ('recommending', NULL,  'Jude',    'I.', 'Jabilles', 'Head, Maintenance and Engineering Services Office (MESO)'),
    ('approved_by',  'Dr.', 'Maricel', 'A.', 'Gomez',    'Campus Director, EVSU-Ormoc Campus')
ON CONFLICT (role_key) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 8b. Enable Row Level Security (RLS) on All Application Tables
--     The FastAPI backend uses a privileged PostgreSQL connection that bypasses
--     RLS. Enabling RLS with no anon policies blocks direct public REST access.
-- -----------------------------------------------------------------------------
ALTER TABLE public.admin_users              ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.admin_otps               ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.maintenance_personnel    ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.personnel_otps           ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.work_requests            ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.work_request_assignments ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sms_logs                 ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.email_logs               ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.official_signatories     ENABLE ROW LEVEL SECURITY;

-- -----------------------------------------------------------------------------
-- 9. Supabase Storage Bucket for Uploaded Request Photos
-- -----------------------------------------------------------------------------
INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
VALUES (
    'work-request-photos',
    'work-request-photos',
    TRUE,
    10485760,
    ARRAY['image/jpeg', 'image/png', 'image/webp', 'image/heic', 'image/heif', 'image/gif']
)
ON CONFLICT (id) DO NOTHING;

-- Allow public read of uploaded request photos (uploads are handled server-side via Service Role key)
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'storage'
          AND tablename = 'objects'
          AND policyname = 'Public read work request photos'
    ) THEN
        CREATE POLICY "Public read work request photos"
            ON storage.objects FOR SELECT
            USING (bucket_id = 'work-request-photos');
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- 10. Pre-Seed 13 EVSU-OC MESO Personnel Slots
--     Replace placeholder first_name, middle_name, last_name, and phone_number values with the exact
--     13 EVSU-OC MESO staff names from the campus roster (or edit them inside
--     the Admin Dashboard -> Maintenance Personnel Directory).
--     NOTE: The backend startup seeder also creates the default MESO Admin
--     account with a live bcrypt hash from .env (ADMIN_DEFAULT_EMAIL/PASSWORD).
-- -----------------------------------------------------------------------------
INSERT INTO maintenance_personnel (sort_order, first_name, middle_name, last_name, phone_number, specializations, status)
VALUES
    (1,  'MESO', NULL, 'Personnel 01', '09170000001', '["Electrical"]'::jsonb, 'pending_activation'),
    (2,  'MESO', NULL, 'Personnel 02', '09170000002', '["Electrical", "Repair and Maintenance"]'::jsonb, 'pending_activation'),
    (3,  'MESO', NULL, 'Personnel 03', '09170000003', '["Electrical"]'::jsonb, 'pending_activation'),
    (4,  'MESO', NULL, 'Personnel 04', '09170000004', '["Plumbing"]'::jsonb, 'pending_activation'),
    (5,  'MESO', NULL, 'Personnel 05', '09170000005', '["Plumbing", "Repair and Maintenance"]'::jsonb, 'pending_activation'),
    (6,  'MESO', NULL, 'Personnel 06', '09170000006', '["Plumbing"]'::jsonb, 'pending_activation'),
    (7,  'MESO', NULL, 'Personnel 07', '09170000007', '["Repair and Maintenance"]'::jsonb, 'pending_activation'),
    (8,  'MESO', NULL, 'Personnel 08', '09170000008', '["Repair and Maintenance"]'::jsonb, 'pending_activation'),
    (9,  'MESO', NULL, 'Personnel 09', '09170000009', '["Repair and Maintenance", "Electrical"]'::jsonb, 'pending_activation'),
    (10, 'MESO', NULL, 'Personnel 10', '09170000010', '["Repair and Maintenance", "Plumbing"]'::jsonb, 'pending_activation'),
    (11, 'MESO', NULL, 'Personnel 11', '09170000011', '["Others", "Repair and Maintenance"]'::jsonb, 'pending_activation'),
    (12, 'MESO', NULL, 'Personnel 12', '09170000012', '["Others"]'::jsonb, 'pending_activation'),
    (13, 'MESO', NULL, 'Personnel 13', '09170000013', '["Others", "Electrical"]'::jsonb, 'pending_activation')
ON CONFLICT (phone_number) DO NOTHING;
