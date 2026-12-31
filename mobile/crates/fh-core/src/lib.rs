//! Shared Android/desktop HTTP boundary. No database, renderer, or token storage.
mod client;
mod contracts;

pub use client::{ApiClient, ClientError};
pub use contracts::{
    AuthResponse, FeaturePolicy, League, SessionToken, Sport, SportsResponse, User,
};
