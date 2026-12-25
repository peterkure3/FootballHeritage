//! Short shared caching for approved anonymous reads. No prices, picks or accounts.
//!
//! A copy may outlive a feature switch by at most `MAX_SECONDS`, an accepted trade-off.
use actix_web::http::{
    header::{HeaderMap, HeaderName, HeaderValue, AUTHORIZATION, CACHE_CONTROL},
    Method, StatusCode,
};
use chrono::{DateTime, Utc};
use std::sync::OnceLock;

/// Total lifetime of a shared copy, including its stale-while-revalidate time.
const MAX_SECONDS: i64 = 60;

fn is_public_read(path: &str) -> bool {
    static PATHS: OnceLock<Vec<String>> = OnceLock::new();
    let paths = PATHS.get_or_init(|| {
        serde_json::from_str(include_str!("../contracts/public_reads.json"))
            .expect("Bundled public read list must be valid")
    });
    let Some(path) = path.strip_prefix("/api/v1") else {
        return false;
    };
    paths.iter().any(|allowed| {
        allowed.split('/').count() == path.split('/').count()
            && allowed
                .split('/')
                .zip(path.split('/'))
                .all(|(a, b)| a == b || (a.starts_with('{') && !b.is_empty()))
    })
}

pub fn eligible(method: &Method, path: &str, headers: &HeaderMap) -> bool {
    method == Method::GET && !headers.contains_key(AUTHORIZATION) && is_public_read(path)
}

/// Allow shared caching, but never beyond the publication's own freshness limit.
pub fn apply(status: StatusCode, headers: &mut HeaderMap, now: DateTime<Utc>) {
    if status != StatusCode::OK {
        return;
    }
    let remaining = match headers.get("X-Fresh-Until") {
        None => MAX_SECONDS,
        Some(value) => value
            .to_str()
            .ok()
            .and_then(|value| DateTime::parse_from_rfc3339(value).ok())
            .map_or(0, |until| (until.with_timezone(&Utc) - now).num_seconds()),
    }
    .min(MAX_SECONDS);
    if remaining < 2 {
        return;
    }
    let fresh = remaining / 2;
    let policy = format!(
        "max-age={fresh}, stale-while-revalidate={}",
        remaining - fresh
    );
    if let Ok(policy) = HeaderValue::from_str(&policy) {
        headers.insert(HeaderName::from_static("vercel-cdn-cache-control"), policy);
        headers.insert(
            CACHE_CONTROL,
            HeaderValue::from_static("public, max-age=0, must-revalidate"),
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn policy(status: StatusCode, fresh_for: Option<i64>) -> Option<String> {
        let now = Utc::now();
        let mut headers = HeaderMap::new();
        headers.insert(CACHE_CONTROL, HeaderValue::from_static("no-store"));
        if let Some(seconds) = fresh_for {
            let until = (now + chrono::Duration::seconds(seconds)).to_rfc3339();
            headers.insert(
                HeaderName::from_static("x-fresh-until"),
                HeaderValue::from_str(&until).unwrap(),
            );
        }
        apply(status, &mut headers, now);
        let cached = headers
            .get("vercel-cdn-cache-control")
            .map(|value| value.to_str().unwrap().to_string());
        let browser = headers.get(CACHE_CONTROL).unwrap().to_str().unwrap();
        assert_eq!(cached.is_none(), browser == "no-store");
        cached
    }

    #[test]
    fn only_anonymous_approved_reads_are_eligible() {
        let anonymous = HeaderMap::new();
        let mut signed_in = HeaderMap::new();
        signed_in.insert(AUTHORIZATION, HeaderValue::from_static("Bearer token"));
        for path in [
            "/api/v1/sports",
            "/api/v1/pipeline/matches",
            "/api/v1/pipeline/sport-schedule/nba",
            "/api/v1/pipeline/betting-intel/nba/settled-performance",
        ] {
            assert!(eligible(&Method::GET, path, &anonymous));
            assert!(!eligible(&Method::GET, path, &signed_in));
            assert!(!eligible(&Method::POST, path, &anonymous));
        }
        for path in [
            "/api/v1/me/features",
            "/api/v1/wallet/balance",
            "/api/v1/betting/odds",
            "/api/v1/ai-picks",
            "/api/v1/intelligence/ev-bets",
            "/api/v1/pipeline/betting-intel",
            "/api/v1/pipeline/betting-intel/nba",
            "/api/v1/pipeline/best-value-bets",
            "/api/v1/pipeline/sport-schedule/",
            "/api/v1/pipeline/admin-operations/tasks",
        ] {
            assert!(!eligible(&Method::GET, path, &anonymous), "{path}");
        }
    }

    #[test]
    fn copies_never_outlive_sixty_seconds_or_publication_freshness() {
        let full = Some("max-age=30, stale-while-revalidate=30".to_string());
        assert_eq!(policy(StatusCode::OK, None), full);
        assert_eq!(policy(StatusCode::OK, Some(300)), full);
        assert_eq!(
            policy(StatusCode::OK, Some(20)),
            Some("max-age=10, stale-while-revalidate=10".to_string())
        );
        assert_eq!(policy(StatusCode::OK, Some(-5)), None);
        for status in [
            StatusCode::ACCEPTED,
            StatusCode::FORBIDDEN,
            StatusCode::SERVICE_UNAVAILABLE,
        ] {
            assert_eq!(policy(status, None), None);
        }
    }
}
