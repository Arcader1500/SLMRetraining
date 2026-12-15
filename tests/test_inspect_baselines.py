"""Offline unit tests for baseline error and feature inspection."""

from __future__ import annotations

import unittest

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.multiclass import OneVsRestClassifier

from test_prediction.inspect_baselines import (
    compute_per_label_metrics,
    top_tfidf_features_per_label,
)


class TestInspectBaselines(unittest.TestCase):
    def test_compute_per_label_metrics_sorts_by_pr_auc(self) -> None:
        y_true = np.array([[1, 0], [1, 1], [0, 0], [0, 1]])
        y_prob = np.array([[0.9, 0.4], [0.8, 0.2], [0.1, 0.8], [0.2, 0.6]])
        rows = compute_per_label_metrics(y_true, y_prob, ["easy", "hard"], threshold=0.5)
        self.assertEqual(rows[0]["label"], "hard")
        self.assertEqual(rows[1]["label"], "easy")
        self.assertEqual(rows[1]["pr_auc"], 1.0)

    def test_top_tfidf_features_per_label(self) -> None:
        texts = [
            "diabetes metformin glucose",
            "diabetes insulin glucose",
            "asthma inhaler wheeze",
            "asthma spirometry wheeze",
        ]
        y = np.array([[1, 0], [1, 0], [0, 1], [0, 1]])
        vec = TfidfVectorizer()
        X = vec.fit_transform(texts)
        clf = OneVsRestClassifier(LogisticRegression()).fit(X, y)
        feats = top_tfidf_features_per_label(
            clf, vec, ["lab_hba1c", "exam_spirometry"], target_labels=["lab_hba1c"], top_k=2
        )
        self.assertEqual(len(feats["lab_hba1c"]), 2)
        self.assertEqual(feats["lab_hba1c"][0]["feature"], "diabetes")


if __name__ == "__main__":
    unittest.main()
