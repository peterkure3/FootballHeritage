use fh_core::{ApiClient, AuthResponse, ClientError, FeaturePolicy, SessionToken};
use std::{
    io::{Read, Write},
    net::TcpListener,
    thread::{self, JoinHandle},
    time::Duration,
};

fn backend(response: String) -> (ApiClient, JoinHandle<String>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let origin = format!("http://{}", listener.local_addr().unwrap());
    let server = thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        stream
            .set_read_timeout(Some(Duration::from_secs(5)))
            .unwrap();
        let mut request = Vec::new();
        let mut buffer = [0; 4096];
        loop {
            let count = stream.read(&mut buffer).unwrap();
            assert!(count > 0, "request ended before its body");
            request.extend_from_slice(&buffer[..count]);
            if let Some(end) = request.windows(4).position(|part| part == b"\r\n\r\n") {
                let headers = String::from_utf8_lossy(&request[..end]).to_lowercase();
                let length: usize = headers
                    .lines()
                    .find_map(|line| line.strip_prefix("content-length: "))
                    .map(|value| value.parse().unwrap())
                    .unwrap_or(0);
                if request.len() >= end + 4 + length {
                    break;
                }
            }
        }
        stream.write_all(response.as_bytes()).unwrap();
        String::from_utf8(request).unwrap()
    });
    (
        ApiClient::for_loopback_development(&origin).unwrap(),
        server,
    )
}

fn json(status: u16, body: &str) -> String {
    format!(
        "HTTP/1.1 {status} Test\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    )
}

#[test]
fn origins_require_https_and_cannot_retarget_requests() {
    for origin in [
        "http://example.com",
        "https://user:secret@example.com",
        "https://example.com/pipeline",
        "https://example.com?token=secret",
        "https://example.com/#fragment",
        "file:///tmp/backend",
    ] {
        assert!(matches!(
            ApiClient::new(origin),
            Err(ClientError::InvalidOrigin)
        ));
    }
    assert!(ApiClient::new("https://example.com/api/v1").is_ok());
    for origin in [
        "http://localhost:8888",
        "http://10.0.2.2:8888",
        "http://192.168.1.2",
    ] {
        assert!(matches!(
            ApiClient::for_loopback_development(origin),
            Err(ClientError::InvalidOrigin)
        ));
    }
    assert!(ApiClient::for_loopback_development("http://[::1]:8888").is_ok());
}

#[test]
fn tokens_are_redacted_and_reject_header_injection() {
    let token = SessionToken::from_storage("test-session".into()).unwrap();
    assert_eq!(format!("{token:?}"), "SessionToken([REDACTED])");
    token.with_secret(|value| assert_eq!(value, "test-session"));
    for value in [
        "",
        "a\r\nInjected: true",
        "contains space",
        "non-ascii-\u{e9}",
    ] {
        assert!(matches!(
            SessionToken::from_storage(value.into()),
            Err(ClientError::InvalidToken)
        ));
    }
}

#[tokio::test]
async fn login_matches_backend_fields_and_redacts_token() {
    let body = r#"{"token":"test-session","user":{"id":"00000000-0000-0000-0000-000000000001","email":"test@example.invalid","first_name":"Test","last_name":"User","is_verified":true,"is_admin":false,"is_super_admin":false}}"#;
    let (client, server) = backend(json(200, body));
    let session: AuthResponse = client
        .login("test@example.invalid", "fixture-password")
        .await
        .unwrap();
    assert_eq!(session.user.first_name, "Test");
    assert!(!format!("{session:?}").contains("test-session"));
    let request = server.join().unwrap();
    assert!(request.starts_with("POST /api/v1/auth/login HTTP/1.1"));
    let body: serde_json::Value =
        serde_json::from_str(request.split("\r\n\r\n").nth(1).unwrap()).unwrap();
    assert_eq!(body["email"], "test@example.invalid");
    assert_eq!(body["password"], "fixture-password");
    assert!(!request.to_lowercase().contains("authorization:"));
}

#[tokio::test]
async fn feature_policy_is_authenticated_and_unknown_keys_fail_closed() {
    let (client, server) = backend(json(200, r#"{"features":{"sports":true,"betting":false}}"#));
    let token = SessionToken::from_storage("test-session".into()).unwrap();
    let policy = client.features(Some(&token)).await.unwrap();
    assert!(policy.allows("sports"));
    assert!(!policy.allows("betting"));
    assert!(!policy.allows("new-feature"));
    let request = server.join().unwrap().to_lowercase();
    assert!(request.starts_with("get /api/v1/me/features http/1.1"));
    assert!(request.contains("authorization: bearer test-session\r\n"));
    assert!(request.contains("cache-control: no-store\r\n"));
    assert!(serde_json::from_str::<FeaturePolicy>(r#"{"features":{"sports":"true"}}"#).is_err());
}

#[tokio::test]
async fn sports_use_the_runtime_catalogue() {
    let body = r#"{"sports":[{"name":"basketball","display_name":"Basketball","icon":"ball","event_count":2,"active":true,"leagues":[{"name":"NBA","sport":"basketball","event_count":2,"upcoming_events":2}]}],"total_events":2}"#;
    let (client, server) = backend(json(200, body));
    let sports = client.sports(None).await.unwrap();
    assert_eq!(sports.total_events, 2);
    assert_eq!(sports.sports[0].leagues[0].name, "NBA");
    assert!(server
        .join()
        .unwrap()
        .starts_with("GET /api/v1/sports HTTP/1.1"));
}

#[tokio::test]
async fn revocation_failure_is_not_reported_as_logout_success() {
    let token = SessionToken::from_storage("test-session".into()).unwrap();
    for (status, body, expected) in [
        (
            503,
            r#"{"error":{"code":"AUTH_STORAGE_UNAVAILABLE"}}"#,
            Some(ClientError::Http { status: 503 }),
        ),
        (
            200,
            r#"{"message":"Token refreshed"}"#,
            Some(ClientError::InvalidResponse),
        ),
        (200, r#"{"message":"Logged out successfully"}"#, None),
    ] {
        let (client, server) = backend(json(status, body));
        assert_eq!(client.logout(&token).await.err(), expected);
        assert!(server
            .join()
            .unwrap()
            .starts_with("POST /api/v1/auth/logout HTTP/1.1"));
    }
}

#[tokio::test]
async fn errors_preserve_status_without_leaking_server_bodies() {
    for status in [202, 401, 403, 429, 503] {
        let (client, server) = backend(json(status, "secret-server-content"));
        let error = client.features(None).await.unwrap_err();
        assert_eq!(error, ClientError::Http { status });
        assert_eq!(error.requires_sign_in(), status == 401);
        assert!(!format!("{error:?}").contains("secret-server-content"));
        server.join().unwrap();
    }
}

#[tokio::test]
async fn malformed_json_and_refresh_placeholder_are_not_sessions() {
    for body in ["{malformed", r#"{"message":"Token refreshed"}"#] {
        let (client, server) = backend(json(200, body));
        assert_eq!(
            client
                .login("test@example.invalid", "fixture-password")
                .await
                .unwrap_err(),
            ClientError::InvalidResponse
        );
        server.join().unwrap();
    }
}

#[tokio::test]
async fn redirects_are_not_followed() {
    let response = "HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:1/steal\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
    let (client, server) = backend(response.into());
    let token = SessionToken::from_storage("test-session".into()).unwrap();
    assert_eq!(
        client.features(Some(&token)).await.unwrap_err(),
        ClientError::Http { status: 302 }
    );
    server.join().unwrap();
}

#[tokio::test]
async fn oversized_and_truncated_bodies_are_rejected() {
    let response = "HTTP/1.1 200 OK\r\nContent-Length: 2097153\r\nConnection: close\r\n\r\n";
    let (client, server) = backend(response.into());
    assert_eq!(
        client.features(None).await.unwrap_err(),
        ClientError::ResponseTooLarge
    );
    server.join().unwrap();
    let response = "HTTP/1.1 200 OK\r\nContent-Length: 100\r\nConnection: close\r\n\r\n{}";
    let (client, server) = backend(response.into());
    assert_eq!(
        client.features(None).await.unwrap_err(),
        ClientError::Connection
    );
    server.join().unwrap();
}

#[tokio::test]
async fn response_limit_also_applies_without_content_length() {
    let response = format!(
        "HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n{}",
        "x".repeat(2 * 1024 * 1024 + 1)
    );
    let (client, server) = backend(response);
    assert_eq!(
        client.features(None).await.unwrap_err(),
        ClientError::ResponseTooLarge
    );
    server.join().unwrap();
}

#[tokio::test]
async fn event_catalogue_uses_the_backend_and_preserves_auth() {
    let (client, server) = backend(json(
        200,
        r#"[{"id":"fixture-1","home_team":"Home","away_team":"Away"}]"#,
    ));
    let token = SessionToken::from_storage("test-session".into()).unwrap();
    let value = client.events(Some(&token)).await.unwrap();
    assert_eq!(value[0]["id"], "fixture-1");
    let request = server.join().unwrap().to_lowercase();
    assert!(request.starts_with("get /api/v1/betting/events http/1.1"));
    assert!(request.contains("authorization: bearer test-session"));
}

#[tokio::test]
async fn football_fixtures_use_the_rust_gateway() {
    let (client, server) = backend(json(200, "[]"));
    assert!(client
        .football_matches(None)
        .await
        .unwrap()
        .as_array()
        .unwrap()
        .is_empty());
    assert!(server
        .join()
        .unwrap()
        .starts_with("GET /api/v1/pipeline/matches?limit=50 HTTP/1.1"));
}

#[tokio::test]
async fn chat_sends_prompt_in_the_existing_authenticated_contract() {
    let (client, server) = backend(json(200, r#"{"response":"Published fixture analysis"}"#));
    let token = SessionToken::from_storage("test-session".into()).unwrap();
    let value = client.chat("Analyse this fixture", &token).await.unwrap();
    assert_eq!(value["response"], "Published fixture analysis");
    let request = server.join().unwrap();
    assert!(request.starts_with("POST /api/v1/chat HTTP/1.1"));
    let body: serde_json::Value =
        serde_json::from_str(request.split("\r\n\r\n").nth(1).unwrap()).unwrap();
    assert_eq!(body["prompt"], "Analyse this fixture");
}

#[tokio::test]
async fn prediction_ids_and_chat_limits_reject_bad_requests_before_network_io() {
    let client = ApiClient::new("https://example.invalid").unwrap();
    for id in ["", "../wallet", "1?token=secret", "1/../auth"] {
        assert_eq!(
            client.prediction(id, None).await.unwrap_err(),
            ClientError::InvalidResponse
        );
    }
    let token = SessionToken::from_storage("test-session".into()).unwrap();
    for prompt in [" ".into(), "x".repeat(501), "界".repeat(200)] {
        assert_eq!(
            client.chat(&prompt, &token).await.unwrap_err(),
            ClientError::InvalidResponse
        );
    }
}
