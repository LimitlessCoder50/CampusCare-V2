-- =============================================================================
-- Migration 001: Add admin_otps table for MESO Admin Gmail OTP password reset
-- Run this in the Supabase SQL Editor on existing databases created prior to
-- this change. (Already included in schema.sql for fresh installations.)
-- =============================================================================

CREATE TABLE IF NOT EXISTS admin_otps (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    admin_id UUID NOT NULL REFERENCES admin_users(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    otp_hash TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    consumed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_admin_otps_lookup
    ON admin_otps(admin_id, created_at DESC);
