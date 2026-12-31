//! Authenticated chat served by the in-process Rust RAG agent.
use actix_web::{web, HttpRequest, HttpResponse};
use serde::{Deserialize, Serialize};
use tracing::info;

use crate::auth::AuthService;
use crate::errors::ApiError;

// ============================================================================
// REQUEST/RESPONSE TYPES
// ============================================================================

#[derive(Debug, Deserialize)]
pub struct ChatRequest {
    pub prompt: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ChatResponse {
    pub response: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub confidence: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub data: Option<serde_json::Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub timestamp: Option<String>,
}

// ============================================================================
// CHAT HANDLER
// ============================================================================

/// POST /api/v1/chat: validates the session, applies limits and answers from published evidence.
pub async fn chat(
    req: HttpRequest,
    body: web::Json<ChatRequest>,
    auth_service: web::Data<AuthService>,
    pool: web::Data<sqlx::PgPool>,
    agent: web::Data<crate::rag::RagAgent>,
) -> Result<HttpResponse, ApiError> {
    // Extract and verify JWT token
    let auth_header = req
        .headers()
        .get("Authorization")
        .and_then(|h| h.to_str().ok())
        .ok_or_else(|| ApiError::Unauthorized("Missing authorization header".to_string()))?;

    // Verify token format: "Bearer <token>"
    if !auth_header.starts_with("Bearer ") {
        return Err(ApiError::Unauthorized(
            "Invalid authorization header format".to_string(),
        ));
    }

    let token = &auth_header[7..]; // Skip "Bearer "

    // Verify JWT token
    let claims = match auth_service.validate_request_token(token).await {
        Ok(claims) => claims,
        Err(crate::errors::AppError::Database(_)) => return Ok(HttpResponse::ServiceUnavailable().json(
            serde_json::json!({"error":{"code":"AUTH_STORAGE_UNAVAILABLE","message":"Authentication is temporarily unavailable."}})
        )),
        Err(_) => return Err(ApiError::Unauthorized("Invalid or expired token".to_string())),
    };

    let user_id = claims.sub;

    info!("Chat request from user {}", user_id);

    // Validate input
    if body.prompt.trim().is_empty() {
        return Err(ApiError::BadRequest("Prompt cannot be empty".to_string()));
    }

    if body.prompt.len() > 500 {
        return Err(ApiError::BadRequest(
            "Prompt too long (max 500 characters)".to_string(),
        ));
    }

    if let Err(error) =
        crate::shared_limits::enforce_request(&req, &pool, "chat", &user_id, 20, 60).await
    {
        return Ok(actix_web::ResponseError::error_response(&error));
    }
    let user = uuid::Uuid::parse_str(&user_id)
        .map_err(|_| ApiError::Unauthorized("Invalid user".into()))?;
    if !agent.allow_request(user) {
        return Ok(HttpResponse::TooManyRequests()
            .json(serde_json::json!({"error":"Chat rate limit exceeded"})));
    }
    let answer = agent
        .answer(
            &pool,
            &[crate::rag::Message {
                role: "user".into(),
                content: body.prompt.trim().into(),
            }],
        )
        .await;
    Ok(HttpResponse::Ok().json(ChatResponse {
        response: answer["reply"].as_str().unwrap_or_default().to_string(),
        confidence: None,
        data: Some(answer),
        timestamp: Some(chrono::Utc::now().to_rfc3339()),
    }))
}

// ============================================================================
// CHAT HEALTH CHECK
// ============================================================================

/// GET /api/v1/chat/health: reports whether the evidence database is reachable.
pub async fn chat_health(pool: web::Data<sqlx::PgPool>) -> Result<HttpResponse, ApiError> {
    let connected = tokio::time::timeout(
        std::time::Duration::from_secs(3),
        sqlx::query("SELECT 1").execute(pool.get_ref()),
    )
    .await
    .is_ok_and(|r| r.is_ok());
    let status = if connected {
        HttpResponse::Ok
    } else {
        HttpResponse::ServiceUnavailable
    };
    Ok(status().json(serde_json::json!({"status":if connected{"healthy"}else{"unhealthy"},
            "chatbot_service":if connected{"available"}else{"unavailable"},"details":{"mode":"rust_rag","prediction_source":"published_postgresql"}})))
}
