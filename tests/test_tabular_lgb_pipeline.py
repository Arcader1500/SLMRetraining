"""Offline unit tests for tabular LightGBM bundle training, saving, and inference."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

from test_prediction.infer_tabular_lgb import (
    format_encounter_report,
    format_prediction_records,
    load_lightgbm_bundle,
    predict_encounters,
    run_single_encounter,
)
from test_prediction.tabular_lgb_pipeline import TabularFeaturePipeline, train_and_save_lightgbm


def _synthetic_encounters(split: str, n: int) -> list[dict]:
    rows = []
    for i in range(n):
        is_sick = i % 2 == 0
        rows.append(
            {
                "encounter_id": f"{split}_{i}",
                "patient_id": f"p_{split}_{i // 2}",
                "split": split,
                "age_years": 62.0 if is_sick else 24.0,
                "gender": "M" if is_sick else "F",
                "encounter_class": "ambulatory" if is_sick else "wellness",
                "encounter_desc": "Visit",
                "reason_desc": "Diabetes" if is_sick else "",
                "prior_encounter_count": 4 if is_sick else 0,
                "n_prior_lab_bmp": 2 if is_sick else 0,
                "n_prior_lab_cbc": 1 if is_sick else 0,
                "days_since_lab_bmp": 30.0 if is_sick else -1.0,
                "days_since_lab_cbc": 90.0 if is_sick else -1.0,
                "prior_conditions": ["Diabetes"] if is_sick else [],
                "prior_medications": ["Metformin"] if is_sick else [],
                "prior_tests": ["lab_bmp"] if is_sick else [],
                "target_labels": ["lab_bmp", "lab_cbc"] if is_sick else [],
            }
        )
    return rows


class TestTabularLgbPipeline(unittest.TestCase):
    def test_feature_pipeline_deterministic(self) -> None:
        df = pd.DataFrame(_synthetic_encounters("train", 30))
        p1 = TabularFeaturePipeline()
        X1 = p1.fit_transform(df)
        X2 = p1.transform(df)
        self.assertEqual(X1.shape, X2.shape)
        self.assertTrue(np.allclose(X1.toarray(), X2.toarray()))

    def test_train_save_load_and_infer_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dataset_dir = root / "dataset"
            bundle_dir = root / "bundle"
            dataset_dir.mkdir()
            labels = ["lab_bmp", "lab_cbc"]
            (dataset_dir / "manifest.json").write_text(
                json.dumps({"label_vocabulary": labels, "feature_version": "v2_recency"}),
                encoding="utf-8",
            )
            rows = (
                _synthetic_encounters("train", 60)
                + _synthetic_encounters("val", 20)
                + _synthetic_encounters("test", 20)
            )
            pd.DataFrame(rows).to_parquet(dataset_dir / "encounters.parquet", index=False)

            meta = train_and_save_lightgbm(
                dataset_dir,
                bundle_dir,
                device="cpu",
                n_estimators=20,
                early_stopping_rounds=5,
            )
            self.assertTrue((bundle_dir / "bundle.joblib").exists())
            self.assertTrue((bundle_dir / "metadata.json").exists())
            self.assertEqual(meta["num_labels"], 2)

            bundle = load_lightgbm_bundle(bundle_dir)
            self.assertIn("label_metadata", bundle)
            feature_names = bundle["pipeline"].get_feature_names_out()
            self.assertEqual(len(feature_names), meta["num_features"])
            # Also verify inference handles missing optional recency/history columns.
            minimal_df = pd.DataFrame(
                [
                    {
                        "encounter_id": "new_1",
                        "patient_id": "p_new",
                        "age_years": 62.0,
                        "gender": "M",
                        "encounter_class": "ambulatory",
                        "reason_desc": "Diabetes",
                    }
                ]
            )
            res = predict_encounters(bundle, minimal_df, explain=True, top_features=3)
            self.assertEqual(res["probabilities"].shape, (1, 2))
            self.assertEqual(res["predictions"].shape, (1, 2))
            self.assertIsNotNone(res["explanations"])
            self.assertTrue(len(res["explanations"][0]) >= 1)
            records = format_prediction_records(
                minimal_df, res, top_k=2, label_metadata=bundle.get("label_metadata")
            )
            self.assertEqual(records[0]["encounter_id"], "new_1")
            self.assertEqual(len(records[0]["top_probabilities"]), 2)
            self.assertIn("shap_explanations", records[0])
            self.assertIn("test_pr_auc", records[0]["top_probabilities"][0])

            empty_res = predict_encounters(bundle, minimal_df.iloc[0:0])
            self.assertEqual(empty_res["probabilities"].shape, (0, 2))
            self.assertEqual(empty_res["predicted_labels"], [])

            test_df = pd.DataFrame(_synthetic_encounters("test", 4))
            single = run_single_encounter(bundle, test_df, index=0, top_k=2, top_features=3)
            self.assertIn("input", single)
            self.assertIn("reference_labels", single)
            self.assertIn("shap_explanations", single)
            report = format_encounter_report(single, index=0)
            self.assertIn("[1] INPUT", report)
            self.assertIn("[2] REFERENCE", report)
            self.assertIn("[3] MODEL OUTPUT", report)
            self.assertIn("[4] SHAP EXPLANATIONS", report)
            with self.assertRaises(IndexError):
                run_single_encounter(bundle, test_df, index=99)

    def test_feature_set_ablations_and_only_has_target(self) -> None:
        df = pd.DataFrame(_synthetic_encounters("train", 30))
        df["days_since_last_encounter"] = [10.0 if i % 2 == 0 else -1.0 for i in range(30)]

        p_no_tests = TabularFeaturePipeline(feature_set="no_prior_tests")
        X_no_tests = p_no_tests.fit_transform(df)
        names_no_tests = p_no_tests.get_feature_names_out()
        self.assertEqual(X_no_tests.shape[1], len(names_no_tests))
        self.assertIn("prior_encounter_count", names_no_tests)
        self.assertIn("days_since_last_encounter", names_no_tests)
        self.assertTrue(any(n.startswith("prior_conditions:") for n in names_no_tests))
        self.assertFalse(any(n.startswith("n_prior_") for n in names_no_tests))
        self.assertFalse(any(n.startswith("days_since_lab_") for n in names_no_tests))
        self.assertFalse(any(n.startswith("prior_tests:") for n in names_no_tests))

        p_cond = TabularFeaturePipeline(feature_set="condition_only")
        X_cond = p_cond.fit_transform(df)
        names_cond = p_cond.get_feature_names_out()
        self.assertEqual(X_cond.shape[1], len(names_cond))
        self.assertIn("age_years", names_cond)
        self.assertNotIn("prior_encounter_count", names_cond)
        self.assertNotIn("days_since_last_encounter", names_cond)
        self.assertTrue(any(n.startswith("prior_conditions:") for n in names_cond))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dataset_dir = root / "dataset"
            bundle_dir = root / "bundle"
            dataset_dir.mkdir()
            (dataset_dir / "manifest.json").write_text(
                json.dumps({"label_vocabulary": ["lab_bmp", "lab_cbc"], "feature_version": "v2_recency"}),
                encoding="utf-8",
            )
            rows = (
                _synthetic_encounters("train", 60)
                + _synthetic_encounters("val", 20)
                + _synthetic_encounters("test", 20)
            )
            pd.DataFrame(rows).to_parquet(dataset_dir / "encounters.parquet", index=False)
            meta = train_and_save_lightgbm(
                dataset_dir,
                bundle_dir,
                device="cpu",
                n_estimators=20,
                early_stopping_rounds=5,
                feature_set="condition_only",
                only_has_target=True,
            )
            self.assertEqual(meta["feature_set"], "condition_only")
            self.assertTrue(meta["only_has_target"])
            self.assertEqual(meta["splits"], {"train": 30, "val": 10, "test": 10})


if __name__ == "__main__":
    unittest.main()
