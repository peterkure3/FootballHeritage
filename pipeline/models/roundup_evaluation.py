"""Probability diagnostics and a frozen, research-only adoption rule."""
from __future__ import annotations

import numpy as np
import pandas as pd


def normalized_probabilities(values: np.ndarray) -> np.ndarray:
    """Remove only numerical row-sum roundoff, preserving class order."""
    values = np.asarray(values, dtype=float)
    if (values.ndim != 2 or not np.isfinite(values).all() or (values < 0).any()
            or (abs(values.sum(axis=1) - 1) > 1e-6).any()):
        raise ValueError('Invalid probability vectors')
    return values / values.sum(axis=1, keepdims=True)


def binary_reliability(actual: np.ndarray, probability: np.ndarray) -> dict:
    actual, probability = np.asarray(actual), np.asarray(probability, dtype=float)
    if (actual.ndim != 1 or probability.shape != actual.shape or not len(actual)
            or not np.isin(actual, [0, 1]).all() or not np.isfinite(probability).all()
            or ((probability < 0) | (probability > 1)).any()):
        raise ValueError('Need nonempty binary outcomes and finite probabilities in [0, 1]')
    bucket = np.minimum((10 * probability).astype(int), 9)
    return {'samples': len(actual), 'positives': int(actual.sum()),
            'brier_score': float(np.mean((probability - actual) ** 2)),
            'mean_probability': float(probability.mean()), 'observed_frequency': float(actual.mean()),
            'reliability': [{'count': int((bucket == b).sum()),
                             'mean_probability': float(probability[bucket == b].mean()),
                             'observed_frequency': float(actual[bucket == b].mean())}
                            for b in range(10) if (bucket == b).any()]}


def paired_scores(actual: np.ndarray, candidate: np.ndarray, reference: np.ndarray,
                  blocks: np.ndarray, draws: int = 2000) -> dict:
    """Paired difference; resample whole UTC match days, retaining all their games."""
    actual = np.asarray(actual, dtype=int)
    candidate, reference = np.asarray(candidate, float), np.asarray(reference, float)
    blocks = np.asarray(blocks)
    if (candidate.shape != reference.shape or candidate.ndim != 2
            or candidate.shape[0] != len(actual) or blocks.shape != actual.shape or not len(actual)
            or draws < 1 or (actual < 0).any() or (actual >= candidate.shape[1]).any()):
        raise ValueError('Paired scores need the same nonempty fixtures, classes, and blocks')
    for probability in (candidate, reference):
        if not np.isfinite(probability).all() or (probability < 0).any() or not np.allclose(probability.sum(axis=1), 1):
            raise ValueError('Invalid probability vectors')
    one_hot = np.eye(candidate.shape[1])[actual]
    differences = {
        'log_loss': -np.log(np.clip(candidate[np.arange(len(actual)), actual], 1e-15, 1))
                    + np.log(np.clip(reference[np.arange(len(actual)), actual], 1e-15, 1)),
        'brier_score': ((candidate - one_hot) ** 2).sum(axis=1) - ((reference - one_hot) ** 2).sum(axis=1),
    }
    groups = [np.flatnonzero(blocks == block) for block in np.unique(blocks)]
    rng = np.random.default_rng(42)
    selected = rng.integers(0, len(groups), (draws, len(groups)))
    counts = np.array([len(g) for g in groups])
    report = {'samples': len(actual), 'blocks': len(groups), 'resamples': draws,
              'difference_direction': 'candidate_minus_reference; negative favors candidate',
              'uncertainty_unit': 'UTC match day; not season-level uncertainty'}
    for name, delta in differences.items():
        sums = np.array([delta[g].sum() for g in groups])
        replicas = sums[selected].sum(axis=1) / counts[selected].sum(axis=1)
        report[name] = {'estimate': float(delta.mean()),
                        'confidence_interval_95': np.quantile(replicas, [.025, .975]).tolist()}
    return report


def choose_blend(actual: np.ndarray, model: np.ndarray, reference: np.ndarray) -> float:
    """Choose the model weight from earlier-fold forecasts only."""
    actual = np.asarray(actual, int)
    if not len(actual):
        raise ValueError('Blend fitting requires earlier out-of-fold forecasts')
    weights = np.linspace(0, 1, 21)
    scores = []
    for weight in weights:
        blended = weight * model + (1 - weight) * reference
        paired_scores(actual, blended, reference, np.arange(len(actual)), draws=1)
        scores.append(-np.log(np.clip(blended[np.arange(len(actual)), actual], 1e-15, 1)).mean())
    return float(weights[int(np.argmin(scores))])


def walk_forward_blend(frame: pd.DataFrame, minimum_fit_games: int = 30) -> dict:
    """Binary game forecasts at a shared cutoff; weights use earlier settled folds."""
    required = {'game_id', 'fold', 'kickoff', 'model_at', 'reference_at', 'result_available_at',
                'model_home_probability', 'reference_home_probability', 'actual'}
    if required - set(frame) or frame[list(required)].isna().any().any() or frame.game_id.duplicated().any():
        raise ValueError('Blend rows need unique games and complete forecast/outcome provenance')
    frame = frame.copy()
    for column in ('kickoff', 'model_at', 'reference_at', 'result_available_at'):
        if any(pd.Timestamp(value).tzinfo is None for value in frame[column]):
            raise ValueError('Blend timestamps must include a timezone')
        frame[column] = pd.to_datetime(frame[column], utc=True)
    cutoff = frame.kickoff - pd.Timedelta(minutes=60)
    if ((frame.model_at > cutoff) | (frame.reference_at > cutoff)
            | ((frame.model_at - frame.reference_at).abs() > pd.Timedelta(seconds=120))
            | (frame.result_available_at <= frame.kickoff)).any():
        raise ValueError('Blend forecasts must share the declared pregame cutoff and observed later outcomes')
    binary_reliability(frame.actual.to_numpy(), frame.model_home_probability.to_numpy())
    binary_reliability(frame.actual.to_numpy(), frame.reference_home_probability.to_numpy())
    folds = sorted(frame.fold.unique(), key=lambda key: frame.loc[frame.fold.eq(key), 'kickoff'].min())
    previous, output = frame.iloc[:0], []
    for fold in folds:
        test = frame[frame.fold.eq(fold)]
        if len(previous) and previous.kickoff.max() >= test.kickoff.min():
            raise ValueError('Blend folds must be chronological whole-game blocks')
        # Use only earlier out-of-fold forecasts whose results were already known.
        fit = previous[previous.result_available_at < min(test.model_at.min(), test.reference_at.min())]
        if len(fit) >= minimum_fit_games:
            two_way = lambda p: np.column_stack([1 - p, p])
            weight = choose_blend(fit.actual.to_numpy(), two_way(fit.model_home_probability), two_way(fit.reference_home_probability))
            probability = weight * test.model_home_probability + (1 - weight) * test.reference_home_probability
            output.append({'fold': str(fold), 'fit_games': len(fit), 'fit_game_ids': fit.game_id.tolist(),
                           'test_game_ids': test.game_id.tolist(), 'model_weight': weight,
                           'metrics': binary_reliability(test.actual.to_numpy(), probability.to_numpy())})
        else:
            output.append({'fold': str(fold), 'fit_games': len(fit), 'status': 'insufficient_earlier_out_of_fold_games'})
        previous = pd.concat([previous, test])
    return {'folds': output, 'production_changed': False}


def event_recalibration(dates: np.ndarray, actual: np.ndarray, probability: np.ndarray,
                        minimum_partition_games: int = 100) -> dict:
    """Fit isotonic on earlier dates only; report raw and recalibrated later scores."""
    from sklearn.isotonic import IsotonicRegression

    binary_reliability(actual, probability)
    days = pd.to_datetime(dates, utc=True).normalize()
    unique = np.sort(days.unique())
    if len(unique) < 2:
        return {'status': 'insufficient_distinct_dates'}
    boundary = unique[int(len(unique) * .6)]
    train, test = np.flatnonzero(days < boundary), np.flatnonzero(days >= boundary)
    if min(len(train), len(test)) < minimum_partition_games or len(np.unique(np.asarray(actual)[train])) < 2:
        return {'status': 'insufficient_calibration_or_evaluation_games', 'train_games': len(train), 'test_games': len(test),
                'minimum_partition_games': minimum_partition_games}
    actual, probability = np.asarray(actual), np.asarray(probability)
    calibrator = IsotonicRegression(out_of_bounds='clip').fit(probability[train], actual[train])
    return {'status': 'exploratory_temporal_evaluation', 'train_games': len(train), 'test_games': len(test),
            'calibration_end': pd.Timestamp(days[train].max()).isoformat(), 'evaluation_start': pd.Timestamp(days[test].min()).isoformat(),
            'raw': binary_reliability(actual[test], probability[test]),
            'recalibrated': binary_reliability(actual[test], calibrator.predict(probability[test])), 'production_changed': False}


def adoption_decision(protocol: dict, comparison: dict, reference_log_loss: float,
                      first_kickoff: str, last_kickoff: str, timing_verified: bool) -> dict:
    """Evaluate the declared gate without publishing or touching a model registry."""
    reasons = []
    numeric = [reference_log_loss, comparison['log_loss']['estimate'], comparison['brier_score']['estimate'],
               *comparison['log_loss']['confidence_interval_95']]
    if not np.isfinite(numeric).all() or len(comparison['log_loss']['confidence_interval_95']) != 2:
        raise ValueError('Adoption scores and uncertainty bounds must be finite')
    start, end = pd.Timestamp(first_kickoff), pd.Timestamp(last_kickoff)
    if start.tzinfo is None or end.tzinfo is None or end < start:
        raise ValueError('Evaluation dates must be ordered and timezone-aware')
    if pd.Timestamp(protocol['registered_at']) >= pd.Timestamp(protocol['final_start']):
        raise ValueError('Protocol must be registered before the final block')
    if start < pd.Timestamp(protocol['final_start']) or end >= pd.Timestamp(protocol['final_end_exclusive']):
        reasons.append('outside_reserved_final_block')
    if comparison['samples'] < protocol['minimum_final_games']:
        reasons.append('insufficient_final_games')
    if comparison['blocks'] < protocol['minimum_final_days']:
        reasons.append('insufficient_final_days')
    if not timing_verified:
        reasons.append('unverified_feature_or_forecast_timing')
    if reference_log_loss <= 0 or comparison['log_loss']['estimate'] > -protocol['minimum_relative_log_loss_gain'] * reference_log_loss:
        reasons.append('log_loss_gain_below_threshold')
    if comparison['log_loss']['confidence_interval_95'][1] >= 0:
        reasons.append('log_loss_uncertainty_includes_no_gain')
    if comparison['brier_score']['estimate'] > 0:
        reasons.append('brier_score_degraded')
    return {'status': 'eligible_for_review' if not reasons else 'retain_reference',
            'reasons': reasons, 'production_changed': False}


def adoption_review(protocol: dict, references: dict, first_kickoff: str,
                    last_kickoff: str, timing_verified: bool) -> dict:
    """Require the candidate to pass against every preregistered reference."""
    required = set(protocol['required_references'])
    missing = sorted(required - set(references))
    results = {name: adoption_decision(protocol, references[name]['comparison'],
                references[name]['reference_log_loss'], first_kickoff, last_kickoff, timing_verified)
               for name in sorted(required & set(references))}
    passed = bool(required) and not missing and all(row['status'] == 'eligible_for_review' for row in results.values())
    return {'status': 'eligible_for_review' if passed else 'retain_reference',
            'missing_references': missing, 'reference_decisions': results, 'production_changed': False}


def threshold_probabilities(samples: np.ndarray, actual: np.ndarray, thresholds: dict) -> dict:
    """One probability per fixture; never filter fixtures on the realized event."""
    samples, actual = np.asarray(samples, float), np.asarray(actual, float)
    if (samples.ndim != 3 or samples.shape[2] != 2 or samples.shape[0] != len(actual)
            or samples.shape[1] < 2 or actual.shape != (len(samples), 2)
            or not np.isfinite(samples).all() or not np.isfinite(actual).all()
            or (samples < 0).any() or (actual < 0).any()
            or (samples != np.floor(samples)).any() or (actual != np.floor(actual)).any()):
        raise ValueError('Need paired integer score draws and one final score per game')
    result = {}
    for name, rule in thresholds.items():
        if rule['quantity'] not in ('total', 'margin') or not np.isfinite(rule['above']):
            raise ValueError('Use a finite total or margin threshold')
        total = rule['quantity'] == 'total'
        draws = samples.sum(axis=2) if total else samples[:, :, 0] - samples[:, :, 1]
        truth = actual.sum(axis=1) if total else actual[:, 0] - actual[:, 1]
        probability = (draws > rule['above']).mean(axis=1)
        result[name] = binary_reliability(truth > rule['above'], probability)
        result[name]['probabilities'] = probability.tolist()
        result[name]['rule'] = rule
    return result
