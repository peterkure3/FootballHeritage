use crate::errors::{AppError, AppResult};
use crate::utils::extract_user_id;
use actix_web::{web, HttpRequest, HttpResponse};
use bigdecimal::BigDecimal;
use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};
use sqlx::{PgPool, Postgres, Transaction};
use tracing::error;
use uuid::Uuid;

#[derive(Debug, Serialize)]
pub struct GamblingLimitsResponse {
    pub daily_bet_limit: Option<BigDecimal>,
    pub weekly_bet_limit: Option<BigDecimal>,
    pub monthly_bet_limit: Option<BigDecimal>,
    pub daily_loss_limit: Option<BigDecimal>,
    pub weekly_loss_limit: Option<BigDecimal>,
    pub monthly_loss_limit: Option<BigDecimal>,
    pub max_single_bet: Option<BigDecimal>,
    pub self_excluded_until: Option<DateTime<Utc>>,
}

#[derive(Debug, Deserialize)]
pub struct UpdateLimitsRequest {
    pub daily_bet_limit: Option<BigDecimal>,
    pub weekly_bet_limit: Option<BigDecimal>,
    pub monthly_bet_limit: Option<BigDecimal>,
    pub daily_loss_limit: Option<BigDecimal>,
    pub weekly_loss_limit: Option<BigDecimal>,
    pub monthly_loss_limit: Option<BigDecimal>,
    pub max_single_bet: Option<BigDecimal>,
}

#[derive(Debug, Deserialize)]
pub struct SelfExcludeRequest {
    pub duration_days: i64,
}

/// Longest self-exclusion accepted, in days (ten years)
const MAX_EXCLUSION_DAYS: i64 = 3650;

pub fn configure(cfg: &mut web::ServiceConfig, auth: crate::auth::AuthService) {
    cfg.service(
        web::scope("/limits")
            .wrap(crate::middleware::jwt_auth::RequireAuth::new(auth))
            .route("/", web::get().to(get_limits))
            .route("/", web::put().to(update_limits))
            .route("/self-exclude", web::post().to(self_exclude)),
    );
}

/// Lock the user's limits row, creating it if the account has none. The table
/// has no unique user_id, so the user row serializes concurrent creation.
async fn lock_limits(tx: &mut Transaction<'_, Postgres>, user_id: Uuid) -> AppResult<()> {
    sqlx::query("SELECT id FROM users WHERE id = $1 FOR UPDATE")
        .bind(user_id)
        .execute(&mut **tx)
        .await?;
    sqlx::query(
        "INSERT INTO gambling_limits (user_id) SELECT $1 WHERE NOT EXISTS (SELECT 1 FROM gambling_limits WHERE user_id = $1)",
    )
    .bind(user_id)
    .execute(&mut **tx)
    .await?;
    Ok(())
}

type LimitsRow = (
    Option<BigDecimal>,
    Option<BigDecimal>,
    Option<BigDecimal>,
    Option<BigDecimal>,
    Option<BigDecimal>,
    Option<BigDecimal>,
    Option<BigDecimal>,
    Option<DateTime<Utc>>,
);

pub async fn get_limits(req: HttpRequest, pool: web::Data<PgPool>) -> AppResult<HttpResponse> {
    let user_id = extract_user_id(&req)?;

    let limits: Option<LimitsRow> = sqlx::query_as(
        r#"
        SELECT daily_bet_limit, weekly_bet_limit, monthly_bet_limit,
               daily_loss_limit, weekly_loss_limit, monthly_loss_limit,
               max_single_bet, self_exclusion_until
        FROM gambling_limits
        WHERE user_id = $1
        "#,
    )
    .bind(user_id)
    .fetch_optional(pool.as_ref())
    .await
    .map_err(|e| {
        error!("Failed to fetch gambling limits: {}", e);
        AppError::Database(e)
    })?;
    // An account without a row has no limits set.
    let limits = limits.unwrap_or_default();

    Ok(HttpResponse::Ok().json(GamblingLimitsResponse {
        daily_bet_limit: limits.0,
        weekly_bet_limit: limits.1,
        monthly_bet_limit: limits.2,
        daily_loss_limit: limits.3,
        weekly_loss_limit: limits.4,
        monthly_loss_limit: limits.5,
        max_single_bet: limits.6,
        self_excluded_until: limits.7,
    }))
}

pub async fn update_limits(
    req: HttpRequest,
    pool: web::Data<PgPool>,
    body: web::Json<UpdateLimitsRequest>,
) -> AppResult<HttpResponse> {
    let user_id = extract_user_id(&req)?;

    let zero = BigDecimal::from(0);
    if [
        &body.daily_bet_limit,
        &body.weekly_bet_limit,
        &body.monthly_bet_limit,
        &body.daily_loss_limit,
        &body.weekly_loss_limit,
        &body.monthly_loss_limit,
        &body.max_single_bet,
    ]
    .into_iter()
    .flatten()
    .any(|limit| limit < &zero)
    {
        return Err(AppError::Validation("Limits cannot be negative".into()));
    }

    let mut tx = pool.begin().await?;
    lock_limits(&mut tx, user_id).await?;
    sqlx::query(
        r#"
        UPDATE gambling_limits
        SET daily_bet_limit = COALESCE($1, daily_bet_limit),
            weekly_bet_limit = COALESCE($2, weekly_bet_limit),
            monthly_bet_limit = COALESCE($3, monthly_bet_limit),
            daily_loss_limit = COALESCE($4, daily_loss_limit),
            weekly_loss_limit = COALESCE($5, weekly_loss_limit),
            monthly_loss_limit = COALESCE($6, monthly_loss_limit),
            max_single_bet = COALESCE($7, max_single_bet),
            updated_at = NOW()
        WHERE user_id = $8
        "#,
    )
    .bind(&body.daily_bet_limit)
    .bind(&body.weekly_bet_limit)
    .bind(&body.monthly_bet_limit)
    .bind(&body.daily_loss_limit)
    .bind(&body.weekly_loss_limit)
    .bind(&body.monthly_loss_limit)
    .bind(&body.max_single_bet)
    .bind(user_id)
    .execute(&mut *tx)
    .await
    .map_err(|e| {
        error!("Failed to update gambling limits: {}", e);
        AppError::Database(e)
    })?;
    tx.commit().await?;

    Ok(HttpResponse::Ok().json(serde_json::json!({
        "message": "Limits updated successfully"
    })))
}

pub async fn self_exclude(
    req: HttpRequest,
    pool: web::Data<PgPool>,
    body: web::Json<SelfExcludeRequest>,
) -> AppResult<HttpResponse> {
    let user_id = extract_user_id(&req)?;

    if !(1..=MAX_EXCLUSION_DAYS).contains(&body.duration_days) {
        return Err(AppError::Validation(format!(
            "Self-exclusion must last 1 to {MAX_EXCLUSION_DAYS} days"
        )));
    }
    let requested = Utc::now() + chrono::Duration::days(body.duration_days);

    let mut tx = pool.begin().await?;
    lock_limits(&mut tx, user_id).await?;
    // A new request may extend an active exclusion but never shorten it.
    let excluded_until: DateTime<Utc> = sqlx::query_scalar(
        r#"
        UPDATE gambling_limits
        SET self_exclusion_until = GREATEST(self_exclusion_until, $1), updated_at = NOW()
        WHERE user_id = $2
        RETURNING self_exclusion_until
        "#,
    )
    .bind(requested)
    .bind(user_id)
    .fetch_one(&mut *tx)
    .await
    .map_err(|e| {
        error!("Failed to set self-exclusion: {}", e);
        AppError::Database(e)
    })?;
    tx.commit().await?;

    Ok(HttpResponse::Ok().json(serde_json::json!({
        "message": "Self-exclusion set successfully",
        "excluded_until": excluded_until
    })))
}
