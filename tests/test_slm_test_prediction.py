"""Offline unit tests for the zero-shot SLM test-prediction eval harness."""

from __future__ import annotations

import json
from pathlib import Path
import unittest

from test_prediction.eval_slm_test_prediction import (
    FILLER,
    LABEL_DESCRIPTIONS,
    PROMPT_PREFIX,
    build_sequences,
)

ROOT = Path(__file__).resolve().parents[1]


class _CharTokenizer:
    """Character-level stand-in so the slot layout can be checked without a download."""

    pad_token_id = 0

    def __call__(self, text: str, add_special_tokens: bool = False):
        return type("Enc", (), {"input_ids": [ord(ch) for ch in text]})()


class TestSlmEvalLayout(unittest.TestCase):
    labels = json.loads(
        (ROOT / "prepared_test_prediction/synthea_5000/manifest.json").read_text(
            encoding="utf-8"
        )
    )["label_vocabulary"]

    def test_every_label_has_a_description(self) -> None:
        self.assertEqual(sorted(LABEL_DESCRIPTIONS), sorted(self.labels))
        self.assertIn("{clinical_text}", PROMPT_PREFIX)

    def test_slots_mark_the_answer_position_after_each_colon(self) -> None:
        sequences, slots = build_sequences(["note"], self.labels, _CharTokenizer())
        self.assertEqual(len(slots), 1)
        self.assertEqual(len(slots[0]), len(self.labels))
        sequence = sequences[0]
        for slot in slots[0]:
            self.assertEqual(sequence[slot], ord(FILLER))
            prompt = "".join(chr(i) for i in sequence[:slot])
            self.assertTrue(prompt.endswith(":"), prompt[-40:])
        # Label blocks are contiguous and ordered after the clinical note.
        self.assertLess(slots[0][0], slots[0][1])
        self.assertIn("Patient encounter note:\nnote", "".join(map(chr, sequence)))


if __name__ == "__main__":
    unittest.main()
