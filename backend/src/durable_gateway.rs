//! Approved response snapshots and explicit asynchronous computation, never local HTTP.
use actix_web::{http::StatusCode, web, HttpRequest, HttpResponse};
use chrono::{DateTime, Utc};
use serde::Deserialize;
use serde_json::{json, Value};
use sqlx::PgPool;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::OnceLock;
use uuid::Uuid;

use crate::features::{self, FeatureError};

static CACHE_HITS: AtomicU64 = AtomicU64::new(0);
static CACHE_MISSES: AtomicU64 = AtomicU64::new(0);

pub fn cache_metrics() -> (u64, u64) {
    (
        CACHE_HITS.load(Ordering::Relaxed),
        CACHE_MISSES.load(Ordering::Relaxed),
    )
}

#[derive(Deserialize)]
pub struct Route {
    pub method: String,
    pub path: String,
    pub admin: bool,
    pub side_effect: bool,
    pub ttl_seconds: i64,
}

pub fn route(method: &str, path: &str) -> Option<&'static Route> {
    static ROUTES: OnceLock<Vec<Route>> = OnceLock::new();
    let routes = ROUTES.get_or_init(|| {
        serde_json::from_str(include_str!("../contracts/gateway_routes.json"))
            .expect("Bundled gateway manifest must be valid")
    });
    // Exact routes take precedence over parameters, as in FastAPI's reviewed table.
    routes
        .iter()
        .filter(|r| r.method == method)
        .find(|r| r.path == path)
        .or_else(|| {
            routes.iter().find(|r| {
                r.method == method
                    && r.path.split('/').count() == path.split('/').count()
                    && r.path
                        .split('/')
                        .zip(path.split('/'))
                        .all(|(pattern, value)| {
                            (pattern.starts_with('{') && !value.is_empty()) || pattern == value
                        })
            })
        })
}

#[cfg(test)]
mod settled_tests {
    #[test]
    fn full_queue_allows_polling_but_not_expired_snapshot_requeues() {
        for state in [None, Some("completed"), Some("failed")] {
            assert!(super::queue_is_full(128, state, false));
            assert!(!super::queue_is_full(127, state, false));
        }
        for state in [Some("queued"), Some("running")] {
            assert!(!super::queue_is_full(128, state, false));
            assert!(!super::queue_is_full(128, state, true));
        }
    }
    #[test]
    fn anonymous_reads_cannot_take_places_reserved_for_signed_in_work() {
        assert!(!super::queue_is_full(95, None, true));
        assert!(super::queue_is_full(96, None, true));
        assert!(!super::queue_is_full(96, None, false));
    }
    #[test]
    fn cached_manifest_preserves_every_exact_contract_and_parameter_precedence() {
        let contracts: Vec<super::Route> =
            serde_json::from_str(include_str!("../contracts/gateway_routes.json")).unwrap();
        for contract in contracts {
            let found = super::route(&contract.method, &contract.path).unwrap();
            assert_eq!(
                (
                    &found.path,
                    found.admin,
                    found.side_effect,
                    found.ttl_seconds
                ),
                (
                    &contract.path,
                    contract.admin,
                    contract.side_effect,
                    contract.ttl_seconds
                )
            );
        }
        assert!(
            super::route("GET", "predictions/validate-data")
                .unwrap()
                .admin
        );
        assert!(!super::route("GET", "predictions/42").unwrap().admin);
    }

    #[test]
    #[ignore = "explicit microbenchmark, not a capacity assertion"]
    fn benchmark_route_lookup() {
        let iterations = 10000;
        let start = std::time::Instant::now();
        for _ in 0..iterations {
            let routes: Vec<super::Route> = serde_json::from_str(std::hint::black_box(
                include_str!("../contracts/gateway_routes.json"),
            ))
            .unwrap();
            std::hint::black_box(
                routes
                    .iter()
                    .find(|route| route.method == "GET" && route.path == "health"),
            );
        }
        let before = start.elapsed();
        let start = std::time::Instant::now();
        for _ in 0..iterations {
            std::hint::black_box(super::route("GET", std::hint::black_box("health")));
        }
        println!(
            "route_lookup iterations={iterations} before_ms={} after_ms={}",
            before.as_secs_f64() * 1000.0,
            start.elapsed().as_secs_f64() * 1000.0
        );
    }
    #[test]
    fn sport_schedule_route_is_read_only_and_sports_gated() {
        let path = "sport-schedule/nba";
        let contract = super::route("GET", path).expect("sport schedule must be published");
        assert!(!contract.admin);
        assert!(!contract.side_effect);
        assert_eq!(contract.ttl_seconds, 300);
        assert!(super::route("POST", path).is_none());
        assert_eq!(
            crate::features::route_features("/api/v1/pipeline/sport-schedule/nba"),
            vec!["sports"]
        );
    }

    #[test]
    fn settled_performance_route_is_read_only() {
        for sport in ["nba", "ncaab"] {
            let path = format!("betting-intel/{sport}/settled-performance");
            let contract = super::route("GET", &path).expect("settled feed must be published");
            assert!(!contract.admin);
            assert!(!contract.side_effect);
            assert_eq!(contract.ttl_seconds, 300);
            assert!(super::route("POST", &path).is_none());
        }
    }
}

#[derive(sqlx::FromRow)]
struct Job {
    id: Uuid,
    state: String,
    response_status: Option<i32>,
    response: Option<Value>,
    generated_at: Option<DateTime<Utc>>,
    fresh_until: Option<DateTime<Utc>>,
}

fn unavailable(code: &str) -> HttpResponse {
    HttpResponse::ServiceUnavailable().insert_header(("Cache-Control","no-store"))
        .json(json!({"status":"unavailable","error":{"code":code,"message":"Published computation is unavailable. Try again later."}}))
}

pub async fn serve(
    req: HttpRequest,
    body: web::Bytes,
    pool: web::Data<PgPool>,
) -> Result<HttpResponse, FeatureError> {
    let tail = req.match_info().query("tail").to_string();
    serve_path(req, body, pool, &tail).await
}

pub async fn serve_path(
    req: HttpRequest,
    body: web::Bytes,
    pool: web::Data<PgPool>,
    tail: &str,
) -> Result<HttpResponse, FeatureError> {
    let Some(contract) = route(req.method().as_str(), tail) else {
        return Ok(
            HttpResponse::NotFound().json(json!({"error":{"code":"UNKNOWN_PIPELINE_ROUTE"}}))
        );
    };
    if body.len() > 262144
        || req.query_string().len() > 8192
        || tail.len() > 512
        || tail
            .chars()
            .any(|c| !(c.is_alphanumeric() || "-_/.".contains(c)))
        || tail.split('/').any(|s| s == "." || s == "..")
    {
        return Err(FeatureError::Invalid);
    }
    let parsed = reqwest::Url::parse(&format!("http://gateway.invalid/?{}", req.query_string()))
        .map_err(|_| FeatureError::Invalid)?;
    let mut pairs: Vec<(String, String)> = parsed
        .query_pairs()
        .map(|(k, v)| (k.into_owned(), v.into_owned()))
        .collect();
    // Stable key sorting preserves repeated-value order (FastAPI uses the last scalar).
    pairs.sort_by(|a, b| a.0.cmp(&b.0));
    let refresh = pairs
        .iter()
        .any(|(k, v)| k == "refresh" && !matches!(v.as_str(), "false" | "0" | ""));
    let admin = contract.admin || refresh;
    let side_effect = contract.side_effect || refresh;
    let private = req.method() != actix_web::http::Method::GET || admin;
    let owner = if admin {
        Some(features::administrator(&req, &pool).await?)
    } else if private {
        Some(
            features::identity(&req, &pool)
                .await?
                .0
                .ok_or(FeatureError::Unauthorized)?,
        )
    } else {
        None
    };
    let nonce = if private || side_effect {
        let Some(value) = req
            .headers()
            .get("Idempotency-Key")
            .and_then(|v| v.to_str().ok())
            .and_then(|v| Uuid::parse_str(v).ok())
        else {
            return Ok(HttpResponse::PreconditionRequired().json(json!({"error":{"code":"IDEMPOTENCY_KEY_REQUIRED","message":"Send a UUID Idempotency-Key and reuse it while polling this operation."}})));
        };
        Some(value)
    } else {
        None
    };
    let body: Value = if body.is_empty() {
        Value::Null
    } else {
        serde_json::from_slice(&body).map_err(|_| FeatureError::Invalid)?
    };
    let envelope = json!({"schema_version":1,"method":req.method().as_str(),"path":tail,"query":pairs,"body":body,
        "ttl_seconds":contract.ttl_seconds,"side_effect":side_effect,"admin":admin});
    let key = hex::encode(ring::digest::digest(
        &ring::digest::SHA256,
        serde_json::to_vec(&json!([owner, nonce, envelope]))
            .map_err(|_| FeatureError::Invalid)?
            .as_slice(),
    ));
    let config = req
        .app_data::<web::Data<crate::config::AppConfig>>()
        .ok_or(FeatureError::Invalid)?;
    let client = crate::utils::rate_limit_key(&crate::utils::extract_ip_address(&req));
    let allowances = PUBLIC_COMPUTATIONS.map(|(name, limit, window)| Allowance {
        key: crate::shared_limits::hashed_key(config, name, &client),
        limit,
        window,
    });
    let Some(stream) = std::env::var("PUBLICATION_STREAM_ID")
        .ok()
        .and_then(|v| v.parse::<Uuid>().ok())
    else {
        return Ok(unavailable("PUBLICATION_STREAM_NOT_CONFIGURED"));
    };
    let result = tokio::time::timeout(
        std::time::Duration::from_secs(8),
        resolve(
            &pool,
            stream,
            Requester {
                owner,
                nonce,
                allowances: &allowances,
            },
            &key,
            &envelope,
            side_effect,
        ),
    )
    .await;
    match result {
        Ok(Ok(response)) => Ok(response),
        Ok(Err(error)) => {
            if let Some(database_error) = error.as_database_error() {
                tracing::warn!(code=?database_error.code(), message=database_error.message(), "Durable gateway database query failed");
            } else {
                tracing::warn!("Durable gateway storage or decoding unavailable");
            }
            Ok(unavailable("PUBLICATION_DATABASE_UNAVAILABLE"))
        }
        _ => Ok(unavailable("PUBLICATION_DATABASE_UNAVAILABLE")),
    }
}

/// New computations one address may start through public reads: name, limit, seconds.
/// Published answers and polling are free; only queueing work is counted.
const PUBLIC_COMPUTATIONS: [(&str, i64, i32); 2] = [
    ("public-computation-minute", 30, 60),
    ("public-computation-hour", 300, 3600),
];

struct Allowance {
    key: String,
    limit: i64,
    window: i32,
}

struct Requester<'a> {
    owner: Option<Uuid>,
    nonce: Option<Uuid>,
    allowances: &'a [Allowance],
}

async fn resolve(
    pool: &PgPool,
    stream: Uuid,
    requester: Requester<'_>,
    key: &str,
    envelope: &Value,
    side_effect: bool,
) -> Result<HttpResponse, sqlx::Error> {
    let Requester {
        owner,
        nonce,
        allowances,
    } = requester;
    // A completed response needs one approved-source read, not a queue lock or
    // enqueue transaction. Keep cache hits independent across API instances.
    let cached: Option<Job> = sqlx::query_as("SELECT j.id,j.state,j.response_status,j.response,j.generated_at,j.fresh_until FROM published.gateway_jobs j JOIN published.sources s USING(stream_id) WHERE j.stream_id=$1 AND j.request_key=$2 AND s.enabled AND j.state='completed' AND ($3 OR j.fresh_until>NOW())")
        .bind(stream).bind(key).bind(nonce.is_some()).fetch_optional(pool).await?;
    if let Some(job) = cached {
        CACHE_HITS.fetch_add(1, Ordering::Relaxed);
        return Ok(completed_response(job));
    }
    CACHE_MISSES.fetch_add(1, Ordering::Relaxed);
    let mut tx = pool.begin().await?;
    sqlx::query("SET LOCAL statement_timeout='3s'")
        .execute(&mut *tx)
        .await?;
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended($1,0))")
        .bind(format!("gateway-queue:{stream}"))
        .execute(&mut *tx)
        .await?;
    let source: Option<Uuid> = sqlx::query_scalar(
        "SELECT stream_id FROM published.sources WHERE stream_id=$1 AND enabled",
    )
    .bind(stream)
    .fetch_optional(&mut *tx)
    .await?;
    if source.is_none() {
        return Ok(unavailable("PUBLICATION_SOURCE_UNAVAILABLE"));
    }
    if let Some(nonce) = nonce {
        let existing: Option<String> = sqlx::query_scalar("SELECT request_key FROM published.gateway_jobs WHERE stream_id=$1 AND owner_id=$2 AND request_nonce=$3")
            .bind(stream).bind(owner).bind(nonce).fetch_optional(&mut *tx).await?;
        if existing.is_some_and(|existing| existing != key) {
            return Ok(
                HttpResponse::Conflict().json(json!({"error":{"code":"IDEMPOTENCY_KEY_CONFLICT"}}))
            );
        }
    }
    let active: i64 = sqlx::query_scalar("SELECT count(*) FROM published.gateway_jobs WHERE stream_id=$1 AND state IN ('queued','running')")
        .bind(stream).fetch_one(&mut *tx).await?;
    let existing: Option<String> = sqlx::query_scalar(
        "SELECT state FROM published.gateway_jobs WHERE stream_id=$1 AND request_key=$2",
    )
    .bind(stream)
    .bind(key)
    .fetch_optional(&mut *tx)
    .await?;
    if queue_is_full(active, existing.as_deref(), nonce.is_none()) {
        return Ok(HttpResponse::TooManyRequests()
            .insert_header(("Retry-After", "5"))
            .json(json!({"error":{"code":"COMPUTATION_QUEUE_FULL"}})));
    }
    if existing.is_none() && owner.is_some() {
        let count: i64 = sqlx::query_scalar("SELECT count(*) FROM published.gateway_jobs WHERE stream_id=$1 AND owner_id=$2 AND state IN ('queued','running')")
            .bind(stream).bind(owner).fetch_one(&mut *tx).await?;
        if count >= 16 {
            return Ok(HttpResponse::TooManyRequests()
                .json(json!({"error":{"code":"USER_COMPUTATION_QUEUE_FULL"}})));
        }
    }
    let inserted = sqlx::query("INSERT INTO published.gateway_jobs(stream_id,request_key,id,owner_id,request_nonce,request,side_effect) VALUES($1,$2,$3,$4,$5,$6,$7) ON CONFLICT DO NOTHING")
        .bind(stream).bind(key).bind(Uuid::new_v4()).bind(owner).bind(nonce).bind(envelope).bind(side_effect).execute(&mut *tx).await?.rows_affected();
    // Reuse public GET snapshots until their explicit freshness deadline. Private
    // idempotency responses are immutable; a new operation must use a new UUID.
    if nonce.is_none() {
        let requeued = sqlx::query("UPDATE published.gateway_jobs SET state='queued',attempts=0,created_at=NOW() WHERE stream_id=$1 AND request_key=$2 AND ((state='completed' AND fresh_until<NOW()) OR (state='failed' AND created_at<NOW()-INTERVAL '5 minutes'))")
            .bind(stream).bind(key).execute(&mut *tx).await?.rows_affected();
        if inserted + requeued > 0 {
            crate::shared_limits::prune(&mut tx).await?;
            for allowance in allowances {
                if !crate::shared_limits::acquire(
                    &mut *tx,
                    &allowance.key,
                    allowance.limit,
                    allowance.window,
                )
                .await?
                {
                    // Dropping the transaction also withdraws the queued job.
                    return Ok(HttpResponse::TooManyRequests()
                        .insert_header(("Retry-After", "60"))
                        .insert_header(("Cache-Control", "no-store"))
                        .json(json!({"error":{"code":"PUBLIC_COMPUTATION_LIMIT",
                            "message":"Too many new views were requested. Try again shortly."}})));
                }
            }
        }
    }
    let job: Job = sqlx::query_as("SELECT id,state,response_status,response,generated_at,fresh_until FROM published.gateway_jobs WHERE stream_id=$1 AND request_key=$2")
        .bind(stream).bind(key).fetch_one(&mut *tx).await?;
    tx.commit().await?;
    if job.state == "completed" {
        return Ok(completed_response(job));
    }
    if matches!(job.state.as_str(), "failed" | "indeterminate") {
        return Ok(unavailable(if job.state == "indeterminate" {
            "COMPUTATION_OUTCOME_UNKNOWN"
        } else {
            "COMPUTATION_FAILED"
        }));
    }
    if job.state == "queued" {
        wake_worker().await;
    }
    Ok(HttpResponse::Accepted().insert_header(("Retry-After","2")).insert_header(("Cache-Control","no-store"))
        .insert_header(("X-Gateway-Pending","1"))
        .json(json!({"status":"pending","job_id":job.id,"state":job.state,"message":"The requested output is awaiting publication."})))
}

/// Tell a sleeping worker that work is queued. The queue stays authoritative, so
/// a failed or unconfigured wake-up only delays the job until the next poll.
async fn wake_worker() {
    static TARGET: OnceLock<Option<(reqwest::Client, String, String)>> = OnceLock::new();
    let target = TARGET.get_or_init(|| {
        let url = std::env::var("GATEWAY_WAKE_URL").ok()?;
        let token = std::env::var("GATEWAY_WAKE_TOKEN").ok()?;
        if !url.starts_with("https://") || token.len() < 32 {
            tracing::warn!("Gateway wake-up settings are invalid; relying on polling");
            return None;
        }
        let client = reqwest::Client::builder()
            .timeout(std::time::Duration::from_millis(1500))
            .redirect(reqwest::redirect::Policy::none())
            .build()
            .ok()?;
        Some((client, url, token))
    });
    if let Some((client, url, token)) = target {
        let accepted = client.post(url).bearer_auth(token).send().await;
        if !accepted.is_ok_and(|response| response.status().is_success()) {
            tracing::warn!("Gateway worker did not accept a wake-up");
        }
    }
}

/// Anonymous reads stop earlier, keeping places for signed-in and admin work.
fn queue_is_full(active: i64, existing: Option<&str>, public: bool) -> bool {
    active >= if public { 96 } else { 128 } && !matches!(existing, Some("queued" | "running"))
}

fn completed_response(job: Job) -> HttpResponse {
    let status = StatusCode::from_u16(job.response_status.unwrap_or(503) as u16)
        .unwrap_or(StatusCode::SERVICE_UNAVAILABLE);
    HttpResponse::build(status)
        .insert_header(("Cache-Control", "no-store"))
        .insert_header(("X-Data-Source", "published-postgresql"))
        .insert_header((
            "X-Generated-At",
            job.generated_at.map(|v| v.to_rfc3339()).unwrap_or_default(),
        ))
        .insert_header((
            "X-Fresh-Until",
            job.fresh_until.map(|v| v.to_rfc3339()).unwrap_or_default(),
        ))
        .json(job.response.unwrap_or(Value::Null))
}
