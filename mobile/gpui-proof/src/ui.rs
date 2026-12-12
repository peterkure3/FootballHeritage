use super::*;
use app_data::{matches, selected, short_date, Match};
use gpui::{div, img, px, relative, rgb, rgba, AnyElement, FontWeight, ObjectFit};

const GREEN: u32 = 0x147b4c;
const FOREST: u32 = 0x00291b;
const INK: u32 = 0x202723;
const SURFACE: u32 = 0xf0f2ef;
const MUTED: u32 = 0x69746c;
const BORDER: u32 = 0xe1e6dd;

fn text(value: impl Into<String>, size: f32, color: u32, bold: bool) -> AnyElement {
    div()
        .text_size(px(size))
        .text_color(rgb(color))
        .font_weight(if bold {
            FontWeight::BOLD
        } else {
            FontWeight::NORMAL
        })
        .child(value.into())
        .into_any_element()
}
fn row() -> gpui::Div {
    div().flex().items_center().gap_2()
}
fn col() -> gpui::Div {
    div().flex().flex_col().gap_3()
}
fn card() -> gpui::Div {
    col()
        .p_4()
        .bg(rgb(0xffffff))
        .border_1()
        .border_color(rgb(BORDER))
        .rounded_xl()
}
fn icon(name: &'static str, color: u32, size: f32) -> AnyElement {
    gpui::svg()
        .path(name)
        .size(px(size))
        .text_color(rgb(color))
        .into_any_element()
}
fn tap(
    id: impl Into<String>,
    content: AnyElement,
    action: impl Into<String>,
    cx: &mut gpui::Context<Screen>,
) -> AnyElement {
    let key = action.into();
    div()
        .id(gpui::ElementId::Name(id.into().into()))
        .child(content)
        .on_click(cx.listener(move |screen, _, _, cx| screen.action(&key, cx)))
        .into_any_element()
}
fn button(
    id: &str,
    label: &str,
    action: &str,
    primary: bool,
    cx: &mut gpui::Context<Screen>,
) -> AnyElement {
    tap(
        id,
        div()
            .h(px(46.))
            .w_full()
            .flex()
            .items_center()
            .justify_center()
            .rounded_xl()
            .bg(rgb(if primary { GREEN } else { 0xffffff }))
            .border_1()
            .border_color(rgb(if primary { GREEN } else { BORDER }))
            .child(text(
                label,
                14.,
                if primary {
                    0xffffff
                } else if label == "Log out" {
                    0xc91623
                } else {
                    INK
                },
                true,
            ))
            .into_any_element(),
        action,
        cx,
    )
}
fn badge(value: &str, color: u32, background: u32) -> AnyElement {
    div()
        .px_2()
        .py_1()
        .rounded_md()
        .bg(rgb(background))
        .child(text(value, 11., color, true))
        .into_any_element()
}
fn crest(team: &str, size: f32) -> AnyElement {
    if let Some(path) = app_data::crest(team) {
        img(path)
            .size(px(size))
            .object_fit(ObjectFit::Contain)
            .into_any_element()
    } else {
        div()
            .size(px(size))
            .rounded_full()
            .bg(rgb(0xe6eee8))
            .flex()
            .items_center()
            .justify_center()
            .child(text(
                team.chars().take(2).collect::<String>().to_uppercase(),
                size * 0.33,
                GREEN,
                true,
            ))
            .into_any_element()
    }
}
fn header(
    title: &str,
    back: bool,
    sports: bool,
    state: &ScreenState,
    cx: &mut gpui::Context<Screen>,
) -> AnyElement {
    let heading = if back {
        row()
            .child(tap("back", icon("back.svg", 0xffffff, 23.), "back", cx))
            .child(text(title, 17., 0xffffff, true))
            .into_any_element()
    } else if title == "Football Heritage" {
        row()
            .child(
                gpui::svg()
                    .path("logo.svg")
                    .w(px(30.))
                    .h(px(34.))
                    .text_color(rgb(0xffffff)),
            )
            .child(text(title, 16., 0xffffff, true))
            .into_any_element()
    } else {
        text(title, 21., 0xffffff, true)
    };
    let mut block = col().gap_4().px_4().pt_4().pb_4().bg(rgb(FOREST)).child(
        row().justify_between().child(heading).child(
            row()
                .child(tap(
                    "header-bell",
                    icon("bell.svg", 0xffffff, 21.),
                    "notifications",
                    cx,
                ))
                .child(tap(
                    "header-more",
                    icon("profile.svg", 0xffffff, 22.),
                    "more",
                    cx,
                )),
        ),
    );
    if sports {
        let mut chips = row().gap_2();
        for (key, label, symbol) in [
            ("football", "Football", "ball.svg"),
            ("basketball", "Basketball", "ball.svg"),
            ("nfl", "NFL", "ball.svg"),
        ] {
            let active = state.sport == key || (state.sport.is_empty() && key == "football");
            chips = chips.child(tap(
                format!("sport-{key}"),
                row()
                    .px_3()
                    .py_2()
                    .rounded_full()
                    .bg(rgb(if active { GREEN } else { 0x203b31 }))
                    .child(icon(
                        symbol,
                        if key == "football" {
                            0xffffff
                        } else {
                            0xf59e0b
                        },
                        16.,
                    ))
                    .child(text(label, 12., 0xffffff, true))
                    .into_any_element(),
                format!("sport:{key}"),
                cx,
            ));
        }
        block = block.child(chips);
    }
    block.into_any_element()
}
fn segments(
    values: &[(&str, &str)],
    selected: &str,
    prefix: &str,
    cx: &mut gpui::Context<Screen>,
) -> AnyElement {
    let mut strip = row().gap_1().p_1().rounded_xl().bg(rgb(0xe7ece6));
    for (key, label) in values {
        let active = selected == *key;
        let action = format!("{prefix}:{key}");
        strip = strip.child(
            div()
                .id(gpui::ElementId::Name(format!("{prefix}-{key}").into()))
                .flex_1()
                .text_center()
                .px_2()
                .py_2()
                .rounded_lg()
                .bg(rgb(if active { 0xffffff } else { 0xe7ece6 }))
                .border_b_2()
                .border_color(rgb(if active { GREEN } else { 0xe7ece6 }))
                .child(text(*label, 12., INK, active))
                .on_click(cx.listener(move |screen, _, _, cx| screen.action(&action, cx))),
        );
    }
    strip.into_any_element()
}
fn empty(title: &str, message: &str) -> AnyElement {
    card()
        .py_8()
        .items_center()
        .child(icon("ball.svg", GREEN, 32.))
        .child(text(title, 16., INK, true))
        .child(text(message, 13., MUTED, false))
        .into_any_element()
}
fn sport_rows(state: &ScreenState, cx: &mut gpui::Context<Screen>) -> AnyElement {
    let mut rows = col().gap_2();
    for (name, count) in &state.sports {
        let sport = if name.to_lowercase().contains("basket") {
            "basketball"
        } else if name.to_lowercase().contains("nfl") {
            "nfl"
        } else {
            "football"
        };
        rows = rows.child(tap(
            format!("available-{sport}"),
            row()
                .justify_between()
                .p_3()
                .bg(rgb(0xffffff))
                .rounded_lg()
                .child(text(name, 13., INK, true))
                .child(text(format!("{count} events"), 12., GREEN, true))
                .into_any_element(),
            format!("sport:{sport}"),
            cx,
        ));
    }
    rows.into_any_element()
}
fn fixture_card(m: &Match, index: usize, cx: &mut gpui::Context<Screen>) -> AnyElement {
    let live = m.status.to_uppercase().starts_with("LIVE");
    let mut block = card().p_0().gap_0().child(
        row()
            .px_4()
            .py_3()
            .border_b_1()
            .border_color(rgb(BORDER))
            .child(icon("ball.svg", GREEN, 15.))
            .child(text(&m.league, 13., INK, true)),
    );
    for (team, score) in [
        (&m.home, m.scores.map(|v| v.0)),
        (&m.away, m.scores.map(|v| v.1)),
    ] {
        block = block.child(
            row()
                .px_4()
                .py_2()
                .child(crest(team, 25.))
                .child(div().flex_1().child(text(team, 14., INK, false)))
                .child(text(
                    score.map(|n| n.to_string()).unwrap_or_else(|| "—".into()),
                    15.,
                    INK,
                    true,
                )),
        );
    }
    block = block.child(
        row()
            .px_4()
            .pb_3()
            .justify_between()
            .child(text(short_date(&m.date), 11., MUTED, false))
            .child(badge(
                &m.status,
                if live { 0xffffff } else { MUTED },
                if live { 0xc91623 } else { 0xe9ede8 },
            )),
    );
    tap(
        format!("match-{index}"),
        block.into_any_element(),
        format!("match:{index}"),
        cx,
    )
}
fn probability_bar(probs: [u8; 3]) -> AnyElement {
    let mut bar = row()
        .gap_0()
        .w_full()
        .h(px(8.))
        .rounded_full()
        .overflow_hidden();
    for (value, color) in probs.into_iter().zip([GREEN, 0xb8c1ba, 0xdfe4df]) {
        bar = bar.child(
            div()
                .h_full()
                .w(relative(value as f32 / 100.))
                .bg(rgb(color)),
        );
    }
    bar.into_any_element()
}
fn forecast_card(m: &Match, index: usize, cx: &mut gpui::Context<Screen>) -> AnyElement {
    let mut block = card()
        .child(text(
            format!("{} · {}", m.league, short_date(&m.date)),
            11.,
            MUTED,
            true,
        ))
        .child(
            row()
                .justify_between()
                .child(
                    row()
                        .child(crest(&m.home, 32.))
                        .child(text(&m.home, 13., INK, true)),
                )
                .child(text("vs", 12., MUTED, false))
                .child(
                    row()
                        .child(text(&m.away, 13., INK, true))
                        .child(crest(&m.away, 32.)),
                ),
        );
    if let Some(probs) = m.probabilities {
        let mut values = row().justify_between();
        for (label, value) in [("Home", probs[0]), ("Draw", probs[1]), ("Away", probs[2])] {
            values = values.child(
                col()
                    .gap_1()
                    .child(text(label, 11., MUTED, false))
                    .child(text(format!("{value}%"), 16., INK, true)),
            );
        }
        block = block.child(values).child(probability_bar(probs));
    } else {
        block = block.child(text(
            "No published forecast for this fixture yet.",
            12.,
            MUTED,
            false,
        ));
    }
    tap(
        format!("forecast-{index}"),
        block.into_any_element(),
        format!("prediction:{index}"),
        cx,
    )
}
fn scores(state: &ScreenState, cx: &mut gpui::Context<Screen>) -> AnyElement {
    let filter = if state.filter.is_empty() {
        "today"
    } else {
        &state.filter
    };
    let all = matches(state);
    let mut body = col()
        .child(segments(
            &[
                ("live", "Live"),
                ("today", "Today"),
                ("upcoming", "Upcoming"),
            ],
            filter,
            "filter",
            cx,
        ))
        .child(
            row()
                .justify_between()
                .child(text(
                    format!(
                        "{} · {} matches",
                        if filter == "live" {
                            "Live"
                        } else if filter == "upcoming" {
                            "Upcoming"
                        } else {
                            "Today"
                        },
                        all.iter()
                            .filter(|m| app_data::in_period(m, filter, state.demo))
                            .count()
                    ),
                    13.,
                    INK,
                    true,
                ))
                .child(tap(
                    "standings-link",
                    text("Standings", 12., GREEN, true),
                    "standings",
                    cx,
                )),
        );
    let mut shown = 0;
    for (index, m) in all.iter().enumerate() {
        if !app_data::in_period(m, filter, state.demo) {
            continue;
        }
        body = body.child(fixture_card(m, index, cx));
        shown += 1;
    }
    if shown == 0 {
        body = body.child(empty(
            "No matches to show",
            "Choose another sport or check back when fixtures are available.",
        ));
        if !state.demo {
            body = body.child(sport_rows(state, cx));
        }
    }
    body.into_any_element()
}
fn predictions(state: &ScreenState, cx: &mut gpui::Context<Screen>) -> AnyElement {
    let mut body = col().child(
        row()
            .justify_between()
            .child(tap(
                "prediction-day",
                card()
                    .p_3()
                    .child(
                        row()
                            .child(text(
                                if state.filter == "upcoming" {
                                    "Upcoming"
                                } else {
                                    "Today"
                                },
                                13.,
                                INK,
                                true,
                            ))
                            .child(icon("chevron.svg", MUTED, 16.)),
                    )
                    .into_any_element(),
                "day",
                cx,
            ))
            .child(tap(
                "prediction-league",
                card()
                    .flex_row()
                    .items_center()
                    .p_3()
                    .child(text(
                        if state.league.is_empty() {
                            "All leagues"
                        } else {
                            &state.league
                        },
                        13.,
                        INK,
                        true,
                    ))
                    .child(icon("chevron.svg", MUTED, 16.))
                    .into_any_element(),
                "league",
                cx,
            )),
    );
    let rows = matches(state);
    let mut shown = 0;
    for (index, m) in rows.iter().enumerate() {
        if !app_data::in_period(
            m,
            if state.filter == "upcoming" {
                "upcoming"
            } else {
                "today"
            },
            state.demo,
        ) {
            continue;
        }
        if !state.league.is_empty() && m.league != state.league {
            continue;
        }
        body = body.child(forecast_card(m, index, cx));
        shown += 1;
    }
    if shown == 0 {
        body = body.child(empty(
            "Forecasts will appear here",
            "Published model forecasts are shown when available for your selected sport.",
        ));
    }
    body.into_any_element()
}
fn picks(state: &ScreenState, cx: &mut gpui::Context<Screen>) -> AnyElement {
    let mut body = col().child(segments(
        &[
            ("today", "Today"),
            ("week", "This Week"),
            ("all", "All Time"),
        ],
        &state.pick_period,
        "period",
        cx,
    ));
    if state.demo {
        for (index, title, detail, prob, odds) in [
            (0, "Arsenal to Win", "vs Chelsea", 58, "1.83"),
            (1, "Over 2.5 Goals", "Real Madrid vs Barcelona", 62, "1.91"),
            (
                2,
                "Both Teams to Score",
                "Liverpool vs Man City",
                61,
                "1.78",
            ),
        ] {
            let content = row()
                .items_start()
                .justify_between()
                .child(
                    row().items_start().child(icon("ball.svg", INK, 21.)).child(
                        col()
                            .gap_2()
                            .child(text(title, 15., INK, true))
                            .child(text(detail, 12., MUTED, false)),
                    ),
                )
                .child(
                    col()
                        .items_end()
                        .gap_2()
                        .child(badge(&format!("{prob}%"), GREEN, 0xe6efe7))
                        .child(text("Probability", 10., MUTED, false))
                        .child(badge(odds, INK, 0xedf0eb)),
                );
            body = body.child(tap(
                format!("pick-{index}"),
                card().child(content).into_any_element(),
                format!("prediction:{index}"),
                cx,
            ));
        }
    } else {
        body=body.child(empty("No published picks available","We only show picks supported by a published forecast. No sample odds are used in live mode."));
    }
    body.into_any_element()
}
fn chat(state: &ScreenState, cx: &mut gpui::Context<Screen>) -> AnyElement {
    let mut body = col()
        .gap_5()
        .pt_8()
        .items_center()
        .child(
            div().p_2().rounded_lg().bg(rgb(GREEN)).child(
                gpui::svg()
                    .path("logo.svg")
                    .size(px(32.))
                    .text_color(rgb(0xffffff)),
            ),
        )
        .child(text("Ask Football Heritage", 21., INK, true))
        .child(text(
            "Get match analysis, predictions, team insights and more.",
            13.,
            MUTED,
            false,
        ));
    if state.messages.is_empty() {
        for (index, prompt) in [
            "Who will win Arsenal vs Chelsea?",
            "Give me today's best picks",
            "Analyse Real Madrid's form",
            "Injuries and team news?",
        ]
        .iter()
        .enumerate()
        {
            body = body.child(tap(
                format!("chat-prompt-{index}"),
                div()
                    .px_4()
                    .py_3()
                    .rounded_full()
                    .bg(rgb(0xffffff))
                    .border_1()
                    .border_color(rgb(BORDER))
                    .child(text(*prompt, 13., INK, false))
                    .into_any_element(),
                format!("prompt:{prompt}"),
                cx,
            ));
        }
    }
    for (user, message) in &state.messages {
        body = body.child(
            div()
                .w_full()
                .p_4()
                .rounded_xl()
                .bg(rgb(if *user { 0xe1eee4 } else { 0xffffff }))
                .child(text(
                    if *user { "You" } else { "Football Heritage" },
                    11.,
                    GREEN,
                    true,
                ))
                .child(text(message, 14., INK, false)),
        );
    }
    body.into_any_element()
}
fn menu_row(
    id: &str,
    label: &str,
    symbol: &'static str,
    action: &str,
    cx: &mut gpui::Context<Screen>,
) -> AnyElement {
    tap(
        id,
        row()
            .w_full()
            .py_3()
            .justify_between()
            .child(
                row()
                    .gap_3()
                    .child(icon(symbol, INK, 18.))
                    .child(text(label, 14., INK, false)),
            )
            .child(text("›", 20., MUTED, false))
            .into_any_element(),
        action,
        cx,
    )
}
fn more(state: &ScreenState, cx: &mut gpui::Context<Screen>) -> AnyElement {
    let name = if !state.username.is_empty() {
        state.username.as_str()
    } else if state.demo {
        "John Doe"
    } else {
        "Welcome to Football Heritage"
    };
    let mut body = col().child(
        card().child(
            row()
                .gap_3()
                .child(
                    div()
                        .size(px(42.))
                        .rounded_full()
                        .bg(rgb(GREEN))
                        .flex()
                        .items_center()
                        .justify_center()
                        .child(text(
                            if state.demo { "JD" } else { "FH" },
                            17.,
                            0xffffff,
                            true,
                        )),
                )
                .child(col().gap_1().child(text(name, 15., INK, true)).child(text(
                    if !state.username.is_empty() {
                        "Signed in for this session"
                    } else if state.demo {
                        "john@footballheritage.com"
                    } else {
                        "Sign in to personalise your experience"
                    },
                    11.,
                    MUTED,
                    false,
                ))),
        ),
    );
    let mut menu = card().gap_0();
    for (id, label, icon_name) in [
        ("favourites", "Favourites", "star.svg"),
        ("notifications", "Notifications", "bell.svg"),
        ("offline", "Offline Content", "download.svg"),
        ("settings", "Settings", "settings.svg"),
        ("help", "Help & Support", "help.svg"),
        ("responsible", "Responsible Use", "shield.svg"),
        ("developer", "Developer tools", "code.svg"),
    ] {
        menu = menu.child(menu_row(id, label, icon_name, id, cx));
    }
    body = body.child(menu);
    if state.username.is_empty() && !state.demo {
        body = body.child(button("login-more", "Log in", "login", true, cx));
    } else {
        body = body.child(button(
            "logout",
            "Log out",
            if state.demo && state.username.is_empty() {
                "preview-exit"
            } else {
                "logout"
            },
            false,
            cx,
        ));
    }
    body.into_any_element()
}
fn match_banner(m: &Match, state: &ScreenState, cx: &mut gpui::Context<Screen>) -> AnyElement {
    let center = if state.route == "forecast" {
        "vs".into()
    } else if let Some((home, away)) = m.scores {
        format!("{home} - {away}")
    } else {
        "vs".into()
    };
    col()
        .items_center()
        .p_4()
        .gap_4()
        .child(text(&m.league, 12., MUTED, true))
        .child(
            row()
                .w_full()
                .justify_between()
                .child(tap(
                    "home-team",
                    col()
                        .items_center()
                        .gap_2()
                        .child(crest(&m.home, 46.))
                        .child(text(&m.home, 13., INK, true))
                        .into_any_element(),
                    "team",
                    cx,
                ))
                .child(
                    col()
                        .items_center()
                        .child(text(center, 27., INK, true))
                        .child(badge(
                            &m.status,
                            if m.status.starts_with("LIVE") {
                                0xffffff
                            } else {
                                MUTED
                            },
                            if m.status.starts_with("LIVE") {
                                0xc91623
                            } else {
                                0xe9ede8
                            },
                        )),
                )
                .child(
                    col()
                        .items_center()
                        .gap_2()
                        .child(crest(&m.away, 46.))
                        .child(text(&m.away, 13., INK, true)),
                ),
        )
        .child(text(
            if state.route == "forecast" {
                short_date(&m.date)
            } else {
                String::new()
            },
            11.,
            MUTED,
            false,
        ))
        .into_any_element()
}
fn match_centre(state: &ScreenState, cx: &mut gpui::Context<Screen>) -> AnyElement {
    let Some(m) = selected(state) else {
        return empty("Match unavailable", "Return to scores to choose a fixture.");
    };
    let mut body = col().child(match_banner(&m, state, cx)).child(segments(
        &[
            ("overview", "Overview"),
            ("stats", "Stats"),
            ("prediction", "Prediction"),
            ("events", "Events"),
        ],
        &state.detail_tab,
        "detail",
        cx,
    ));
    if state.detail_tab == "prediction" {
        body = body.child(forecast_card(&m, state.selected, cx));
    } else if state.detail_tab == "events" {
        body = body.child(empty(
            "Match events",
            "The event timeline is not available for this fixture.",
        ));
    } else {
        let mut insights = card()
            .child(text("Match Insights", 15., INK, true))
            .child(text("Win Probability", 12., MUTED, false));
        if let Some(probs) = m.probabilities {
            insights = insights
                .child(
                    row().justify_between().children(
                        probs
                            .into_iter()
                            .map(|v| text(format!("{v}%"), 17., INK, true)),
                    ),
                )
                .child(probability_bar(probs));
        } else {
            insights = insights.child(text(
                "A published forecast is not available yet.",
                13.,
                MUTED,
                false,
            ));
        }
        body = body.child(insights);
        if state.demo {
            body = body.child(
                row()
                    .child(
                        card()
                            .flex_1()
                            .child(text("xG", 12., MUTED, false))
                            .child(text("1.84 - 1.07", 18., INK, true)),
                    )
                    .child(
                        card()
                            .flex_1()
                            .child(text("Possession", 12., MUTED, false))
                            .child(text("62% - 38%", 18., INK, true)),
                    ),
            );
        }
        body = body.child(button(
            "match-forecast",
            "View prediction",
            "forecast",
            true,
            cx,
        ));
    }
    body.into_any_element()
}
fn forecast(state: &ScreenState, cx: &mut gpui::Context<Screen>) -> AnyElement {
    let Some(m) = selected(state) else {
        return empty(
            "Prediction unavailable",
            "Choose a match to view its published forecast.",
        );
    };
    let mut body = col().child(match_banner(&m, state, cx)).child(segments(
        &[
            ("forecast", "Forecast"),
            ("analysis", "Analysis"),
            ("form", "Form"),
            ("h2h", "H2H"),
        ],
        &state.forecast_tab,
        "forecast-tab",
        cx,
    ));
    if state.forecast_tab == "forecast" {
        if let Some(probs) = m.probabilities {
            let mut panel = card().child(text("Match Outcome", 16., INK, true));
            for (team, prob, color) in [
                (&m.home, probs[0], GREEN),
                (&"Draw".into(), probs[1], 0xb8c1ba),
                (&m.away, probs[2], 0x82ab95),
            ] {
                panel = panel.child(
                    col()
                        .gap_2()
                        .child(
                            row()
                                .justify_between()
                                .child(text(team, 13., INK, false))
                                .child(text(format!("{prob}%"), 14., INK, true)),
                        )
                        .child(
                            div().h(px(9.)).rounded_full().bg(rgb(0xe9ede8)).child(
                                div()
                                    .h_full()
                                    .w(relative(prob as f32 / 100.))
                                    .rounded_full()
                                    .bg(rgb(color)),
                            ),
                        ),
                );
            }
            body = body.child(panel);
            if state.demo {
                body = body.child(
                    card().child(text("Projected Score", 15., INK, true)).child(
                        row()
                            .justify_between()
                            .child(crest(&m.home, 36.))
                            .child(text("2 - 1", 26., INK, true))
                            .child(crest(&m.away, 36.)),
                    ),
                );
            }
        } else {
            body = body.child(empty(
                "No published forecast",
                "Probabilities will only appear when supplied by the backend model.",
            ));
        }
    } else {
        body=body.child(card().child(text(match state.forecast_tab.as_str(){"analysis"=>"Match analysis","form"=>"Recent form",_=>"Head to head"},16.,INK,true))
        .child(text(if state.demo{"Arsenal enter this match in strong form. Forecasts are uncertain and should be read alongside team news and current prices. This is reference data."}else{"Additional analysis is not available for this fixture."},14.,MUTED,false)));
    }
    body.into_any_element()
}
fn standings(state: &ScreenState, cx: &mut gpui::Context<Screen>) -> AnyElement {
    let mut body = col().child(tap(
        "standings-league",
        card()
            .p_3()
            .child(
                row()
                    .child(text("Premier League", 14., INK, true))
                    .child(icon("chevron.svg", MUTED, 16.)),
            )
            .into_any_element(),
        "league",
        cx,
    ));
    if state.demo {
        let mut table = card().gap_0().child(
            row()
                .py_3()
                .justify_between()
                .child(text("#   Team", 12., MUTED, true))
                .child(text("P     GD     Pts", 12., MUTED, true)),
        );
        for (i, name, gd, pts) in [
            (1, "Arsenal", "+35", 64),
            (2, "Liverpool", "+38", 63),
            (3, "Man City", "+24", 58),
            (4, "Aston Villa", "+14", 55),
            (5, "Spurs", "+14", 50),
        ] {
            table = table.child(tap(
                format!("standing-{i}"),
                row()
                    .py_3()
                    .border_t_1()
                    .border_color(rgb(BORDER))
                    .justify_between()
                    .child(
                        row()
                            .child(text(i.to_string(), 13., MUTED, true))
                            .child(crest(name, 23.))
                            .child(text(name, 13., INK, i == 1)),
                    )
                    .child(text(format!("28     {gd}     {pts}"), 13., INK, true))
                    .into_any_element(),
                "team",
                cx,
            ));
        }
        body = body.child(table);
    } else {
        body = body.child(empty(
            "Standings unavailable",
            "A verified league table is not available from the connected service yet.",
        ));
    }
    body.into_any_element()
}
fn team(state: &ScreenState, cx: &mut gpui::Context<Screen>) -> AnyElement {
    let m = selected(state).unwrap_or_default();
    let name = if m.home.is_empty() {
        "Arsenal"
    } else {
        &m.home
    };
    let mut body = col()
        .child(
            div()
                .relative()
                .w_full()
                .h(px(190.))
                .overflow_hidden()
                .rounded_xl()
                .child(
                    img("stadium.jpg")
                        .absolute()
                        .inset_0()
                        .size_full()
                        .object_fit(ObjectFit::Cover),
                )
                .child(div().absolute().inset_0().bg(rgba(0x001b11c0)))
                .child(
                    col()
                        .relative()
                        .size_full()
                        .items_center()
                        .justify_center()
                        .gap_2()
                        .child(crest(name, 58.))
                        .child(text(name, 26., 0xffffff, true))
                        .child(text(&m.league, 13., 0xffffff, false)),
                ),
        )
        .child(segments(
            &[
                ("overview", "Overview"),
                ("squad", "Squad"),
                ("stats", "Stats"),
                ("fixtures", "Fixtures"),
            ],
            &state.team_tab,
            "team-tab",
            cx,
        ));
    if state.demo && state.team_tab == "overview" {
        body = body
            .child(
                row()
                    .child(
                        card()
                            .flex_1()
                            .min_w_0()
                            .p_3()
                            .child(text("Position", 11., MUTED, false))
                            .child(text("1st", 22., INK, true)),
                    )
                    .child(
                        card()
                            .flex_1()
                            .min_w_0()
                            .p_3()
                            .child(text("Points", 11., MUTED, false))
                            .child(text("64", 22., INK, true)),
                    )
                    .child(card().child(text("Form", 11., MUTED, false)).child(text(
                        "W W W D W",
                        12.,
                        GREEN,
                        true,
                    ))),
            )
            .child(tap(
                "team-next",
                card()
                    .w_full()
                    .child(text("Next Match", 16., INK, true))
                    .child(text("vs Chelsea · Today, 17:30", 13., MUTED, false))
                    .into_any_element(),
                "match:0",
                cx,
            ));
    } else if state.team_tab == "fixtures" {
        for (index, m) in matches(state)
            .iter()
            .enumerate()
            .filter(|(_, m)| m.home == name || m.away == name)
        {
            body = body.child(fixture_card(m, index, cx));
        }
    } else {
        body = body.child(empty(
            "Team information",
            "Detailed team information is not available for this selection.",
        ));
    }
    body.into_any_element()
}
fn info(state: &ScreenState, cx: &mut gpui::Context<Screen>) -> AnyElement {
    let (title,body)=match state.route.as_str(){
        "offline"=>("Offline Content","Offline downloads are not available yet. Connect to view the latest published information."),
        "notifications"=>("Notifications","There are no in-app alerts to display. Match notifications are not available in this build."),
        "responsible"=>("Stay in control","Set a budget, take regular breaks and never chase losses. Predictions are uncertain; no outcome is guaranteed."),
        "help"=>("Help & Support","Use the sport tabs to find matches, explore published predictions and review match details. Connection information and the original feature-test screen are under Developer tools."),
        "settings"=>("Settings","Manage your display and connection preferences below."),
        _=>("Favourites","Save a fixture with the star in Match Centre. Favourites are kept for this app session."),
    };
    let mut content = col().child(
        card()
            .child(text(title, 20., INK, true))
            .child(text(body, 14., MUTED, false)),
    );
    if state.route == "settings" {
        content = content
            .child(button(
                "settings-connection",
                "Backend connection",
                "connection",
                false,
                cx,
            ))
            .child(button(
                "settings-developer",
                "Developer tools",
                "developer",
                false,
                cx,
            ));
    }
    if state.route == "favourites" {
        for (index, m) in matches(state)
            .iter()
            .enumerate()
            .filter(|(_, m)| state.favourites.contains(&m.id))
        {
            content = content.child(fixture_card(m, index, cx));
        }
    }
    content.into_any_element()
}
fn welcome(state: &ScreenState, cx: &mut gpui::Context<Screen>) -> AnyElement {
    div()
        .relative()
        .size_full()
        .bg(rgb(FOREST))
        .font_family("Roboto")
        .child(
            img("stadium.jpg")
                .absolute()
                .inset_0()
                .size_full()
                .object_fit(ObjectFit::Cover),
        )
        .child(div().absolute().inset_0().bg(rgba(0x001b11b8)))
        .child(
            col()
                .relative()
                .size_full()
                .justify_between()
                .p_6()
                .pt_16()
                .pb_6()
                .child(
                    col()
                        .mt_12()
                        .items_center()
                        .gap_6()
                        .child(
                            row()
                                .gap_4()
                                .child(
                                    gpui::svg()
                                        .path("logo.svg")
                                        .size(px(66.))
                                        .text_color(rgb(0xffffff)),
                                )
                                .child(
                                    col()
                                        .gap_0()
                                        .child(text("Football", 29., 0xffffff, true))
                                        .child(text("Heritage", 29., 0xffffff, true)),
                                ),
                        )
                        .child(text(
                            match state.intro {
                                1 => "The numbers behind every match.",
                                2 => "Your edge. Your limits.",
                                _ => "Sports predictions, analysis\nand insights.",
                            },
                            16.,
                            0xffffff,
                            false,
                        )),
                )
                .child(
                    col()
                        .gap_3()
                        .child(button("get-started", "Get started", "scores", true, cx))
                        .child(tap(
                            "welcome-login",
                            div()
                                .h(px(46.))
                                .w_full()
                                .rounded_xl()
                                .border_1()
                                .border_color(rgba(0xffffff50))
                                .flex()
                                .items_center()
                                .justify_center()
                                .child(text("Log in", 14., 0xffffff, true))
                                .into_any_element(),
                            "login",
                            cx,
                        ))
                        .child(row().justify_center().mt_3().children((0..3).map(|index| {
                            tap(
                                format!("intro-{index}"),
                                div()
                                    .size(px(6.))
                                    .rounded_full()
                                    .bg(rgb(if state.intro == index {
                                        0xffffff
                                    } else {
                                        0x6d8276
                                    }))
                                    .into_any_element(),
                                format!("intro:{index}"),
                                cx,
                            )
                        }))),
                ),
        )
        .into_any_element()
}

pub fn render(
    screen: &mut Screen,
    _window: &mut gpui::Window,
    cx: &mut gpui::Context<Screen>,
) -> AnyElement {
    let state = screen.state.clone();
    if state.route.is_empty() || state.route == "welcome" {
        return welcome(&state, cx);
    }
    let title = match state.route.as_str() {
        "scores" => "Football Heritage",
        "predictions" => "Predictions",
        "best" => "Best Picks",
        "chat" => "Chat",
        "more" => "More",
        "match" => "Match Centre",
        "forecast" => "Prediction",
        "standings" => "Standings",
        "team" => "Team",
        "favourites" => "Favourites",
        "notifications" => "Notifications",
        "settings" => "Settings",
        "offline" => "Offline Content",
        "responsible" => "Responsible Use",
        _ => "Help & Support",
    };
    let primary = ["scores", "predictions", "best", "chat", "more"].contains(&state.route.as_str());
    let body = match state.route.as_str() {
        "scores" => scores(&state, cx),
        "predictions" => predictions(&state, cx),
        "best" => picks(&state, cx),
        "chat" => chat(&state, cx),
        "more" => more(&state, cx),
        "match" => match_centre(&state, cx),
        "forecast" => forecast(&state, cx),
        "standings" => standings(&state, cx),
        "team" => team(&state, cx),
        _ => info(&state, cx),
    };
    let mut content = col().gap_3().p_4();
    if state.demo {
        content = content.child(badge("DESIGN PREVIEW · REFERENCE DATA", GREEN, 0xe2ece4));
    }
    content = content.child(body);
    if !state.notice.is_empty() {
        content = content.child(card().child(text(&state.notice, 12., MUTED, false)));
    }
    let mut head = header(
        title,
        !primary,
        ["scores", "predictions"].contains(&state.route.as_str()),
        &state,
        cx,
    );
    if state.route == "match" {
        head = col()
            .gap_0()
            .child(head)
            .child(div().px_4().pb_2().child(tap(
                "save-match",
                text(
                    if selected(&state).is_some_and(|m| state.favourites.contains(&m.id)) {
                        "★ Saved"
                    } else {
                        "☆ Save match"
                    },
                    13.,
                    0xffffff,
                    true,
                ),
                "favourite",
                cx,
            )))
            .into_any_element();
    }
    col()
        .gap_0()
        .size_full()
        .font_family("Roboto")
        .bg(rgb(FOREST))
        .text_color(rgb(INK))
        .child(head)
        .child(
            div()
                .id("page-scroll")
                .flex_1()
                .min_h_0()
                .w_full()
                .overflow_y_scroll()
                .rounded_t_xl()
                .bg(rgb(SURFACE))
                .child(content),
        )
        .into_any_element()
}
