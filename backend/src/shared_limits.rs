//! Optional cross-instance fixed windows for sensitive operations; no raw IPs stored.
use crate::{
    config::AppConfig,
    errors::{AppError, AppResult},
};
use sqlx::PgPool;

pub fn enabled() -> bool {
    std::env::var("DISTRIBUTED_RATE_LIMITS").as_deref() == Ok("true")
}

pub async fn enforce_request(
    req: &actix_web::HttpRequest,
    pool: &PgPool,
    operation: &str,
    subject: &str,
    limit: u32,
    window_seconds: i32,
) -> AppResult<()> {
    if !enabled() {
        return Ok(());
    }
    let config = req
        .app_data::<actix_web::web::Data<AppConfig>>()
        .ok_or(AppError::Unavailable)?;
    enforce(pool, config, operation, subject, limit, window_seconds).await
}

pub async fn enforce(
    pool: &PgPool,
    config: &AppConfig,
    operation: &str,
    subject: &str,
    limit: u32,
    window_seconds: i32,
) -> AppResult<()> {
    if !enabled() {
        return Ok(());
    }
    let key = hashed_key(config, operation, subject);
    match tokio::time::timeout(
        std::time::Duration::from_secs(2),
        acquire(pool, &key, i64::from(limit), window_seconds),
    )
    .await
    {
        Ok(Ok(true)) => Ok(()),
        Ok(Ok(false)) => Err(AppError::RateLimitExceeded(
            "Operation limit reached; retry after the current window".into(),
        )),
        _ => Err(AppError::Unavailable),
    }
}

/// Counters are stored under a keyed hash, never a raw address or account.
pub fn hashed_key(config: &AppConfig, operation: &str, subject: &str) -> String {
    let key = ring::hmac::Key::new(ring::hmac::HMAC_SHA256, config.jwt_secret.as_bytes());
    hex::encode(ring::hmac::sign(&key, format!("{operation}:{subject}").as_bytes()).as_ref())
}

/// Remove a few long-expired counters so the table cannot grow without bound.
pub async fn prune(connection: &mut sqlx::PgConnection) -> Result<(), sqlx::Error> {
    sqlx::query(
        "DELETE FROM request_rate_limits WHERE key_hash IN (SELECT key_hash \
         FROM request_rate_limits WHERE expires_at<NOW()-INTERVAL '1 day' \
         ORDER BY expires_at LIMIT 20 FOR UPDATE SKIP LOCKED)",
    )
    .execute(connection)
    .await?;
    Ok(())
}

/// Count one use of a fixed window; false means the limit was already reached.
pub async fn acquire<'e, E: sqlx::Executor<'e, Database = sqlx::Postgres>>(
    executor: E,
    key: &str,
    limit: i64,
    window: i32,
) -> Result<bool, sqlx::Error> {
    let value: Option<i32> = sqlx::query_scalar(
        "INSERT INTO request_rate_limits(key_hash,hits,expires_at) VALUES($1,1,NOW()+($3 * INTERVAL '1 second')) \
        ON CONFLICT(key_hash) DO UPDATE SET \
        hits=CASE WHEN request_rate_limits.expires_at<=NOW() THEN 1 ELSE request_rate_limits.hits+1 END, \
        expires_at=CASE WHEN request_rate_limits.expires_at<=NOW() THEN EXCLUDED.expires_at ELSE request_rate_limits.expires_at END \
        WHERE request_rate_limits.expires_at<=NOW() OR request_rate_limits.hits<$2 RETURNING hits")
        .bind(key).bind(limit).bind(window).fetch_optional(executor).await?;
    Ok(value.is_some())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[actix_web::test]
    #[ignore = "requires loopback SESSION_TEST_DATABASE_URL; temporary table only"]
    async fn shared_counter_is_atomic_under_concurrent_requests_and_recovers_after_expiry() {
        let url = std::env::var("SESSION_TEST_DATABASE_URL").expect("Set local test URL");
        let parsed = reqwest::Url::parse(&url).unwrap();
        assert!(matches!(
            parsed.host_str(),
            Some("127.0.0.1" | "localhost" | "::1")
        ));
        let pool = sqlx::postgres::PgPoolOptions::new()
            .max_connections(1)
            .connect(&url)
            .await
            .unwrap();
        let migration = include_str!("../migrations/20261112000002_shared_request_limits.sql")
            .replace(
                "CREATE TABLE request_rate_limits",
                "CREATE TEMP TABLE request_rate_limits",
            );
        sqlx::raw_sql(&migration).execute(&pool).await.unwrap();
        let key = "a".repeat(64);
        let results =
            futures_util::future::join_all((0..20).map(|_| acquire(&pool, &key, 5, 60))).await;
        assert_eq!(
            results
                .into_iter()
                .filter(|result| matches!(result, Ok(true)))
                .count(),
            5
        );
        sqlx::query("UPDATE request_rate_limits SET expires_at=NOW()-INTERVAL '1 second'")
            .execute(&pool)
            .await
            .unwrap();
        assert!(acquire(&pool, &key, 5, 60).await.unwrap());
        pool.close().await;
    }
}
