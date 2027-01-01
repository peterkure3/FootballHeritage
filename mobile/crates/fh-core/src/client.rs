use crate::{AuthResponse, FeaturePolicy, SessionToken, SportsResponse};
use reqwest::{header, redirect::Policy, Client, RequestBuilder, Url};
use serde::{de::DeserializeOwned, Serialize};
use std::{net::IpAddr, time::Duration};

const MAX_RESPONSE_BYTES: usize = 2 * 1024 * 1024;

#[derive(Debug, thiserror::Error, PartialEq, Eq)]
pub enum ClientError {
    #[error("Use a backend HTTPS origin without credentials, query, or fragment")]
    InvalidOrigin,
    #[error("Invalid session token")]
    InvalidToken,
    #[error("HTTP client initialization failed")]
    Initialization,
    #[error("Request timed out")]
    Timeout,
    #[error("Backend connection failed")]
    Connection,
    #[error("Backend response exceeded the size limit")]
    ResponseTooLarge,
    #[error("Backend returned an invalid response")]
    InvalidResponse,
    #[error("Backend returned HTTP {status}")]
    Http { status: u16 },
}

impl ClientError {
    pub fn requires_sign_in(&self) -> bool {
        matches!(self, Self::Http { status: 401 })
    }
}

/// One reusable connection pool per application. Requests are never retried or
/// redirected; a gateway 202 remains pending instead of masquerading as data.
#[derive(Clone)]
pub struct ApiClient {
    http: Client,
    base: Url,
}

impl ApiClient {
    pub fn new(origin: &str) -> Result<Self, ClientError> {
        Self::build(origin, false)
    }

    /// Explicit opt-in for adb reverse / desktop tests, restricted to literal
    /// loopback addresses. DNS names and emulator host aliases are not accepted.
    pub fn for_loopback_development(origin: &str) -> Result<Self, ClientError> {
        Self::build(origin, true)
    }

    fn build(origin: &str, loopback: bool) -> Result<Self, ClientError> {
        let mut base = Url::parse(origin).map_err(|_| ClientError::InvalidOrigin)?;
        let is_loopback = base
            .host_str()
            .and_then(|host| host.trim_matches(['[', ']']).parse::<IpAddr>().ok())
            .is_some_and(|ip| ip.is_loopback());
        if base.host_str().is_none()
            || !base.username().is_empty()
            || base.password().is_some()
            || base.query().is_some()
            || base.fragment().is_some()
            || !matches!(base.path(), "/" | "/api/v1" | "/api/v1/")
            || !(base.scheme() == "https" || (loopback && is_loopback && base.scheme() == "http"))
        {
            return Err(ClientError::InvalidOrigin);
        }
        base.set_path("/api/v1/");
        let http = Client::builder()
            .redirect(Policy::none())
            .connect_timeout(Duration::from_secs(10))
            .timeout(Duration::from_secs(30))
            .pool_idle_timeout(Duration::from_secs(60))
            .user_agent("FootballHeritage-Mobile/0.1")
            .build()
            .map_err(|_| ClientError::Initialization)?;
        Ok(Self { http, base })
    }

    fn endpoint(&self, path: &str) -> Url {
        // All call sites use fixed paths, never untrusted URL fragments.
        let mut endpoint = self.base.clone();
        endpoint.set_path(&format!("/api/v1/{path}"));
        endpoint
    }

    pub async fn login(&self, email: &str, password: &str) -> Result<AuthResponse, ClientError> {
        #[derive(Serialize)]
        struct Login<'a> {
            email: &'a str,
            password: &'a str,
        }
        self.send(
            self.http
                .post(self.endpoint("auth/login"))
                .json(&Login { email, password }),
        )
        .await
    }

    pub async fn features(
        &self,
        token: Option<&SessionToken>,
    ) -> Result<FeaturePolicy, ClientError> {
        let request = self.http.get(self.endpoint("me/features"));
        self.send(Self::authenticate(request, token)?).await
    }

    pub async fn sports(
        &self,
        token: Option<&SessionToken>,
    ) -> Result<SportsResponse, ClientError> {
        let request = self.http.get(self.endpoint("sports"));
        self.send(Self::authenticate(request, token)?).await
    }

    pub async fn football_matches(
        &self,
        token: Option<&SessionToken>,
    ) -> Result<serde_json::Value, ClientError> {
        self.send(Self::authenticate(
            self.http
                .get(self.endpoint("pipeline/matches"))
                .query(&[("limit", "50")]),
            token,
        )?)
        .await
    }

    pub async fn events(
        &self,
        token: Option<&SessionToken>,
    ) -> Result<serde_json::Value, ClientError> {
        self.send(Self::authenticate(
            self.http.get(self.endpoint("betting/events")),
            token,
        )?)
        .await
    }

    pub async fn prediction(
        &self,
        id: &str,
        token: Option<&SessionToken>,
    ) -> Result<serde_json::Value, ClientError> {
        if id.is_empty()
            || id.len() > 128
            || !id
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
        {
            return Err(ClientError::InvalidResponse);
        }
        self.send(Self::authenticate(
            self.http.get(self.endpoint(&format!("predictions/{id}"))),
            token,
        )?)
        .await
    }

    pub async fn chat(
        &self,
        prompt: &str,
        token: &SessionToken,
    ) -> Result<serde_json::Value, ClientError> {
        if prompt.trim().is_empty() || prompt.len() > 500 {
            return Err(ClientError::InvalidResponse);
        }
        self.send(Self::authenticate(
            self.http
                .post(self.endpoint("chat"))
                .json(&serde_json::json!({"prompt":prompt})),
            Some(token),
        )?)
        .await
    }

    /// On success the host deletes its stored token. On failure keep a revocation
    /// action pending; local credential deletion alone cannot revoke a session.
    pub async fn logout(&self, token: &SessionToken) -> Result<(), ClientError> {
        #[derive(serde::Deserialize)]
        struct Logout {
            message: String,
        }
        let request = self.http.post(self.endpoint("auth/logout"));
        let response: Logout = self.send(Self::authenticate(request, Some(token))?).await?;
        if response.message != "Logged out successfully" {
            return Err(ClientError::InvalidResponse);
        }
        Ok(())
    }

    fn authenticate(
        request: RequestBuilder,
        token: Option<&SessionToken>,
    ) -> Result<RequestBuilder, ClientError> {
        match token {
            Some(token) => {
                let mut value =
                    header::HeaderValue::from_str(&format!("Bearer {}", token.expose()))
                        .map_err(|_| ClientError::InvalidToken)?;
                value.set_sensitive(true);
                Ok(request.header(header::AUTHORIZATION, value))
            }
            None => Ok(request),
        }
    }

    async fn send<T: DeserializeOwned>(&self, request: RequestBuilder) -> Result<T, ClientError> {
        let mut response = request
            .header(header::ACCEPT, "application/json")
            .header(header::CACHE_CONTROL, "no-store")
            .send()
            .await
            .map_err(connection_error)?;
        if response.status().as_u16() != 200 {
            return Err(ClientError::Http {
                status: response.status().as_u16(),
            });
        }
        if response
            .content_length()
            .is_some_and(|size| size > MAX_RESPONSE_BYTES as u64)
        {
            return Err(ClientError::ResponseTooLarge);
        }
        let mut body = zeroize::Zeroizing::new(Vec::new());
        while let Some(chunk) = response.chunk().await.map_err(connection_error)? {
            if chunk.len() > MAX_RESPONSE_BYTES - body.len() {
                return Err(ClientError::ResponseTooLarge);
            }
            body.extend_from_slice(&chunk);
        }
        // Never include response bodies, URLs, or serde errors in diagnostics:
        // they may contain credentials or server-side details.
        serde_json::from_slice(&body).map_err(|_| ClientError::InvalidResponse)
    }
}

fn connection_error(error: reqwest::Error) -> ClientError {
    if error.is_timeout() {
        ClientError::Timeout
    } else {
        ClientError::Connection
    }
}
