"""Offline unit tests for test_prediction.explore_synthea."""

from __future__ import annotations

import unittest
from unittest.mock import patch

import pandas as pd

from test_prediction import explore_synthea


class TestExploreSynthea(unittest.TestCase):
    def test_summarize_dataset_aggregates_tables(self) -> None:
        fake_tables = {
            "patients.parquet": pd.DataFrame({"Id": ["p1", "p2"]}),
            "encounters.parquet": pd.DataFrame(
                {
                    "Id": ["e1", "e2", "e3"],
                    "PATIENT": ["p1", "p1", "p2"],
                    "ENCOUNTERCLASS": ["wellness", "ambulatory", "emergency"],
                }
            ),
            "conditions.parquet": pd.DataFrame({"PATIENT": ["p1"]}),
            "observations.parquet": pd.DataFrame(
                {
                    "CATEGORY": ["laboratory", None, "vital-signs"],
                    "DESCRIPTION": ["Glucose", "Hemoglobin", "Heart rate"],
                }
            ),
            "procedures.parquet": pd.DataFrame({"DESCRIPTION": ["Plain chest X-ray (procedure)"]}),
            "imaging_studies.parquet": pd.DataFrame({"MODALITY_DESCRIPTION": ["Computed Tomography"]}),
            "medications.parquet": pd.DataFrame({"PATIENT": ["p1"]}),
        }

        with patch.object(
            explore_synthea,
            "load_table",
            side_effect=lambda name, local_files_only=True: fake_tables[name],
        ):
            summary = explore_synthea.summarize_dataset(local_files_only=True, top_n=5)

        self.assertEqual(summary["row_counts"]["patients"], 2)
        self.assertEqual(summary["row_counts"]["encounters"], 3)
        self.assertEqual(summary["unique_observation_descriptions"], 3)
        self.assertEqual(summary["encounters_per_patient"]["max"], 2)
        self.assertEqual(summary["top_observations_laboratory_category"], {"Glucose": 1})


if __name__ == "__main__":
    unittest.main()
