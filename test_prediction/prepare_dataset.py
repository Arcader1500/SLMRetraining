"""Leakage-free Synthea dataset builder for Phase 1 historical test prediction.

Samples a reproducible patient subset, splits strictly by PATIENT ID into
train/val/test, extracts only features available at or before encounter START,
and curates multi-label diagnostic test/exam targets per encounter.
"""

from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from test_prediction.explore_synthea import load_table
from test_prediction.labels import IMAGING_TO_TEST, OBS_TO_PANEL, PROC_TO_TEST


@dataclass(frozen=True)
class IntervalEvent:
    start_ns: int
    stop_ns: int | None
    label: str


@dataclass(frozen=True)
class PointEvent:
    ts_ns: int
    label: str


def _to_ns(series: pd.Series) -> pd.Series:
    dt = pd.to_datetime(series, errors="coerce", utc=True).dt.as_unit("ns")
    ns = dt.astype("int64")
    return ns.where(dt.notna(), None)


def _age_band(age_years: float | None) -> str:
    if age_years is None:
        return "unknown age band"
    if age_years < 1:
        return "under 1 year"
    low = int(age_years // 10) * 10
    return f"{low}-{low + 9}"


def _format_text_summary(
    age_years: float | None,
    gender: str,
    encounter_class: str,
    encounter_desc: str,
    reason_desc: str,
    prior_encounter_count: int,
    prior_conditions: list[str],
    prior_medications: list[str],
    prior_tests: list[str],
    prior_test_days: dict[str, float | None] | None = None,
) -> str:
    age_str = f"{age_years:.1f}y" if age_years is not None else "unknown age"
    parts = [
        f"Patient: {age_str} {gender or 'unknown'} ({_age_band(age_years)}).",
        f"Encounter: {encounter_class} - {encounter_desc}.",
    ]
    if reason_desc:
        parts.append(f"Reason: {reason_desc}.")
    parts.append(f"Prior visits: {prior_encounter_count}.")
    parts.append(
        "Active conditions: " + (", ".join(prior_conditions) if prior_conditions else "none") + "."
    )
    parts.append(
        "Active medications: " + (", ".join(prior_medications) if prior_medications else "none") + "."
    )
    if prior_test_days:
        prior_tests = [
            f"{lbl} ({prior_test_days[lbl]:.0f}d ago)"
            if prior_test_days.get(lbl) is not None
            else lbl
            for lbl in prior_tests
        ]
    parts.append(
        "Prior tests: " + (", ".join(prior_tests) if prior_tests else "none") + "."
    )
    return " ".join(parts)


def _label_history(
    events: list[PointEvent], ts_list: list[int], t_ns: int
) -> tuple[Counter[str], dict[str, int]]:
    """Count prior occurrences of every label and remember the most recent timestamp."""
    counts: Counter[str] = Counter()
    last_ts: dict[str, int] = {}
    idx = bisect_left(ts_list, t_ns)
    for i in range(idx - 1, -1, -1):
        lbl = events[i].label
        counts[lbl] += 1
        if lbl not in last_ts:
            last_ts[lbl] = events[i].ts_ns
    return counts, last_ts


def _active_before(events: list[IntervalEvent], t_ns: int, limit: int = 20) -> list[str]:
    seen: list[str] = []
    seen_set: set[str] = set()
    for ev in reversed(events):
        if ev.start_ns >= t_ns:
            continue
        if ev.stop_ns is not None and ev.stop_ns < t_ns:
            continue
        if ev.label not in seen_set:
            seen_set.add(ev.label)
            seen.append(ev.label)
            if len(seen) >= limit:
                break
    return seen


def _prior_points(events: list[PointEvent], ts_list: list[int], t_ns: int, limit: int = 15) -> list[str]:
    idx = bisect_left(ts_list, t_ns)
    seen: list[str] = []
    seen_set: set[str] = set()
    for i in range(idx - 1, -1, -1):
        lbl = events[i].label
        if lbl not in seen_set:
            seen_set.add(lbl)
            seen.append(lbl)
            if len(seen) >= limit:
                break
    return seen


def build_dataset_from_tables(
    patients: pd.DataFrame,
    encounters: pd.DataFrame,
    conditions: pd.DataFrame,
    medications: pd.DataFrame,
    observations: pd.DataFrame,
    procedures: pd.DataFrame,
    imaging_studies: pd.DataFrame,
    n_patients: int = 5000,
    seed: int = 42,
    min_label_count: int = 50,
    train_frac: float = 0.70,
    val_frac: float = 0.15,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Build leakage-free encounter dataset and manifest from Synthea DataFrames."""
    rng = np.random.default_rng(seed)

    valid_patients = np.array(sorted(set(patients["Id"]).intersection(set(encounters["PATIENT"]))))
    if n_patients < len(valid_patients):
        sampled_ids = rng.choice(valid_patients, size=n_patients, replace=False)
    else:
        sampled_ids = valid_patients
    rng.shuffle(sampled_ids)

    n_total = len(sampled_ids)
    n_train = int(n_total * train_frac)
    n_val = int(n_total * val_frac)
    split_map: dict[str, str] = {}
    for idx, pid in enumerate(sampled_ids):
        if idx < n_train:
            split_map[str(pid)] = "train"
        elif idx < n_train + n_val:
            split_map[str(pid)] = "val"
        else:
            split_map[str(pid)] = "test"

    sampled_set = set(split_map.keys())
    pat = patients[patients["Id"].isin(sampled_set)].copy()
    enc = encounters[encounters["PATIENT"].isin(sampled_set)].copy()
    cond = conditions[conditions["PATIENT"].isin(sampled_set)].copy()
    med = medications[medications["PATIENT"].isin(sampled_set)].copy()
    obs = observations[observations["PATIENT"].isin(sampled_set)].copy()
    proc = procedures[procedures["PATIENT"].isin(sampled_set)].copy()
    img = imaging_studies[imaging_studies["PATIENT"].isin(sampled_set)].copy()

    # Patient demographics lookup
    pat["birth_ns"] = _to_ns(pat["BIRTHDATE"])
    pat_info = {
        str(row.Id): (row.birth_ns, str(row.GENDER or ""))
        for row in pat.itertuples(index=False)
    }

    # Encounter-level curated targets
    obs_t = obs[obs["DESCRIPTION"].isin(OBS_TO_PANEL)].copy()
    obs_t["label"] = obs_t["DESCRIPTION"].map(OBS_TO_PANEL)
    obs_t["ts_ns"] = _to_ns(obs_t["DATE"])

    proc_t = proc[proc["DESCRIPTION"].isin(PROC_TO_TEST)].copy()
    proc_t["label"] = proc_t["DESCRIPTION"].map(PROC_TO_TEST)
    proc_t["ts_ns"] = _to_ns(proc_t["DATE"])

    img_t = img.copy()
    img_t["label"] = [
        IMAGING_TO_TEST.get((m, b))
        for m, b in zip(img_t["MODALITY_DESCRIPTION"], img_t["BODYSITE_DESCRIPTION"])
    ]
    img_t = img_t.dropna(subset=["label"])
    img_t["ts_ns"] = _to_ns(img_t["DATE"])

    all_targets = pd.concat(
        [
            obs_t[["PATIENT", "ENCOUNTER", "ts_ns", "label"]],
            proc_t[["PATIENT", "ENCOUNTER", "ts_ns", "label"]],
            img_t[["PATIENT", "ENCOUNTER", "ts_ns", "label"]],
        ],
        ignore_index=True,
    ).dropna(subset=["ENCOUNTER", "label"])

    enc_targets: dict[str, list[str]] = defaultdict(list)
    pat_test_events: dict[str, list[PointEvent]] = defaultdict(list)
    for row in all_targets.drop_duplicates(subset=["ENCOUNTER", "label"]).itertuples(index=False):
        enc_id = str(row.ENCOUNTER)
        lbl = str(row.label)
        enc_targets[enc_id].append(lbl)
        if row.ts_ns is not None and not pd.isna(row.ts_ns):
            pat_test_events[str(row.PATIENT)].append(PointEvent(int(row.ts_ns), lbl))

    for pid in pat_test_events:
        pat_test_events[pid].sort(key=lambda e: e.ts_ns)
    pat_test_ts = {pid: [e.ts_ns for e in evs] for pid, evs in pat_test_events.items()}

    # Prior condition intervals per patient
    cond["start_ns"] = _to_ns(cond["START"])
    cond["stop_ns"] = _to_ns(cond["STOP"])
    pat_conds: dict[str, list[IntervalEvent]] = defaultdict(list)
    for row in cond.dropna(subset=["start_ns", "DESCRIPTION"]).itertuples(index=False):
        stop_v = None if pd.isna(row.stop_ns) else int(row.stop_ns)
        pat_conds[str(row.PATIENT)].append(
            IntervalEvent(int(row.start_ns), stop_v, str(row.DESCRIPTION))
        )
    for pid in pat_conds:
        pat_conds[pid].sort(key=lambda e: e.start_ns)

    # Prior medication intervals per patient
    med["start_ns"] = _to_ns(med["START"])
    med["stop_ns"] = _to_ns(med["STOP"])
    pat_meds: dict[str, list[IntervalEvent]] = defaultdict(list)
    for row in med.dropna(subset=["start_ns", "DESCRIPTION"]).itertuples(index=False):
        stop_v = None if pd.isna(row.stop_ns) else int(row.stop_ns)
        pat_meds[str(row.PATIENT)].append(
            IntervalEvent(int(row.start_ns), stop_v, str(row.DESCRIPTION))
        )
    for pid in pat_meds:
        pat_meds[pid].sort(key=lambda e: e.start_ns)

    # Sort encounters chronologically per patient
    enc["start_ns"] = _to_ns(enc["START"])
    enc = enc.dropna(subset=["start_ns"]).sort_values(["PATIENT", "start_ns", "Id"])

    # Determine train label vocabulary filtered by min_label_count
    train_label_counts: Counter[str] = Counter()
    for row in enc.itertuples(index=False):
        if split_map[str(row.PATIENT)] == "train":
            for lbl in enc_targets.get(str(row.Id), ()):
                train_label_counts[lbl] += 1

    allowed_labels = sorted(
        lbl for lbl, cnt in train_label_counts.items() if cnt >= min_label_count
    )
    allowed_set = set(allowed_labels)

    rows: list[dict[str, Any]] = []
    recency_rows: list[list[float]] = []
    count_rows: list[list[float]] = []
    prior_visit_counter: Counter[str] = Counter()
    last_visit_ns: dict[str, int] = {}
    ns_per_year = 365.25 * 24 * 3600 * 1e9
    ns_per_day = 24 * 3600 * 1e9
    max_recency_days = 3650.0

    for row in enc.itertuples(index=False):
        pid = str(row.PATIENT)
        enc_id = str(row.Id)
        t_ns = int(row.start_ns)
        birth_ns, gender = pat_info.get(pid, (None, ""))
        age_years = None
        if birth_ns is not None and not pd.isna(birth_ns):
            age_years = round(max(0.0, (t_ns - int(birth_ns)) / ns_per_year), 2)

        enc_class = str(row.ENCOUNTERCLASS or "")
        enc_desc = str(row.DESCRIPTION or "")
        reason_desc = "" if pd.isna(row.REASONDESCRIPTION) else str(row.REASONDESCRIPTION)

        prior_c = _active_before(pat_conds.get(pid, []), t_ns, limit=20)
        prior_m = _active_before(pat_meds.get(pid, []), t_ns, limit=20)
        prior_t = _prior_points(pat_test_events.get(pid, []), pat_test_ts.get(pid, []), t_ns, limit=15)
        history_counts, history_last = _label_history(
            pat_test_events.get(pid, []), pat_test_ts.get(pid, []), t_ns
        )
        days_since = {
            lbl: round(min((t_ns - ts) / ns_per_day, max_recency_days), 1)
            for lbl, ts in history_last.items()
        }
        n_prior = prior_visit_counter[pid]
        prior_visit_counter[pid] += 1
        prev_visit_ns = last_visit_ns.get(pid)
        last_visit_ns[pid] = t_ns

        targets = sorted(lbl for lbl in enc_targets.get(enc_id, ()) if lbl in allowed_set)
        text = _format_text_summary(
            age_years=age_years,
            gender=gender,
            encounter_class=enc_class,
            encounter_desc=enc_desc,
            reason_desc=reason_desc,
            prior_encounter_count=n_prior,
            prior_conditions=prior_c,
            prior_medications=prior_m,
            prior_tests=prior_t,
            prior_test_days={lbl: days_since.get(lbl) for lbl in prior_t},
        )

        recency_rows.append(
            [days_since.get(lbl, -1.0) for lbl in allowed_labels]
        )
        count_rows.append([float(history_counts.get(lbl, 0)) for lbl in allowed_labels])

        rows.append(
            {
                "encounter_id": enc_id,
                "patient_id": pid,
                "split": split_map[pid],
                "start": str(row.START),
                "age_years": age_years,
                "gender": gender,
                "encounter_class": enc_class,
                "encounter_desc": enc_desc,
                "reason_desc": reason_desc,
                "prior_encounter_count": n_prior,
                "prior_conditions": prior_c,
                "prior_medications": prior_m,
                "prior_tests": prior_t,
                "days_since_last_encounter": (
                    -1.0
                    if prev_visit_ns is None
                    else round(min((t_ns - prev_visit_ns) / ns_per_day, max_recency_days), 1)
                ),
                "n_prior_test_events": int(sum(history_counts.values())),
                "n_prior_distinct_tests": len(history_last),
                "clinical_text": text,
                "target_labels": targets,
                "has_target": len(targets) > 0,
            }
        )

    df = pd.DataFrame(rows)
    if allowed_labels:
        recency = np.asarray(recency_rows, dtype=np.float32)
        counts = np.asarray(count_rows, dtype=np.float32)
        for j, lbl in enumerate(allowed_labels):
            df[f"days_since_{lbl}"] = recency[:, j]
            df[f"n_prior_{lbl}"] = counts[:, j]
    manifest = {
        "feature_version": "v2_recency",
        "n_patients_requested": n_patients,
        "n_patients_sampled": int(len(sampled_ids)),
        "seed": seed,
        "min_label_count": min_label_count,
        "label_vocabulary": allowed_labels,
        "num_labels": len(allowed_labels),
        "split_counts": {
            s: {
                "patients": int(df[df["split"] == s]["patient_id"].nunique()),
                "encounters": int((df["split"] == s).sum()),
                "positive_encounters": int(((df["split"] == s) & df["has_target"]).sum()),
            }
            for s in ("train", "val", "test")
        },
        "train_label_counts": {lbl: int(train_label_counts[lbl]) for lbl in allowed_labels},
    }
    return df, manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Build leakage-free Synthea Phase 1 dataset.")
    parser.add_argument("--n-patients", type=int, default=5000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--min-label-count", type=int, default=50)
    parser.add_argument("--allow-download", action="store_true")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("prepared_test_prediction/synthea_5000"),
    )
    args = parser.parse_args()

    local_only = not args.allow_download
    df, manifest = build_dataset_from_tables(
        patients=load_table("patients.parquet", local_files_only=local_only),
        encounters=load_table("encounters.parquet", local_files_only=local_only),
        conditions=load_table("conditions.parquet", local_files_only=local_only),
        medications=load_table("medications.parquet", local_files_only=local_only),
        observations=load_table("observations.parquet", local_files_only=local_only),
        procedures=load_table("procedures.parquet", local_files_only=local_only),
        imaging_studies=load_table("imaging_studies.parquet", local_files_only=local_only),
        n_patients=args.n_patients,
        seed=args.seed,
        min_label_count=args.min_label_count,
    )

    args.output_dir.mkdir(parents=True, exist_ok=True)
    df.to_parquet(args.output_dir / "encounters.parquet", index=False)
    (args.output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
