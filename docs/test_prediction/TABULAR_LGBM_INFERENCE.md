# Tabular LightGBM Inference Bundle & `synthea_full` Audit

## 1. Saved Model Bundle

Trained on `prepared_test_prediction/synthea_full` (`304,917` train / `72,113` val / `59,303` test encounters, `618` sparse features, `38` labels) using [tabular_lgb_pipeline.py](../../test_prediction/tabular_lgb_pipeline.py) on a Colab T4 GPU (`441.3s`):

- **Artifacts** (gitignored under `prepared_test_prediction/`):
  - `prepared_test_prediction/synthea_full/tabular_lightgbm/bundle.joblib` (`7,065,632` bytes): `TabularFeaturePipeline`, 38 per-label `LGBMClassifier` boosters, `label_vocabulary`, `thresholds`, `best_iterations`, `feature_version`.
  - `prepared_test_prediction/synthea_full/tabular_lightgbm/metadata.json`: split counts, per-label thresholds, `best_iterations`, `val`/`test` aggregate metrics, and `per_label_test`.
- **Held-out `test` metrics (`59,303` encounters):**
  - Enc. Micro-F1 `0.8320`, Macro-F1 `0.8289`, Enc. Micro PR-AUC `0.9162`, Macro PR-AUC `0.8700`
  - Patient-Wtd F1 `0.9033`, Patient-Wtd PR-AUC `0.9645`
  - Positive-encounter Precision@3 `0.6916`, Recall@3 `0.8536`, Precision@5 `0.5012`, Recall@5 `0.9333`

## 2. Inference & TreeSHAP Explanations

Entrypoint: [infer_tabular_lgb.py](../../test_prediction/infer_tabular_lgb.py)

```powershell
# Basic prediction on parquet, jsonl, or json
.venv\Scripts\python.exe -m test_prediction.infer_tabular_lgb `
  --bundle prepared_test_prediction/synthea_full/tabular_lightgbm `
  --input path\to\encounters.jsonl `
  --output predictions.json

# With exact LightGBM TreeSHAP drivers (pred_contrib=True)
.venv\Scripts\python.exe -m test_prediction.infer_tabular_lgb `
  --bundle prepared_test_prediction/synthea_full/tabular_lightgbm `
  --input prepared_test_prediction/synthea_full/encounters.parquet `
  --split test --limit 3 --explain --top-features 5
```

- Missing optional `n_prior_*` / `days_since_*` / history-list columns in partial JSON inputs are defaulted safely (`0.0` / `-1.0` / `[]`).
- When `metadata.json` sits next to `bundle.joblib`, each `top_probabilities` item includes the label's held-out `test_pr_auc`.
- Retraining/saving entrypoint:
  ```powershell
  .venv\Scripts\python.exe -m test_prediction.tabular_lgb_pipeline `
    --dataset-dir prepared_test_prediction/synthea_full `
    --output-dir prepared_test_prediction/synthea_full/tabular_lightgbm `
    --device auto
  ```

## 3. `synthea_full` Data & Calibration Audit

1. **Exact Synthea order-set clusters (`Jaccard >= 0.999` across `436,333` encounters):**
   - **Acute COVID-19 panel (`support = 2,415`):** `lab_coagulation`, `lab_creatine_kinase`, `lab_d_dimer`, `lab_inflammatory`, `lab_ldh`, `lab_procalcitonin` co-occur 100% of the time (`reason_desc_COVID-19` is the dominant gain feature).
   - **Ferritin + Troponin (`support = 2,621`):** `lab_ferritin` and `lab_troponin` have `Jaccard = 1.0` with each other and `0.9214` with the 6-label panel above.
   - **Preventive / STI / TB / Urine culture (`support = 945`):** `exam_cervical_cytology`, `lab_sti_hiv_panel`, `lab_tb_screening`, `lab_urine_culture` co-occur 100% of the time.
   - **High-overlap pair (`Jaccard = 0.981`, `cooc = 1,650`):** `exam_hearing` and `img_chest_ct`.
2. **Screening label failure mode (`screen_social_safety`, `screen_anxiety`, `screen_substance_use`, `screen_fall_risk`, `screen_depression`):**
   - `60%–75%` of positive encounters are `wellness` visits with empty `reason_desc` (e.g., `screen_social_safety`: `1,903/2,680` wellness, `2,489/2,680` empty reason).
   - Top LightGBM gain features are SDOH/employment findings (`full-time employment`, `part-time employment`, `limited social contact`, `stress`) plus `General examination of patient (procedure)` — reflecting Synthea's periodic wellness-survey workflow rather than acute clinical triggers.
3. **Probability calibration on `test` (`59,303` encounters):**
   - Mean per-label Brier score: `0.00239`; Micro ECE: `0.00071`.
   - Extremes are well-calibrated (`[0.0, 0.1]`: pred `0.0009` vs obs `0.0006`; `[0.8, 0.9]`: `0.8499` vs `0.8327`; `[0.9, 1.0]`: `0.9883` vs `0.9812`), while `[0.1, 0.7]` is mildly under-confident (e.g., `[0.4, 0.5]`: `0.4487` vs `0.5093`).
