"""Per-label error and feature-importance inspection for Phase 1 baselines."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from lightgbm import LGBMClassifier
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.multiclass import OneVsRestClassifier
from sklearn.preprocessing import MultiLabelBinarizer

from test_prediction.train_baselines import (
    build_tabular_matrices,
    compute_per_label_metrics,
    tune_threshold,
)


def top_tfidf_features_per_label(
    clf: OneVsRestClassifier,
    vectorizer: TfidfVectorizer,
    labels: list[str],
    target_labels: list[str] | None = None,
    top_k: int = 8,
) -> dict[str, list[dict[str, float | str]]]:
    """Extract top positive TF-IDF n-gram weights for selected labels."""
    feature_names = vectorizer.get_feature_names_out()
    label_to_idx = {lbl: i for i, lbl in enumerate(labels)}
    selected = target_labels or labels[:10]
    out: dict[str, list[dict[str, float | str]]] = {}
    for lbl in selected:
        if lbl not in label_to_idx:
            continue
        est = clf.estimators_[label_to_idx[lbl]]
        coefs = est.coef_.ravel()
        top_idx = np.argsort(-coefs)[:top_k]
        out[lbl] = [
            {"feature": str(feature_names[i]), "weight": round(float(coefs[i]), 3)}
            for i in top_idx
        ]
    return out


def inspect_dataset_baselines(
    dataset_dir: Path,
    output_json: Path | None = None,
) -> dict[str, Any]:
    """Run per-label and feature diagnostics on Phase 1 baselines."""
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

    # Numeric range check across splits (e.g., extreme prior_encounter_count outliers)
    split_stats = {
        s: {
            "max_prior_encounters": int(sub["prior_encounter_count"].max()),
            "p99_prior_encounters": float(np.percentile(sub["prior_encounter_count"], 99)),
            "max_age": float(sub["age_years"].max()),
        }
        for s, sub in (("train", train_df), ("val", val_df), ("test", test_df))
    }

    X_train_tab, X_val_tab, X_test_tab = build_tabular_matrices(train_df, val_df, test_df)
    tab_lr = OneVsRestClassifier(LogisticRegression(max_iter=400, C=1.0), n_jobs=-1)
    tab_lr.fit(X_train_tab, Y_train)
    lr_val_p = tab_lr.predict_proba(X_val_tab)
    lr_test_p = tab_lr.predict_proba(X_test_tab)
    lr_thr = tune_threshold(Y_val, lr_val_p)

    tab_lgb = OneVsRestClassifier(
        LGBMClassifier(
            n_estimators=120,
            learning_rate=0.08,
            num_leaves=31,
            random_state=42,
            n_jobs=1,
            verbose=-1,
        ),
        n_jobs=-1,
    )
    tab_lgb.fit(X_train_tab, Y_train)
    lgb_val_p = tab_lgb.predict_proba(X_val_tab)
    lgb_test_p = tab_lgb.predict_proba(X_test_tab)
    lgb_thr = tune_threshold(Y_val, lgb_val_p)

    tfidf = TfidfVectorizer(ngram_range=(1, 2), max_features=20000, min_df=3)
    X_train_txt = tfidf.fit_transform(train_df["clinical_text"])
    X_val_txt = tfidf.transform(val_df["clinical_text"])
    X_test_txt = tfidf.transform(test_df["clinical_text"])
    nlp_lr = OneVsRestClassifier(LogisticRegression(max_iter=400, C=2.0), n_jobs=-1)
    nlp_lr.fit(X_train_txt, Y_train)
    nlp_val_p = nlp_lr.predict_proba(X_val_txt)
    nlp_test_p = nlp_lr.predict_proba(X_test_txt)
    nlp_thr = tune_threshold(Y_val, nlp_val_p)

    key_labels = [
        "lab_hba1c",
        "lab_lipid_panel",
        "lab_bmp",
        "lab_cbc",
        "img_chest_xray",
        "img_chest_ct",
        "img_echocardiogram",
        "exam_colonoscopy",
        "screen_depression",
    ]

    report = {
        "dataset_dir": str(dataset_dir),
        "split_numeric_stats": split_stats,
        "per_label_test": {
            "tabular_logreg": compute_per_label_metrics(Y_test, lr_test_p, labels, lr_thr),
            "tabular_lightgbm": compute_per_label_metrics(Y_test, lgb_test_p, labels, lgb_thr),
            "nlp_tfidf_logreg": compute_per_label_metrics(Y_test, nlp_test_p, labels, nlp_thr),
        },
        "top_nlp_features": top_tfidf_features_per_label(
            nlp_lr, tfidf, labels, target_labels=key_labels, top_k=8
        ),
    }

    if output_json is not None:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect Phase 1 baseline errors and features.")
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=Path("prepared_test_prediction/synthea_5000"),
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=Path("docs/test_prediction/baseline_inspection_synthea_5000.json"),
    )
    args = parser.parse_args()
    report = inspect_dataset_baselines(args.dataset_dir, args.output_json)
    print("Split numeric stats:", json.dumps(report["split_numeric_stats"], indent=2))
    print("\nHardest 10 labels (tabular_lightgbm test):")
    for row in report["per_label_test"]["tabular_lightgbm"][:10]:
        print(row)
    print("\nEasiest 10 labels (tabular_lightgbm test):")
    for row in report["per_label_test"]["tabular_lightgbm"][-10:]:
        print(row)
    print("\nHardest 10 labels (tabular_logreg test):")
    for row in report["per_label_test"]["tabular_logreg"][:10]:
        print(row)


if __name__ == "__main__":
    main()
