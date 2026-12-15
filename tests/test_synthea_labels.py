"""Offline unit tests for curated Synthea target label taxonomy."""

from __future__ import annotations

import unittest

from test_prediction.labels import (
    IMAGING_TO_TEST,
    OBS_TO_PANEL,
    PROC_TO_TEST,
    all_curated_labels,
)


class TestSyntheaLabels(unittest.TestCase):
    def test_curated_labels_exclude_vitals_surveys_and_therapeutics(self) -> None:
        excluded_examples = {
            "Diastolic Blood Pressure",
            "Systolic Blood Pressure",
            "Heart rate",
            "Body Weight",
            "QALY",
            "What address do you live at?",
            "Tobacco smoking status NHIS",
            "Oxygen administration by mask (procedure)",
            "Renal dialysis (procedure)",
        }
        self.assertTrue(excluded_examples.isdisjoint(OBS_TO_PANEL.keys()))
        self.assertTrue(excluded_examples.isdisjoint(PROC_TO_TEST.keys()))

    def test_all_curated_labels_is_nonempty_and_prefixed(self) -> None:
        labels = all_curated_labels()
        self.assertGreaterEqual(len(labels), 20)
        valid_prefixes = ("lab_", "img_", "exam_", "screen_")
        for label in labels:
            self.assertTrue(label.startswith(valid_prefixes), f"Unexpected prefix: {label}")

    def test_imaging_mapping_covers_ct_and_xray(self) -> None:
        self.assertEqual(
            IMAGING_TO_TEST[("Computed Tomography", "Thoracic structure (body structure)")],
            "img_chest_ct",
        )
        self.assertEqual(
            IMAGING_TO_TEST[("Digital Radiography", "Chest")],
            "img_chest_xray",
        )


if __name__ == "__main__":
    unittest.main()
