use crate::monitoring::MonitoringService;
use actix_web::{web, HttpRequest, HttpResponse};

pub async fn metrics(
    req: HttpRequest,
    pool: web::Data<sqlx::PgPool>,
    monitoring: web::Data<MonitoringService>,
) -> Result<HttpResponse, crate::features::FeatureError> {
    crate::features::administrator(&req, &pool).await?;
    let mut metrics = serde_json::to_value(monitoring.get_metrics().await).unwrap_or_default();
    let (hits, misses) = crate::durable_gateway::cache_metrics();
    metrics["publication_cache_hits"] = hits.into();
    metrics["publication_cache_misses"] = misses.into();
    metrics["database_pool_size"] = pool.size().into();
    metrics["database_pool_idle"] = pool.num_idle().into();

    Ok(HttpResponse::Ok()
        .insert_header(("Cache-Control", "no-store"))
        .json(metrics))
}
