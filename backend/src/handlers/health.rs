#![allow(dead_code)]
use crate::errors::AppResult;
use crate::monitoring::MonitoringService;
use actix_web::{web, HttpResponse};
use serde::Serialize;

#[derive(Debug, Serialize)]
pub struct HealthCheckResponse {
    pub status: String,
    pub timestamp: chrono::DateTime<chrono::Utc>,
    pub version: String,
}

pub async fn health_check(monitoring: web::Data<MonitoringService>) -> AppResult<HttpResponse> {
    let health = monitoring.get_health_status();

    Ok(HttpResponse::Ok().json(health))
}

pub async fn readiness(pool: web::Data<sqlx::PgPool>) -> HttpResponse {
    match tokio::time::timeout(
        std::time::Duration::from_secs(2),
        sqlx::query_scalar::<_, i32>("SELECT 1").fetch_one(pool.get_ref()),
    )
    .await
    {
        Ok(Ok(_)) => HttpResponse::Ok()
            .insert_header(("Cache-Control", "no-store"))
            .json(serde_json::json!({"status":"ready"})),
        _ => HttpResponse::ServiceUnavailable()
            .insert_header(("Cache-Control", "no-store"))
            .insert_header(("Retry-After", "2"))
            .json(serde_json::json!({"status":"unavailable"})),
    }
}
