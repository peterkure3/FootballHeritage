#![allow(dead_code)]
use crate::errors::{AppError, AppResult};
use crate::models::Claims;
use actix_web::{HttpMessage, HttpRequest};
use chrono::{NaiveDate, Utc};
use uuid::Uuid;
use validator::ValidationError;

/// Extract IP address from HTTP request
pub fn extract_ip_address(req: &HttpRequest) -> String {
    let trusted: Vec<std::net::IpAddr> = std::env::var("TRUSTED_PROXY_IPS")
        .unwrap_or_default()
        .split(',')
        .filter_map(|value| value.trim().parse().ok())
        .collect();
    client_ip(req, &trusted)
}

fn client_ip(req: &HttpRequest, trusted: &[std::net::IpAddr]) -> String {
    let Some(peer) = req.peer_addr().map(|address| address.ip()) else {
        return "unknown".into();
    };
    if trusted.contains(&peer) {
        if let Some(header) = req
            .headers()
            .get("X-Forwarded-For")
            .and_then(|value| value.to_str().ok())
        {
            if header.len() <= 512 {
                let chain: Result<Vec<std::net::IpAddr>, _> = header
                    .split(',')
                    .map(|value| value.trim().parse())
                    .collect();
                if let Ok(chain) = chain {
                    // Walk inward from ingress; do not trust a supplied leftmost prefix.
                    if let Some(address) = chain
                        .iter()
                        .rev()
                        .find(|address| !trusted.contains(address))
                    {
                        return address.to_string();
                    }
                }
            }
        }
    }
    peer.to_string()
}

#[cfg(test)]
mod proxy_tests {
    use super::*;
    use actix_web::test::TestRequest;

    #[test]
    fn forwarded_headers_require_an_explicit_trusted_peer() {
        let request = TestRequest::default()
            .peer_addr("127.0.0.1:1234".parse().unwrap())
            .insert_header(("X-Forwarded-For", "192.0.2.1, 198.51.100.2"))
            .to_http_request();
        assert_eq!(client_ip(&request, &[]), "127.0.0.1");
        assert_eq!(
            client_ip(&request, &["127.0.0.1".parse().unwrap()]),
            "198.51.100.2"
        );
        let malformed = TestRequest::default()
            .peer_addr("127.0.0.1:1234".parse().unwrap())
            .insert_header(("X-Forwarded-For", "invalid"))
            .to_http_request();
        assert_eq!(
            client_ip(&malformed, &["127.0.0.1".parse().unwrap()]),
            "127.0.0.1"
        );
    }
}

/// Extract User-Agent from HTTP request
pub fn extract_user_agent(req: &HttpRequest) -> String {
    req.headers()
        .get("User-Agent")
        .and_then(|h| h.to_str().ok())
        .unwrap_or("unknown")
        .to_string()
}

/// Extract authenticated user ID from request extensions
pub fn extract_user_id(req: &HttpRequest) -> AppResult<Uuid> {
    let claims = req
        .extensions()
        .get::<Claims>()
        .cloned()
        .ok_or_else(|| AppError::Authentication("Invalid or missing token".to_string()))?;

    Uuid::parse_str(&claims.sub)
        .map_err(|_| AppError::Authentication("Invalid user ID in token".to_string()))
}

/// Validate age (must be 21+)
pub fn validate_age(date_of_birth: &NaiveDate) -> AppResult<()> {
    let today = Utc::now().date_naive();
    let age = today.years_since(*date_of_birth).unwrap_or(0);

    if age < 21 {
        return Err(AppError::Validation(
            "Must be 21 years or older to register".to_string(),
        ));
    }

    Ok(())
}

/// Validate bet type
pub fn validate_bet_type(bet_type: &str) -> Result<(), ValidationError> {
    match bet_type {
        "moneyline" | "spread" | "total" => Ok(()),
        _ => Err(ValidationError::new("Invalid bet type")),
    }
}

/// Validate bet selection
pub fn validate_selection(selection: &str) -> Result<(), ValidationError> {
    match selection {
        "home" | "away" | "over" | "under" => Ok(()),
        _ => Err(ValidationError::new("Invalid selection")),
    }
}

/// Validate email format (basic)
pub fn validate_email(email: &str) -> AppResult<()> {
    if !email.contains('@') || !email.contains('.') {
        return Err(AppError::Validation("Invalid email format".to_string()));
    }
    Ok(())
}

/// Sanitize string input
pub fn sanitize_string(input: &str) -> String {
    input
        .trim()
        .chars()
        .filter(|c| {
            c.is_alphanumeric()
                || c.is_whitespace()
                || *c == '@'
                || *c == '.'
                || *c == '-'
                || *c == '_'
        })
        .collect()
}

/// Generate session ID
pub fn generate_session_id() -> String {
    use rand::distributions::Alphanumeric;
    use rand::{thread_rng, Rng};

    let session_id: String = thread_rng()
        .sample_iter(&Alphanumeric)
        .take(32)
        .map(char::from)
        .collect();

    format!("sess_{}", session_id)
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::NaiveDate;

    #[test]
    fn test_validate_age_valid() {
        let dob = NaiveDate::from_ymd_opt(1990, 1, 1).unwrap();
        assert!(validate_age(&dob).is_ok());
    }

    #[test]
    fn test_validate_age_invalid() {
        let dob = NaiveDate::from_ymd_opt(2010, 1, 1).unwrap();
        assert!(validate_age(&dob).is_err());
    }

    #[test]
    fn test_validate_bet_type() {
        assert!(validate_bet_type("moneyline").is_ok());
        assert!(validate_bet_type("spread").is_ok());
        assert!(validate_bet_type("total").is_ok());
        assert!(validate_bet_type("invalid").is_err());
    }

    #[test]
    fn test_validate_selection() {
        assert!(validate_selection("home").is_ok());
        assert!(validate_selection("away").is_ok());
        assert!(validate_selection("over").is_ok());
        assert!(validate_selection("under").is_ok());
        assert!(validate_selection("invalid").is_err());
    }

    #[test]
    fn test_sanitize_string() {
        let input = "test@example.com<script>alert('xss')</script>";
        let sanitized = sanitize_string(input);
        assert!(!sanitized.contains("<script>"));
    }
}
