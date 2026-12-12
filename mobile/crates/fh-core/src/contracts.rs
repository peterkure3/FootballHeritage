use serde::{de, Deserialize, Deserializer};
use std::{collections::BTreeMap, fmt};
use zeroize::Zeroizing;

/// The Android host owns persistence using Keystore-backed storage. This type
/// deliberately cannot be serialized and always redacts its Debug representation.
pub struct SessionToken(Zeroizing<String>);

impl SessionToken {
    /// Pass the token directly to the platform's secure-storage bridge. Do not
    /// write it to logs, preferences, cache databases, or application snapshots.
    pub fn with_secret<T>(&self, store: impl FnOnce(&str) -> T) -> T {
        store(&self.0)
    }

    pub fn from_storage(value: String) -> Result<Self, crate::ClientError> {
        let value = Zeroizing::new(value);
        if value.is_empty() || !value.bytes().all(|b| b.is_ascii_graphic()) {
            return Err(crate::ClientError::InvalidToken);
        }
        Ok(Self(value))
    }

    pub(crate) fn expose(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for SessionToken {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("SessionToken([REDACTED])")
    }
}

impl<'de> Deserialize<'de> for SessionToken {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let value = String::deserialize(deserializer)?;
        Self::from_storage(value).map_err(|_| de::Error::custom("invalid session token"))
    }
}

#[derive(Debug, Deserialize)]
pub struct AuthResponse {
    pub token: SessionToken,
    pub user: User,
}

#[derive(Debug, Deserialize)]
pub struct User {
    pub id: String,
    pub email: String,
    pub first_name: String,
    pub last_name: String,
    pub is_verified: bool,
    pub is_admin: bool,
    pub is_super_admin: bool,
}

/// A presentation hint, never an authorization substitute. Do not persist it:
/// backend policy is checked again on each protected request.
#[derive(Debug, Deserialize)]
pub struct FeaturePolicy {
    pub features: BTreeMap<String, bool>,
}

impl FeaturePolicy {
    pub fn allows(&self, key: &str) -> bool {
        self.features.get(key) == Some(&true)
    }
}

#[derive(Debug, Deserialize)]
pub struct SportsResponse {
    pub sports: Vec<Sport>,
    pub total_events: i64,
}

#[derive(Debug, Deserialize)]
pub struct Sport {
    pub name: String,
    pub display_name: String,
    pub icon: String,
    pub event_count: i64,
    pub leagues: Vec<League>,
    pub active: bool,
}

#[derive(Debug, Deserialize)]
pub struct League {
    pub name: String,
    pub sport: String,
    pub event_count: i64,
    pub upcoming_events: i64,
}
