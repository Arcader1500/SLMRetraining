"""Offline unit tests for Phase 1 baseline evaluation and pipeline."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

from test_prediction.train_baselines import evaluate_predictions, run_baselines, tune_threshold


class TestTrainBaselines(unittest.TestCase):
    def test_evaluate_predictions_metrics_and_threshold(self) -> None:
        y_true = np.array([[1, 0, 1], [0, 1, 0], [0, 0, 0]])
        y_prob = np.array([[0.8, 0.1, 0.7], [0.2, 0.9, 0.1], [0.1, 0.1, 0.1]])
        thr = tune_threshold(y_true, y_prob)
        m = evaluate_predictions(
            y_true, y_prob, threshold=thr, patient_ids=np.array(["p1", "p1", "p2"])
        )
        self.assertEqual(m["micro_f1"], 1.0)
        self.assertEqual(m["micro_pr_auc"], 1.0)
        self.assertEqual(m["pos_recall_at_3"], 1.0)
        self.assertEqual(m["patient_weighted_micro_f1"], 1.0)
        self.assertEqual(m["patient_weighted_micro_pr_auc"], 1.0)

    def test_run_baselines_smoke_on_synthetic_parquet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            labels = ["lab_bmp", "lab_cbc"]
            (root / "manifest.json").write_text(
                json.dumps({"label_vocabulary": labels}),
                encoding="utf-8",
            )
            rows = []
            for split, n in (("train", 40), ("val", 12), ("test", 12)):
                for i in range(n):
                    is_sick = i % 2 == 0
                    rows.append(
                        {
                            "encounter_id": f"{split}_{i}",
                            "patient_id": f"p_{split}_{i // 2}",
                            "split": split,
                            "age_years": 60.0 if is_sick else 25.0,
                            "gender": "M" if is_sick else "F",
                            "encounter_class": "ambulatory" if is_sick else "wellness",
                            "encounter_desc": "Visit",
                            "reason_desc": "Diabetes" if is_sick else "",
                            "prior_encounter_count": 3 if is_sick else 0,
                            "prior_conditions": ["Diabetes"] if is_sick else [],
                            "prior_medications": ["Metformin"] if is_sick else [],
                            "prior_tests": ["lab_bmp"] if is_sick else [],
                            "clinical_text": (
                                "Patient: 60y M. Encounter: ambulatory. Active conditions: Diabetes."
                                if is_sick
                                else "Patient: 25y F. Encounter: wellness. Active conditions: none."
                            ),
                            "target_labels": ["lab_bmp", "lab_cbc"] if is_sick else [],
                        }
                    )
            pd.DataFrame(rows).to_parquet(root / "encounters.parquet", index=False)
            res = run_baselines(root)
            self.assertIn("tabular_logreg", res["models"])
            self.assertIn("tabular_lightgbm", res["models"])
            self.assertIn("nlp_tfidf_logreg", res["models"])
            self.assertGreater(
                res["models"]["tabular_logreg"]["test"]["micro_pr_auc"],
                res["models"]["prevalence_global"]["test"]["micro_pr_auc"],
            )


if __name__ == "__main__":
    unittest.main()
