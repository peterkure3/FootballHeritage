use crate::config::AppConfig;
use crate::crypto::CryptoService;
use crate::errors::{AppError, AppResult};
use crate::monitoring::MonitoringService;
use crate::rates::RateLimiters;
use crate::utils::extract_user_id;
use actix_web::{web, HttpRequest, HttpResponse};
use bigdecimal::BigDecimal;
use serde::{Deserialize, Serialize};
use sqlx::PgPool;
use std::str::FromStr;
use tracing::{error, info};
use uuid::Uuid;
use validator::Validate;

#[derive(Debug, Deserialize, Validate)]
pub struct DepositRequest {
    #[validate(range(min = 10.0, max = 10000.0))]
    pub amount: f64,
}

#[derive(Debug, Deserialize, Validate)]
pub struct WithdrawRequest {
    #[validate(range(min = 10.0, max = 10000.0))]
    pub amount: f64,
}

#[derive(Debug, Serialize)]
pub struct BalanceResponse {
    pub balance: BigDecimal,
    pub currency: String,
}

#[derive(Debug, Serialize)]
pub struct TransactionResponse {
    pub id: Uuid,
    pub transaction_type: String,
    pub amount: BigDecimal,
    pub status: String,
    pub created_at: chrono::DateTime<chrono::Utc>,
}

pub async fn get_balance(
    req: HttpRequest,
    pool: web::Data<PgPool>,
    config: web::Data<AppConfig>,
) -> AppResult<HttpResponse> {
    let user_id = extract_user_id(&req)?;

    let crypto_service = CryptoService::from_string(&config.encryption_key);

    // Balance reads never initialize or mint a wallet. Registration and an
    // authorized funding workflow own wallet creation.
    let wallet_result: Result<(String, String), sqlx::Error> =
        sqlx::query_as("SELECT encrypted_balance, encryption_iv FROM wallets WHERE user_id = $1")
            .bind(user_id)
            .fetch_one(pool.as_ref())
            .await;

    let wallet = match wallet_result {
        Ok(w) => w,
        Err(sqlx::Error::RowNotFound) => {
            return Ok(HttpResponse::Ok().json(BalanceResponse {
                balance: BigDecimal::from(0),
                currency: "USD".into(),
            }))
        }
        Err(e) => {
            error!("Failed to fetch wallet: {}", e);
            return Err(AppError::Database(e));
        }
    };

    let balance = crypto_service.decrypt_balance(&wallet.0, &wallet.1)?;

    Ok(HttpResponse::Ok().json(BalanceResponse {
        balance,
        currency: "USD".to_string(),
    }))
}

pub async fn deposit(
    req: HttpRequest,
    pool: web::Data<PgPool>,
    config: web::Data<AppConfig>,
    rate_limiters: web::Data<RateLimiters>,
    monitoring: web::Data<MonitoringService>,
    body: web::Json<DepositRequest>,
) -> AppResult<HttpResponse> {
    body.validate()
        .map_err(|e| AppError::Validation(e.to_string()))?;

    let user_id = extract_user_id(&req)?;

    // Check rate limit
    rate_limiters.check_deposit_limit(user_id)?;
    crate::shared_limits::enforce(&pool, &config, "deposit", &user_id.to_string(), 10, 3600)
        .await?;

    let crypto_service = CryptoService::from_string(&config.encryption_key);
    let amount = BigDecimal::from_str(&body.amount.to_string()).unwrap();

    // Start transaction
    let mut tx = pool.begin().await.map_err(|e| {
        error!("Failed to start transaction: {}", e);
        AppError::Database(e)
    })?;

    // Lock the owner before looking for a wallet: a missing row cannot be locked
    // with FOR UPDATE, so simultaneous first deposits otherwise race creation.
    let owner = sqlx::query_scalar::<_, Uuid>(
        "SELECT id FROM users WHERE id=$1 AND is_active AND (locked_until IS NULL OR locked_until<=NOW()) FOR UPDATE",
    ).bind(user_id).fetch_optional(&mut *tx).await?;
    if owner.is_none() {
        return Err(AppError::Authentication("Account unavailable".into()));
    }
    // Get current balance or create wallet if doesn't exist
    let wallet_result: Result<(Uuid, String, String), sqlx::Error> = sqlx::query_as(
        "SELECT id, encrypted_balance, encryption_iv FROM wallets WHERE user_id = $1 FOR UPDATE",
    )
    .bind(user_id)
    .fetch_one(&mut *tx)
    .await;

    let (wallet_id, current_balance) = match wallet_result {
        Ok((wallet_id, encrypted_balance, iv)) => (
            wallet_id,
            crypto_service.decrypt_balance(&encrypted_balance, &iv)?,
        ),
        Err(sqlx::Error::RowNotFound) => {
            // Create wallet with 0.00 balance
            info!("Creating new wallet for user_id={} during deposit", user_id);
            let wallet_id = Uuid::new_v4();
            let initial_balance = BigDecimal::from_str("0.00").unwrap();
            let (encrypted_balance, iv) = crypto_service.encrypt_balance(&initial_balance)?;

            sqlx::query(
                "INSERT INTO wallets (id, user_id, encrypted_balance, encryption_iv, created_at, updated_at) VALUES ($1, $2, $3, $4, NOW(), NOW())"
            )
            .bind(wallet_id)
            .bind(user_id)
            .bind(&encrypted_balance)
            .bind(&iv)
            .execute(&mut *tx)
            .await
            .map_err(|e| {
                error!("Failed to create wallet: {}", e);
                AppError::Database(e)
            })?;

            (wallet_id, initial_balance)
        }
        Err(e) => {
            error!("Failed to fetch wallet: {}", e);
            return Err(AppError::Database(e));
        }
    };
    let new_balance = &current_balance + &amount;
    let (encrypted_balance, iv) = crypto_service.encrypt_balance(&new_balance)?;

    // Update wallet
    sqlx::query(
        "UPDATE wallets SET encrypted_balance = $1, encryption_iv = $2, updated_at = NOW() WHERE user_id = $3"
    )
    .bind(&encrypted_balance)
    .bind(&iv)
    .bind(user_id)
    .execute(&mut *tx)
    .await
    .map_err(|e| {
        error!("Failed to update wallet: {}", e);
        AppError::Database(e)
    })?;

    // Create transaction record (transaction_type must match the schema CHECK: uppercase)
    let transaction_id = Uuid::new_v4();
    sqlx::query(
        r#"
        INSERT INTO transactions (id, user_id, wallet_id, transaction_type, amount, balance_before, balance_after, status, created_at)
        VALUES ($1, $2, $3, 'DEPOSIT', $4, $5, $6, 'completed', NOW())
        "#,
    )
    .bind(transaction_id)
    .bind(user_id)
    .bind(wallet_id)
    .bind(&amount)
    .bind(&current_balance)
    .bind(&new_balance)
    .execute(&mut *tx)
    .await
    .map_err(|e| {
        error!("Failed to create transaction: {}", e);
        AppError::Database(e)
    })?;

    tx.commit().await.map_err(|e| {
        error!("Failed to commit transaction: {}", e);
        AppError::Database(e)
    })?;

    info!("Deposit successful: user_id={}, amount={}", user_id, amount);

    monitoring.record_deposit().await;

    Ok(HttpResponse::Ok().json(BalanceResponse {
        balance: new_balance,
        currency: "USD".to_string(),
    }))
}

pub async fn withdraw(
    req: HttpRequest,
    pool: web::Data<PgPool>,
    config: web::Data<AppConfig>,
    rate_limiters: web::Data<RateLimiters>,
    monitoring: web::Data<MonitoringService>,
    body: web::Json<WithdrawRequest>,
) -> AppResult<HttpResponse> {
    body.validate()
        .map_err(|e| AppError::Validation(e.to_string()))?;

    let user_id = extract_user_id(&req)?;

    // Check rate limit
    rate_limiters.check_withdraw_limit(user_id)?;
    crate::shared_limits::enforce(&pool, &config, "withdraw", &user_id.to_string(), 5, 3600)
        .await?;

    let crypto_service = CryptoService::from_string(&config.encryption_key);
    let amount = BigDecimal::from_str(&body.amount.to_string()).unwrap();

    // Start transaction
    let mut tx = pool.begin().await.map_err(|e| {
        error!("Failed to start transaction: {}", e);
        AppError::Database(e)
    })?;

    // Get current balance or create wallet if doesn't exist
    let wallet_result: Result<(Uuid, String, String), sqlx::Error> = sqlx::query_as(
        "SELECT id, encrypted_balance, encryption_iv FROM wallets WHERE user_id = $1 FOR UPDATE",
    )
    .bind(user_id)
    .fetch_one(&mut *tx)
    .await;

    let (wallet_id, current_balance) = match wallet_result {
        Ok((wallet_id, encrypted_balance, iv)) => (
            wallet_id,
            crypto_service.decrypt_balance(&encrypted_balance, &iv)?,
        ),
        Err(sqlx::Error::RowNotFound) => {
            // Create wallet with 0.00 balance
            info!(
                "Creating new wallet for user_id={} during withdraw",
                user_id
            );
            let wallet_id = Uuid::new_v4();
            let initial_balance = BigDecimal::from_str("0.00").unwrap();
            let (encrypted_balance, iv) = crypto_service.encrypt_balance(&initial_balance)?;

            sqlx::query(
                "INSERT INTO wallets (id, user_id, encrypted_balance, encryption_iv, created_at, updated_at) VALUES ($1, $2, $3, $4, NOW(), NOW())"
            )
            .bind(wallet_id)
            .bind(user_id)
            .bind(&encrypted_balance)
            .bind(&iv)
            .execute(&mut *tx)
            .await
            .map_err(|e| {
                error!("Failed to create wallet: {}", e);
                AppError::Database(e)
            })?;

            (wallet_id, initial_balance)
        }
        Err(e) => {
            error!("Failed to fetch wallet: {}", e);
            return Err(AppError::Database(e));
        }
    };

    if current_balance < amount {
        return Err(AppError::InsufficientFunds);
    }

    let new_balance = &current_balance - &amount;
    let (encrypted_balance, iv) = crypto_service.encrypt_balance(&new_balance)?;

    // Update wallet
    sqlx::query(
        "UPDATE wallets SET encrypted_balance = $1, encryption_iv = $2, updated_at = NOW() WHERE user_id = $3"
    )
    .bind(&encrypted_balance)
    .bind(&iv)
    .bind(user_id)
    .execute(&mut *tx)
    .await
    .map_err(|e| {
        error!("Failed to update wallet: {}", e);
        AppError::Database(e)
    })?;

    // Create transaction record (transaction_type must match the schema CHECK: uppercase)
    let transaction_id = Uuid::new_v4();
    sqlx::query(
        r#"
        INSERT INTO transactions (id, user_id, wallet_id, transaction_type, amount, balance_before, balance_after, status, created_at)
        VALUES ($1, $2, $3, 'WITHDRAWAL', $4, $5, $6, 'completed', NOW())
        "#,
    )
    .bind(transaction_id)
    .bind(user_id)
    .bind(wallet_id)
    .bind(&amount)
    .bind(&current_balance)
    .bind(&new_balance)
    .execute(&mut *tx)
    .await
    .map_err(|e| {
        error!("Failed to create transaction: {}", e);
        AppError::Database(e)
    })?;

    tx.commit().await.map_err(|e| {
        error!("Failed to commit transaction: {}", e);
        AppError::Database(e)
    })?;

    info!(
        "Withdrawal successful: user_id={}, amount={}",
        user_id, amount
    );

    monitoring.record_withdrawal().await;

    Ok(HttpResponse::Ok().json(BalanceResponse {
        balance: new_balance,
        currency: "USD".to_string(),
    }))
}

pub async fn get_transactions(
    req: HttpRequest,
    pool: web::Data<PgPool>,
) -> AppResult<HttpResponse> {
    let user_id = extract_user_id(&req)?;

    let transactions: Vec<(
        Uuid,
        String,
        BigDecimal,
        String,
        chrono::DateTime<chrono::Utc>,
    )> = sqlx::query_as(
        r#"
        SELECT id, transaction_type, amount, status, created_at
        FROM transactions
        WHERE user_id = $1
        ORDER BY created_at DESC
        LIMIT 50
        "#,
    )
    .bind(user_id)
    .fetch_all(pool.as_ref())
    .await
    .map_err(|e| {
        error!("Failed to fetch transactions: {}", e);
        AppError::Database(e)
    })?;

    let transaction_responses: Vec<TransactionResponse> = transactions
        .into_iter()
        .map(
            |(id, transaction_type, amount, status, created_at)| TransactionResponse {
                id,
                transaction_type,
                amount,
                status,
                created_at,
            },
        )
        .collect();

    Ok(HttpResponse::Ok().json(transaction_responses))
}
