//! One bounded pool per process; settings are validated before connecting.
use sqlx::postgres::PgPoolOptions;
use std::time::Duration;

#[derive(Debug)]
pub struct PoolSettings {
    pub max: u32,
    pub min: u32,
    pub acquire_seconds: u64,
    pub idle_seconds: u64,
}

impl PoolSettings {
    pub fn from_env(development: bool) -> Result<Self, std::io::Error> {
        Self::parse(development, |name| std::env::var(name).ok())
    }

    fn parse(
        development: bool,
        get: impl Fn(&str) -> Option<String>,
    ) -> Result<Self, std::io::Error> {
        let number = |name: &str, default: u64| -> Result<u64, std::io::Error> {
            get(name).map_or(Ok(default), |value| {
                value
                    .parse()
                    .map_err(|_| std::io::Error::other(format!("Invalid {name}")))
            })
        };
        let max = number("DB_MAX_CONNECTIONS", if development { 10 } else { 3 })?;
        let min = number("DB_MIN_CONNECTIONS", if development { 1 } else { 0 })?;
        let acquire_seconds = number("DB_ACQUIRE_TIMEOUT_SECONDS", 5)?;
        let idle_seconds = number("DB_IDLE_TIMEOUT_SECONDS", 60)?;
        if max == 0 || max > 100 || min > max || acquire_seconds == 0 || idle_seconds == 0 {
            return Err(std::io::Error::other("Invalid database pool bounds"));
        }
        Ok(Self {
            max: max as u32,
            min: min as u32,
            acquire_seconds,
            idle_seconds,
        })
    }

    pub fn options(&self) -> PgPoolOptions {
        PgPoolOptions::new()
            .max_connections(self.max)
            .min_connections(self.min)
            .acquire_timeout(Duration::from_secs(self.acquire_seconds))
            .idle_timeout(Duration::from_secs(self.idle_seconds))
            .max_lifetime(Duration::from_secs(1800))
            .test_before_acquire(true)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn production_pool_is_bounded_and_does_not_pin_idle_connections() {
        let settings = PoolSettings::parse(false, |_| None).unwrap();
        assert_eq!(
            (settings.max, settings.min, settings.acquire_seconds),
            (3, 0, 5)
        );
        assert_eq!(PoolSettings::parse(true, |_| None).unwrap().max, 10);
    }

    #[test]
    fn rejects_invalid_pool_configuration_without_echoing_values() {
        for (key, value) in [
            ("DB_MAX_CONNECTIONS", "0"),
            ("DB_MIN_CONNECTIONS", "4"),
            ("DB_ACQUIRE_TIMEOUT_SECONDS", "0"),
            ("DB_IDLE_TIMEOUT_SECONDS", "secret-invalid"),
        ] {
            let error =
                PoolSettings::parse(false, |name| (name == key).then(|| value.into())).unwrap_err();
            assert!(!error.to_string().contains("secret-invalid"));
        }
    }
}
