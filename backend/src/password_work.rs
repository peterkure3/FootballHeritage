//! Keep Argon2 off async workers and bound memory/CPU across all HTTP workers.
use crate::errors::{AppError, AppResult};
use argon2::{
    password_hash::{rand_core::OsRng, SaltString},
    Argon2, PasswordHash, PasswordHasher, PasswordVerifier,
};
use std::sync::{Arc, OnceLock};
use tokio::sync::Semaphore;

async fn compute<T: Send + 'static>(
    work: impl FnOnce() -> AppResult<T> + Send + 'static,
) -> AppResult<T> {
    static SLOTS: OnceLock<Arc<Semaphore>> = OnceLock::new();
    let permit = SLOTS
        .get_or_init(|| Arc::new(Semaphore::new(2)))
        .clone()
        .try_acquire_owned()
        .map_err(|_| AppError::RateLimitExceeded("Authentication is busy; retry shortly".into()))?;
    actix_web::web::block(move || {
        // Cancellation of the HTTP future must not free a slot while Argon2 runs.
        let _permit = permit;
        work()
    })
    .await
    .map_err(|_| AppError::Internal("Password worker unavailable".into()))?
}

pub async fn hash(password: String) -> AppResult<String> {
    compute(move || {
        Argon2::default()
            .hash_password(password.as_bytes(), &SaltString::generate(&mut OsRng))
            .map(|hash| hash.to_string())
            .map_err(|_| AppError::Internal("Password hashing failed".into()))
    })
    .await
}

pub async fn verify(password: String, encoded: String) -> AppResult<bool> {
    compute(move || {
        let parsed = PasswordHash::new(&encoded)
            .map_err(|_| AppError::Internal("Authentication error".into()))?;
        Ok(Argon2::default()
            .verify_password(password.as_bytes(), &parsed)
            .is_ok())
    })
    .await
}

#[cfg(test)]
mod tests {
    #[actix_web::test]
    async fn preserves_argon2_verification_and_invalid_hash_errors() {
        let encoded = super::hash("test-only-password".into()).await.unwrap();
        assert!(super::verify("test-only-password".into(), encoded.clone())
            .await
            .unwrap());
        assert!(!super::verify("incorrect".into(), encoded).await.unwrap());
        assert!(super::verify("test".into(), "invalid".into())
            .await
            .is_err());
    }
}
