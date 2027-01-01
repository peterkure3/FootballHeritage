//! GPUI renderer hosted by an Android Kotlin Activity. JNI never owns GPUI entities.
// The transitive NativeActivity glue references this symbol even though our APK
// uses a plain Kotlin Activity. It must exist for dlopen; this entry is never run.
#[no_mangle]
pub fn android_main(_app: android_activity::AndroidApp) {
    log::error!("FH_UNEXPECTED_NATIVE_ACTIVITY_ENTRY");
    std::process::abort();
}

// gpui-mobile calls the API-29 libandroid getter directly. Supply its API-26
// compatibility implementation using the stable Bionic system-property ABI,
// rather than increasing the APK's minimum Android version or leaving a symbol
// unresolved. The property is the same SDK level exposed by Build.VERSION.SDK_INT.
#[no_mangle]
pub extern "C" fn android_get_device_api_level() -> i32 {
    extern "C" {
        fn __system_property_get(
            name: *const std::ffi::c_char,
            value: *mut std::ffi::c_char,
        ) -> i32;
    }
    let mut value = [0_u8; 92];
    let length = unsafe {
        __system_property_get(
            b"ro.build.version.sdk\0".as_ptr().cast(),
            value.as_mut_ptr().cast(),
        )
    };
    if !(1..92).contains(&length) {
        return 26;
    }
    std::str::from_utf8(&value[..length as usize])
        .ok()
        .and_then(|value| value.parse::<i32>().ok())
        .unwrap_or(26)
}

use gpui_mobile::{
    android::{host, jni as platform},
    gpui::{self, prelude::*},
};
use jni::{
    errors::ThrowRuntimeExAndDefault,
    objects::{JObject, JString},
    EnvUnowned,
};
use std::{
    cell::RefCell,
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        Arc, LazyLock, Mutex,
    },
    time::{Duration, Instant},
};

#[derive(Clone, Default)]
struct ScreenState {
    query: String,
    taps: u32,
    status: String,
    sports: Vec<(String, i64)>,
    route: String,
    sport: String,
    filter: String,
    league: String,
    pick_period: String,
    detail_tab: String,
    forecast_tab: String,
    team_tab: String,
    selected: usize,
    intro: usize,
    demo: bool,
    matches: Vec<app_data::Match>,
    favourites: Vec<String>,
    messages: Vec<(bool, String)>,
    draft: String,
    notice: String,
    username: String,
    origin: String,
    history: Vec<String>,
}
static STATE: LazyLock<Mutex<ScreenState>> = LazyLock::new(|| {
    Mutex::new(ScreenState {
        route: "welcome".into(),
        sport: "football".into(),
        filter: "today".into(),
        pick_period: "today".into(),
        detail_tab: "overview".into(),
        forecast_tab: "forecast".into(),
        team_tab: "overview".into(),
        ..ScreenState::default()
    })
});
type StoredSession = Option<(String, Arc<fh_core::SessionToken>)>;
static SESSION: Mutex<StoredSession> = Mutex::new(None);
static READY: AtomicBool = AtomicBool::new(false);
static REQUEST: AtomicU64 = AtomicU64::new(0);
thread_local! {
    static ROOT: RefCell<Option<(gpui::Entity<Screen>, gpui::AsyncApp)>> = const { RefCell::new(None) };
}

struct Screen {
    state: ScreenState,
}

impl Screen {
    fn action(&mut self, action: &str, cx: &mut gpui::Context<Self>) {
        if action == "preview-exit" {
            if let Ok(mut state) = STATE.lock() {
                state.demo = false;
                state.route = "welcome".into();
                self.state = state.clone();
            }
            emit_route("welcome");
            cx.notify();
            return;
        }
        if ["login", "connection", "league", "day"].contains(&action) {
            emit_route(&format!("dialog:{action}"));
            return;
        }
        if action == "logout" {
            logout();
            return;
        }
        if let Some(prompt) = action.strip_prefix("prompt:") {
            if let Ok(mut state) = STATE.lock() {
                state.draft = prompt.into();
            }
            emit_route("compose");
            return;
        }
        let mut destination = None;
        if let Ok(mut state) = STATE.lock() {
            if let Some(value) = action.strip_prefix("sport:") {
                state.sport = value.into();
                state.selected = 0;
            } else if let Some(value) = action.strip_prefix("filter:") {
                state.filter = value.into();
            } else if let Some(value) = action.strip_prefix("league:") {
                state.league = value.into();
            } else if let Some(value) = action.strip_prefix("period:") {
                state.pick_period = value.into();
            } else if let Some(value) = action.strip_prefix("detail:") {
                state.detail_tab = value.into();
            } else if let Some(value) = action.strip_prefix("forecast-tab:") {
                state.forecast_tab = value.into();
            } else if let Some(value) = action.strip_prefix("team-tab:") {
                state.team_tab = value.into();
            } else if let Some(value) = action.strip_prefix("intro:") {
                state.intro = value.parse().unwrap_or(0);
            } else if action == "favourite" {
                if let Some(m) = app_data::selected(&state) {
                    if state.favourites.contains(&m.id) {
                        state.favourites.retain(|id| id != &m.id);
                    } else {
                        state.favourites.push(m.id);
                    }
                }
            } else {
                let route = if action == "back" {
                    state.history.pop().unwrap_or_else(|| "scores".into())
                } else if let Some(value) = action.strip_prefix("match:") {
                    state.selected = value.parse().unwrap_or(0);
                    state.detail_tab = "overview".into();
                    "match".into()
                } else if let Some(value) = action.strip_prefix("prediction:") {
                    state.selected = value.parse().unwrap_or(0);
                    state.forecast_tab = "forecast".into();
                    "forecast".into()
                } else {
                    action.to_owned()
                };
                if action != "back" && state.route != route {
                    let old = state.route.clone();
                    state.history.push(old);
                }
                state.route = route.clone();
                destination = Some(route);
            }
            self.state = state.clone();
        }
        cx.notify();
        if let Some(route) = destination {
            emit_route(&route);
            if ["match", "forecast"].contains(&route.as_str()) && !self.state.demo {
                load_forecast();
            }
        }
    }
}

fn emit_route(route: &str) {
    let _ = platform::with_env(|env| {
        let activity = platform::activity(env)?;
        let value = env.new_string(route).map_err(|e| e.to_string())?;
        env.call_method(
            &activity,
            jni::jni_str!("onNativeRoute"),
            jni::jni_sig!("(Ljava/lang/String;)V"),
            &[jni::objects::JValue::Object(&value)],
        )
        .map_err(|e| e.to_string())?;
        Ok(())
    });
}

fn client(origin: &str) -> Result<fh_core::ApiClient, String> {
    (if origin.starts_with("http://") {
        fh_core::ApiClient::for_loopback_development(origin)
    } else {
        fh_core::ApiClient::new(origin)
    })
    .map_err(|e| e.to_string())
}
fn session(origin: &str) -> Option<Arc<fh_core::SessionToken>> {
    SESSION.lock().ok().and_then(|value| {
        value
            .as_ref()
            .filter(|(bound, _)| bound == origin)
            .map(|(_, token)| token.clone())
    })
}
fn logout() {
    let origin = STATE.lock().map(|s| s.origin.clone()).unwrap_or_default();
    std::thread::spawn(move || {
        let result = (|| -> Result<(), String> {
            let token = session(&origin).ok_or("No active session")?;
            let api = client(&origin)?;
            let runtime = tokio::runtime::Runtime::new().map_err(|_| "Network unavailable")?;
            runtime
                .block_on(api.logout(&token))
                .map_err(|e| e.to_string())
        })();
        if let Ok(mut state) = STATE.lock() {
            match result {
                Ok(()) => {
                    if let Ok(mut token) = SESSION.lock() {
                        *token = None;
                    }
                    state.username.clear();
                    state.messages.clear();
                    state.notice = "Logged out successfully".into();
                }
                Err(error) => state.notice = format!("Logout could not be confirmed: {error}"),
            }
        }
        refresh();
    });
}

fn load_forecast() {
    let Some((origin, id)) = STATE
        .lock()
        .ok()
        .and_then(|s| app_data::selected(&s).map(|m| (s.origin.clone(), m.id)))
    else {
        return;
    };
    if id.parse::<i32>().is_err() {
        return;
    }
    std::thread::spawn(move || {
        let result = (|| -> Result<serde_json::Value, String> {
            let api = client(&origin)?;
            let token = session(&origin);
            let runtime = tokio::runtime::Runtime::new().map_err(|_| "Network unavailable")?;
            runtime
                .block_on(api.prediction(&id, token.as_deref()))
                .map_err(|e| e.to_string())
        })();
        if let Ok(mut state) = STATE.lock() {
            if state.origin != origin {
                return;
            }
            if let Ok(value) = result {
                let probabilities: Option<Vec<f64>> = ["home_prob", "draw_prob", "away_prob"]
                    .iter()
                    .map(|key| value[*key].as_f64())
                    .collect();
                if let Some(p) = probabilities.filter(|p| {
                    p.iter().all(|n| n.is_finite() && (0.0..=1.0).contains(n))
                        && (p.iter().sum::<f64>() - 1.0).abs() < 0.01
                }) {
                    if let Some(m) = state.matches.iter_mut().find(|m| m.id == id) {
                        m.probabilities = Some([
                            (p[0] * 100.).round() as u8,
                            (p[1] * 100.).round() as u8,
                            (p[2] * 100.).round() as u8,
                        ]);
                    }
                    state.notice = format!(
                        "Published forecast · {} · {} · generated {}",
                        value["freshness"]["state"]
                            .as_str()
                            .unwrap_or("Freshness unavailable"),
                        value["model_version"]
                            .as_str()
                            .unwrap_or("Model unavailable"),
                        value["created_at"].as_str().unwrap_or("Time unavailable")
                    );
                }
            }
        }
        refresh();
    });
}

mod app_data;
mod assets;
mod developer;
mod ui;

impl Render for Screen {
    fn render(
        &mut self,
        window: &mut gpui::Window,
        cx: &mut gpui::Context<Self>,
    ) -> impl IntoElement {
        if self.state.route == "developer" {
            self.render_developer(window, cx).into_any_element()
        } else {
            ui::render(self, window, cx)
        }
    }
}

fn refresh() {
    if let Some(platform) = platform::platform() {
        platform.foreground_executor().dispatch_on_main_thread(|| {
            ROOT.with(|root| {
                if let Some((view, app)) = root.borrow_mut().as_mut() {
                    let state = STATE.lock().map(|s| s.clone()).unwrap_or_default();
                    let _ = view.update(app, |view, cx| {
                        view.state = state;
                        cx.notify();
                    });
                }
            });
        });
    }
}

#[no_mangle]
pub extern "system" fn Java_com_footballheritage_app_MainActivity_nativeStart<'a>(
    mut env: EnvUnowned<'a>,
    activity: JObject<'a>,
) -> i32 {
    env.with_env(|env| -> jni::errors::Result<i32> {
        gpui_mobile::android::init_logger();
        std::panic::set_hook(Box::new(|info| log::error!("FH_GPUI_PANIC: {info}")));
        platform::set_host_activity(env, &activity)
            .map_err(|_| jni::errors::Error::NullPtr("host registration"))?;
        host::start_with_assets(assets::Assets, |cx| {
            cx.text_system()
                .add_fonts(vec![
                    std::borrow::Cow::Borrowed(include_bytes!("../assets/Roboto-Regular.ttf")),
                    std::borrow::Cow::Borrowed(include_bytes!("../assets/Roboto-Bold.ttf")),
                ])
                .expect("bundled Roboto fonts");
            match cx.open_window(gpui::WindowOptions::default(), |_, cx| {
                let view = cx.new(|_| Screen {
                    state: STATE.lock().map(|s| s.clone()).unwrap_or_default(),
                });
                ROOT.with(|root| *root.borrow_mut() = Some((view.clone(), cx.to_async())));
                view
            }) {
                Ok(_) => {
                    READY.store(true, Ordering::Release);
                    log::info!("FH_GPUI_READY");
                }
                Err(_) => log::error!("FH_GPUI_WINDOW_FAILED"),
            }
        });
        Ok(1)
    })
    .resolve::<ThrowRuntimeExAndDefault>()
}

#[no_mangle]
pub extern "system" fn Java_com_footballheritage_app_MainActivity_nativeSurface<'a>(
    mut env: EnvUnowned<'a>,
    _this: JObject<'a>,
    surface: JObject<'a>,
    density: f32,
) -> i32 {
    env.with_env(|env| -> jni::errors::Result<i32> {
        // from_surface acquires a reference owned by NativeWindow until dropped.
        // JNI 0.22 and NDK 0.9 name two versions of the same JNI C ABI.
        let window = unsafe {
            ndk::native_window::NativeWindow::from_surface(
                env.get_raw().cast(),
                surface.as_raw().cast(),
            )
        }
        .ok_or(jni::errors::Error::NullPtr("Android surface"))?;
        host::surface_created(window, density.max(1.0));
        Ok(1)
    })
    .resolve::<ThrowRuntimeExAndDefault>()
}

#[no_mangle]
pub extern "system" fn Java_com_footballheritage_app_MainActivity_nativeSurfaceDestroyed<'a>(
    mut env: EnvUnowned<'a>,
    _this: JObject<'a>,
) {
    env.with_env(|_| -> jni::errors::Result<()> {
        let start = Instant::now();
        host::surface_destroyed();
        // The upstream two-second timeout cannot permit reuse of a potentially
        // live surface. Fail closed in this experimental host if it is reached.
        if start.elapsed() >= Duration::from_millis(1900) {
            log::error!("FH_SURFACE_RELEASE_TIMEOUT");
            std::process::abort();
        }
        log::info!("FH_SURFACE_RELEASED");
        Ok(())
    })
    .resolve::<ThrowRuntimeExAndDefault>()
}

#[no_mangle]
pub extern "system" fn Java_com_footballheritage_app_MainActivity_nativeLifecycle<'a>(
    mut env: EnvUnowned<'a>,
    _this: JObject<'a>,
    resumed: i32,
) {
    env.with_env(|_| -> jni::errors::Result<()> {
        if resumed != 0 {
            host::resumed();
        } else {
            host::paused();
        }
        log::info!("FH_LIFECYCLE {}", resumed);
        Ok(())
    })
    .resolve::<ThrowRuntimeExAndDefault>()
}

#[no_mangle]
pub extern "system" fn Java_com_footballheritage_app_MainActivity_nativeTouch<'a>(
    mut env: EnvUnowned<'a>,
    _this: JObject<'a>,
    action: i32,
    id: i32,
    x: f32,
    y: f32,
) {
    env.with_env(|_| -> jni::errors::Result<()> {
        host::motion_event(action as u32, 0, &[host::Pointer { id, x, y }]);
        Ok(())
    })
    .resolve::<ThrowRuntimeExAndDefault>()
}

#[no_mangle]
pub extern "system" fn Java_com_footballheritage_app_MainActivity_nativeInput<'a>(
    mut env: EnvUnowned<'a>,
    _this: JObject<'a>,
    text: JString<'a>,
    increment: i32,
) {
    env.with_env(|env| -> jni::errors::Result<()> {
        let text = text.mutf8_chars(env)?.to_string();
        if let Ok(mut state) = STATE.lock() {
            state.query = text.chars().take(256).collect();
            if increment != 0 {
                state.taps = state.taps.saturating_add(1);
            }
        }
        refresh();
        Ok(())
    })
    .resolve::<ThrowRuntimeExAndDefault>()
}

#[no_mangle]
pub extern "system" fn Java_com_footballheritage_app_MainActivity_nativeConnect<'a>(
    mut env: EnvUnowned<'a>,
    _this: JObject<'a>,
    origin: JString<'a>,
) {
    env.with_env(|env| -> jni::errors::Result<()> {
        let origin = origin.mutf8_chars(env)?.to_string();
        if let Ok(mut state) = STATE.lock() {
            if state.origin != origin {
                if let Ok(mut token) = SESSION.lock() {
                    *token = None;
                }
                state.username.clear();
                state.matches.clear();
            }
            state.origin = origin.clone();
        }
        let generation = REQUEST.fetch_add(1, Ordering::SeqCst) + 1;
        if let Ok(mut state) = STATE.lock() {
            state.status = "Loading your sports catalogue...".into();
            state.sports.clear();
        }
        refresh();
        std::thread::spawn(move || {
            let result = (|| -> Result<(Vec<(String, i64)>, Vec<app_data::Match>), String> {
                // HTTP is restricted to literal loopback for adb reverse testing.
                let client = if origin.starts_with("http://") {
                    fh_core::ApiClient::for_loopback_development(&origin)
                } else {
                    fh_core::ApiClient::new(&origin)
                }
                .map_err(|e| e.to_string())?;
                let runtime = tokio::runtime::Runtime::new()
                    .map_err(|_| "Could not start networking".to_string())?;
                runtime.block_on(async {
                    let token = session(&origin);
                    let policy = client
                        .features(token.as_deref())
                        .await
                        .map_err(|e| e.to_string())?;
                    if !policy.allows("sports") {
                        return Err("Sports are unavailable under the current guest policy".into());
                    }
                    let sports = client
                        .sports(token.as_deref())
                        .await
                        .map_err(|e| e.to_string())?;
                    let mut events = if policy.allows("betting") {
                        client
                            .events(token.as_deref())
                            .await
                            .ok()
                            .map(|v| app_data::from_events(&v))
                            .unwrap_or_default()
                    } else {
                        vec![]
                    };
                    if policy.allows("predictions") {
                        if let Ok(value) = client.football_matches(token.as_deref()).await {
                            let mut football = app_data::from_events(&value);
                            for m in &mut football {
                                m.sport = "football".into();
                            }
                            events.extend(football);
                        }
                    }
                    Ok((
                        sports
                            .sports
                            .into_iter()
                            .map(|sport| (sport.display_name, sport.event_count))
                            .collect(),
                        events,
                    ))
                })
            })();
            if let Ok(mut state) = STATE.lock() {
                if REQUEST.load(Ordering::SeqCst) != generation {
                    return;
                }
                match result {
                    Ok((sports, events)) => {
                        state.status = format!("{} sports available", sports.len());
                        state.sports = sports;
                        state.matches = events;
                    }
                    Err(error) => {
                        state.status = error;
                        state.sports.clear();
                    }
                }
            }
            refresh();
        });
        Ok(())
    })
    .resolve::<ThrowRuntimeExAndDefault>()
}

#[no_mangle]
pub extern "system" fn Java_com_footballheritage_app_MainActivity_nativeStatus<'a>(
    mut env: EnvUnowned<'a>,
    _this: JObject<'a>,
) -> JString<'a> {
    env.with_env(|env| -> jni::errors::Result<JString<'a>> {
        let summary = STATE
            .lock()
            .map(|state| {
                format!(
                    "{}; search {}; touch count {}",
                    state.status, state.query, state.taps
                )
            })
            .unwrap_or_default();
        env.new_string(summary)
    })
    .resolve::<ThrowRuntimeExAndDefault>()
}

#[no_mangle]
pub extern "system" fn Java_com_footballheritage_app_MainActivity_nativeNavigate<'a>(
    mut env: EnvUnowned<'a>,
    _this: JObject<'a>,
    route: JString<'a>,
) {
    env.with_env(|env| -> jni::errors::Result<()> {
        let route = route.mutf8_chars(env)?.to_string();
        if !READY.load(Ordering::Acquire) {
            if let Ok(mut state) = STATE.lock() {
                state.route = route.clone();
            }
            emit_route(&route);
            return Ok(());
        }
        if let Some(platform) = platform::platform() {
            platform
                .foreground_executor()
                .dispatch_on_main_thread(move || {
                    ROOT.with(|root| {
                        if let Some((view, app)) = root.borrow_mut().as_mut() {
                            let _ = view.update(app, |screen, cx| screen.action(&route, cx));
                        }
                    });
                });
        }
        Ok(())
    })
    .resolve::<ThrowRuntimeExAndDefault>()
}

#[no_mangle]
pub extern "system" fn Java_com_footballheritage_app_MainActivity_nativePreview<'a>(
    mut env: EnvUnowned<'a>,
    _this: JObject<'a>,
    enabled: i32,
) {
    env.with_env(|_| -> jni::errors::Result<()> {
        if let Ok(mut state) = STATE.lock() {
            state.demo = enabled != 0;
            state.sport = "football".into();
            state.route = "scores".into();
            state.selected = 0;
            state.history.clear();
        }
        refresh();
        emit_route("scores");
        Ok(())
    })
    .resolve::<ThrowRuntimeExAndDefault>()
}

#[no_mangle]
pub extern "system" fn Java_com_footballheritage_app_MainActivity_nativeUiState<'a>(
    mut env: EnvUnowned<'a>,
    _this: JObject<'a>,
) -> JString<'a> {
    env.with_env(|env|->jni::errors::Result<JString<'a>>{
        let value=STATE.lock().map(|state|serde_json::json!({"route":state.route,"demo":state.demo,"draft":state.draft,"notice":state.notice,"user":state.username,
            "leagues":app_data::matches(&state).iter().map(|m|m.league.clone()).collect::<Vec<_>>()}).to_string()).unwrap_or_else(|_|"{}".into());
        env.new_string(value)
    }).resolve::<ThrowRuntimeExAndDefault>()
}

#[no_mangle]
pub extern "system" fn Java_com_footballheritage_app_MainActivity_nativeLogin<'a>(
    mut env: EnvUnowned<'a>,
    _this: JObject<'a>,
    email: JString<'a>,
    password: JString<'a>,
) {
    env.with_env(|env| -> jni::errors::Result<()> {
        let email = email.mutf8_chars(env)?.to_string();
        let password = password.mutf8_chars(env)?.to_string();
        let origin = STATE.lock().map(|s| s.origin.clone()).unwrap_or_default();
        if let Ok(mut state) = STATE.lock() {
            state.notice = "Signing in...".into();
        }
        refresh();
        std::thread::spawn(move || {
            let result = (|| -> Result<fh_core::AuthResponse, String> {
                let api = client(&origin)?;
                let runtime = tokio::runtime::Runtime::new().map_err(|_| "Network unavailable")?;
                runtime
                    .block_on(api.login(&email, &password))
                    .map_err(|e| e.to_string())
            })();
            let mut signed_in = false;
            if let Ok(mut state) = STATE.lock() {
                if state.origin != origin {
                    return;
                }
                match result {
                    Ok(response) => {
                        state.username =
                            format!("{} {}", response.user.first_name, response.user.last_name);
                        if let Ok(mut token) = SESSION.lock() {
                            *token = Some((origin, Arc::new(response.token)));
                        }
                        state.notice = "Signed in for this session".into();
                        state.route = "more".into();
                        signed_in = true;
                    }
                    Err(error) => state.notice = format!("Could not sign in. {error}"),
                }
            }
            refresh();
            if signed_in {
                emit_route("more");
            }
        });
        Ok(())
    })
    .resolve::<ThrowRuntimeExAndDefault>()
}

#[no_mangle]
pub extern "system" fn Java_com_footballheritage_app_MainActivity_nativeMessage<'a>(
    mut env: EnvUnowned<'a>,
    _this: JObject<'a>,
    prompt: JString<'a>,
) {
    env.with_env(|env|->jni::errors::Result<()>{
        let prompt=prompt.mutf8_chars(env)?.to_string();if prompt.trim().is_empty(){return Ok(());}
        let (origin,demo)=STATE.lock().map(|mut state|{state.messages.push((true,prompt.clone()));state.draft.clear();(state.origin.clone(),state.demo)}).unwrap_or_default();
        refresh();
        std::thread::spawn(move||{
            let answer=if demo {"Reference preview: Arsenal 58%, draw 24%, Chelsea 18%. This is sample content for the design preview, not a live forecast.".into()}
            else{(||->Result<String,String>{let token=session(&origin).ok_or("Please log in to chat about your matches.")?;let api=client(&origin)?;
                let runtime=tokio::runtime::Runtime::new().map_err(|_|"Network unavailable")?;
                let response=runtime.block_on(api.chat(&prompt,&token)).map_err(|e|e.to_string())?;
                Ok(response["response"].as_str().unwrap_or("The assistant did not return a response.").to_owned())})().unwrap_or_else(|error|error)};
            if let Ok(mut state)=STATE.lock(){if state.origin==origin{state.messages.push((false,answer));}}
            refresh();
        });Ok(())
    }).resolve::<ThrowRuntimeExAndDefault>()
}
