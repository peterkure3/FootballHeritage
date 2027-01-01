use actix_cors::Cors;
use actix_web::{web, App, HttpServer};
use rustls::pki_types::CertificateDer;
use std::rc::Rc;
use tracing::{debug, error, info, warn};
use tracing_subscriber::Layer;
use tracing_subscriber::{layer::SubscriberExt, util::SubscriberInitExt};

mod auth;
mod betting_simple;
mod config;
mod crypto;
mod database;
mod durable_gateway;
mod errors;
mod features;
mod handlers;
mod middleware;
mod models;
mod monitoring;
mod password_work;
mod pick_selection;
mod pipeline_gateway;
mod public_cache;
mod published;
mod published_picks;
mod rag;
mod rates;
#[cfg(test)]
mod session_tests;
mod sessions;
mod shared_limits;
mod utils;

use config::AppConfig;

#[actix_web::main]
async fn main() -> std::io::Result<()> {
    run_server().await
}

pub(crate) async fn run_server() -> std::io::Result<()> {
    let initialized_at = std::time::Instant::now();
    // Initialize tracing
    tracing_subscriber::registry()
        .with(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| "info,football_heritage_backend=debug".into()),
        )
        .with(
            tracing_subscriber::fmt::layer().with_filter(tracing_subscriber::filter::filter_fn(
                |metadata| metadata.target() != "sqlx::postgres::notice",
            )),
        )
        .init();

    // Load configuration
    dotenvy::dotenv().ok();
    let config = AppConfig::from_env().map_err(|e| {
        error!("Failed to load configuration: {}", e);
        std::io::Error::other(e)
    })?;

    info!("Starting Football Heritage Betting API Server");
    if let Ok(value) = std::env::var("DISTRIBUTED_RATE_LIMITS") {
        value
            .parse::<bool>()
            .map_err(|_| std::io::Error::other("Invalid DISTRIBUTED_RATE_LIMITS"))?;
    }
    info!(
        "Environment: {}",
        if config.is_development() {
            "Development"
        } else {
            "Production"
        }
    );

    // Initialize database connection pool
    let pool_settings = database::PoolSettings::from_env(config.is_development())?;
    let db_pool = pool_settings
        .options()
        .connect(&config.database_url)
        .await
        .map_err(|e| {
            error!("Failed to connect to database: {}", e);
            std::io::Error::other("Database connection failed")
        })?;

    info!(
        max_connections = pool_settings.max,
        min_connections = pool_settings.min,
        acquire_timeout_seconds = pool_settings.acquire_seconds,
        "Database pool initialized"
    );

    // Persistent hosts can run the dedicated migration binary with a separate
    // credential, then serve requests with a non-owner account.
    let run_migrations = std::env::var("RUN_MIGRATIONS")
        .unwrap_or_else(|_| "true".into())
        .parse::<bool>()
        .map_err(|_| std::io::Error::other("Invalid RUN_MIGRATIONS"))?;
    if run_migrations {
        sqlx::migrate!("./migrations")
            .run(&db_pool)
            .await
            .map_err(|e| {
                error!("Failed to run database migrations: {}", e);
                std::io::Error::other("Migration failed")
            })?;
    }

    info!("Database startup checks completed successfully");
    info!(
        vercel_ingress = utils::behind_vercel(),
        "Client address source selected"
    );

    // Initialize rate limiters
    let rate_limiters = web::Data::new(rates::RateLimiters::new(&config));

    // Start monitoring service
    let monitoring_service = web::Data::new(monitoring::MonitoringService::new(&config));

    // Initialize auth service (Clone-able, shared across all handlers and middleware)
    let config_arc = std::sync::Arc::new(config.clone());
    let auth_service = auth::AuthService::new(config_arc).with_database(db_pool.clone());
    let ai_picks_service = handlers::ai_picks::AiPicksService::from_env().map_err(|e| {
        error!("Failed to initialize AI Picks service: {}", e);
        std::io::Error::other("AI Picks client initialization failed")
    })?;
    let rag_agent = web::Data::new(
        rag::RagAgent::from_env()
            .map_err(|_| std::io::Error::other("RAG agent configuration is invalid"))?,
    );

    // Initialize TLS configuration if HTTPS is enabled
    let tls_config = if config.https_enabled {
        Some({
            let cert_file = std::fs::File::open(&config.tls_cert_path).map_err(|e| {
                error!("Failed to read TLS certificate: {}", e);
                std::io::Error::other("TLS certificate error")
            })?;
            let mut cert_reader = std::io::BufReader::new(cert_file);
            let certs: Vec<CertificateDer> = rustls_pemfile::certs(&mut cert_reader)
                .collect::<Result<Vec<_>, _>>()
                .map_err(|e| {
                    error!("Failed to parse certificates: {}", e);
                    std::io::Error::other("Certificate parse error")
                })?;

            let key_file = std::fs::File::open(&config.tls_key_path).map_err(|e| {
                error!("Failed to read TLS private key: {}", e);
                std::io::Error::other("TLS key error")
            })?;
            let mut key_reader = std::io::BufReader::new(key_file);
            let key = rustls_pemfile::private_key(&mut key_reader)
                .map_err(|e| {
                    error!("Failed to parse private key: {}", e);
                    std::io::Error::other("Private key parse error")
                })?
                .ok_or_else(|| {
                    error!("No private key found in TLS key file");
                    std::io::Error::other("No TLS private key")
                })?;

            rustls::ServerConfig::builder()
                .with_no_client_auth()
                .with_single_cert(certs, key)
                .map_err(|e| {
                    error!("Failed to create TLS configuration: {}", e);
                    std::io::Error::other("TLS configuration error")
                })?
        })
    } else {
        None
    };

    let workers = match std::env::var("HTTP_WORKERS") {
        Ok(value) => value
            .parse::<usize>()
            .ok()
            .filter(|count| *count > 0)
            .ok_or_else(|| std::io::Error::other("HTTP_WORKERS must be positive"))?,
        Err(_) => num_cpus::get() * 2,
    };
    let bind_addr = format!("{}:{}", config.host, config.port);

    info!("Starting server on {}", bind_addr);
    if config.https_enabled {
        info!("HTTPS enabled with TLS");
    } else {
        warn!("HTTPS disabled - running in insecure mode");
    }

    info!("CORS allowed origins: {:?}", config.allowed_origins);

    // Create HTTP server
    let allowed_origins = config.allowed_origins.clone();
    let auth_service_for_app = auth_service.clone();
    info!(
        initialization_ms = initialized_at.elapsed().as_millis() as u64,
        workers, "Application initialized"
    );
    let server = HttpServer::new(move || {
        // Configure CORS
        let allowed_origins_clone = allowed_origins.clone();
        let cors = Cors::default()
            .allowed_origin_fn(move |origin, _req_head| {
                let origin_str = origin.to_str().unwrap_or("");
                debug!("CORS request from origin: {}", origin_str);
                allowed_origins_clone.contains(&origin_str.to_string())
            })
            .allowed_methods(vec!["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"])
            .allowed_headers(vec![
                actix_web::http::header::AUTHORIZATION,
                actix_web::http::header::CONTENT_TYPE,
                actix_web::http::header::ACCEPT,
                actix_web::http::header::HeaderName::from_static("idempotency-key"),
            ])
            .expose_headers(vec![
                actix_web::http::header::AUTHORIZATION,
                actix_web::http::header::CONTENT_TYPE,
                actix_web::http::header::HeaderName::from_static("x-gateway-pending"),
                actix_web::http::header::HeaderName::from_static("x-data-source"),
                actix_web::http::header::HeaderName::from_static("x-generated-at"),
                actix_web::http::header::HeaderName::from_static("x-fresh-until"),
                actix_web::http::header::HeaderName::from_static("x-request-id"),
                actix_web::http::header::RETRY_AFTER,
            ])
            .supports_credentials()
            .max_age(3600);

        App::new()
            .app_data(web::Data::new(config.clone()))
            .app_data(web::Data::new(db_pool.clone()))
            .app_data(web::Data::new(auth_service_for_app.clone()))
            .app_data(web::Data::new(ai_picks_service.clone()))
            .app_data(rag_agent.clone())
            .app_data(rate_limiters.clone())
            .app_data(monitoring_service.clone())
            .wrap(features::FeatureGate)
            .wrap(middleware::rate_limit::RateLimitMiddleware::new())
            .wrap(cors)
            .wrap(actix_web::middleware::Logger::default())
            .wrap(actix_web::middleware::Compress::default())
            .wrap(actix_web::middleware::NormalizePath::trim())
            .wrap(crate::middleware::security_headers::SecurityHeaders)
            .wrap(middleware::monitoring::Metrics::new(
                monitoring_service.clone(),
            ))
            .service(
                web::scope("/api/v1")
                    .route(
                        "/predictions/{match_id}",
                        web::get().to(published::prediction),
                    )
                    .route("/me/features", web::get().to(features::effective))
                    .route(
                        "/pipeline/{tail:.*}",
                        web::route().to(pipeline_gateway::proxy),
                    )
                    .service(
                        web::scope("/auth")
                            .route("/register", web::post().to(handlers::auth::register))
                            .route("/login", web::post().to(handlers::auth::login))
                            .route("/logout", web::post().to(handlers::auth::logout))
                            .route("/refresh", web::post().to(handlers::auth::refresh))
                            .route(
                                "/verify-email",
                                web::post().to(handlers::auth::verify_email),
                            ),
                    )
                    .configure(|cfg| {
                        handlers::ai_picks::configure(cfg, auth_service_for_app.clone())
                    })
                    .service(
                        web::scope("/intelligence")
                            .route(
                                "/devigged-odds",
                                web::get().to(handlers::intelligence::get_devigged_odds),
                            )
                            .route(
                                "/ev-bets",
                                web::get().to(handlers::intelligence::get_ev_bets),
                            )
                            .route(
                                "/arbitrage",
                                web::get().to(handlers::intelligence::get_arbitrage),
                            )
                            .route(
                                "/refresh",
                                web::post().to(handlers::intelligence::refresh_intelligence),
                            ),
                    )
                    .service(
                        web::scope("/wallet")
                            .wrap(middleware::jwt_auth::RequireAuth::new(
                                auth_service_for_app.clone(),
                            ))
                            .route("/balance", web::get().to(handlers::wallet::get_balance))
                            .route("/deposit", web::post().to(handlers::wallet::deposit))
                            .route("/withdraw", web::post().to(handlers::wallet::withdraw))
                            .route(
                                "/transactions",
                                web::get().to(handlers::wallet::get_transactions),
                            ),
                    )
                    .service(
                        web::scope("/betting")
                            .route("/events", web::get().to(handlers::betting::get_events))
                            .route("/events/{id}", web::get().to(handlers::betting::get_event))
                            .service(
                                web::scope("")
                                    .wrap(middleware::jwt_auth::RequireAuth::new(
                                        auth_service_for_app.clone(),
                                    ))
                                    .route("/bets", web::post().to(handlers::betting::place_bet))
                                    .route("/bets", web::get().to(handlers::betting::get_user_bets))
                                    .route("/bets/{id}", web::get().to(handlers::betting::get_bet)),
                            ),
                    )
                    .service(
                        web::scope("/limits")
                            .wrap(middleware::jwt_auth::RequireAuth::new(
                                auth_service_for_app.clone(),
                            ))
                            .route("/", web::get().to(handlers::limits::get_limits))
                            .route("/", web::put().to(handlers::limits::update_limits))
                            .route(
                                "/self-exclude",
                                web::post().to(handlers::limits::self_exclude),
                            ),
                    )
                    .service(
                        web::scope("/user")
                            .wrap(middleware::jwt_auth::RequireAuth::new(
                                auth_service_for_app.clone(),
                            ))
                            .route("/profile", web::get().to(handlers::user::get_profile))
                            .route("/profile", web::put().to(handlers::user::update_profile))
                            .route("/activity", web::get().to(handlers::user::get_activity))
                            .route("/password", web::put().to(handlers::user::change_password)),
                    )
                    .service(
                        web::scope("/chat")
                            .route("", web::post().to(handlers::chat::chat))
                            .route("/health", web::get().to(handlers::chat::chat_health)),
                    )
                    .service(
                        web::scope("/sports")
                            .route("", web::get().to(handlers::sports::get_sports))
                            .route(
                                "/categories",
                                web::get().to(handlers::sports::get_bet_categories),
                            )
                            .route(
                                "/{sport}/leagues",
                                web::get().to(handlers::sports::get_sport_leagues),
                            ),
                    )
                    .service(
                        web::scope("/player-props")
                            .route("", web::get().to(handlers::player_props::get_player_props))
                            .route(
                                "/event/{id}",
                                web::get().to(handlers::player_props::get_player_props_by_event),
                            ),
                    )
                    .service(
                        web::scope("/parlay")
                            .route(
                                "/calculate",
                                web::post().to(handlers::parlay::calculate_parlay),
                            )
                            .route("/save", web::post().to(handlers::parlay::save_parlay))
                            .route("/saved", web::get().to(handlers::parlay::get_saved_parlays))
                            .route(
                                "/history",
                                web::get().to(handlers::parlay::get_calculation_history),
                            )
                            .route("/{id}", web::get().to(handlers::parlay::get_parlay))
                            .route("/{id}", web::delete().to(handlers::parlay::delete_parlay)),
                    )
                    .service(
                        web::scope("/admin")
                            .configure(features::configure_admin)
                            .wrap(middleware::admin_auth::RequireAdmin::new(Rc::new(
                                auth_service_for_app.clone(),
                            )))
                            // User management
                            .route("/users", web::get().to(handlers::admin::users::list_users))
                            .route(
                                "/users/{id}",
                                web::get().to(handlers::admin::users::get_user_details),
                            )
                            .route(
                                "/users/{id}/status",
                                web::put().to(handlers::admin::users::update_user_status),
                            )
                            .route(
                                "/users/{id}/verify",
                                web::put().to(handlers::admin::users::verify_user),
                            )
                            // Event management
                            .route(
                                "/events",
                                web::get().to(handlers::admin::events::get_all_events),
                            )
                            .route(
                                "/events",
                                web::post().to(handlers::admin::events::create_event),
                            )
                            .route(
                                "/events/{id}",
                                web::get().to(handlers::admin::events::get_event),
                            )
                            .route(
                                "/events/{id}",
                                web::put().to(handlers::admin::events::update_event),
                            )
                            .route(
                                "/events/{id}",
                                web::delete().to(handlers::admin::events::delete_event),
                            )
                            .route(
                                "/events/{id}/status",
                                web::put().to(handlers::admin::events::update_event_status),
                            )
                            // Bet management - Temporarily disabled
                            // .route("/bets", web::get().to(handlers::admin::bets::get_all_bets))
                            // .route("/bets/{id}", web::get().to(handlers::admin::bets::get_bet))
                            // .route("/bets/{id}", web::delete().to(handlers::admin::bets::delete_bet))
                            // .route("/bets/{id}/settle", web::put().to(handlers::admin::bets::settle_bet))
                            // .route("/bets/{id}/void", web::put().to(handlers::admin::bets::void_bet))
                            // Analytics
                            .route(
                                "/analytics/dashboard",
                                web::get().to(handlers::admin::analytics::get_dashboard_metrics),
                            )
                            // Monitoring
                            .route(
                                "/monitoring/fraud-alerts",
                                web::get().to(handlers::admin::monitoring::get_fraud_alerts),
                            )
                            .route(
                                "/monitoring/audit-logs",
                                web::get().to(handlers::admin::monitoring::get_audit_logs),
                            ),
                    ),
            )
            .route("/health", web::get().to(handlers::health::health_check))
            .route("/ready", web::get().to(handlers::health::readiness))
            .route("/metrics", web::get().to(handlers::monitoring::metrics))
            .default_service(web::route().to(handlers::not_found::not_found))
    });

    // Bind server with or without TLS
    if let Some(tls) = tls_config {
        server
            .bind_rustls_0_23(bind_addr, tls)?
            .workers(workers)
            .run()
            .await
    } else {
        server.bind(bind_addr)?.workers(workers).run().await
    }
}
