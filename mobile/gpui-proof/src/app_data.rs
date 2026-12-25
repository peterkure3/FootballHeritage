use super::ScreenState;

#[derive(Clone, Default)]
pub struct Match {
    pub id: String,
    pub sport: String,
    pub league: String,
    pub home: String,
    pub away: String,
    pub date: String,
    pub status: String,
    pub scores: Option<(i64, i64)>,
    pub probabilities: Option<[u8; 3]>,
}

pub fn from_events(value: &serde_json::Value) -> Vec<Match> {
    value
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|row| {
            let home = row["home_team"].as_str()?;
            let away = row["away_team"].as_str()?;
            Some(Match {
                id: row["match_id"]
                    .as_i64()
                    .or_else(|| row["id"].as_i64())
                    .map(|n| n.to_string())
                    .unwrap_or_else(|| row["id"].as_str().unwrap_or_default().into()),
                sport: row["sport"].as_str().unwrap_or_default().into(),
                league: row["competition"]
                    .as_str()
                    .or_else(|| row["league"].as_str())
                    .unwrap_or("Competition")
                    .into(),
                home: home.into(),
                away: away.into(),
                date: row["event_date"]
                    .as_str()
                    .or_else(|| row["date"].as_str())
                    .unwrap_or_default()
                    .into(),
                status: row["status"].as_str().unwrap_or("UPCOMING").into(),
                scores: row["home_score"].as_i64().zip(row["away_score"].as_i64()),
                probabilities: None,
            })
        })
        .collect()
}

pub fn matches(state: &ScreenState) -> Vec<Match> {
    if state.demo {
        if state.sport == "basketball" {
            return vec![Match {
                id: "demo-nba".into(),
                sport: "basketball".into(),
                league: "NBA".into(),
                home: "Boston Celtics".into(),
                away: "Los Angeles Lakers".into(),
                date: "Today, 20:00".into(),
                status: "UPCOMING".into(),
                scores: None,
                probabilities: Some([58, 0, 42]),
            }];
        }
        if state.sport == "nfl" {
            return vec![];
        }
        return vec![
            Match {
                id: "demo-arsenal".into(),
                sport: "football".into(),
                league: "Premier League".into(),
                home: "Arsenal".into(),
                away: "Chelsea".into(),
                date: "Today, 17:30".into(),
                status: "LIVE 72'".into(),
                scores: Some((2, 1)),
                probabilities: Some([58, 24, 18]),
            },
            Match {
                id: "demo-real".into(),
                sport: "football".into(),
                league: "La Liga".into(),
                home: "Real Madrid".into(),
                away: "Barcelona".into(),
                date: "Today, 20:00".into(),
                status: "FT".into(),
                scores: Some((3, 2)),
                probabilities: Some([46, 27, 27]),
            },
            Match {
                id: "demo-liverpool".into(),
                sport: "football".into(),
                league: "Premier League".into(),
                home: "Liverpool".into(),
                away: "Man City".into(),
                date: "Tomorrow, 18:00".into(),
                status: "UPCOMING".into(),
                scores: None,
                probabilities: Some([41, 28, 31]),
            },
        ];
    }
    state
        .matches
        .iter()
        .filter(|m| match state.sport.as_str() {
            "basketball" => {
                m.sport.eq_ignore_ascii_case("basketball") || m.sport.eq_ignore_ascii_case("nba")
            }
            "nfl" => {
                m.sport.eq_ignore_ascii_case("nfl")
                    || m.sport.eq_ignore_ascii_case("american_football")
            }
            _ => m.sport.eq_ignore_ascii_case("football") || m.sport.eq_ignore_ascii_case("soccer"),
        })
        .cloned()
        .collect()
}

pub fn selected(state: &ScreenState) -> Option<Match> {
    matches(state).get(state.selected).cloned()
}

pub fn in_period(m: &Match, period: &str, reference: bool) -> bool {
    let status = m.status.to_ascii_uppercase();
    let live = ["LIVE", "IN_PLAY", "1H", "2H", "HT", "PAUSED"]
        .iter()
        .any(|s| status.starts_with(s));
    if period == "live" {
        return live;
    }
    let upcoming = ["UPCOMING", "SCHEDULED", "TIMED", "NOT_STARTED"].contains(&status.as_str());
    if reference {
        return if period == "upcoming" {
            upcoming
        } else {
            m.date.starts_with("Today")
        };
    }
    let date = chrono::DateTime::parse_from_rfc3339(&m.date)
        .map(|d| d.with_timezone(&chrono::Local).date_naive())
        .or_else(|_| {
            chrono::NaiveDateTime::parse_from_str(&m.date, "%Y-%m-%dT%H:%M:%S")
                .map(|d| d.and_utc().with_timezone(&chrono::Local).date_naive())
        })
        .or_else(|_| chrono::NaiveDate::parse_from_str(m.date.get(..10).unwrap_or(""), "%Y-%m-%d"));
    let today = chrono::Local::now().date_naive();
    match date {
        Ok(date) if period == "upcoming" => upcoming && date >= today,
        Ok(date) => date == today,
        Err(_) => false,
    }
}

pub fn crest(team: &str) -> Option<&'static str> {
    match team {
        "Arsenal" => Some("arsenal.png"),
        "Chelsea" => Some("chelsea.png"),
        "Real Madrid" => Some("real.png"),
        "Barcelona" => Some("barcelona.png"),
        "Liverpool" => Some("liverpool.png"),
        "Man City" | "Manchester City" => Some("city.png"),
        _ => None,
    }
}

pub fn short_date(value: &str) -> String {
    if value.as_bytes().get(10) == Some(&b'T')
        && value.get(5..10).is_some()
        && value.get(11..16).is_some()
    {
        format!(
            "{} · {}{}",
            &value[5..10],
            &value[11..16],
            if value.ends_with('Z') { " UTC" } else { "" }
        )
    } else if value.is_empty() {
        "Time to be confirmed".into()
    } else {
        value.into()
    }
}
