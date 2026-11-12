-- Opt-in shared enforcement; application traffic does not use this until enabled.
CREATE TABLE request_rate_limits (
    key_hash TEXT PRIMARY KEY CHECK (length(key_hash)=64),
    hits INTEGER NOT NULL CHECK (hits > 0),
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX request_rate_limits_expiry ON request_rate_limits(expires_at);
REVOKE ALL ON request_rate_limits FROM PUBLIC;
