-- Apply once as the migration owner to an existing database before deploying
-- the sanitized 20251024000001 migration. See backend/MIGRATION_INSTRUCTIONS.md.
\set ON_ERROR_STOP on

BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE _sqlx_migrations IN ACCESS EXCLUSIVE MODE;
DO $$
DECLARE
    current_checksum bytea;
    migration_succeeded boolean;
    old_checksum constant bytea := decode(
        '32ea946600e1144e6b9e19a9c593b6b0f125f4726f9cdde5070c5217b771e4618bcc884f60daf6f787b5c767c3e0c151',
        'hex'
    );
    new_checksum constant bytea := decode(
        '9fe4ecf265cf3fe8d453ae70a9c7bd28abf30422322114104ba86db3ebe0ec3849a1f41ecd13ee79f76f82f2a0a97e75',
        'hex'
    );
BEGIN
    IF EXISTS (SELECT 1 FROM users WHERE email = 'admin@footballheritage.com' AND is_active) THEN
        RAISE EXCEPTION 'Disable the legacy seeded admin before reconciliation';
    END IF;
    IF EXISTS (SELECT 1 FROM auth_sessions s JOIN users u ON u.id=s.user_id
               WHERE u.email='admin@footballheritage.com' AND s.revoked_at IS NULL AND s.expires_at>NOW()) THEN
        RAISE EXCEPTION 'Revoke legacy admin sessions before reconciliation';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM users WHERE email <> 'admin@footballheritage.com'
                   AND role IN ('admin','superadmin') AND is_active AND is_verified) THEN
        RAISE EXCEPTION 'A separate active verified admin is required';
    END IF;
    SELECT checksum, success INTO current_checksum, migration_succeeded
    FROM _sqlx_migrations
    WHERE version = 20251024000001
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Admin migration is absent; use the normal migration path';
    END IF;
    IF migration_succeeded IS DISTINCT FROM true THEN
        RAISE EXCEPTION 'Admin migration did not complete successfully';
    END IF;
    IF current_checksum = new_checksum THEN
        RETURN;
    END IF;
    IF current_checksum IS DISTINCT FROM old_checksum THEN
        RAISE EXCEPTION 'Unexpected admin migration checksum; investigate the deployed migration';
    END IF;

    UPDATE _sqlx_migrations SET checksum = new_checksum WHERE version = 20251024000001;
END;
$$;
COMMIT;
