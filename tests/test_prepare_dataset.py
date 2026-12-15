"""Offline unit tests for leakage-free Synthea dataset preparation."""

from __future__ import annotations

import unittest

import pandas as pd

from test_prediction.prepare_dataset import build_dataset_from_tables


class TestPrepareDataset(unittest.TestCase):
    def test_no_temporal_leakage_and_patient_level_split(self) -> None:
        patients = pd.DataFrame(
            {
                "Id": ["p1", "p2", "p3", "p4", "p5", "p6", "p7", "p8", "p9", "p10"],
                "BIRTHDATE": ["1980-01-01"] * 10,
                "GENDER": ["F", "M"] * 5,
            }
        )
        encounters = pd.DataFrame(
            {
                "Id": [f"e{i}" for i in range(1, 13)],
                "PATIENT": ["p1", "p1", "p1", "p2", "p3", "p4", "p5", "p6", "p7", "p8", "p9", "p10"],
                "START": [
                    "2020-01-01T10:00:00Z",
                    "2021-01-01T10:00:00Z",
                    "2022-01-01T10:00:00Z",
                ]
                + ["2021-06-01T10:00:00Z"] * 9,
                "ENCOUNTERCLASS": ["wellness"] * 12,
                "DESCRIPTION": ["General examination"] * 12,
                "REASONDESCRIPTION": [None] * 12,
            }
        )
        conditions = pd.DataFrame(
            {
                "PATIENT": ["p1", "p1"],
                "START": ["2019-01-01T00:00:00Z", "2021-01-01T10:00:00Z"],
                "STOP": [None, None],
                "DESCRIPTION": ["Hypertension", "Same-encounter diabetes (must not leak)"],
            }
        )
        medications = pd.DataFrame(
            {
                "PATIENT": ["p1", "p1"],
                "START": ["2019-06-01T00:00:00Z", "2022-05-01T00:00:00Z"],
                "STOP": [None, None],
                "DESCRIPTION": ["Lisinopril", "Future med (must not leak)"],
            }
        )
        observations = pd.DataFrame(
            {
                "PATIENT": ["p1", "p1", "p2", "p3", "p4", "p5", "p6", "p7"],
                "ENCOUNTER": ["e1", "e2", "e4", "e5", "e6", "e7", "e8", "e9"],
                "DATE": [
                    "2020-01-01T10:15:00Z",
                    "2021-01-01T10:15:00Z",
                    "2021-06-01T10:15:00Z",
                    "2021-06-01T10:15:00Z",
                    "2021-06-01T10:15:00Z",
                    "2021-06-01T10:15:00Z",
                    "2021-06-01T10:15:00Z",
                    "2021-06-01T10:15:00Z",
                ],
                "DESCRIPTION": ["Glucose"] * 8,
            }
        )
        procedures = pd.DataFrame(columns=["PATIENT", "ENCOUNTER", "DATE", "DESCRIPTION"])
        imaging = pd.DataFrame(
            columns=["PATIENT", "ENCOUNTER", "DATE", "MODALITY_DESCRIPTION", "BODYSITE_DESCRIPTION"]
        )

        df, manifest = build_dataset_from_tables(
            patients=patients,
            encounters=encounters,
            conditions=conditions,
            medications=medications,
            observations=observations,
            procedures=procedures,
            imaging_studies=imaging,
            n_patients=10,
            seed=42,
            min_label_count=1,
        )

        # Patient-level split: no patient appears in >1 split
        splits_per_patient = df.groupby("patient_id")["split"].nunique()
        self.assertTrue((splits_per_patient == 1).all())

        # Check temporal leakage on p1's second encounter (e2 at 2021-01-01T10:00:00Z)
        e2 = df[df["encounter_id"] == "e2"].iloc[0]
        self.assertAlmostEqual(e2["age_years"], 41.0, delta=0.1)
        self.assertEqual(e2["prior_encounter_count"], 1)
        self.assertIn("Hypertension", e2["prior_conditions"])
        self.assertNotIn("Same-encounter diabetes (must not leak)", e2["prior_conditions"])
        self.assertIn("Lisinopril", e2["prior_medications"])
        self.assertNotIn("Future med (must not leak)", e2["prior_medications"])
        self.assertIn("lab_bmp", e2["prior_tests"])
        self.assertIn("lab_bmp", manifest["label_vocabulary"])

        # Recency features must not see the encounter's own tests (same timestamp).
        self.assertEqual(e2["n_prior_lab_bmp"], 1)
        self.assertAlmostEqual(e2["days_since_lab_bmp"], 365.99, delta=0.05)
        e1 = df[df["encounter_id"] == "e1"].iloc[0]
        self.assertEqual(e1["n_prior_lab_bmp"], 0)
        self.assertEqual(e1["days_since_lab_bmp"], -1)
        self.assertIn("(40-49)", e2["clinical_text"])


if __name__ == "__main__":
    unittest.main()
