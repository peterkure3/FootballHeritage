use crate::auth::AuthService;
use crate::config::AppConfig;
use crate::crypto::CryptoService;
use crate::errors::{AppError, AppResult};
use crate::models::{LoginRequest, User};
use crate::monitoring::MonitoringService;
use crate::rates::RateLimiters;
use crate::utils::{extract_ip_address, extract_user_agent, generate_session_id, validate_age};
use actix_web::{web, HttpRequest, HttpResponse};
use chrono::Utc;
use serde::{Deserialize, Serialize};
use sqlx::PgPool;
use tracing::{error, info};
use uuid::Uuid;
use validator::Validate;

#[derive(Debug, Deserialize, Validate)]
pub struct RegisterRequestHandler {
    #[validate(email)]
    pub email: String,
    #[validate(length(min = 8))]
    pub password: String,
    pub first_name: String,
    pub last_name: String,
    pub date_of_birth: chrono::NaiveDate,
    pub phone: Option<String>,
    pub address: Option<String>,
}

#[derive(Debug, Serialize)]
pub struct AuthResponse {
    pub token: String,
    pub user: UserResponse,
}

#[derive(Debug, Serialize)]
pub struct UserResponse {
    pub id: Uuid,
    pub email: String,
    pub first_name: String,
    pub last_name: String,
    pub is_verified: bool,
    pub is_admin: bool,
    pub is_super_admin: bool,
}

pub async fn register(
    req: HttpRequest,
    pool: web::Data<PgPool>,
    config: web::Data<AppConfig>,
    auth_service: web::Data<AuthService>,
    rate_limiters: web::Data<RateLimiters>,
    monitoring: web::Data<MonitoringService>,
    body: web::Json<RegisterRequestHandler>,
) -> AppResult<HttpResponse> {
    // Validate input
    body.validate()
        .map_err(|e| AppError::Validation(e.to_string()))?;

    // Check rate limit
    let ip_address = extract_ip_address(&req);
    rate_limiters.check_register_limit(&ip_address)?;
    crate::shared_limits::enforce(
        &pool,
        &config,
        "register",
        &crate::utils::rate_limit_key(&ip_address),
        config.register_rate_limit_per_hour,
        3600,
    )
    .await?;

    // Validate age (21+)
    validate_age(&body.date_of_birth)?;

    // Check if user already exists
    let existing_user = sqlx::query_as::<_, User>("SELECT * FROM users WHERE email = $1")
        .bind(&body.email)
        .fetch_optional(pool.as_ref())
        .await
        .map_err(|e| {
            error!("Database error checking existing user: {}", e);
            AppError::Database(e)
        })?;

    if existing_user.is_some() {
        return Err(AppError::Validation("Email already registered".to_string()));
    }

    // Hash password with Argon2
    let password_hash = crate::password_work::hash(body.password.clone()).await?;

    // Create user
    let mut transaction = pool.begin().await?;
    let user_id = Uuid::new_v4();
    let user = sqlx::query_as::<_, User>(
        r#"
        INSERT INTO users (id, email, password_hash, first_name, last_name, date_of_birth, phone, address, is_verified, is_active, created_at, updated_at, login_count, failed_login_attempts)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, false, true, NOW(), NOW(), 0, 0)
        RETURNING *
        "#
    )
    .bind(user_id)
    .bind(&body.email)
    .bind(&password_hash)
    .bind(&body.first_name)
    .bind(&body.last_name)
    .bind(body.date_of_birth)
    .bind(&body.phone)
    .bind(&body.address)
    .fetch_one(&mut *transaction)
    .await
    .map_err(|e| {
        error!("Failed to create user: {}", e);
        AppError::Database(e)
    })?;

    // Create wallet with zero balance
    let crypto_service = CryptoService::from_string(&config.encryption_key);
    let zero_balance = bigdecimal::BigDecimal::from(0);
    let (encrypted_balance, iv) = crypto_service.encrypt_balance(&zero_balance)?;

    sqlx::query(
        r#"
        INSERT INTO wallets (id, user_id, encrypted_balance, encryption_iv, created_at, updated_at)
        VALUES ($1, $2, $3, $4, NOW(), NOW())
        "#,
    )
    .bind(Uuid::new_v4())
    .bind(user_id)
    .bind(&encrypted_balance)
    .bind(&iv)
    .execute(&mut *transaction)
    .await
    .map_err(|e| {
        error!("Failed to create wallet: {}", e);
        AppError::Database(e)
    })?;

    // Create default gambling limits
    sqlx::query(
        r#"
        INSERT INTO gambling_limits (id, user_id, daily_bet_limit, weekly_bet_limit, monthly_bet_limit, daily_loss_limit, weekly_loss_limit, monthly_loss_limit, max_single_bet, created_at, updated_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, NOW(), NOW())
        "#
    )
    .bind(Uuid::new_v4())
    .bind(user_id)
    .bind(config.default_daily_bet_limit)
    .bind(config.default_weekly_bet_limit)
    .bind(config.default_monthly_bet_limit)
    .bind(config.default_daily_loss_limit)
    .bind(config.default_weekly_loss_limit)
    .bind(config.default_monthly_loss_limit)
    .bind(config.default_max_single_bet)
    .execute(&mut *transaction)
    .await
    .map_err(|e| {
        error!("Failed to create gambling limits: {}", e);
        AppError::Database(e)
    })?;

    // Generate JWT token
    let session_id = generate_session_id();
    let user_agent = extract_user_agent(&req);

    auth_service
        .create_session_in_transaction(
            &mut transaction,
            &user,
            &session_id,
            &ip_address,
            &user_agent,
        )
        .await?;
    let token = auth_service.generate_token(&user, &session_id)?;
    transaction.commit().await?;
    info!(user_id = %user.id, "User registered successfully");
    monitoring.record_registration().await;

    Ok(HttpResponse::Created().json(AuthResponse {
        token,
        user: UserResponse {
            id: user.id,
            email: user.email.clone(),
            first_name: user.first_name.clone(),
            last_name: user.last_name.clone(),
            is_verified: user.is_verified,
            is_admin: user.is_admin(),
            is_super_admin: user.is_super_admin(),
        },
    }))
}

pub async fn login(
    req: HttpRequest,
    pool: web::Data<PgPool>,
    config: web::Data<AppConfig>,
    auth_service: web::Data<AuthService>,
    rate_limiters: web::Data<RateLimiters>,
    body: web::Json<LoginRequest>,
) -> AppResult<HttpResponse> {
    // Check rate limit
    let ip_address = extract_ip_address(&req);
    rate_limiters.check_login_limit(&ip_address)?;
    crate::shared_limits::enforce(
        &pool,
        &config,
        "login",
        &crate::utils::rate_limit_key(&ip_address),
        config.login_rate_limit_per_minute,
        60,
    )
    .await?;

    // Fetch user
    let user = sqlx::query_as::<_, User>("SELECT * FROM users WHERE email = $1")
        .bind(&body.email)
        .fetch_optional(pool.as_ref())
        .await
        .map_err(|e| {
            error!("Database error fetching user: {}", e);
            AppError::Database(e)
        })?
        .ok_or_else(|| AppError::Authentication("Invalid credentials".to_string()))?;

    // Check if account is locked
    if !user.is_active {
        return Err(AppError::Authentication("Invalid credentials".to_string()));
    }
    if let Some(locked_until) = user.locked_until {
        if locked_until > Utc::now() {
            return Err(AppError::AccountLocked);
        }
    }

    // Verify password
    if !crate::password_work::verify(body.password.clone(), user.password_hash.clone()).await? {
        let lock_minutes = i64::try_from(config.account_lock_minutes)
            .map_err(|_| AppError::Configuration("Invalid account lock duration".into()))?;
        // The threshold is evaluated against the locked database row, not the
        // stale user snapshot read before another instance's password check.
        // Counting restarts once a lock has expired.
        sqlx::query(
            "UPDATE users SET
            failed_login_attempts=CASE WHEN locked_until<=NOW() THEN 1
                ELSE failed_login_attempts+1 END,
            locked_until=CASE WHEN locked_until<=NOW() AND $2>1 THEN NULL
                WHEN locked_until<=NOW() OR failed_login_attempts+1 >= $2
                THEN NOW()+($3 * INTERVAL '1 minute') ELSE locked_until END,
            updated_at=NOW() WHERE id=$1",
        )
        .bind(user.id)
        .bind(i64::from(config.max_login_attempts))
        .bind(lock_minutes)
        .execute(pool.as_ref())
        .await?;

        return Err(AppError::Authentication("Invalid credentials".to_string()));
    }

    // Reset failed login attempts and update last login
    let mut transaction = pool.begin().await?;
    let updated = sqlx::query(
        "UPDATE users SET failed_login_attempts = 0, login_count = login_count + 1, last_login = NOW(), updated_at = NOW()
         WHERE id = $1 AND is_active AND password_hash = $2 AND (locked_until IS NULL OR locked_until<=NOW())"
    )
    .bind(user.id)
    .bind(&user.password_hash)
    .execute(&mut *transaction)
    .await
    .map_err(|e| {
        error!("Failed to update user login info: {}", e);
        AppError::Database(e)
    })?;

    if updated.rows_affected() != 1 {
        return Err(AppError::Authentication("Account is unavailable".into()));
    }

    // Generate JWT token
    let session_id = generate_session_id();
    let user_agent = extract_user_agent(&req);

    auth_service
        .create_session_in_transaction(
            &mut transaction,
            &user,
            &session_id,
            &ip_address,
            &user_agent,
        )
        .await?;
    let token = auth_service.generate_token(&user, &session_id)?;
    transaction.commit().await?;
    info!(user_id = %user.id, "User logged in successfully");

    Ok(HttpResponse::Ok().json(AuthResponse {
        token,
        user: UserResponse {
            id: user.id,
            email: user.email.clone(),
            first_name: user.first_name.clone(),
            last_name: user.last_name.clone(),
            is_verified: user.is_verified,
            is_admin: user.is_admin(),
            is_super_admin: user.is_super_admin(),
        },
    }))
}

pub async fn logout(
    req: HttpRequest,
    auth_service: web::Data<AuthService>,
) -> AppResult<HttpResponse> {
    // Idempotent even for expired sessions; only a verified bearer can identify
    // a session for revocation. Logout remains available during maintenance.
    if let Some(token) = req
        .headers()
        .get("Authorization")
        .and_then(|header| header.to_str().ok())
        .and_then(|value| value.strip_prefix("Bearer "))
    {
        match auth_service.validate_request_token(token.trim()).await {
            Ok(claims) => auth_service.revoke_request_session(&claims).await?,
            Err(AppError::Database(_)) => return Ok(HttpResponse::ServiceUnavailable().json(
                serde_json::json!({"error":{"code":"AUTH_STORAGE_UNAVAILABLE","message":"Logout could not be verified. Try again."}})
            )),
            Err(_) => {},
        }
    }
    Ok(HttpResponse::Ok().json(serde_json::json!({
        "message": "Logged out successfully"
    })))
}

pub async fn refresh(_req: HttpRequest, _pool: web::Data<PgPool>) -> AppResult<HttpResponse> {
    // Implement token refresh logic
    Ok(HttpResponse::Ok().json(serde_json::json!({
        "message": "Token refreshed"
    })))
}

pub async fn verify_email(_req: HttpRequest, _pool: web::Data<PgPool>) -> AppResult<HttpResponse> {
    // Implement email verification logic
    Ok(HttpResponse::Ok().json(serde_json::json!({
        "message": "Email verified"
    })))
}
