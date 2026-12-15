"""Reproducible exploratory data analysis for george-essam-ai/synthea-healthcare-dataset."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pandas as pd
from huggingface_hub import hf_hub_download

REPO_ID = "george-essam-ai/synthea-healthcare-dataset"
CORE_TABLES = (
    "patients.parquet",
    "encounters.parquet",
    "conditions.parquet",
    "observations.parquet",
    "procedures.parquet",
    "imaging_studies.parquet",
    "medications.parquet",
)


def load_table(filename: str, local_files_only: bool = True) -> pd.DataFrame:
    """Download (or read from HF cache) a single Synthea Parquet table."""
    path = hf_hub_download(
        repo_id=REPO_ID,
        filename=filename,
        repo_type="dataset",
        local_files_only=local_files_only,
    )
    return pd.read_parquet(path)


def summarize_dataset(local_files_only: bool = True, top_n: int = 25) -> dict[str, Any]:
    """Compute core table counts and top test/procedure/imaging distributions."""
    tables = {name: load_table(name, local_files_only=local_files_only) for name in CORE_TABLES}
    pat = tables["patients.parquet"]
    enc = tables["encounters.parquet"]
    cond = tables["conditions.parquet"]
    obs = tables["observations.parquet"]
    proc = tables["procedures.parquet"]
    img = tables["imaging_studies.parquet"]
    med = tables["medications.parquet"]

    enc_counts = enc.groupby("PATIENT").size()
    lab_obs = obs[obs["CATEGORY"] == "laboratory"]

    return {
        "repo_id": REPO_ID,
        "row_counts": {
            "patients": int(len(pat)),
            "encounters": int(len(enc)),
            "conditions": int(len(cond)),
            "observations": int(len(obs)),
            "procedures": int(len(proc)),
            "imaging_studies": int(len(img)),
            "medications": int(len(med)),
        },
        "encounters_per_patient": {
            "median": float(enc_counts.median()),
            "mean": round(float(enc_counts.mean()), 2),
            "max": int(enc_counts.max()),
        },
        "encounter_classes": enc["ENCOUNTERCLASS"].value_counts(dropna=False).to_dict(),
        "observation_categories": {
            str(k): int(v) for k, v in obs["CATEGORY"].value_counts(dropna=False).items()
        },
        "unique_observation_descriptions": int(obs["DESCRIPTION"].nunique()),
        "top_observations_all": obs["DESCRIPTION"].value_counts().head(top_n).to_dict(),
        "top_observations_laboratory_category": (
            lab_obs["DESCRIPTION"].value_counts().head(top_n).to_dict()
        ),
        "top_procedures": proc["DESCRIPTION"].value_counts().head(top_n).to_dict(),
        "top_imaging_modalities": (
            img["MODALITY_DESCRIPTION"].value_counts(dropna=False).head(top_n).to_dict()
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Explore cached Synthea Parquet tables.")
    parser.add_argument(
        "--allow-download",
        action="store_true",
        help="Allow downloading from Hugging Face if not already cached.",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=None,
        help="Optional path to write the JSON summary.",
    )
    args = parser.parse_args()

    summary = summarize_dataset(local_files_only=not args.allow_download)
    rendered = json.dumps(summary, indent=2)
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
