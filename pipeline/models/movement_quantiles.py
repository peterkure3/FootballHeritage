"""Tracking-data research features for quantile time-to-arrival estimates."""
from __future__ import annotations

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor


def arrival_time_lower_bound(distance: np.ndarray, speed: np.ndarray, acceleration: np.ndarray) -> np.ndarray:
    """Physics lower bound used as a feature until tracking data supports fitting quantiles."""
    distance, speed, acceleration = np.broadcast_arrays(np.asarray(distance, float), np.asarray(speed, float), np.asarray(acceleration, float))
    if (distance < 0).any() or (speed < 0).any() or (acceleration <= 0).any():
        raise ValueError("Distance and speed must be nonnegative; acceleration must be positive")
    return (np.sqrt(speed ** 2 + 2 * acceleration * distance) - speed) / acceleration


def arrival_advantage(attacker_time: np.ndarray, defender_time: np.ndarray) -> np.ndarray:
    return np.asarray(defender_time, float) - np.asarray(attacker_time, float)


def fit_arrival_quantile(features: np.ndarray, arrival_seconds: np.ndarray,
                         quantile: float = .1) -> GradientBoostingRegressor:
    """Fit a low arrival-time quantile only from timestamped tracking observations."""
    if not 0 < quantile < 1:
        raise ValueError("Quantile must be between zero and one")
    X, y = np.asarray(features, float), np.asarray(arrival_seconds, float)
    if X.ndim != 2 or len(X) != len(y) or not np.isfinite(X).all() or not np.isfinite(y).all() or (y < 0).any():
        raise ValueError("Tracking features and nonnegative arrival labels must be finite and aligned")
    return GradientBoostingRegressor(loss="quantile", alpha=quantile, n_estimators=200,
                                     max_depth=3, min_samples_leaf=10, random_state=42).fit(X, y)
