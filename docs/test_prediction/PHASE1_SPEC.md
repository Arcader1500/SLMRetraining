# Phase 1 Spec: Historical Test Prediction on Synthea

## 1. Goal & Roadmap Context
- **Phase 1 (Current Scope):** Historical test & examination prediction on a 5,000–10,000 patient subset of [`george-essam-ai/synthea-healthcare-dataset`](https://huggingface.co/datasets/george-essam-ai/synthea-healthcare-dataset), benchmarking **Tabular ML** and **NLP** baselines.
- **Phase 2 (Future):** Introduce clinical guidelines and expert-reviewed examples so models distinguish *appropriate* investigations from *merely common* ones, and produce:
  1. Recommended tests and examinations
  2. Clinical justification for each recommendation
  3. Tests that are not currently indicated, with reasons

> [!NOTE]
> This work is isolated in `test_prediction/` and `docs/test_prediction/` so frozen `v4-5000` / `v4` / `v3` / `v2` clinical JSON extraction artifacts remain untouched.

## 2. Dataset Findings (Observed via `test_prediction/explore_synthea.py`)
The full Hugging Face dataset contains **14,686 patients** and **436,333 encounters** across Parquet tables:
- `patients.parquet`: 14,686 rows
- `encounters.parquet`: 436,333 rows (`wellness`: 199,363; `ambulatory`: 125,129; `outpatient`: 78,207; `inpatient`: 13,150; `emergency`: 11,491; `urgentcare`: 8,993)
- `conditions.parquet`: 161,014 rows
- `observations.parquet`: 2,490,591 rows (only **260 unique `DESCRIPTION` values**)
- `procedures.parquet`: 219,231 rows
- `imaging_studies.parquet`: 156,996 rows
- `medications.parquet`: 530,681 rows

### Key Data Quirks Discovered
1. **Do NOT filter labs solely by `CATEGORY == 'laboratory'`:** ~1.96M observation rows have `CATEGORY = NaN`, including most CBC and CMP/BMP lab panels (e.g., `Hemoglobin [Mass/volume] in Blood` has 28,726 rows in `NaN` vs. 3,173 in `laboratory`).
2. **Exclude non-test items from `laboratory` and `observations`:** Survey/admin items such as `"What address do you live at?"` (8,886 rows), `"QALY"`, `"DALY"`, `"QOLS"`, `"Tobacco smoking status NHIS"`, and vital signs (`BP`, `Heart rate`, `Weight`, `Height`, `BMI`, `Temp`, `SpO2`, `Resp rate`) must be excluded from prediction targets.
3. **Lab panel co-occurrence:** Synthea orders individual analytes together as panels (e.g., BMP = 8 analytes all at 23,857 rows; Lipid Panel = 4 analytes all at 5,398 rows; CBC = ~31,876 rows). Both **individual test** and **panel-grouped** targets are worth tracking.
4. **Procedures mix therapeutic and diagnostic items:** `procedures.parquet` contains therapeutic interventions (`Oxygen administration by mask`, `Renal dialysis`, `Intramuscular injection`) alongside diagnostic exams (`Plain chest X-ray (procedure)`, `Colonoscopy`, `Depression screening (procedure)`, `Hearing examination (procedure)`). Target curation must keep only diagnostic procedures/screenings.

## 3. Leakage-Free Problem Formulation (Next Step After Setup)
- **Unit of prediction:** Encounter $e$ for patient $p$ at timestamp $t = \text{encounters.START}$.
- **Subset:** Stratified/random sample of 5,000–10,000 patients (all encounters for sampled patients), split **strictly by `PATIENT` ID** (e.g., 70% train / 15% val / 15% test) so no patient appears in multiple splits.
- **Inputs (strictly at or before $t$, no same-encounter target leakage):**
  - Demographics: age at $t$, `GENDER`, `RACE`/`ETHNICITY` (optional ablation).
  - Encounter context: `ENCOUNTERCLASS`, `CODE`/`DESCRIPTION`, `REASONCODE`/`REASONDESCRIPTION`.
  - Prior history ($< t$): active chronic conditions (`conditions.START < t` and unresolved or recent), active/recent medications (`medications.START < t`), prior abnormal/recent lab counts or time-since-last-test.
- **Targets (recorded during encounter $e$):**
  - Multi-label binary vector over curated diagnostic tests (lab panels/tests + diagnostic procedures + imaging modalities/sites).

## 4. Planned Baselines (Not Yet Run)

> Status: all four families below have been run. Current numbers are in [baseline_results_synthea_full.json](baseline_results_synthea_full.json) (`14,664` patients, per-label recency features added in the `v2_recency` build); see [SESSION_HANDOFF.md](../SESSION_HANDOFF.md) for the comparison and ablations.
1. **Frequency / Prevalence Baseline:** Predict top-$K$ most common tests overall or per `ENCOUNTERCLASS`.
2. **Tabular ML Baselines:** Multi-label / One-vs-Rest **Logistic Regression** and **LightGBM** over structured patient/history/encounter features.
3. **NLP Baselines:** **TF-IDF + Logistic Regression / LinearSVC** over serialized clinical encounter summaries (demographics + active conditions + active meds + encounter reason).
4. **Metrics:** Micro-F1, Macro-F1, PR-AUC (macro & micro), Precision@$K$ / Recall@$K$ ($K \in \{3, 5, 10\}$).
