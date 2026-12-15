"""Inference API and CLI for the saved tabular LightGBM test-prediction bundle."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

from test_prediction.tabular_lgb_pipeline import CAT_COLS, LIST_COLS, TabularFeaturePipeline


def load_lightgbm_bundle(bundle_path: Path) -> dict[str, Any]:
    """Load a saved tabular LightGBM bundle from a directory or .joblib file."""
    target = bundle_path / "bundle.joblib" if bundle_path.is_dir() else bundle_path
    if not target.exists():
        raise FileNotFoundError(f"LightGBM bundle not found: {target}")
    bundle = joblib.load(target)
    required = {"pipeline", "models", "label_vocabulary", "thresholds"}
    missing = required - set(bundle)
    if missing:
        raise ValueError(f"Invalid LightGBM bundle {target}; missing keys: {sorted(missing)}")
    meta_path = target.parent / "metadata.json"
    if meta_path.exists() and "label_metadata" not in bundle:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        bundle["label_metadata"] = {
            row["label"]: {"test_pr_auc": row["pr_auc"], "test_f1": row["f1"], "support": row["support"]}
            for row in meta.get("per_label_test", [])
        }
    return bundle


def _normalize_input_frame(df: pd.DataFrame, pipeline: TabularFeaturePipeline) -> pd.DataFrame:
    """Ensure all expected numeric, categorical, and history-list columns exist."""
    out = df.copy()
    for col in pipeline.num_cols:
        if col not in out.columns:
            out[col] = -1.0 if col.startswith("days_since_") else 0.0
    for col in CAT_COLS:
        if col not in out.columns:
            out[col] = ""
    for col in LIST_COLS:
        if col not in out.columns:
            out[col] = [[] for _ in range(len(out))]
    return out


def _explain_single_label(
    model: Any,
    X: Any,
    feature_names: list[str],
    top_features: int,
) -> list[dict[str, Any]]:
    """Compute exact TreeSHAP contributions via LightGBM pred_contrib=True."""
    if model is None:
        return [{"base_value": 0.0, "top_positive": [], "top_negative": []} for _ in range(X.shape[0])]
    raw = model.booster_.predict(X, pred_contrib=True)
    contrib = raw.toarray() if hasattr(raw, "toarray") else np.asarray(raw, dtype=np.float64)
    explanations: list[dict[str, Any]] = []
    for i in range(X.shape[0]):
        shap_vals = contrib[i, :-1]
        base_val = float(contrib[i, -1])
        pos_idx = np.argsort(-shap_vals)[:top_features]
        neg_idx = np.argsort(shap_vals)[:top_features]
        explanations.append(
            {
                "base_value": round(base_val, 4),
                "top_positive": [
                    {"feature": feature_names[int(j)], "shap": round(float(shap_vals[j]), 4)}
                    for j in pos_idx
                    if shap_vals[j] > 0
                ],
                "top_negative": [
                    {"feature": feature_names[int(j)], "shap": round(float(shap_vals[j]), 4)}
                    for j in neg_idx
                    if shap_vals[j] < 0
                ],
            }
        )
    return explanations


def predict_encounters(
    bundle: dict[str, Any],
    df: pd.DataFrame,
    threshold_override: float | list[float] | None = None,
    explain: bool = False,
    top_k_explain: int = 3,
    top_features: int = 5,
) -> dict[str, Any]:
    """Run tabular LightGBM inference (and optional TreeSHAP explanations) on encounters."""
    labels: list[str] = list(bundle["label_vocabulary"])
    if len(df) == 0:
        return {
            "label_vocabulary": labels,
            "probabilities": np.zeros((0, len(labels)), dtype=np.float64),
            "predictions": np.zeros((0, len(labels)), dtype=int),
            "predicted_labels": [],
            "explanations": [] if explain else None,
        }

    pipeline: TabularFeaturePipeline = bundle["pipeline"]
    models: list[Any] = bundle["models"]
    thr = np.asarray(
        bundle["thresholds"] if threshold_override is None else threshold_override,
        dtype=np.float64,
    )

    norm_df = _normalize_input_frame(df, pipeline)
    X = pipeline.transform(norm_df)
    probs = np.column_stack(
        [
            np.zeros(X.shape[0], dtype=np.float64)
            if m is None
            else m.predict_proba(X)[:, 1]
            for m in models
        ]
    )
    preds = (probs >= thr).astype(int)
    predicted_labels = [
        [labels[j] for j in range(len(labels)) if preds[i, j] == 1]
        for i in range(len(norm_df))
    ]

    explanations: list[dict[str, Any]] | None = None
    if explain:
        feature_names = pipeline.get_feature_names_out()
        # Explain all predicted-positive labels, or top_k_explain highest-prob labels.
        target_indices_per_row: list[list[int]] = []
        needed_labels: set[int] = set()
        for i in range(len(norm_df)):
            pos = [j for j in range(len(labels)) if preds[i, j] == 1]
            if not pos:
                pos = [int(j) for j in np.argsort(-probs[i])[:top_k_explain]]
            target_indices_per_row.append(pos)
            needed_labels.update(pos)

        per_label_expl = {
            j: _explain_single_label(models[j], X, feature_names, top_features)
            for j in sorted(needed_labels)
        }
        explanations = [
            {labels[j]: per_label_expl[j][i] for j in target_indices_per_row[i]}
            for i in range(len(norm_df))
        ]

    return {
        "label_vocabulary": labels,
        "probabilities": probs,
        "predictions": preds,
        "predicted_labels": predicted_labels,
        "explanations": explanations,
    }


def _read_inputs(
    path: Path,
    split: str | None = None,
    limit: int | None = None,
    only_positive: bool = False,
) -> pd.DataFrame:
    suffix = path.suffix.lower()
    if suffix == ".parquet":
        df = pd.read_parquet(path)
    elif suffix == ".jsonl":
        df = pd.read_json(path, lines=True)
    elif suffix == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        df = pd.DataFrame(payload if isinstance(payload, list) else [payload])
    else:
        raise ValueError(f"Unsupported input format '{suffix}' (use .parquet, .jsonl, or .json)")
    if split is not None and "split" in df.columns:
        df = df[df["split"] == split].reset_index(drop=True)
    if only_positive:
        if "has_target" in df.columns:
            df = df[df["has_target"].astype(bool)].reset_index(drop=True)
        elif "target_labels" in df.columns:
            df = df[df["target_labels"].map(lambda x: len(_to_jsonable_list(x)) > 0)].reset_index(drop=True)
    if limit is not None:
        df = df.head(limit).reset_index(drop=True)
    return df


def _to_jsonable_list(val: Any) -> list[str]:
    if isinstance(val, np.ndarray):
        return [str(x) for x in val.tolist()]
    if isinstance(val, (list, tuple)):
        return [str(x) for x in val]
    return []


def _extract_input_summary(row: pd.Series) -> dict[str, Any]:
    """Extract readable clinical input fields from an encounter row."""
    summary: dict[str, Any] = {}
    for col in (
        "encounter_id",
        "patient_id",
        "split",
        "start",
        "age_years",
        "gender",
        "encounter_class",
        "encounter_desc",
        "reason_desc",
        "prior_encounter_count",
        "days_since_last_encounter",
        "n_prior_test_events",
        "n_prior_distinct_tests",
    ):
        if col in row.index:
            val = row[col]
            if isinstance(val, (np.floating, float)):
                summary[col] = None if np.isnan(val) else round(float(val), 2)
            elif isinstance(val, (np.integer, int)):
                summary[col] = int(val)
            else:
                summary[col] = "" if pd.isna(val) else str(val)
    for col in LIST_COLS:
        if col in row.index:
            summary[col] = _to_jsonable_list(row[col])
    if "clinical_text" in row.index and pd.notna(row["clinical_text"]):
        summary["clinical_text"] = str(row["clinical_text"])
    return summary


def format_prediction_records(
    df: pd.DataFrame,
    result: dict[str, Any],
    top_k: int = 5,
    label_metadata: dict[str, dict[str, Any]] | None = None,
    include_input: bool = False,
    include_reference: bool = False,
) -> list[dict[str, Any]]:
    """Format per-encounter predictions, top-K probabilities, and optional SHAP explanations."""
    labels: list[str] = result["label_vocabulary"]
    probs: np.ndarray = result["probabilities"]
    predicted_labels: list[list[str]] = result["predicted_labels"]
    explanations: list[dict[str, Any]] | None = result.get("explanations")
    records: list[dict[str, Any]] = []
    for i in range(len(df)):
        row = df.iloc[i]
        order = np.argsort(-probs[i])[:top_k]
        top_probs = []
        for j in order:
            lbl = labels[int(j)]
            entry: dict[str, Any] = {"label": lbl, "prob": round(float(probs[i, j]), 4)}
            if label_metadata and lbl in label_metadata:
                entry["test_pr_auc"] = label_metadata[lbl]["test_pr_auc"]
            top_probs.append(entry)
        rec: dict[str, Any] = {
            "predicted_labels": predicted_labels[i],
            "top_probabilities": top_probs,
        }
        if include_reference and "target_labels" in df.columns:
            rec["reference_labels"] = _to_jsonable_list(row["target_labels"])
        if include_input:
            rec["input"] = _extract_input_summary(row)
        if explanations is not None:
            rec["shap_explanations"] = explanations[i]
        if "encounter_id" in df.columns:
            rec["encounter_id"] = str(row["encounter_id"])
        if "patient_id" in df.columns:
            rec["patient_id"] = str(row["patient_id"])
        records.append(rec)
    return records


def format_encounter_report(rec: dict[str, Any], index: int | None = None) -> str:
    """Render a readable terminal report for a single encounter (input, reference, output, SHAP)."""
    bar = "=" * 72
    sub_bar = "-" * 72
    lines: list[str] = [bar]
    lines.append(f"ENCOUNTER #{index}" if index is not None else "ENCOUNTER")
    lines.append(bar)

    inp = rec.get("input", {})
    if inp:
        lines.append("\n[1] INPUT")
        lines.append(sub_bar)
        lines.append(f"  Encounter ID : {inp.get('encounter_id', '?')}")
        lines.append(f"  Patient ID   : {inp.get('patient_id', '?')}")
        lines.append(
            f"  Demographics : {inp.get('age_years', '?')}y | {inp.get('gender', '?')}"
        )
        lines.append(
            f"  Visit        : {inp.get('encounter_class', '')} — {inp.get('encounter_desc', '')}"
        )
        lines.append(f"  Reason       : {inp.get('reason_desc', '') or '<none>'}")
        lines.append(
            f"  History      : {inp.get('prior_encounter_count', 0)} prior visits | "
            f"last visit {inp.get('days_since_last_encounter', -1)}d ago | "
            f"{inp.get('n_prior_test_events', 0)} prior test events"
        )
        if inp.get("clinical_text"):
            lines.append(f"  Clinical Text: {inp['clinical_text']}")

    ref = rec.get("reference_labels")
    if ref is not None:
        lines.append(f"\n[2] REFERENCE (Ground Truth: {len(ref)} ordered)")
        lines.append(sub_bar)
        if ref:
            for lbl in ref:
                lines.append(f"  - {lbl}")
        else:
            lines.append("  (none — 0 tests ordered in this encounter)")

    pred = rec.get("predicted_labels", [])
    lines.append(f"\n[3] MODEL OUTPUT ({len(pred)} predicted)")
    lines.append(sub_bar)
    if pred:
        for lbl in pred:
            lines.append(f"  - {lbl}")
    else:
        lines.append("  (none above threshold)")

    if ref is not None:
        ref_set, pred_set = set(ref), set(pred)
        hits = sorted(ref_set & pred_set)
        missed = sorted(ref_set - pred_set)
        extra = sorted(pred_set - ref_set)
        lines.append(
            f"  Match Summary: {len(hits)} correct | {len(missed)} missed | {len(extra)} extra"
        )
        if missed:
            lines.append(f"  Missed       : {', '.join(missed)}")
        if extra:
            lines.append(f"  Extra        : {', '.join(extra)}")

    lines.append("\n  Top-K Probabilities:")
    for item in rec.get("top_probabilities", []):
        pr_auc = f" | test PR-AUC={item['test_pr_auc']:.4f}" if "test_pr_auc" in item else ""
        lines.append(f"    {item['label']:<26s} prob={item['prob']:.4f}{pr_auc}")

    shap = rec.get("shap_explanations")
    if shap:
        lines.append("\n[4] SHAP EXPLANATIONS (TreeSHAP log-odds)")
        lines.append(sub_bar)
        for lbl, info in shap.items():
            lines.append(f"  Label: {lbl} (base={info.get('base_value')})")
            for f in info.get("top_positive", []):
                lines.append(f"    + {f['shap']:+8.4f}  {f['feature']}")
            for f in info.get("top_negative", []):
                lines.append(f"    - {f['shap']:+8.4f}  {f['feature']}")
    lines.append(bar)
    return "\n".join(lines)


def run_single_encounter(
    bundle: dict[str, Any],
    df: pd.DataFrame,
    index: int,
    top_k: int = 5,
    top_features: int = 5,
) -> dict[str, Any]:
    """Select one encounter by 0-based index and return input, reference, output, and SHAP."""
    if index < 0 or index >= len(df):
        raise IndexError(f"Encounter index {index} out of range [0, {len(df) - 1}]")
    sub = df.iloc[[index]].reset_index(drop=True)
    result = predict_encounters(
        bundle,
        sub,
        explain=True,
        top_k_explain=min(top_k, 3),
        top_features=top_features,
    )
    return format_prediction_records(
        sub,
        result,
        top_k=top_k,
        label_metadata=bundle.get("label_metadata"),
        include_input=True,
        include_reference=True,
    )[0]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run inference using a saved tabular LightGBM bundle."
    )
    parser.add_argument(
        "--bundle",
        type=Path,
        default=Path("prepared_test_prediction/synthea_full/tabular_lightgbm"),
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("prepared_test_prediction/synthea_full/encounters.parquet"),
        help="Input .parquet, .jsonl, or .json file of encounter records.",
    )
    parser.add_argument("--split", type=str, default=None)
    parser.add_argument(
        "--only-positive",
        "--positives-only",
        action="store_true",
        help="Filter to encounters with at least one ordered test in target_labels.",
    )
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--index", type=int, default=None, help="0-based encounter index to inspect.")
    parser.add_argument(
        "-i",
        "--interactive",
        action="store_true",
        help="Interactively enter encounter indices from the terminal.",
    )
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--explain", action="store_true", help="Include TreeSHAP feature drivers.")
    parser.add_argument("--top-features", type=int, default=5)
    parser.add_argument("--json", action="store_true", help="Print JSON instead of text report.")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    bundle = load_lightgbm_bundle(args.bundle)
    df = _read_inputs(
        args.input, split=args.split, limit=args.limit, only_positive=args.only_positive
    )

    if args.interactive:
        print(f"Loaded {len(df)} encounters from {args.input}" + (f" (split={args.split})" if args.split else ""))
        while True:
            try:
                raw = input(f"\nEnter encounter index (0..{len(df) - 1}, or 'q' to quit): ").strip()
            except EOFError:
                break
            if raw.lower() in {"q", "quit", "exit", ""}:
                break
            try:
                idx = int(raw)
                rec = run_single_encounter(
                    bundle, df, idx, top_k=args.top_k, top_features=args.top_features
                )
            except (ValueError, IndexError) as exc:
                print(f"Invalid selection: {exc}")
                continue
            print(json.dumps(rec, indent=2) if args.json else format_encounter_report(rec, index=idx))
        return

    if args.index is not None:
        rec = run_single_encounter(
            bundle, df, args.index, top_k=args.top_k, top_features=args.top_features
        )
        text = (json.dumps(rec, indent=2) + "\n") if (args.json or args.output is not None) else (format_encounter_report(rec, index=args.index) + "\n")
    else:
        result = predict_encounters(
            bundle,
            df,
            explain=args.explain,
            top_k_explain=min(args.top_k, 3),
            top_features=args.top_features,
        )
        records = format_prediction_records(
            df, result, top_k=args.top_k, label_metadata=bundle.get("label_metadata")
        )
        text = json.dumps(records, indent=2) + "\n"

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
