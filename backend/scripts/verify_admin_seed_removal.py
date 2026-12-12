"""Exercise the migration and reconciliation in a disposable local database."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import uuid
from urllib.parse import urlsplit, urlunsplit

import psycopg2
from psycopg2 import sql
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / 'backend'
VERSION = 20251024000001
OLD = '32ea946600e1144e6b9e19a9c593b6b0f125f4726f9cdde5070c5217b771e4618bcc884f60daf6f787b5c767c3e0c151'
NEW = hashlib.sha384((BACKEND / 'migrations/20251024000001_add_admin_system.sql').read_bytes()).hexdigest()
RECONCILE = '\n'.join(line for line in (BACKEND / 'scripts/reconcile_admin_seed_migration.sql').read_text().splitlines() if not line.startswith('\\'))
url = dotenv_values(BACKEND / '.env')['DATABASE_URL']
parsed = urlsplit(url)
assert parsed.hostname in ('localhost', '127.0.0.1'), 'Only loopback PostgreSQL is allowed'
name = 'fh_seed_test_' + uuid.uuid4().hex
test_url = urlunsplit(parsed._replace(path='/' + name))
admin = psycopg2.connect(url, connect_timeout=5)
admin.autocommit = True
checks = []

def migrate():
    completed = subprocess.run([str(BACKEND / 'target/rust-1.99.1/debug/migrate.exe')], cwd=BACKEND, env={**os.environ, 'MIGRATION_DATABASE_URL': test_url}, capture_output=True, text=True)
    assert completed.returncode == 0, 'SQLx migration failed in disposable database'

try:
    with admin.cursor() as c:
        c.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    migrate()
    conn = psycopg2.connect(test_url)
    conn.autocommit = True
    with conn.cursor() as c:
        c.execute('SELECT count(*) FROM users')
        assert c.fetchone()[0] == 0, 'Fresh migrations created a user'
        c.execute('SELECT count(*) FROM wallets')
        assert c.fetchone()[0] == 0, 'Fresh migrations created a wallet'
        checks.append('fresh SQLx migrations create no users or wallets')
        c.execute("INSERT INTO users(email,password_hash,first_name,last_name,date_of_birth,role,is_verified) VALUES ('named-admin@example.invalid','unusable-test-hash','Test','Admin','1990-01-01','admin',true)")
        c.execute("SELECT version,encode(checksum,'hex') FROM _sqlx_migrations WHERE version<>%s ORDER BY version", (VERSION,))
        others = c.fetchall()

        def checksum(value):
            c.execute('UPDATE _sqlx_migrations SET checksum=decode(%s,\'hex\'),success=true WHERE version=%s', (value, VERSION))

        def rejects(label):
            try:
                c.execute(RECONCILE)
            except psycopg2.Error:
                c.execute('ROLLBACK')
                checks.append(label)
            else:
                raise AssertionError('Reconciliation accepted: ' + label)

        checksum('00' * 48)
        rejects('unknown checksum rejected')
        checksum(OLD)
        c.execute('UPDATE _sqlx_migrations SET success=false WHERE version=%s', (VERSION,))
        rejects('failed migration rejected')
        checksum(OLD)
        c.execute("INSERT INTO users(email,password_hash,first_name,last_name,date_of_birth,role,is_verified) VALUES ('admin@footballheritage.com','unusable-test-hash','Legacy','Admin','1990-01-01','admin',true) RETURNING id")
        legacy = c.fetchone()[0]
        rejects('active legacy admin rejected')
        c.execute('UPDATE users SET is_active=false WHERE id=%s', (legacy,))
        c.execute("INSERT INTO auth_sessions(session_id,user_id,expires_at,ip_address,user_agent) VALUES ('seed-removal-test',%s,NOW()+INTERVAL '1 hour','127.0.0.1','seed-removal-test')", (legacy,))
        rejects('unrevoked legacy session rejected')
        c.execute('UPDATE auth_sessions SET revoked_at=NOW() WHERE user_id=%s', (legacy,))
        c.execute("UPDATE users SET is_active=false WHERE email='named-admin@example.invalid'")
        rejects('missing separate active admin rejected')
        c.execute("UPDATE users SET is_active=true WHERE email='named-admin@example.invalid'")
        c.execute(RECONCILE)
        c.execute("SELECT encode(checksum,'hex') FROM _sqlx_migrations WHERE version=%s", (VERSION,))
        assert c.fetchone()[0] == NEW
        checks.append('known original checksum reconciles to exact source bytes')
        c.execute(RECONCILE)
        checks.append('reconciliation is idempotent')
        c.execute("SELECT version,encode(checksum,'hex') FROM _sqlx_migrations WHERE version<>%s ORDER BY version", (VERSION,))
        assert c.fetchall() == others
        checks.append('other migration checksums unchanged')
        c.execute('UPDATE users SET role=\'superadmin\',is_active=true WHERE id=%s', (legacy,))
        try:
            c.execute('UPDATE users SET is_active=false WHERE id=%s', (legacy,))
        except psycopg2.Error:
            checks.append('last active superadmin cannot be disabled before ownership transfer')
        else:
            raise AssertionError('Last superadmin guard was bypassed')
        c.execute("UPDATE users SET role='superadmin' WHERE email='named-admin@example.invalid'")
        c.execute('UPDATE users SET is_active=false WHERE id=%s', (legacy,))
        c.execute("SELECT count(*) FROM users WHERE role='superadmin' AND is_active")
        assert c.fetchone()[0] == 1
        checks.append('ownership transfer preserves a separate active superadmin')
        c.execute('DELETE FROM _sqlx_migrations WHERE version=%s', (VERSION,))
        rejects('absent migration rejected')
    conn.close()
finally:
    with admin.cursor() as c:
        c.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(name)))
    admin.close()
print(json.dumps({'checks': checks, 'passed': len(checks), 'disposable_database_removed': True}, indent=2))
