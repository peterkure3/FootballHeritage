# Admin system migration and seed removal

Fresh databases receive the role system, audit logs, metrics, fraud alerts, event tracking, functions and dashboard view. No administrator or wallet is seeded.

Use the normal SQLx migration chain rather than replaying individual files. Start the backend with `backend/scripts/run.ps1`, or set `MIGRATION_DATABASE_URL` privately to the approved owner connection and run `backend/run_migration.ps1`. Neither runner prints credentials.

Provision a named administrator with a unique password using the interactive `init_admin` maintenance binary from the backend directory (`cargo run --features maintenance-tools --bin init_admin`). Use the compatible Rust toolchain described in `scripts/run.ps1`. The tool hashes the password and encrypts the initial wallet balance through backend code. Do not use online password hashing sites or placeholder wallet values. The current maintenance tool reads passwords with visible terminal input; use a private terminal.

## Existing database with the original seed migration

1. Verify a separate named administrator can sign in and access `/admin`.
2. Reset or disable the legacy `admin@footballheritage.com` account and revoke all of its sessions. Preserve the account, wallet and audit history.
3. Pause migration runners. Stop old backend processes before building and starting the replacement; old binaries embed the original checksum.
4. Apply `backend/scripts/reconcile_admin_seed_migration.sql` as the migration owner against the explicitly selected database, using `psql -X -v ON_ERROR_STOP=1 -f backend/scripts/reconcile_admin_seed_migration.sql`. Configure connection credentials privately; this example intentionally omits a connection string.
5. Rebuild and run normal SQLx migrations, then verify `/health`, `/ready` and named admin access.

The reconciliation script only changes migration metadata for the known original checksum, or accepts the exact new checksum idempotently. It aborts for an absent/failed migration, an unknown checksum, an active legacy account, unrevoked legacy sessions, or absence of a separate active verified administrator. It does not modify accounts or replay migration SQL. It locks migration metadata while reconciling. All other migration records remain unchanged.

Rollback to an old binary requires a reviewed reverse reconciliation to its original checksum with runners paused; do not blindly restore old binaries. This does not re-enable the legacy account. Avoid globally normalizing historical migration line endings because SQLx hashes exact bytes.

## Verification

Verify `users.role`, the `admin_logs`, `platform_metrics` and `fraud_alerts` tables, `events.created_by`, `updated_by`, `settled_by`, `settled_at`, both `update_platform_metrics()` and `log_admin_action()`, and `SELECT * FROM admin_dashboard_summary`.

A fresh database must have no seeded administrator. An existing database should retain its named administrator and a disabled legacy account after remediation. Never drop admin tables or delete migration records to work around an already-applied migration or checksum error.
## Local remediation completed — 2026-12-12

The verified named administrator was promoted to superadmin before disabling the sole legacy superadmin, preserving the database last-superadmin safeguard. All legacy sessions are revoked (none were present). No account, wallet or audit history was deleted. The source migration and local SQLx metadata now share the reviewed sanitized checksum. Other databases must complete their own account checks and reconciliation before using the new binary.
