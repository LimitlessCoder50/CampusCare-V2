-- =============================================================================
-- CampusCare V2 — Wipe Transactional & Log Data (Preserve Admin & Personnel)
-- =============================================================================
-- Safe to run in the Supabase SQL Editor.
--
-- PRESERVED (NOT touched):
--   - public.admin_users
--   - public.maintenance_personnel
--
-- WIPED CLEAN:
--   - public.work_request_assignments
--   - public.work_requests
--   - public.sms_logs
--   - public.email_logs
--   - public.admin_otps
--   - public.personnel_otps
-- =============================================================================

BEGIN;

TRUNCATE TABLE
    public.work_request_assignments,
    public.sms_logs,
    public.email_logs,
    public.admin_otps,
    public.personnel_otps,
    public.work_requests
RESTART IDENTITY;

COMMIT;

-- Quick verification (optional — confirms accounts remain intact and tables are empty)
SELECT 'admin_users' AS table_name, COUNT(*) AS remaining_rows FROM public.admin_users
UNION ALL
SELECT 'maintenance_personnel', COUNT(*) FROM public.maintenance_personnel
UNION ALL
SELECT 'work_requests', COUNT(*) FROM public.work_requests
UNION ALL
SELECT 'work_request_assignments', COUNT(*) FROM public.work_request_assignments
UNION ALL
SELECT 'sms_logs', COUNT(*) FROM public.sms_logs
UNION ALL
SELECT 'email_logs', COUNT(*) FROM public.email_logs
UNION ALL
SELECT 'admin_otps', COUNT(*) FROM public.admin_otps
UNION ALL
SELECT 'personnel_otps', COUNT(*) FROM public.personnel_otps;

-- Note: To also remove uploaded site photos, empty the 'work-request-photos'
-- bucket from Supabase Dashboard -> Storage -> work-request-photos.
