"""Reusable tabular feature pipeline and LightGBM training/bundle serialization."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
from pathlib import Path
import time
from typing import Any

import joblib
import numpy as np
import pandas as pd
from scipy import sparse
from sklearn.feature_extraction.text import CountVectorizer
from sklearn.preprocessing import MultiLabelBinarizer, OneHotEncoder, StandardScaler

CAT_COLS = ("gender", "encounter_class", "encounter_desc", "reason_desc")
LIST_COLS = ("prior_conditions", "prior_medications", "prior_tests")
FEATURE_SETS = ("full", "no_prior_tests", "condition_only")


def _join_tokens(series: pd.Series) -> list[str]:
    return [
        " | ".join(items) if isinstance(items, (list, np.ndarray)) and len(items) else ""
        for items in series
    ]


def _pipe_tok(s: str) -> list[str]:
    return [tok.strip() for tok in s.split("|") if tok.strip()]


def numeric_columns(df: pd.DataFrame, feature_set: str = "full") -> list[str]:
    """Numeric feature columns for the requested feature_set."""
    if feature_set not in FEATURE_SETS:
        raise ValueError(f"Unknown feature_set {feature_set!r}; expected one of {FEATURE_SETS}")
    if feature_set == "condition_only":
        return ["age_years"]
    if feature_set == "no_prior_tests":
        cols = ["age_years", "prior_encounter_count"]
        if "days_since_last_encounter" in df.columns:
            cols.append("days_since_last_encounter")
        return cols
    count_cols = ["prior_encounter_count"] + [
        c for c in df.columns if c.startswith("n_prior_")
    ]
    recency_cols = [c for c in df.columns if c.startswith("days_since_")]
    return ["age_years"] + count_cols + recency_cols


def list_columns(feature_set: str = "full") -> tuple[str, ...]:
    """List-valued history columns for the requested feature_set."""
    if feature_set not in FEATURE_SETS:
        raise ValueError(f"Unknown feature_set {feature_set!r}; expected one of {FEATURE_SETS}")
    if feature_set == "full":
        return LIST_COLS
    return ("prior_conditions", "prior_medications")


@dataclass
class TabularFeaturePipeline:
    """Leakage-free tabular preprocessor matching Phase 1 baseline matrices."""

    feature_set: str = "full"
    num_cols: list[str] = field(default_factory=list)
    list_cols: tuple[str, ...] = field(default_factory=lambda: LIST_COLS)
    n_count_cols: int = 0
    count_caps: list[float] = field(default_factory=list)
    scaler: StandardScaler = field(default_factory=StandardScaler)
    ohe: OneHotEncoder = field(
        default_factory=lambda: OneHotEncoder(handle_unknown="ignore", min_frequency=5)
    )
    list_vectorizers: dict[str, CountVectorizer] = field(default_factory=dict)

    def _prepare_numeric(self, df: pd.DataFrame, fit: bool) -> np.ndarray:
        arr = df[self.num_cols].fillna(0.0).to_numpy(dtype=np.float64)
        if fit:
            self.count_caps = [
                float(np.percentile(arr[:, j], 99))
                for j in range(1, 1 + self.n_count_cols)
            ]
        # Long-tailed prior history: clip at train p99, then compress counts with log1p.
        for idx, cap in enumerate(self.count_caps):
            j = 1 + idx
            arr[:, j] = np.log1p(np.clip(arr[:, j], 0.0, cap))
        # -1 marks "never ordered"; cap the horizon so decade-old tests stay comparable.
        for j in range(1 + self.n_count_cols, arr.shape[1]):
            arr[:, j] = np.clip(arr[:, j], -1.0, 3650.0)
        return arr

    def fit(self, df: pd.DataFrame) -> TabularFeaturePipeline:
        """Fit scalers, caps, encoders, and bag-of-history vectorizers on train."""
        self.num_cols = numeric_columns(df, feature_set=self.feature_set)
        self.list_cols = list_columns(feature_set=self.feature_set)
        self.n_count_cols = sum(
            1 for c in self.num_cols if c == "prior_encounter_count" or c.startswith("n_prior_")
        )
        train_num = self._prepare_numeric(df, fit=True)
        self.scaler.fit(train_num)
        self.ohe.fit(df[list(CAT_COLS)].fillna(""))
        self.list_vectorizers = {}
        for col in self.list_cols:
            vec = CountVectorizer(
                tokenizer=_pipe_tok, token_pattern=None, binary=True, min_df=5
            )
            vec.fit(_join_tokens(df[col]))
            self.list_vectorizers[col] = vec
        return self

    def transform(self, df: pd.DataFrame) -> sparse.csr_matrix:
        """Transform encounters dataframe into the sparse tabular feature matrix."""
        num = self._prepare_numeric(df, fit=False)
        x_num = sparse.csr_matrix(self.scaler.transform(num).astype(np.float32))
        x_cat = self.ohe.transform(df[list(CAT_COLS)].fillna(""))
        list_cols = getattr(self, "list_cols", LIST_COLS)
        x_lists = [
            self.list_vectorizers[col].transform(_join_tokens(df[col]))
            for col in list_cols
        ]
        return sparse.hstack([x_num, x_cat, *x_lists], format="csr")

    def fit_transform(self, df: pd.DataFrame) -> sparse.csr_matrix:
        return self.fit(df).transform(df)

    def get_feature_names_out(self) -> list[str]:
        """Return ordered feature names matching the columns of transform()."""
        names = list(self.num_cols)
        names.extend(str(n) for n in self.ohe.get_feature_names_out(list(CAT_COLS)))
        list_cols = getattr(self, "list_cols", LIST_COLS)
        for col in list_cols:
            vec = self.list_vectorizers[col]
            names.extend(f"{col}:{tok}" for tok in vec.get_feature_names_out())
        return names


def _resolve_lgb_device(device: str) -> str:
    """Return 'gpu' if requested/auto and supported by LightGBM, else 'cpu'."""
    if device == "cpu":
        return "cpu"
    from lightgbm import LGBMClassifier

    X_probe = sparse.csr_matrix(np.eye(16, 4, dtype=np.float32))
    y_probe = np.array([0, 1] * 8)
    try:
        LGBMClassifier(n_estimators=2, device="gpu", verbose=-1).fit(X_probe, y_probe)
        return "gpu"
    except Exception as exc:
        if device == "gpu":
            print(f"[warn] LightGBM GPU probe failed ({exc}); falling back to cpu", flush=True)
        return "cpu"


def train_and_save_lightgbm(
    dataset_dir: Path,
    output_dir: Path,
    device: str = "auto",
    n_estimators: int = 400,
    early_stopping_rounds: int = 50,
    feature_set: str = "full",
    only_has_target: bool = False,
) -> dict[str, Any]:
    """Train tabular LightGBM on a prepared dataset and save a self-contained bundle."""
    if feature_set not in FEATURE_SETS:
        raise ValueError(f"Unknown feature_set {feature_set!r}; expected one of {FEATURE_SETS}")

    from test_prediction.train_baselines import (
        compute_per_label_metrics,
        evaluate_predictions,
        fit_lightgbm_per_label,
        predict_lightgbm,
        tune_thresholds_micro,
    )

    started = time.perf_counter()

    def _log(msg: str) -> None:
        print(f"[{time.perf_counter() - started:7.1f}s] {msg}", flush=True)

    manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    labels: list[str] = manifest["label_vocabulary"]
    df = pd.read_parquet(dataset_dir / "encounters.parquet")
    if only_has_target:
        mask = df["has_target"].astype(bool) if "has_target" in df.columns else df["target_labels"].map(len) > 0
        df = df[mask].reset_index(drop=True)

    train_df = df[df["split"] == "train"].reset_index(drop=True)
    val_df = df[df["split"] == "val"].reset_index(drop=True)
    test_df = df[df["split"] == "test"].reset_index(drop=True)

    mlb = MultiLabelBinarizer(classes=labels)
    Y_train = mlb.fit_transform(train_df["target_labels"])
    Y_val = mlb.transform(val_df["target_labels"])
    Y_test = mlb.transform(test_df["target_labels"])

    _log(f"fitting tabular feature pipeline (feature_set={feature_set}, only_has_target={only_has_target})")
    pipeline = TabularFeaturePipeline(feature_set=feature_set)
    X_train = pipeline.fit_transform(train_df)
    X_val = pipeline.transform(val_df)
    X_test = pipeline.transform(test_df)
    _log(f"tabular matrices ready: {X_train.shape[1]} columns")

    lgb_device = _resolve_lgb_device(device)
    _log(f"training 38 per-label LightGBM models (device={lgb_device})")
    models, best_iters = fit_lightgbm_per_label(
        X_train,
        Y_train,
        X_val,
        Y_val,
        n_estimators=n_estimators,
        early_stopping_rounds=early_stopping_rounds,
        device=lgb_device,
        log=_log,
    )

    _log("scoring val/test and tuning micro-F1 thresholds")
    val_prob = predict_lightgbm(models, X_val)
    test_prob = predict_lightgbm(models, X_test)
    thresholds = tune_thresholds_micro(Y_val, val_prob)

    val_metrics = evaluate_predictions(
        Y_val, val_prob, threshold=thresholds, patient_ids=val_df["patient_id"]
    )
    test_metrics = evaluate_predictions(
        Y_test, test_prob, threshold=thresholds, patient_ids=test_df["patient_id"]
    )
    per_label_test = compute_per_label_metrics(Y_test, test_prob, labels, thresholds)

    output_dir.mkdir(parents=True, exist_ok=True)
    bundle = {
        "pipeline": pipeline,
        "models": models,
        "label_vocabulary": labels,
        "thresholds": thresholds,
        "best_iterations": best_iters,
        "feature_version": manifest.get("feature_version", "v2_recency"),
        "feature_set": feature_set,
        "only_has_target": only_has_target,
    }
    bundle_path = output_dir / "bundle.joblib"
    joblib.dump(bundle, bundle_path, compress=3)

    metadata: dict[str, Any] = {
        "model_name": "tabular_lightgbm",
        "dataset_dir": str(dataset_dir),
        "feature_version": manifest.get("feature_version", "v2_recency"),
        "feature_set": feature_set,
        "only_has_target": only_has_target,
        "num_labels": len(labels),
        "num_features": int(X_train.shape[1]),
        "lgb_device": lgb_device,
        "splits": {
            "train": int(len(train_df)),
            "val": int(len(val_df)),
            "test": int(len(test_df)),
        },
        "label_vocabulary": labels,
        "thresholds": thresholds,
        "best_iterations": best_iters,
        "val": val_metrics,
        "test": test_metrics,
        "per_label_test": per_label_test,
        "bundle_file": bundle_path.name,
    }
    (output_dir / "metadata.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
    )
    _log(f"saved bundle to {output_dir}")
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Train and save tabular LightGBM bundle for Synthea test prediction."
    )
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=Path("prepared_test_prediction/synthea_full"),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("prepared_test_prediction/synthea_full/tabular_lightgbm"),
    )
    parser.add_argument(
        "--device",
        choices=("auto", "gpu", "cpu"),
        default="auto",
    )
    parser.add_argument(
        "--feature-set",
        choices=FEATURE_SETS,
        default="full",
        help="Feature subset: full, no_prior_tests, or condition_only.",
    )
    parser.add_argument(
        "--only-has-target",
        action="store_true",
        help="Filter train/val/test to encounters with at least one ordered test.",
    )
    args = parser.parse_args()
    meta = train_and_save_lightgbm(
        args.dataset_dir,
        args.output_dir,
        device=args.device,
        feature_set=args.feature_set,
        only_has_target=args.only_has_target,
    )
    print(json.dumps({"val": meta["val"], "test": meta["test"]}, indent=2))


if __name__ == "__main__":
    # Re-import as a package module so pickled classes don't bind to __main__.
    from test_prediction.tabular_lgb_pipeline import main as _pkg_main

    _pkg_main()
