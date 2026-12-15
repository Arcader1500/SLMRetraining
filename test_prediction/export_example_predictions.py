"""Export one held-out encounter for the Synthea test-prediction HTML explainer.

No model fitting happens here. The two no-learning baselines are computed
exactly from the training label rates, the zero-shot SLM is scored directly
(one forward pass on CPU), and the trained models contribute their saved
held-out per-label metrics — their per-encounter probability vectors only exist
in memory while ``run_baselines`` is running.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.preprocessing import MultiLabelBinarizer

SELECTION_RULE = (
    "test split · 4-5 ordered tests · 8-60 prior visits · non-empty visit reason · "
    "lowest encounter id"
)
SLM_MODEL_ID = "LiquidAI/LFM2.5-230M-Base"


def pick_example(test_df: pd.DataFrame) -> pd.Series:
    candidates = test_df[
        test_df["has_target"]
        & test_df["target_labels"].apply(lambda t: 4 <= len(t) <= 5)
        & test_df["prior_encounter_count"].between(8, 60)
        & (test_df["reason_desc"] != "")
    ]
    if candidates.empty:
        raise SystemExit("no candidate encounter matched the selection rule")
    return candidates.sort_values("encounter_id").iloc[0]


def main() -> None:
    parser = argparse.ArgumentParser(description="Export one example encounter for the explainer.")
    parser.add_argument(
        "--dataset-dir", type=Path, default=Path("prepared_test_prediction/synthea_5000_feat")
    )
    parser.add_argument(
        "--results-5k",
        type=Path,
        default=Path("docs/test_prediction/baseline_results_synthea_5000_feat.json"),
    )
    parser.add_argument(
        "--results-full",
        type=Path,
        default=Path("docs/test_prediction/baseline_results_synthea_full.json"),
    )
    parser.add_argument(
        "--slm-results",
        type=Path,
        default=Path("docs/test_prediction/slm_results_synthea_5000.json"),
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=Path("docs/test_prediction/example_predictions_synthea_5000.json"),
    )
    parser.add_argument("--skip-slm", action="store_true")
    args = parser.parse_args()

    manifest = json.loads((args.dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    labels: list[str] = manifest["label_vocabulary"]
    df = pd.read_parquet(args.dataset_dir / "encounters.parquet")
    train_df = df[df["split"] == "train"].reset_index(drop=True)
    test_df = df[df["split"] == "test"].reset_index(drop=True)
    example = pick_example(test_df)

    mlb = MultiLabelBinarizer(classes=labels)
    Y_train = mlb.fit_transform(train_df["target_labels"])

    # Both reference baselines are exact, not approximations.
    global_prev = Y_train.mean(axis=0)
    class_prev = {
        str(cls): Y_train[list(idxs)].mean(axis=0)
        for cls, idxs in train_df.groupby("encounter_class").groups.items()
    }
    res_5k = json.loads(args.results_5k.read_text(encoding="utf-8"))
    res_full = json.loads(args.results_full.read_text(encoding="utf-8"))
    slm_res = json.loads(args.slm_results.read_text(encoding="utf-8"))

    def threshold_of(results: dict, name: str) -> list[float]:
        model = results["models"][name]
        if "thresholds" in model:
            return model["thresholds"]
        return [model["test"]["threshold"]] * len(labels)

    baseline_scores = {
        "prevalence_global": global_prev,
        "prevalence_by_encounter_class": class_prev.get(
            str(example["encounter_class"]), global_prev
        ),
    }
    baseline_thresholds = {
        name: threshold_of(res_5k, name) for name in baseline_scores
    }

    per_label = {
        "5k": {
            name: {r["label"]: r for r in model["per_label_test"]}
            for name, model in res_5k["models"].items()
            if "per_label_test" in model
        },
        "full": {
            name: {r["label"]: r for r in model["per_label_test"]}
            for name, model in res_full["models"].items()
            if "per_label_test" in model
        },
    }
    per_label["5k"]["slm_zeroshot_lfm25_230m"] = {
        r["label"]: r for r in slm_res["per_label_test"]
    }

    slm_scores: list[float] | None = None
    slm_threshold = 0.25
    token_sample: list[str] = []
    token_count = 0
    label_lines: list[str] = []
    if not args.skip_slm:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        from test_prediction.eval_slm_test_prediction import LABEL_DESCRIPTIONS, score_texts

        tokenizer = AutoTokenizer.from_pretrained(SLM_MODEL_ID)
        prompt_ids = tokenizer(
            "Patient encounter note:\n" + str(example["clinical_text"]),
            add_special_tokens=False,
        ).input_ids
        token_count = len(prompt_ids)
        token_sample = [
            t.replace("▁", "·").replace("Ġ", "·")
            for t in tokenizer.convert_ids_to_tokens(prompt_ids[:110])
        ]
        label_lines = [
            f"{i}. {LABEL_DESCRIPTIONS[lbl]}:" for i, lbl in enumerate(labels, start=1)
        ]
        model = AutoModelForCausalLM.from_pretrained(SLM_MODEL_ID, dtype=torch.float32)
        model.eval()
        slm_scores = score_texts(
            [str(example["clinical_text"])], labels, model, tokenizer, batch_size=1
        ).ravel().tolist()

    def predicted(scores, thresholds) -> list[str]:
        return sorted(
            lbl for lbl, s, t in zip(labels, scores, thresholds) if float(s) >= float(t)
        )

    target = sorted(example["target_labels"])
    example_models: dict[str, dict] = {}
    for name, scores in baseline_scores.items():
        predicted_set = predicted(scores, baseline_thresholds[name])
        example_models[name] = {
            "source": "exact prevalence from the 5,000-patient train split",
            "scores": [round(float(s), 4) for s in scores],
            "thresholds": baseline_thresholds[name],
            "predicted": predicted_set,
            "true_positives": len(set(predicted_set) & set(target)),
        }
    if slm_scores is not None:
        predicted_set = predicted(slm_scores, [slm_threshold] * len(labels))
        example_models["slm_zeroshot_lfm25_230m"] = {
            "source": "one CPU forward pass, P(yes) vs P(no) at each of the 38 slots",
            "scores": [round(float(s), 4) for s in slm_scores],
            "thresholds": [slm_threshold] * len(labels),
            "predicted": predicted_set,
            "true_positives": len(set(predicted_set) & set(target)),
        }

    out = {
        "dataset_dir": str(args.dataset_dir),
        "split": "test",
        "selection_rule": SELECTION_RULE,
        "num_labels": len(labels),
        "labels": labels,
        "splits": {
            "train": int(len(train_df)),
            "val": int(len(df[df["split"] == "val"])),
            "test": int(len(test_df)),
        },
        "example": {
            "encounter_id": str(example["encounter_id"]),
            "patient_id": str(example["patient_id"]),
            "start": str(example["start"]),
            "age_years": round(float(example["age_years"]), 1),
            "gender": str(example["gender"]),
            "encounter_class": str(example["encounter_class"]),
            "encounter_desc": str(example["encounter_desc"]),
            "reason_desc": str(example["reason_desc"]),
            "prior_encounter_count": int(example["prior_encounter_count"]),
            "prior_conditions": list(example["prior_conditions"]),
            "prior_medications": list(example["prior_medications"]),
            "prior_tests": list(example["prior_tests"]),
            "days_since_last_encounter": float(example["days_since_last_encounter"]),
            "n_prior_test_events": int(example["n_prior_test_events"]),
            "n_prior_distinct_tests": int(example["n_prior_distinct_tests"]),
            "clinical_text": str(example["clinical_text"]),
            "target_labels": target,
            "recency": {
                lbl: {
                    "days_since": float(example[f"days_since_{lbl}"]),
                    "n_prior": int(example[f"n_prior_{lbl}"]),
                }
                for lbl in labels
            },
        },
        "encoding": {
            "n_numeric_features": int(res_5k["features"]["n_numeric"]),
            "n_numeric_features_full": int(res_full["features"]["n_numeric"]),
            "n_recency_features": int(res_5k["features"]["n_recency_features"]),
            "slm_prompt_tokens": token_count,
            "slm_prompt_token_sample": token_sample,
            "slm_label_lines": label_lines,
        },
        "example_models": example_models,
        "per_label_metrics": per_label,
    }

    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.output_json}")
    print("example:", example["encounter_id"], "| targets:", target)
    for name, m in example_models.items():
        print(f"  {name:32s} predicted={len(m['predicted'])} tp={m['true_positives']} {m['predicted']}")


if __name__ == "__main__":
    main()
