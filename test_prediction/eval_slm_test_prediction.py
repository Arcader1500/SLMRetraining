"""Zero-shot SLM evaluation for Phase 1 Synthea historical test prediction.

Scores every candidate label in a single forward pass per encounter: the model
reads the leakage-free clinical text followed by one ``<n>. <test>:`` line per
candidate test, and the probability of "yes" vs "no" is read from the logits at
each slot. Threshold tuning and metrics are imported from ``train_baselines`` so
the numbers are directly comparable to the ML/NLP baselines.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import torch
from sklearn.preprocessing import MultiLabelBinarizer
from transformers import AutoModelForCausalLM, AutoTokenizer

from test_prediction.inspect_baselines import compute_per_label_metrics
from test_prediction.train_baselines import evaluate_predictions, tune_threshold

# Human-readable names for the 38 curated targets in manifest.json.
LABEL_DESCRIPTIONS: dict[str, str] = {
    "exam_cervical_cytology": "cervical cytology (Pap smear)",
    "exam_colonoscopy": "colonoscopy",
    "exam_hearing": "hearing examination",
    "exam_obstetric": "obstetric exam (fundal height, fetal heart auscultation)",
    "exam_spirometry": "spirometry / pulmonary function test",
    "img_bone_density": "bone density scan (DEXA)",
    "img_chest_ct": "chest CT",
    "img_chest_xray": "chest X-ray",
    "img_echocardiogram": "echocardiogram",
    "img_extremity_xray": "extremity X-ray (arm, wrist, ankle, knee, clavicle)",
    "img_fetal_ultrasound": "fetal ultrasound",
    "img_mammography": "mammography",
    "img_thoracic_ultrasound": "thoracic ultrasound",
    "lab_bmp": "basic metabolic panel (BMP, electrolytes, renal function)",
    "lab_cbc": "complete blood count (CBC)",
    "lab_coagulation": "coagulation panel (PT/INR)",
    "lab_creatine_kinase": "creatine kinase (CK)",
    "lab_d_dimer": "D-dimer",
    "lab_ferritin": "ferritin",
    "lab_hba1c": "hemoglobin A1c",
    "lab_hepatic_panel": "hepatic function panel (LFTs)",
    "lab_inflammatory": "C-reactive protein (CRP)",
    "lab_ldh": "lactate dehydrogenase (LDH)",
    "lab_lipid_panel": "lipid panel (cholesterol, triglycerides, LDL, HDL)",
    "lab_pregnancy_test": "pregnancy test",
    "lab_prenatal_panel": "prenatal screening panel (rubella, blood type, AFP, aneuploidy)",
    "lab_procalcitonin": "procalcitonin",
    "lab_sti_hiv_panel": "STI panel (HIV, hepatitis B/C, syphilis, chlamydia, gonorrhea)",
    "lab_tb_screening": "tuberculosis skin test",
    "lab_throat_culture": "throat culture",
    "lab_troponin": "troponin",
    "lab_urinalysis": "urinalysis",
    "lab_urine_culture": "urine culture",
    "screen_anxiety": "anxiety screening",
    "screen_depression": "depression screening (PHQ-2/PHQ-9)",
    "screen_fall_risk": "fall risk screening (Morse Fall Scale)",
    "screen_social_safety": "domestic abuse screening",
    "screen_substance_use": "substance use screening (AUDIT-C, drug abuse)",
}

PROMPT_PREFIX = (
    "Patient encounter note:\n{clinical_text}\n\n"
    "Which diagnostic tests or examinations were ordered at this encounter? "
    "Answer yes or no for each option.\n\n"
)
FILLER = "\n"


def _token_id(tokenizer: Any, text: str) -> int:
    ids = tokenizer(text, add_special_tokens=False).input_ids
    if len(ids) != 1:
        raise ValueError(f"{text!r} is not a single token: {ids}")
    return ids[0]


def build_sequences(
    texts: list[str], labels: list[str], tokenizer: Any
) -> tuple[list[list[int]], list[list[int]]]:
    """Return token id sequences and the filler slot index for each label."""
    lines = [
        f"{i}. {LABEL_DESCRIPTIONS[lbl]}:" for i, lbl in enumerate(labels, start=1)
    ]
    line_ids = [tokenizer(line, add_special_tokens=False).input_ids for line in lines]
    filler_id = tokenizer(FILLER, add_special_tokens=False).input_ids[0]

    sequences: list[list[int]] = []
    slots: list[list[int]] = []
    for text in texts:
        ids = tokenizer(
            PROMPT_PREFIX.format(clinical_text=text), add_special_tokens=False
        ).input_ids
        enc_slots: list[int] = []
        for lid in line_ids:
            ids = ids + lid
            enc_slots.append(len(ids))  # index of the filler token appended below
            ids.append(filler_id)
        sequences.append(ids)
        slots.append(enc_slots)
    return sequences, slots


@torch.inference_mode()
def score_texts(
    texts: list[str],
    labels: list[str],
    model: Any,
    tokenizer: Any,
    batch_size: int = 64,
) -> np.ndarray:
    """Return P(yes) for every (text, label) pair."""
    yes_id = _token_id(tokenizer, " yes")
    no_id = _token_id(tokenizer, " no")
    pad_id = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else 0

    probs = np.zeros((len(texts), len(labels)), dtype=np.float32)

    for start in range(0, len(texts), batch_size):
        chunk, chunk_slots = build_sequences(
            texts[start : start + batch_size], labels, tokenizer
        )
        width = max(len(seq) for seq in chunk)
        input_ids = torch.full((len(chunk), width), pad_id, dtype=torch.long)
        attention_mask = torch.zeros((len(chunk), width), dtype=torch.long)
        slot_tensor = torch.tensor(chunk_slots, dtype=torch.long)
        for row, seq in enumerate(chunk):
            input_ids[row, : len(seq)] = torch.tensor(seq, dtype=torch.long)
            attention_mask[row, : len(seq)] = 1
        input_ids = input_ids.to(model.device)
        attention_mask = attention_mask.to(model.device)

        logits = model(input_ids=input_ids, attention_mask=attention_mask).logits
        # logits at slot-1 predict the token at the slot, i.e. the answer position.
        rows = torch.arange(len(chunk)).unsqueeze(1)
        yes_logit = logits[rows, slot_tensor - 1, yes_id].float()
        no_logit = logits[rows, slot_tensor - 1, no_id].float()
        probs[start : start + len(chunk)] = torch.sigmoid(yes_logit - no_logit).cpu().numpy()

    return probs


def run_eval(
    dataset_dir: Path,
    model_id: str,
    output_json: Path | None = None,
    batch_size: int = 64,
    limit: int | None = None,
) -> dict[str, Any]:
    started = time.time()
    manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    labels: list[str] = manifest["label_vocabulary"]
    df = pd.read_parquet(dataset_dir / "encounters.parquet")
    if limit is not None:
        df = df.groupby("split", group_keys=False).head(limit)

    val_df = df[df["split"] == "val"].reset_index(drop=True)
    test_df = df[df["split"] == "test"].reset_index(drop=True)

    tokenizer = AutoTokenizer.from_pretrained(model_id)
    model = AutoModelForCausalLM.from_pretrained(
        model_id, dtype=torch.bfloat16, device_map="cuda"
    )
    model.eval()

    mlb = MultiLabelBinarizer(classes=labels)
    Y_val = mlb.fit_transform(val_df["target_labels"])
    Y_test = mlb.transform(test_df["target_labels"])

    val_prob = score_texts(
        val_df["clinical_text"].tolist(), labels, model, tokenizer, batch_size
    )
    test_prob = score_texts(
        test_df["clinical_text"].tolist(), labels, model, tokenizer, batch_size
    )

    threshold = tune_threshold(Y_val, val_prob)
    results: dict[str, Any] = {
        "model": {
            "id": model_id,
            "revision": getattr(model.config, "_commit_hash", None),
            "dtype": "bfloat16",
            "device": torch.cuda.get_device_name(0),
            "torch": torch.__version__,
            "transformers": __import__("transformers").__version__,
            "prompt_prefix": PROMPT_PREFIX,
            "answer_scoring": "P(' yes') vs P(' no') at each '<n>. <test>:' slot, one forward pass per encounter",
        },
        "dataset_dir": str(dataset_dir),
        "num_labels": len(labels),
        "splits": {"val": int(len(val_df)), "test": int(len(test_df))},
        "models": {
            "slm_zeroshot": {
                "val": evaluate_predictions(
                    Y_val, val_prob, threshold=threshold, patient_ids=val_df["patient_id"]
                ),
                "test": evaluate_predictions(
                    Y_test, test_prob, threshold=threshold, patient_ids=test_df["patient_id"]
                ),
            }
        },
        "per_label_test": compute_per_label_metrics(
            Y_test, test_prob, labels, threshold
        ),
        "runtime_seconds": round(time.time() - started, 1),
    }

    if output_json is not None:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Zero-shot SLM eval for Phase 1 test prediction.")
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=Path("prepared_test_prediction/synthea_5000"),
    )
    parser.add_argument("--model-id", default="LiquidAI/LFM2.5-230M-Base")
    parser.add_argument(
        "--output-json",
        type=Path,
        default=Path("docs/test_prediction/slm_results_synthea_5000.json"),
    )
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    res = run_eval(
        args.dataset_dir,
        args.model_id,
        args.output_json,
        batch_size=args.batch_size,
        limit=args.limit,
    )
    print(json.dumps(res["models"], indent=2))
    print(f"runtime_seconds={res['runtime_seconds']}")


if __name__ == "__main__":
    main()
