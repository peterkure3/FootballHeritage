"""Chronological small-competition comparison; never selects on final test data."""
from __future__ import annotations

import argparse
import importlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import log_loss

from models.validation import chronological_split, probability_metrics


def _optional_model(module: str, name: str, **kwargs):
    try:
        return getattr(importlib.import_module(module), name)(**kwargs)
    except ModuleNotFoundError:
        return None


def candidates() -> dict:
    return {
        "xgboost": _optional_model("xgboost", "XGBClassifier", n_estimators=100, max_depth=3, learning_rate=.05, random_state=42),
        "lightgbm": _optional_model("lightgbm", "LGBMClassifier", n_estimators=100, max_depth=3, learning_rate=.05, random_state=42, verbosity=-1),
        "tabpfn": _optional_model("tabpfn", "TabPFNClassifier", random_state=42),
        "hist_gradient_boosting_reference": HistGradientBoostingClassifier(max_iter=100, max_leaf_nodes=15, random_state=42),
    }


def evaluate(frame: pd.DataFrame, target: str, date: str = "date",
             llm_final: pd.DataFrame | None = None) -> dict:
    if target not in frame or date not in frame:
        raise ValueError("Dataset needs target and date columns")
    data = frame.copy(); data[date] = pd.to_datetime(data[date], utc=True, errors="raise")
    features = [column for column in data if column not in {target, date}]
    if not features or not all(pd.api.types.is_numeric_dtype(data[column]) for column in features):
        raise ValueError("Small-sample evaluation requires numeric feature columns")
    labels = sorted(data[target].unique())
    y = pd.Categorical(data[target], categories=labels).codes
    split = chronological_split(data[date])
    selected = None; tuning = {}
    for name, model in candidates().items():
        if model is None:
            tuning[name] = {"available": False}
            continue
        model.fit(data.loc[split["train"], features], y[split["train"]])
        probabilities = model.predict_proba(data.loc[split["tune"], features])
        tuning[name] = {"available": True, "tune_log_loss": float(log_loss(y[split["tune"]], probabilities, labels=np.arange(len(labels))))}
        if selected is None or tuning[name]["tune_log_loss"] < tuning[selected]["tune_log_loss"]:
            selected = name
    if selected is None:
        raise RuntimeError("Install at least one supported tabular model")
    fit_rows = np.r_[split["train"], split["tune"], split["calibration"]]
    final_test = {}
    for name, model in candidates().items():
        if model is None:
            continue
        model.fit(data.loc[fit_rows, features], y[fit_rows])
        final_test[name] = probability_metrics(y[split["test"]], model.predict_proba(data.loc[split["test"], features]), labels)
    if llm_final is not None:
        if "row_index" not in llm_final or "published_at" not in llm_final:
            raise ValueError("LLM predictions require row_index and published_at")
        expected = set(data.index[split["test"]])
        if set(llm_final.row_index) != expected:
            raise ValueError("LLM predictions must cover exactly the final-test rows")
        merged = data.loc[split["test"], [date]].rename_axis("row_index").reset_index().merge(llm_final, on="row_index", validate="one_to_one")
        published = pd.to_datetime(merged.published_at, utc=True, errors="raise")
        if (published >= merged[date]).any():
            raise ValueError("LLM predictions must be frozen before each fixture")
        probability_columns = [f"probability_{label}" for label in labels]
        if set(probability_columns) - set(merged):
            raise ValueError("LLM predictions are missing class probabilities")
        final_test["llm_frozen_baseline"] = probability_metrics(y[split["test"]], merged[probability_columns].to_numpy(float), labels)
    return {"features": features, "classes": labels, "split_samples": {key: int(len(value)) for key, value in split.items()},
            "tuning": tuning, "selected_on_tune_only": selected,
            "final_test": final_test, "production_changed": False,
            "limitations": ["LLM predictions must be recorded separately before the final test and compared by fixture ID.", "No calibration or model selection uses final-test rows."]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--llm-final", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    reader = pd.read_parquet if arguments.dataset.suffix == ".parquet" else pd.read_csv
    report = evaluate(reader(arguments.dataset), arguments.target,
                      llm_final=pd.read_csv(arguments.llm_final) if arguments.llm_final else None)
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    arguments.output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
