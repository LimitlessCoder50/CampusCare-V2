-- =============================================================================
-- Migration 002: Split person names into atomic first_name, middle_name, last_name
-- Run this in the Supabase SQL Editor on existing databases created prior to
-- this change. (Already included in schema.sql for fresh installations.)
-- =============================================================================

-- 1. admin_users: replace full_name -> first_name, middle_name, last_name
ALTER TABLE admin_users
    ADD COLUMN IF NOT EXISTS first_name TEXT,
    ADD COLUMN IF NOT EXISTS middle_name TEXT,
    ADD COLUMN IF NOT EXISTS last_name TEXT;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'admin_users' AND column_name = 'full_name'
    ) THEN
        UPDATE admin_users
        SET
            first_name = COALESCE(first_name, split_part(trim(full_name), ' ', 1)),
            middle_name = COALESCE(
                middle_name,
                CASE
                    WHEN array_length(regexp_split_to_array(trim(full_name), '\s+'), 1) >= 3
                    THEN array_to_string(
                        (regexp_split_to_array(trim(full_name), '\s+'))[2 : array_length(regexp_split_to_array(trim(full_name), '\s+'), 1) - 1],
                        ' '
                    )
                    ELSE NULL
                END
            ),
            last_name = COALESCE(
                last_name,
                CASE
                    WHEN array_length(regexp_split_to_array(trim(full_name), '\s+'), 1) >= 2
                    THEN (regexp_split_to_array(trim(full_name), '\s+'))[array_length(regexp_split_to_array(trim(full_name), '\s+'), 1)]
                    ELSE trim(full_name)
                END
            )
        WHERE first_name IS NULL OR last_name IS NULL;

        ALTER TABLE admin_users
            ALTER COLUMN first_name SET NOT NULL,
            ALTER COLUMN last_name SET NOT NULL;

        ALTER TABLE admin_users DROP COLUMN full_name;
    END IF;
END $$;

-- 2. maintenance_personnel: replace full_name -> first_name, middle_name, last_name
ALTER TABLE maintenance_personnel
    ADD COLUMN IF NOT EXISTS first_name TEXT,
    ADD COLUMN IF NOT EXISTS middle_name TEXT,
    ADD COLUMN IF NOT EXISTS last_name TEXT;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'maintenance_personnel' AND column_name = 'full_name'
    ) THEN
        UPDATE maintenance_personnel
        SET
            first_name = COALESCE(first_name, split_part(trim(full_name), ' ', 1)),
            middle_name = COALESCE(
                middle_name,
                CASE
                    WHEN array_length(regexp_split_to_array(trim(full_name), '\s+'), 1) >= 3
                    THEN array_to_string(
                        (regexp_split_to_array(trim(full_name), '\s+'))[2 : array_length(regexp_split_to_array(trim(full_name), '\s+'), 1) - 1],
                        ' '
                    )
                    ELSE NULL
                END
            ),
            last_name = COALESCE(
                last_name,
                CASE
                    WHEN array_length(regexp_split_to_array(trim(full_name), '\s+'), 1) >= 2
                    THEN (regexp_split_to_array(trim(full_name), '\s+'))[array_length(regexp_split_to_array(trim(full_name), '\s+'), 1)]
                    ELSE trim(full_name)
                END
            )
        WHERE first_name IS NULL OR last_name IS NULL;

        ALTER TABLE maintenance_personnel
            ALTER COLUMN first_name SET NOT NULL,
            ALTER COLUMN last_name SET NOT NULL;

        DROP INDEX IF EXISTS idx_personnel_sort_order;
        ALTER TABLE maintenance_personnel DROP COLUMN full_name;
        CREATE INDEX IF NOT EXISTS idx_personnel_sort_order
            ON maintenance_personnel(sort_order, last_name, first_name);
    END IF;
END $$;

-- 3. work_requests: replace requested_by -> requester_first_name, requester_middle_name, requester_last_name
ALTER TABLE work_requests
    ADD COLUMN IF NOT EXISTS requester_first_name TEXT,
    ADD COLUMN IF NOT EXISTS requester_middle_name TEXT,
    ADD COLUMN IF NOT EXISTS requester_last_name TEXT;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'work_requests' AND column_name = 'requested_by'
    ) THEN
        UPDATE work_requests
        SET
            requester_first_name = COALESCE(requester_first_name, split_part(trim(requested_by), ' ', 1)),
            requester_middle_name = COALESCE(
                requester_middle_name,
                CASE
                    WHEN array_length(regexp_split_to_array(trim(requested_by), '\s+'), 1) >= 3
                    THEN array_to_string(
                        (regexp_split_to_array(trim(requested_by), '\s+'))[2 : array_length(regexp_split_to_array(trim(requested_by), '\s+'), 1) - 1],
                        ' '
                    )
                    ELSE NULL
                END
            ),
            requester_last_name = COALESCE(
                requester_last_name,
                CASE
                    WHEN array_length(regexp_split_to_array(trim(requested_by), '\s+'), 1) >= 2
                    THEN (regexp_split_to_array(trim(requested_by), '\s+'))[array_length(regexp_split_to_array(trim(requested_by), '\s+'), 1)]
                    ELSE trim(requested_by)
                END
            )
        WHERE requester_first_name IS NULL OR requester_last_name IS NULL;

        ALTER TABLE work_requests
            ALTER COLUMN requester_first_name SET NOT NULL,
            ALTER COLUMN requester_last_name SET NOT NULL;

        ALTER TABLE work_requests DROP COLUMN requested_by;
    END IF;
END $$;
