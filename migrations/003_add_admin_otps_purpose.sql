-- =============================================================================
-- Migration 003: Add purpose column to admin_otps (password_reset & email_change)
-- Run this in the Supabase SQL Editor on existing databases created prior to
-- this change. (Already included in schema.sql for fresh installations.)
-- =============================================================================

ALTER TABLE admin_otps
    ADD COLUMN IF NOT EXISTS purpose TEXT NOT NULL DEFAULT 'password_reset';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chk_admin_otps_purpose'
    ) THEN
        ALTER TABLE admin_otps
            ADD CONSTRAINT chk_admin_otps_purpose
            CHECK (purpose IN ('password_reset', 'email_change'));
    END IF;
END $$;

DROP INDEX IF EXISTS idx_admin_otps_lookup;
CREATE INDEX IF NOT EXISTS idx_admin_otps_lookup
    ON admin_otps(admin_id, purpose, created_at DESC);
