use super::*;
use crate::{
    auth::AuthService,
    handlers::{limits, parlay, user},
};
use actix_web::{
    http::Method,
    test::{self, TestRequest},
    App,
};
use std::sync::Arc;

/// Amounts arrive as strings whose trailing zeros do not matter.
fn money(value: &Value) -> bigdecimal::BigDecimal {
    value.as_str().unwrap().parse().unwrap()
}

#[actix_web::test]
async fn parlays_limits_and_activity_use_the_signed_in_user() {
    let Ok(url) = std::env::var("FEATURE_TEST_DATABASE_URL") else {
        eprintln!("SKIP betting DB tests: use an isolated FEATURE_TEST_DATABASE_URL");
        return;
    };
    let bootstrap = PgPool::connect(&url).await.unwrap();
    // The migrations create a fixed "published" schema, so a second full chain
    // needs its own database rather than its own schema.
    let database = format!("betting_test_{}", Uuid::new_v4().simple());
    sqlx::query(&format!("CREATE DATABASE {database}"))
        .execute(&bootstrap)
        .await
        .unwrap();
    let options: sqlx::postgres::PgConnectOptions = url.parse().unwrap();
    let pool = sqlx::postgres::PgPoolOptions::new()
        .max_connections(4)
        .connect_with(options.database(&database))
        .await
        .unwrap();
    sqlx::migrate!("./migrations").run(&pool).await.unwrap();

    let config = super::integration_tests::config();
    let auth = AuthService::new(Arc::new(config.clone()));
    let mut users = Vec::new();
    for name in ["player", "other"] {
        let mut account = super::integration_tests::user("user");
        account.email = format!("{name}@example.test");
        sqlx::query("INSERT INTO users(id,email,password_hash,first_name,last_name,date_of_birth,role,is_active) VALUES($1,$2,'test-only','Test','Account','1990-01-01','user',TRUE)")
            .bind(account.id).bind(&account.email).execute(&pool).await.unwrap();
        auth.create_session(
            &account,
            &account.id.to_string(),
            "127.0.0.1",
            "betting-test",
        );
        let token = auth
            .generate_token(&account, &account.id.to_string())
            .unwrap();
        users.push((account.id, token));
    }
    let (event, synced) = (Uuid::new_v4(), Uuid::new_v4());
    for (id, source, external) in [
        (event, None, None),
        (synced, Some("football_pipeline"), Some("4242")),
        (Uuid::new_v4(), Some("nba_pipeline"), Some("77")),
    ] {
        sqlx::query("INSERT INTO events(id,sport,league,home_team,away_team,event_date,external_source,external_id) VALUES($1,'SOCCER','EPL','Home','Away',NOW()+INTERVAL '1 day',$2,$3)")
            .bind(id).bind(source).bind(external).execute(&pool).await.unwrap();
    }

    let app = test::init_service(
        App::new()
            .app_data(web::Data::new(pool.clone()))
            .app_data(web::Data::new(config))
            .app_data(web::Data::new(auth.clone()))
            .wrap(FeatureGate)
            .service(
                web::scope("/api/v1")
                    .configure(|cfg| parlay::configure(cfg, auth.clone()))
                    .configure(|cfg| limits::configure(cfg, auth.clone()))
                    .service(
                        web::scope("/user")
                            .wrap(crate::middleware::jwt_auth::RequireAuth::new(auth.clone()))
                            .route("/activity", web::get().to(user::get_activity)),
                    ),
            ),
    )
    .await;
    // One request as `who` (None is signed out), returning the status and body.
    macro_rules! call {
        ($method:expr, $path:expr, $who:expr, $body:expr) => {{
            let who: Option<usize> = $who;
            let mut request = TestRequest::default()
                .method($method)
                .uri(&format!("/api/v1{}", $path));
            if let Some(index) = who {
                request =
                    request.insert_header(("Authorization", format!("Bearer {}", users[index].1)));
            }
            let body: Option<Value> = $body;
            if let Some(body) = body {
                request = request.set_json(body);
            }
            let response = test::call_service(&app, request.to_request()).await;
            let status = response.status().as_u16();
            let bytes = test::read_body(response).await;
            (
                status,
                serde_json::from_slice::<Value>(&bytes).unwrap_or(Value::Null),
            )
        }};
    }
    let leg = |ids: Value, selection: &str| {
        let mut leg = json!({"team":"Home","odds":100,"win_prob":0.5,"bet_type":"MONEYLINE","selection":selection});
        leg.as_object_mut()
            .unwrap()
            .extend(ids.as_object().unwrap().clone());
        leg
    };
    let slip = |second: Value| json!({"name":"Test slip","stake":10,"bets":[leg(json!({"event_id":event}), "HOME"), second]});

    // Parlay routes need a session.
    for (method, path) in [
        (Method::POST, "/parlay/calculate"),
        (Method::POST, "/parlay/save"),
        (Method::GET, "/parlay/saved"),
        (Method::GET, "/parlay/history"),
        (Method::GET, "/limits/"),
    ] {
        assert_eq!(call!(method, path, None, None).0, 401, "{path}");
    }

    // Pipeline match IDs resolve to the synced event; unknown ones do not.
    let good = slip(leg(json!({"match_id":4242}), "AWAY"));
    let (status, body) = call!(
        Method::POST,
        "/parlay/calculate",
        Some(0),
        Some(good.clone())
    );
    assert_eq!(status, 200, "{body}");
    assert_eq!(body["combined_odds"], 4.0);
    for ids in [
        json!({"match_id":77}),
        json!({"event_id":Uuid::nil()}),
        json!({}),
    ] {
        for path in ["/parlay/calculate", "/parlay/save"] {
            let bad = slip(leg(ids.clone(), "HOME"));
            assert_eq!(
                call!(Method::POST, path, Some(0), Some(bad)).0,
                404,
                "{ids}"
            );
        }
    }
    let draw = slip(leg(json!({"match_id":4242}), "DRAW"));
    assert_eq!(
        call!(
            Method::POST,
            "/parlay/calculate",
            Some(0),
            Some(draw.clone())
        )
        .0,
        200
    );
    assert_eq!(
        call!(Method::POST, "/parlay/save", Some(0), Some(draw)).0,
        400
    );

    let (status, saved) = call!(Method::POST, "/parlay/save", Some(0), Some(good));
    assert_eq!(status, 201, "{saved}");
    let path = format!("/parlay/{}", saved["id"].as_str().unwrap());
    let (status, detail) = call!(Method::GET, path, Some(0), None);
    assert_eq!(status, 200, "{detail}");
    assert_eq!(detail["legs"][1]["event_id"], json!(synced));
    assert_eq!(call!(Method::GET, path, Some(1), None).0, 404);
    let (status, list) = call!(Method::GET, "/parlay/saved", Some(0), None);
    assert_eq!((status, list.as_array().map(Vec::len)), (200, Some(1)));
    let (status, history) = call!(Method::GET, "/parlay/history", Some(0), None);
    assert_eq!((status, history.as_array().map(Vec::len)), (200, Some(2)));
    assert_eq!(money(&history[0]["total_stake"]), 10.into());
    let (_, history) = call!(Method::GET, "/parlay/history", Some(1), None);
    assert_eq!(history, json!([]));

    // Limits belong to the caller, and a missing row is created on first write.
    let (status, body) = call!(Method::GET, "/limits/", Some(0), None);
    assert_eq!((status, &body["max_single_bet"]), (200, &Value::Null));
    let change = json!({"max_single_bet":"25"});
    assert_eq!(call!(Method::PUT, "/limits/", Some(0), Some(change)).0, 200);
    let negative = json!({"daily_bet_limit":"-1"});
    assert_eq!(
        call!(Method::PUT, "/limits/", Some(0), Some(negative)).0,
        400
    );
    let (_, body) = call!(Method::GET, "/limits/", Some(0), None);
    assert_eq!(money(&body["max_single_bet"]), 25.into());
    let (_, body) = call!(Method::GET, "/limits/", Some(1), None);
    assert_eq!(body["max_single_bet"], Value::Null);

    // Self-exclusion is stored, and cannot be shortened or cancelled.
    let exclude = |days: i64| Some(json!({"duration_days":days}));
    let (status, first) = call!(Method::POST, "/limits/self-exclude", Some(0), exclude(30));
    assert_eq!(status, 200, "{first}");
    let (_, second) = call!(Method::POST, "/limits/self-exclude", Some(0), exclude(1));
    assert_eq!(first["excluded_until"], second["excluded_until"]);
    for days in [0, -30, i64::MAX] {
        assert_eq!(
            call!(Method::POST, "/limits/self-exclude", Some(0), exclude(days)).0,
            400
        );
    }
    let (_, body) = call!(Method::GET, "/limits/", Some(0), None);
    assert_eq!(body["self_excluded_until"], first["excluded_until"]);
    let rows: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM gambling_limits")
        .fetch_one(&pool)
        .await
        .unwrap();
    assert_eq!(rows, 1);

    // Win rate counts bets with the stored upper-case status.
    for status in ["WON", "LOST"] {
        sqlx::query("INSERT INTO bets(user_id,event_id,bet_type,selection,odds,amount,potential_win,status) VALUES($1,$2,'MONEYLINE','HOME',100,10,20,$3)")
            .bind(users[0].0).bind(event).bind(status).execute(&pool).await.unwrap();
    }
    let (status, body) = call!(Method::GET, "/user/activity", Some(0), None);
    assert_eq!((status, &body["win_rate"]), (200, &json!(50.0)));
    assert_eq!(money(&body["total_won"]), 20.into());

    pool.close().await;
    sqlx::query(&format!("DROP DATABASE {database}"))
        .execute(&bootstrap)
        .await
        .unwrap();
    bootstrap.close().await;
}
