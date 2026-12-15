"""Phase 1 ML and NLP baselines for Synthea historical test prediction."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
from typing import Any

from lightgbm import LGBMClassifier, early_stopping
import numpy as np
import pandas as pd
from scipy import sparse
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, f1_score
from sklearn.multiclass import OneVsRestClassifier
from sklearn.preprocessing import MultiLabelBinarizer

from test_prediction.tabular_lgb_pipeline import TabularFeaturePipeline, numeric_columns


def _numeric_columns(df: pd.DataFrame) -> list[str]:
    """Numeric feature columns, including the optional recency/count block."""
    return numeric_columns(df)


def build_tabular_matrices(
    train_df: pd.DataFrame,
    val_df: pd.DataFrame,
    test_df: pd.DataFrame,
) -> tuple[sparse.csr_matrix, sparse.csr_matrix, sparse.csr_matrix]:
    """Build leakage-free sparse tabular feature matrices for train/val/test."""
    pipeline = TabularFeaturePipeline()
    X_train = pipeline.fit_transform(train_df)
    X_val = pipeline.transform(val_df)
    X_test = pipeline.transform(test_df)
    return X_train, X_val, X_test


def tune_threshold(y_true: np.ndarray, y_prob: np.ndarray) -> float:
    """Select global probability threshold maximizing validation micro-F1."""
    best_thr, best_f1 = 0.5, -1.0
    for thr in np.linspace(0.10, 0.65, 12):
        f1 = f1_score(y_true, (y_prob >= thr).astype(int), average="micro", zero_division=0)
        if f1 > best_f1:
            best_f1 = float(f1)
            best_thr = float(thr)
    return round(best_thr, 3)


def tune_thresholds_per_label(
    y_true: np.ndarray, y_prob: np.ndarray, min_support: int = 25
) -> list[float]:
    """Per-label F1 thresholds on validation, falling back to the global threshold."""
    global_thr = tune_threshold(y_true, y_prob)
    thresholds: list[float] = []
    grid = np.linspace(0.05, 0.65, 25)
    for j in range(y_true.shape[1]):
        yt = y_true[:, j]
        if yt.sum() < min_support:
            thresholds.append(global_thr)
            continue
        best_thr, best_f1 = global_thr, -1.0
        for thr in grid:
            f1 = f1_score(yt, (y_prob[:, j] >= thr).astype(int), zero_division=0)
            if f1 > best_f1:
                best_f1, best_thr = float(f1), float(thr)
        thresholds.append(round(best_thr, 3))
    return thresholds


def _micro_f1_from_counts(tp: float, fp: float, fn: float) -> float:
    return float(2.0 * tp / max(2.0 * tp + fp + fn, 1.0))


def tune_thresholds_micro(
    y_true: np.ndarray, y_prob: np.ndarray, rounds: int = 3
) -> list[float]:
    """Coordinate ascent on micro-F1, the reported headline metric.

    Per-label F1-optimal thresholds over-predict rare labels and lose micro-F1
    because every label's false positives count equally in the micro average.
    Counts are updated incrementally so a full sweep is a few seconds.
    """
    yt = y_true.astype(bool)
    grid = np.linspace(0.05, 0.65, 25)
    thresholds = np.full(yt.shape[1], tune_threshold(y_true, y_prob))
    pred = y_prob >= thresholds
    tp = (yt & pred).sum(axis=0)
    fp = (~yt & pred).sum(axis=0)
    fn = (yt & ~pred).sum(axis=0)
    best = _micro_f1_from_counts(tp.sum(), fp.sum(), fn.sum())

    for _ in range(rounds):
        improved = False
        for j in range(yt.shape[1]):
            col_true = yt[:, j]
            col_pos = int(col_true.sum())
            base_tp = tp.sum() - tp[j]
            base_fp = fp.sum() - fp[j]
            base_fn = fn.sum() - fn[j]
            for thr in grid:
                if thr == thresholds[j]:
                    continue
                col_pred = y_prob[:, j] >= thr
                n_pred = int(col_pred.sum())
                t = int(np.logical_and(col_true, col_pred).sum())
                score = _micro_f1_from_counts(
                    base_tp + t, base_fp + n_pred - t, base_fn + col_pos - t
                )
                if score > best + 1e-9:
                    best = score
                    thresholds[j] = thr
                    tp[j], fp[j], fn[j] = t, n_pred - t, col_pos - t
                    improved = True
        if not improved:
            break
    return [round(float(t), 3) for t in thresholds]


def prob_average(*probs: np.ndarray) -> np.ndarray:
    """Equal-weight probability average; members are all trained on the same labels."""
    return np.mean(probs, axis=0)


def evaluate_predictions(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    threshold: float | list[float] | np.ndarray = 0.5,
    patient_ids: pd.Series | np.ndarray | None = None,
) -> dict[str, float]:
    """Compute multi-label F1, PR-AUC, patient-weighted metrics, and top-K ranking."""
    thr = np.asarray(threshold, dtype=np.float64)
    y_pred = (y_prob >= thr).astype(int)
    micro_f1 = float(f1_score(y_true, y_pred, average="micro", zero_division=0))
    macro_f1 = float(f1_score(y_true, y_pred, average="macro", zero_division=0))
    micro_pr_auc = float(average_precision_score(y_true, y_prob, average="micro"))
    macro_pr_auc = float(average_precision_score(y_true, y_prob, average="macro"))

    pos_mask = y_true.sum(axis=1) > 0
    pos_true = y_true[pos_mask]
    pos_prob = y_prob[pos_mask]

    metrics: dict[str, float] = {
        "micro_f1": round(micro_f1, 4),
        "macro_f1": round(macro_f1, 4),
        "micro_pr_auc": round(micro_pr_auc, 4),
        "macro_pr_auc": round(macro_pr_auc, 4),
    }
    if thr.ndim == 0:
        metrics["threshold"] = float(thr)
    else:
        metrics["thresholds"] = [round(float(t), 3) for t in thr]

    if patient_ids is not None:
        pids = pd.Series(patient_ids).reset_index(drop=True)
        counts = pids.map(pids.value_counts()).to_numpy(dtype=np.float64)
        weights = 1.0 / np.maximum(counts, 1.0)
        # Flatten with per-encounter sample_weight repeated across labels
        n_labels = y_true.shape[1]
        flat_w = np.repeat(weights, n_labels)
        pw_f1 = float(
            f1_score(
                y_true.ravel(),
                y_pred.ravel(),
                sample_weight=flat_w,
                zero_division=0,
            )
        )
        pw_pr = float(
            average_precision_score(
                y_true.ravel(),
                y_prob.ravel(),
                sample_weight=flat_w,
            )
        )
        metrics["patient_weighted_micro_f1"] = round(pw_f1, 4)
        metrics["patient_weighted_micro_pr_auc"] = round(pw_pr, 4)

    if len(pos_true) > 0:
        order = np.argsort(-pos_prob, axis=1)
        row_idx = np.arange(len(pos_true))[:, None]
        for k in (3, 5):
            topk_hits = pos_true[row_idx, order[:, :k]].sum(axis=1)
            metrics[f"pos_precision_at_{k}"] = round(float((topk_hits / k).mean()), 4)
            metrics[f"pos_recall_at_{k}"] = round(
                float((topk_hits / pos_true.sum(axis=1)).mean()), 4
            )
    return metrics


def compute_per_label_metrics(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    labels: list[str],
    threshold: float | np.ndarray | list[float],
) -> list[dict[str, Any]]:
    """Return per-label support, F1, and PR-AUC sorted by PR-AUC ascending."""
    y_pred = (y_prob >= np.asarray(threshold, dtype=np.float64)).astype(int)
    rows: list[dict[str, Any]] = []
    for idx, label in enumerate(labels):
        yt = y_true[:, idx]
        yp = y_prob[:, idx]
        yhat = y_pred[:, idx]
        support = int(yt.sum())
        pr_auc = float(average_precision_score(yt, yp)) if support > 0 else 0.0
        f1 = float(f1_score(yt, yhat, zero_division=0))
        rows.append(
            {
                "label": label,
                "support": support,
                "predicted_pos": int(yhat.sum()),
                "f1": round(f1, 4),
                "pr_auc": round(pr_auc, 4),
            }
        )
    rows.sort(key=lambda r: (r["pr_auc"], r["f1"]))
    return rows


def fit_lightgbm_per_label(
    X_train: sparse.csr_matrix,
    Y_train: np.ndarray,
    X_val: sparse.csr_matrix,
    Y_val: np.ndarray,
    n_estimators: int = 400,
    early_stopping_rounds: int = 50,
    device: str = "cpu",
    log: Any = None,
) -> tuple[list[Any], list[int]]:
    """Fit one LightGBM per label, early-stopping on validation PR-AUC."""
    models: list[Any] = []
    best_iters: list[int] = []
    for j in range(Y_train.shape[1]):
        y_tr, y_val = Y_train[:, j], Y_val[:, j]
        if y_tr.sum() == 0:
            models.append(None)  # label never ordered in train: stay at zero
            best_iters.append(0)
            continue
        est = LGBMClassifier(
            n_estimators=n_estimators,
            learning_rate=0.05,
            num_leaves=31,
            min_child_samples=20,
            colsample_bytree=0.7,
            subsample=0.8,
            subsample_freq=1,
            device=device,
            random_state=42,
            n_jobs=-1,
            verbose=-1,
        )
        if 0 < y_val.sum() < len(y_val):
            est.fit(
                X_train,
                y_tr,
                eval_set=[(X_val, y_val)],
                eval_metric="average_precision",
                callbacks=[early_stopping(early_stopping_rounds, verbose=False)],
            )
        else:
            est.set_params(n_estimators=150)
            est.fit(X_train, y_tr)
        models.append(est)
        best_iters.append(int(getattr(est, "best_iteration_", 150) or 150))
        if log is not None:
            log(f"lgb label {j + 1}/{Y_train.shape[1]} trees={best_iters[-1]}")
    return models, best_iters


def predict_lightgbm(models: list[Any], X: sparse.csr_matrix) -> np.ndarray:
    return np.column_stack(
        [
            np.zeros(X.shape[0]) if m is None else m.predict_proba(X)[:, 1]
            for m in models
        ]
    )


def run_baselines(
    dataset_dir: Path,
    output_json: Path | None = None,
) -> dict[str, Any]:
    """Train and evaluate Phase 1 baselines on a prepared Synthea dataset."""
    manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    labels: list[str] = manifest["label_vocabulary"]
    df = pd.read_parquet(dataset_dir / "encounters.parquet")

    train_df = df[df["split"] == "train"].reset_index(drop=True)
    val_df = df[df["split"] == "val"].reset_index(drop=True)
    test_df = df[df["split"] == "test"].reset_index(drop=True)

    mlb = MultiLabelBinarizer(classes=labels)
    Y_train = mlb.fit_transform(train_df["target_labels"])
    Y_val = mlb.transform(val_df["target_labels"])
    Y_test = mlb.transform(test_df["target_labels"])

    results: dict[str, Any] = {
        "dataset_dir": str(dataset_dir),
        "feature_version": manifest.get("feature_version", "v1"),
        "num_labels": len(labels),
        "splits": {
            "train": int(len(train_df)),
            "val": int(len(val_df)),
            "test": int(len(test_df)),
        },
        "threshold_mode": "micro_f1_coordinate_ascent",
        "models": {},
    }
    started = time.perf_counter()

    def _log(msg: str) -> None:
        print(f"[{time.perf_counter() - started:7.1f}s] {msg}", flush=True)

    def _flush() -> None:
        """Persist after every model so an interrupted run keeps finished results."""
        if output_json is not None:
            output_json.parent.mkdir(parents=True, exist_ok=True)
            output_json.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")

    def _record(
        name: str, val_prob: np.ndarray, test_prob: np.ndarray, per_label: bool = True
    ) -> None:
        global_thr = tune_threshold(Y_val, val_prob)
        if per_label:
            thresholds = tune_thresholds_micro(Y_val, val_prob)
            macro_thresholds = tune_thresholds_per_label(Y_val, val_prob)
        else:
            thresholds = [global_thr] * len(labels)
            macro_thresholds = thresholds
        results["models"][name] = {
            "threshold_mode": "micro_f1_coordinate_ascent" if per_label else "global",
            "thresholds": thresholds,
            "val": evaluate_predictions(
                Y_val, val_prob, threshold=thresholds, patient_ids=val_df["patient_id"]
            ),
            "test": evaluate_predictions(
                Y_test, test_prob, threshold=thresholds, patient_ids=test_df["patient_id"]
            ),
            "per_label_f1_thresholds": {
                "thresholds": macro_thresholds,
                "val": evaluate_predictions(
                    Y_val,
                    val_prob,
                    threshold=macro_thresholds,
                    patient_ids=val_df["patient_id"],
                ),
                "test": evaluate_predictions(
                    Y_test,
                    test_prob,
                    threshold=macro_thresholds,
                    patient_ids=test_df["patient_id"],
                ),
            },
            "global_threshold": {
                "threshold": global_thr,
                "val": evaluate_predictions(
                    Y_val, val_prob, threshold=global_thr, patient_ids=val_df["patient_id"]
                ),
                "test": evaluate_predictions(
                    Y_test, test_prob, threshold=global_thr, patient_ids=test_df["patient_id"]
                ),
            },
        }
        if per_label:
            results["models"][name]["per_label_test"] = compute_per_label_metrics(
                Y_test, test_prob, labels, thresholds
            )
        _flush()

    # 1. Global prevalence baseline
    _log("prevalence baselines")
    global_prev = Y_train.mean(axis=0, keepdims=True)
    _record(
        "prevalence_global",
        np.repeat(global_prev, len(val_df), axis=0),
        np.repeat(global_prev, len(test_df), axis=0),
        per_label=False,
    )

    # 2. Encounter-class conditional prevalence baseline
    class_prev: dict[str, np.ndarray] = {}
    for cls, idxs in train_df.groupby("encounter_class").groups.items():
        class_prev[str(cls)] = Y_train[list(idxs)].mean(axis=0)
    default_prev = global_prev.ravel()
    val_cls_prob = np.vstack(
        [class_prev.get(str(c), default_prev) for c in val_df["encounter_class"]]
    )
    test_cls_prob = np.vstack(
        [class_prev.get(str(c), default_prev) for c in test_df["encounter_class"]]
    )
    _record("prevalence_by_encounter_class", val_cls_prob, test_cls_prob, per_label=False)

    # 3. Tabular Logistic Regression
    _log("building tabular matrices")
    X_train_tab, X_val_tab, X_test_tab = build_tabular_matrices(train_df, val_df, test_df)
    _log(f"tabular matrices ready: {X_train_tab.shape[1]} columns")
    results["features"] = {
        "n_numeric": len(_numeric_columns(train_df)),
        "n_recency_features": sum(
            1 for c in train_df.columns if c.startswith("days_since_")
        ),
    }
    tab_lr = OneVsRestClassifier(LogisticRegression(max_iter=400, C=1.0), n_jobs=-1)
    tab_lr.fit(X_train_tab, Y_train)
    _log("tabular_logreg fitted")
    val_probs = tab_lr.predict_proba(X_val_tab)
    test_probs = tab_lr.predict_proba(X_test_tab)
    _record("tabular_logreg", val_probs, test_probs)
    _log("tabular_logreg scored")
    member_probs = {"tabular_logreg": (val_probs, test_probs)}

    # 4. Tabular LightGBM (per-label early stopping on validation PR-AUC)
    tab_lgb, best_iters = fit_lightgbm_per_label(
        X_train_tab, Y_train, X_val_tab, Y_val, log=_log
    )
    _log("tabular_lightgbm fitted")
    val_probs = predict_lightgbm(tab_lgb, X_val_tab)
    test_probs = predict_lightgbm(tab_lgb, X_test_tab)
    _record("tabular_lightgbm", val_probs, test_probs)
    _log("tabular_lightgbm scored")
    results["models"]["tabular_lightgbm"]["best_iterations"] = best_iters
    member_probs["tabular_lightgbm"] = (val_probs, test_probs)

    # 5. NLP TF-IDF + Logistic Regression
    tfidf = TfidfVectorizer(ngram_range=(1, 2), max_features=20000, min_df=3)
    X_train_txt = tfidf.fit_transform(train_df["clinical_text"])
    X_val_txt = tfidf.transform(val_df["clinical_text"])
    X_test_txt = tfidf.transform(test_df["clinical_text"])
    _log("tfidf ready")
    nlp_lr = OneVsRestClassifier(LogisticRegression(max_iter=400, C=2.0), n_jobs=-1)
    nlp_lr.fit(X_train_txt, Y_train)
    _log("nlp_tfidf_logreg fitted")
    val_probs = nlp_lr.predict_proba(X_val_txt)
    test_probs = nlp_lr.predict_proba(X_test_txt)
    _record("nlp_tfidf_logreg", val_probs, test_probs)
    _log("nlp_tfidf_logreg scored")
    member_probs["nlp_tfidf_logreg"] = (val_probs, test_probs)

    # 6. Hybrid tabular + TF-IDF Logistic Regression
    X_train_hyb = sparse.hstack([X_train_tab, X_train_txt], format="csr")
    X_val_hyb = sparse.hstack([X_val_tab, X_val_txt], format="csr")
    X_test_hyb = sparse.hstack([X_test_tab, X_test_txt], format="csr")
    hyb_lr = OneVsRestClassifier(LogisticRegression(max_iter=400, C=1.0), n_jobs=-1)
    hyb_lr.fit(X_train_hyb, Y_train)
    _log("hybrid_logreg fitted")
    val_probs = hyb_lr.predict_proba(X_val_hyb)
    test_probs = hyb_lr.predict_proba(X_test_hyb)
    _record("hybrid_logreg", val_probs, test_probs)
    _log("hybrid_logreg scored")
    member_probs["hybrid_logreg"] = (val_probs, test_probs)

    # 7. Equal-weight probability blend of every trained model
    _log("blending")
    _record(
        "blend_prob_avg",
        prob_average(*(p[0] for p in member_probs.values())),
        prob_average(*(p[1] for p in member_probs.values())),
    )
    _log("blend_prob_avg scored")
    results["models"]["blend_prob_avg"]["members"] = list(member_probs)
    _log("writing results")

    if output_json is not None:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")

    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Train and evaluate Phase 1 Synthea baselines.")
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=Path("prepared_test_prediction/synthea_5000_feat"),
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=Path("docs/test_prediction/baseline_results_synthea_5000_feat.json"),
    )
    args = parser.parse_args()
    res = run_baselines(args.dataset_dir, args.output_json)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
