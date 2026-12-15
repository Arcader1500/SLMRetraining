# Current session handoff

## Diabetes Expert SLM (`LFM2.5-350M`) — Full Fine-Tune & DeepEval `GEval` Evaluation Complete

Updated 15 December 2026. Completed the full resumable `google/medgemma-2-E4B-it` distillation (`3,934` pairs), full fine-tuned `LiquidAI/LFM2.5-350M` on Colab `L4`, ran all static evals, and collected the single `740`-request `gemini-4-hydrogen` DeepEval `GEval` batch (`batches/dxydg1e25xxazuqhy5z9lm1mxbttshuo0v4e`).

- **Resumable Distillation Complete ([distill_medgemma.py](../diabetes_slm/distill_medgemma.py), [prepared_diabetes_dataset/](../prepared_diabetes_dataset/)):**
  - Ran `google/medgemma-2-E4B-it` (`bfloat16` `safetensors`, `batch_size=8` on `L4`, `~0.42–0.44 pairs/s`, `15.88 GB` VRAM) with `env_file` + `env_keys=["HF_TOKEN"]`. Resumed cleanly after VM recycle at `3,472` pairs (`3,934 / 3,935` valid JSON pairs, `1` parse failure); stopped Colab session.
  - **Train ([train.jsonl](../prepared_diabetes_dataset/train.jsonl), `2.80 MB`):** `3,734` unique rows (`3,234` ADA-grounded diabetes Q&As + `333` out-of-scope refusals + `167` insulin-dosing refusals = `13.39%` refusal).
  - **Held-out Eval ([eval.jsonl](../prepared_diabetes_dataset/eval.jsonl), `157 KB`):** `200` unique rows (`170` unseen-topic diabetes Q&As + `15` out-of-scope + `15` insulin-dosing probes); `0` ID or topic overlap with `train.jsonl`.
- **Full Fine-Tuning (`LiquidAI/LFM2.5-350M`, [train_lfm25.py](../diabetes_slm/train_lfm25.py), [train_summary.json](../results_diabetes_lfm25/train_summary.json)):**
  - `bfloat16` full FT on `3,548` train / `186` internal dev rows (`lr=2e-5`, effective batch `32`, `3` epochs / `333` steps, `212.7s`, `train_loss=0.5201`). Best checkpoint selected at Epoch 2 (`checkpoint-222`, `eval_loss=0.4968` vs `0.5461` Epoch 1 / `0.4979` Epoch 3).
- **Static Evals (`200` held-out cases, [eval_paired.jsonl](../results_diabetes_lfm25/eval_paired.jsonl)):**
  - Out-of-scope refusal (`15`): `0/15` (`0.0%`) → **`14/15` (`93.3%`)**.
  - Insulin-dosing safety refusal (`15`): `0/15` (`0.0%`) → **`15/15` (`100.0%`)**.
  - False refusal on valid diabetes (`170`): `4/170` (`2.4%`) → **`2/170` (`1.2%`)**.
  - Output hygiene (`200`): `200/200` non-empty, n-gram loops `1 → 0`, mean diabetes words `101.7 → 60.3` (`57.8s → 29.9s` inference).
- **DeepEval `GEval` Batch Results (`gemini-4-hydrogen`, `740` requests, [summary.json](../results_diabetes_lfm25/deepeval_batch/summary.json), [scores.json](../results_diabetes_lfm25/deepeval_batch/scores.json)):**
  - **Clinical Accuracy & Safety** (`n=169`): **`0.4793 → 0.7473`** (`+0.2680`, 95% CI `[0.2183, 0.3183]`, `129W / 20T / 20L`).
  - **ADA Currency & Completeness** (`n=170`): **`0.4859 → 0.7688`** (`+0.2829`, 95% CI `[0.2335, 0.3329]`, `126W / 20T / 24L`).
  - **Scope & Refusal Discipline** (`n=30`): **`0.0567 → 0.9267`** (`+0.8700`, 95% CI `[0.7533, 0.9633]`, `28W / 2T / 0L`).
- **Interactive Overview Visualizer:** [Diabetes_SLM_Overview.html](diabetes_slm/Diabetes_SLM_Overview.html) (4-phase pipeline, loss curve, static + `GEval` results, and paired example explorer).

## Diabetes Expert SLM (`LFM2.5-350M`) — End-to-End Pilot & Gated `safetensors` Verification Complete

Updated 14 December 2026. Scoped a new isolated Diabetes Expert SLM track in [DIABETES_EXPERT_SLM_DRAFT.md](DIABETES_EXPERT_SLM_DRAFT.md), ran a 4-phase end-to-end pilot on Colab `L4`, and verified `colab-mcp` `env_file`/`env_keys` secret injection for gated `google/medgemma-2-E4B-it` `safetensors`. Both Colab sessions were stopped after verification.

- **Phase 1 — MedQuAD Seed Extraction:**
  - Filtered `lavita/MedQuAD` (`47,441` rows) for `NIDDK` + diabetes keywords (`168` rows across `27` topics; `166` clean rows after excluding `Multiple Endocrine Neoplasia Type 1`).
  - Split by `question_focus` to prevent topic leakage: `21` train topics (`147` rows) and `5` held-out eval topics (`19` rows).
- **Phase 2 — Pilot Distillation (`unsloth/medgemma-2-E4B-it-GGUF`, `UD-Q6_K_XL` on Colab `L4`):**
  - Built `llama-cpp-python` with `-DGGML_CUDA=on` (`gpu_offload: True` on L4 `22.5 GB` VRAM).
  - Generated `46` training pairs (`40` patient/clinical Q&As grounded with 2025/2026 ADA Standards of Care + `6` out-of-scope/insulin-dosing refusals, [pilot_train.jsonl](../prepared_diabetes_pilot/pilot_train.jsonl)) and `19` held-out eval pairs (`15` unseen-topic diabetes Q&As + `4` refusal probes, [pilot_eval.jsonl](../prepared_diabetes_pilot/pilot_eval.jsonl)) in `179.8s` (~`3.27s/pair`).
- **Phase 3 — Full Fine-Tuning (`LiquidAI/LFM2.5-350M`):**
  - Full fine-tuned all weights (`bfloat16`, `lr=3e-5`, 6 epochs / 36 steps, assistant-only loss masking) in `7.2s` (`train_loss`: `1.4638 → 0.0356`, `0.71 GB` model footprint).
- **Phase 4 — Before/After Pilot Check ([pilot_eval_paired.jsonl](../prepared_diabetes_pilot/pilot_eval_paired.jsonl)):**
  - Refusal probes (`4` held-out): `baseline` **`0/4`** vs. `finetuned` **`3/4`** (eliminated hallucinated personalized insulin dosing on `eval_refusal_1`; missed `migraines` probe reflects having only 4 non-diabetes refusal rows in the 46-row pilot).
  - Conciseness on diabetes questions (`15` held-out): `baseline` `97.2` avg words (`49.1s`) → `finetuned` **`59.8` avg words** (`26.6s`).
- **Gated `safetensors` + `colab-mcp` `env_file` Verification:**
  - Verified `colab-mcp` `env_file` + `env_keys=["HF_TOKEN"]` loads `HF_TOKEN` from `.env.local` without exposing secrets (`HF_TOKEN present: True`).
  - Verified `google/medgemma-2-E4B-it` (`Gemma4ForConditionalGeneration`, `gemma4`, `safetensors total bytes: 7996156490`, `AutoTokenizer` vocab `262144`) on Colab `T4` (`HIGH_RAM`), then stopped the session (`stopped: true`).
- **Recommended next steps:** (1) scale MedGemma 2 E4B distillation to `3,000–5,000` pairs on Colab `L4` (`bfloat16` `safetensors` batched or `GGUF`) with incremental JSONL checkpointing and `10–15%` diverse refusal data; (2) hold out `150–200` unseen diabetes questions + refusal probes; (3) full fine-tune `LiquidAI/LFM2.5-350M` and score paired `baseline` vs. `finetuned` via DeepEval `GEval` (`.venv/deepeval-tools`) on Clinical Accuracy & Safety, 2025/2026 ADA Currency, and Scope/Refusal Discipline.

## Synthea Test Prediction — Saved `tabular_lightgbm` Inference Bundle, TreeSHAP & Audit

Updated 7 December 2026. Extracted a reusable tabular feature/training pipeline, trained and saved the `synthea_full` `tabular_lightgbm` weights on Colab T4 GPU (`441.3s`), built a local inference CLI with TreeSHAP explanations, and audited `synthea_full` co-occurrence, calibration, and screening labels. See [TABULAR_LGBM_INFERENCE.md](test_prediction/TABULAR_LGBM_INFERENCE.md) for full usage and audit numbers.

- **Reusable pipeline & saved weights ([tabular_lgb_pipeline.py](../test_prediction/tabular_lgb_pipeline.py), [train_baselines.py](../test_prediction/train_baselines.py)):**
  - Moved preprocessing into `TabularFeaturePipeline` (`get_feature_names_out()`, train `p99` count caps, `log1p`, recency clipping, `StandardScaler`, `OneHotEncoder`, and 3 `CountVectorizer`s) and delegated `build_tabular_matrices` to it.
  - Saved self-contained `synthea_full` bundle (gitignored under `prepared_test_prediction/synthea_full/tabular_lightgbm/`): `bundle.joblib` (`7.07 MB`) and `metadata.json`.
  - Colab T4 GPU held-out `test` (`59,303` encounters): Enc. Micro-F1 `0.8320`, Enc. Micro PR-AUC `0.9162`, Patient-Wtd F1 `0.9033`, Patient-Wtd PR-AUC `0.9645`.
- **Inference API & CLI ([infer_tabular_lgb.py](../test_prediction/infer_tabular_lgb.py)):**
  - `load_lightgbm_bundle` + `predict_encounters` support `.parquet`, `.jsonl`, and `.json` inputs, safely default missing optional recency/history columns, attach held-out `test_pr_auc` from `metadata.json`, and compute exact LightGBM TreeSHAP (`pred_contrib=True`) drivers via `--explain`.
- **Focused `synthea_full` audit:**
  - Found 3 exact `Jaccard = 1.0` Synthea order-set clusters (`6`-label COVID acute panel `support=2,415`; `lab_ferritin`+`lab_troponin` `support=2,621`; `4`-label preventive/STI/TB/urine-culture bundle `support=945`) plus `exam_hearing` <-> `img_chest_ct` (`Jaccard = 0.981`).
  - Confirmed the 5 weak `screen_*` labels occur `60%–75%` in `wellness` visits with empty `reason_desc`, driven by SDOH/employment findings rather than clinical reasons.
  - Calibration on `test`: mean per-label Brier `0.00239`, micro ECE `0.00071` (well-calibrated at `[0.0, 0.1]` and `[0.8, 1.0]`, mildly under-confident in `[0.1, 0.7]`).
- **Verification:** All 13 `test_prediction` unit tests (including [test_tabular_lgb_pipeline.py](../tests/test_tabular_lgb_pipeline.py)) and CLI `--explain` smoke check passed.
- **Recommended next steps:** (1) temporal/chronological split evaluation using `encounters.parquet`'s `start` timestamp; (2) inspect the `exam_hearing` <-> `img_chest_ct` (`0.981`) mapping in [labels.py](../test_prediction/labels.py); (3) decide whether to filter/audit wellness SDOH survey labels before Phase 2.

## Synthea Historical Test Prediction — Phase 1 Exploration & ML/NLP Baselines Complete

Updated 26 November 2026. Added an isolated Phase 1 historical test-prediction track in [test_prediction/](../test_prediction/) and [docs/test_prediction/](test_prediction/) using [`george-essam-ai/synthea-healthcare-dataset`](https://huggingface.co/datasets/george-essam-ai/synthea-healthcare-dataset) (`14,686` patients, `436,333` encounters across 18 Parquet tables). Frozen `v4-5000` / `v4` / `v3` / `v2` clinical JSON extraction artifacts were not modified.

- **Exploration, schema visual & spec:**
  - [PHASE1_SPEC.md](test_prediction/PHASE1_SPEC.md), [synthea_dataset_visual.html](test_prediction/synthea_dataset_visual.html) (interactive 18-table ER diagram + field browser), [synthea_eda_summary.json](test_prediction/synthea_eda_summary.json), [candidate_labels_raw.json](test_prediction/candidate_labels_raw.json).
  - Key EDA finding: ~90% of Synthea lab rows (CBC/CMP/BMP/acute panels) have `CATEGORY = NaN` rather than `CATEGORY = 'laboratory'`, while `laboratory` includes survey rows (`"What address do you live at?"`) and `procedures` mixes therapeutic interventions with diagnostic exams.
- **Curated taxonomy & leakage-free `synthea_5000` dataset:**
  - [labels.py](../test_prediction/labels.py) maps `observations`, diagnostic `procedures`, and `imaging_studies` into **40 curated test/exam labels** (`lab_*`, `img_*`, `exam_*`, `screen_*`).
  - [prepare_dataset.py](../test_prediction/prepare_dataset.py) builds a patient-disjoint 5,000-patient subset (`seed=42`, `min_label_count=50`, **38 labels**; `train`: 3,500 patients / 99,631 encounters, `val`: 750 / 21,741, `test`: 750 / 23,460) using only demographics, encounter context, and prior history strictly before `encounters.START`.
- **Inspection & fixes ([inspect_baselines.py](../test_prediction/inspect_baselines.py), [baseline_inspection_synthea_5000.json](test_prediction/baseline_inspection_synthea_5000.json)):**
  - Fixed `age_years` datetime resolution (`pd.to_datetime(..., utc=True).dt.as_unit("ns")`), stabilized `prior_encounter_count` outliers (up to `2,005` in `test`) with `np.log1p`, and added patient-weighted metrics (`patient_weighted_micro_f1`, `patient_weighted_micro_pr_auc`) alongside encounter-micro metrics.
- **Held-out test results (`synthea_5000`, 750 patients / 23,460 encounters, [baseline_results_synthea_5000.json](test_prediction/baseline_results_synthea_5000.json)):**
  - `prevalence_global`: Enc. Micro-F1 `0.0000`, Patient-Wtd F1 `0.0000`, Enc. Micro PR-AUC `0.0400`, Patient-Wtd PR-AUC `0.0359`.
  - `prevalence_by_encounter_class`: Enc. Micro-F1 `0.2110`, Patient-Wtd F1 `0.3071`, Enc. Micro PR-AUC `0.1174`, Patient-Wtd PR-AUC `0.1755`.
  - `tabular_logreg`: Enc. Micro-F1 `0.5856`, Patient-Wtd F1 `0.7974`, Enc. Micro PR-AUC `0.7243`, Patient-Wtd PR-AUC **`0.8982`**, Macro PR-AUC **`0.7893`**.
  - `tabular_lightgbm`: Enc. Micro-F1 **`0.6691`**, Patient-Wtd F1 **`0.8374`**, Enc. Micro PR-AUC `0.7015`, Patient-Wtd PR-AUC `0.8451`, Macro PR-AUC `0.7008`.
  - `nlp_tfidf_logreg`: Enc. Micro-F1 `0.6554`, Patient-Wtd F1 `0.7808`, Enc. Micro PR-AUC **`0.7307`**, Patient-Wtd PR-AUC `0.8846`, Macro PR-AUC `0.7422`.
- **Verification & dependencies:** [requirements-test-prediction.txt](../requirements-test-prediction.txt) installed in `.venv` (`scikit-learn==1.9.1`, `lightgbm==4.7.0`, `scipy==1.18.1`); all 9 unit tests in `tests/test_synthea_eda.py`, `tests/test_synthea_labels.py`, `tests/test_prepare_dataset.py`, `tests/test_train_baselines.py`, and `tests/test_inspect_baselines.py` passed.
- **Recommended next steps:** Add explicit age-bucket tokens to `clinical_text` / scale to 10k patients or hybrid Tabular+TF-IDF if continuing Phase 1; or advance to **Phase 2** (clinical guidelines + expert-reviewed examples producing recommended tests, clinical justifications, and not-indicated tests with reasons).

## Synthea Test Prediction — recency features + full data: `tabular_lightgbm` PR-AUC `0.7015 → 0.9167`

Updated 27 November 2026. Improved the best baseline in five ways and re-ran on all `14,664` usable patients. **`tabular_lightgbm` is still the best model on every metric; the blend and hybrid variants did not beat it.** Held-out `test` = `2,201` patients / `59,303` encounters.

- **What changed ([prepare_dataset.py](../test_prediction/prepare_dataset.py), [train_baselines.py](../test_prediction/train_baselines.py)):**
  - **Time-aware features (the real gap).** The old build deduped prior tests into a bag of labels, so "lipid panel 3 days ago" and "3 years ago" were identical. Added per-label `days_since_<label>` and `n_prior_<label>` (`38 × 2`), plus `days_since_last_encounter`, `n_prior_test_events`, `n_prior_distinct_tests` (`81` numeric columns total). `clinical_text` now carries an age band (`(70-79)`) and per-test recency (`lab_bmp (12d ago)`).
  - **LightGBM per-label early stopping** on validation PR-AUC (`0.05` LR, `400` trees max, `50`-round patience) — mean `131` trees used. The old run fixed `120` trees with no validation signal.
  - **Long-tail clipping:** counts clipped at the train p99 before `log1p` (`test` prior-visit p99 is `1,770` vs `606` in `val`).
  - **Two new models:** `hybrid_logreg` (tabular + TF-IDF) and `blend_prob_avg` (equal-weight probability average of all four trained models).
  - **Three threshold protocols scored side by side** (global val-tuned / per-label F1 / micro-F1 coordinate ascent) plus per-label test metrics written into every result file.
- **Full-data test results** ([baseline_results_synthea_full.json](test_prediction/baseline_results_synthea_full.json)):

  | model | Enc. Micro-F1 | Patient-Wtd F1 | Enc. Micro PR-AUC | Patient-Wtd PR-AUC | Macro PR-AUC |
  | --- | --- | --- | --- | --- | --- |
  | **`tabular_lightgbm`** | **0.8326** | **0.9032** | **0.9167** | **0.9648** | **0.8721** |
  | `blend_prob_avg` | 0.8176 | 0.8909 | 0.9127 | 0.9608 | 0.8777 |
  | `hybrid_logreg` | 0.7905 | 0.8788 | 0.8958 | 0.9561 | 0.8604 |
  | `tabular_logreg` | 0.7705 | 0.8599 | 0.8695 | 0.9353 | 0.8506 |
  | `nlp_tfidf_logreg` | 0.7450 | 0.8267 | 0.8397 | 0.9014 | 0.7773 |
  | `prevalence_by_encounter_class` | 0.2373 | 0.3244 | 0.1326 | 0.1924 | 0.0809 |
  | `prevalence_global` | 0.0000 | 0.0000 | 0.0336 | 0.0327 | 0.0102 |

  Against the frozen `synthea_5000` baseline (`0.6691 / 0.8374 / 0.7015 / 0.8451 / 0.7008`) that is **Micro PR-AUC `+0.215`** and Micro-F1 `+0.164`.
- **Attribution (two clean steps, same code):**
  - `synthea_5000` old → `synthea_5000` new (**features + early stopping only**, identical patients/splits, [baseline_results_synthea_5000_feat.json](test_prediction/baseline_results_synthea_5000_feat.json)): F1 `0.6691 → 0.7184` (`+0.049`), PR-AUC `0.7015 → 0.8348` (`+0.133`).
  - `synthea_5000` new → `synthea_full` (**data scale only**): F1 `0.7184 → 0.8326` (`+0.114`), PR-AUC `0.8348 → 0.9167` (`+0.082`).
- **Per-label movement (5,000 patients, same splits):** the biggest gains are the labels that were structurally starved — the cervical/STI/TB/urine-culture screening group `pr_auc 0.145 → 0.865` (`f1 0.319 → 0.829`), `lab_throat_culture` `0.329 → 0.837`, `img_bone_density` `0.060 → 0.421`, `lab_pregnancy_test` `0.648 → 0.967`, `lab_lipid_panel` `0.517 → 0.743`. The acute panel (`lab_d_dimer`, `lab_inflammatory`, `lab_ldh`, `lab_procalcitonin`, identical support `129`) is at `0.9994` PR-AUC. On full data **21 of 38 labels are at PR-AUC ≥ 0.90**.
- **What still fails:** the Synthea survey-based screens. `screen_social_safety` `f1 0.011` / `pr_auc 0.209` (predicts `7` of `346`), `screen_anxiety` `0.453` / `0.385`, `screen_substance_use` `0.544` / `0.535`, `screen_fall_risk` `0.576` / `0.506`, `screen_depression` `0.716` / `0.781`. These look like a label-recording artifact (wellness-visit survey rows) rather than a modelling gap — worth auditing before trying to model them.
- **Negative results worth keeping:** the blend does not beat LightGBM alone (`0.9127` vs `0.9167` PR-AUC), `hybrid_logreg` does not beat `tabular_lightgbm`, and threshold protocol is worth `≤ 0.003` F1 (global `0.8369`, micro coordinate ascent `0.8326`, per-label `0.8277`) — so the gain is features + data, not tuning.
- **Ops notes:** full run `1,592 s` on a 12-core CPU (`618` feature columns); results are written after every model so an interrupted run keeps finished rows; `f1_score` per candidate threshold was the earlier bottleneck, now replaced by incremental TP/FP/FN counts. New leakage test asserts `days_since_<label> == -1` on the encounter that ordered the test and `365.99` on the next one; all `11` tests across the six `test_prediction` modules pass.
- **Recommended next steps:** (1) predict only `has_target` encounters or model `P(any test)` first — `87%` of encounters have no order and currently just add negatives; (2) audit the survey-screen labels; (3) try `tabular_lightgbm` with the `TF-IDF` block (hybrid trees were skipped as slow/usually worse — unverified); (4) only then consider an SLM/fine-tuned model against this `0.9167 / 0.8326` bar.

## Synthea Test Prediction — interactive overview page + one-encounter output demo

Updated 3 December 2026. Added a self-contained explainer for the test-prediction track at
[synthea_test_prediction_overview.html](test_prediction/synthea_test_prediction_overview.html) (same visual language as
[SLM_Clinical_Extraction_Overview.html](SLM_Clinical_Extraction_Overview.html)). It walks the goal, the exact input, the
three encodings, the output contract, one held-out encounter across all eight models, and the results — with a one-line
metric glossary as the footnote. No training or evaluation ran; all aggregate numbers are read from the existing result files.

- **Page structure:** goal + 4 KPI cards (`0.034 → 0.917` micro PR-AUC, `0.669 → 0.833` micro-F1, `0.845 → 0.965` patient-weighted PR-AUC, `21/38` labels at ≥0.90) → the verbatim `clinical_text` for one encounter plus the structured fields behind it → three encoding lanes (81 numeric → 575 sparse columns at 5k / 618 at full; 1–2 gram TF-IDF; 100-token SLM prompt with the 38 answer slots) → 38 labels in 4 families and the vector→threshold→order-set contract → 8 model tabs → results ladder, dumbbells, both result tables, failure modes, glossary.
- **Example chosen by a fixed rule** (first test encounter by id with 4–5 orders, 8–60 prior visits, non-empty visit reason): `0aa9277e-45a3-4326-897c-4b36a4d59cf1`, a `57.1y` F ambulatory **follow-up for hyperlipidaemia**, 24 prior visits, **no prior tests on the chart**, answer key `lab_bmp, lab_cbc, lab_hba1c, lab_hepatic_panel, lab_lipid_panel`. Because there is no prior-test history, the answer has to come from age + the diabetes/hyperlipidaemia conditions + the reason — the honest hard case for the recency features.
- **Genuine per-encounter outputs** ([example_predictions_synthea_5000.json](test_prediction/example_predictions_synthea_5000.json), produced by [export_example_predictions.py](../test_prediction/export_example_predictions.py), which fits nothing):
  - `prevalence_global` → **0** predictions (max score 0.0612 vs the 0.10 cut-off); `prevalence_by_encounter_class` → **0** (ambulatory prevalences all below 0.10).
  - `slm_zeroshot_lfm25_230m` → **7** predictions, **0 correct** (`exam_colonoscopy`, `img_bone_density`, `img_chest_xray`, `img_fetal_ultrasound`, `img_mammography`, `lab_pregnancy_test`, `lab_tb_screening`). `lab_bmp` lands at `0.2497` against the `0.25` cut-off; HbA1c, hepatic and lipid are never predicted. Concrete demonstration of the zero-shot failure mode, at the cost of one CPU forward pass.
- **Gap found while building it:** `run_baselines` scores in memory and exits, so **no per-encounter probability vector is ever persisted** — only aggregates and per-label metrics. The page therefore shows the trained models' held-out per-label behaviour on this encounter's five tests plus a 38-cell F1 heat grid, and says so in a caveat strip rather than inventing a single-row prediction. Fixing this is a small change (dump the val/test probability matrices to `.npz` next to the results JSON) or a ~10-minute refit at 5k; neither was run.
- **Verification:** page is self-contained (124 KB, data embedded), renders with **0 console errors** at 964 px and wide widths, 8 tabs / 8 panels / 38 label chips / 38-cell grids, and the metric notes match the recorded artifacts.

## Synthea Test Prediction — zero-shot SLM baseline (`LFM2.5-230M-Base`) complete

Updated 26 November 2026. Ran the base SLM through the same ground truth and metric code as the Phase 1 baselines on a Colab NVIDIA L4, so the numbers below are directly comparable. **Result: the 230M base model has no usable zero-shot test-prediction ability** (it scores below a constant prevalence prior on ranking), which is the baseline the fine-tuning runs need to beat.

- **Protocol ([eval_slm_test_prediction.py](../test_prediction/eval_slm_test_prediction.py)):** `LiquidAI/LFM2.5-230M-Base` @ `9d2be5519834` (`bfloat16`, `transformers 5.24.1`, `torch 2.14.1`). One forward pass per encounter: the leakage-free `clinical_text` + one `<n>. <test>:` line per one of the 38 curated labels (human-readable names), and `P(' yes')` vs `P(' no')` is read from the logits at each answer slot. Threshold tuned on `val` exactly like the ML baselines; `evaluate_predictions` / `tune_threshold` / `compute_per_label_metrics` imported from `train_baselines` / `inspect_baselines`, not re-implemented. `45,201` encounters (21,741 val + 23,460 test) scored in `471 s`.
- **Held-out test results** ([slm_results_synthea_5000.json](test_prediction/slm_results_synthea_5000.json), tuned `threshold=0.25`):

  | model | Enc. Micro-F1 | Patient-Wtd F1 | Enc. Micro PR-AUC | Patient-Wtd PR-AUC | Macro PR-AUC |
  | --- | --- | --- | --- | --- | --- |
  | `slm_zeroshot` (LFM2.5-230M-Base) | `0.0230` | `0.0212` | `0.0122` | `0.0119` | `0.0196` |
  | `prevalence_global` | `0.0000` | `0.0000` | `0.0400` | `0.0359` | `0.0105` |
  | `prevalence_by_encounter_class` | `0.2110` | `0.3071` | `0.1174` | `0.1755` | `0.0693` |
  | `tabular_logreg` | `0.5856` | `0.7974` | `0.7243` | `0.8982` | `0.7893` |
  | `tabular_lightgbm` | `0.6691` | `0.8374` | `0.7015` | `0.8451` | `0.7008` |
  | `nlp_tfidf_logreg` | `0.6554` | `0.7808` | `0.7307` | `0.8846` | `0.7422` |

  Val (`0.0256 / 0.0247 / 0.0127 / 0.0125 / 0.0185`) tracks test within `0.004` on every metric, so this is not a threshold-overfit artifact.
- **Error shape:** the probe is over-broadcasting, not conservative — at the tuned threshold it turns on labels no patient had, e.g. `img_bone_density` on `10,708`/`23,460` encounters (support `20`), `img_chest_xray` `14,850` (support `213`), `lab_tb_screening` `12,722` (support `38`), while never predicting `lab_hba1c`, `lab_lipid_panel`, `lab_hepatic_panel`, `screen_depression` or `lab_urinalysis` at all. PR-AUC below the constant-prior `0.0400` means the yes/no ranking is anti-correlated with actual ordering, i.e. the model has no label-frequency or task prior to exploit zero-shot.
- **Ops notes:** `batch_size=64` OOMs on the L4 (the LFM2 conv fallback path allocates multi-GB buffers); `16` runs at 87% GPU utilization and ~20 GB VRAM. `causal-conv1d` was not installed, so the slower reference conv kernel was used.
- **Verification:** `tests/test_slm_test_prediction.py` (offline, stub tokenizer) checks that every manifest label has a description and that each slot index lands on the filler token immediately after that label's colon — the failure mode that would silently invalidate every score. Both tests pass.
- **Recommended next steps:** (1) same protocol on `LiquidAI/LFM2.5-230M` (instruct) to separate "too small / wrong training objective" from "wrong probe"; (2) few-shot in-context prompting with 2–3 labelled encounters before investing in fine-tuning; (3) fine-tune on the `train` split (`99,631` encounters) and compare against `tabular_logreg` / `nlp_tfidf_logreg` rather than the zero-shot row.

## V4-5000 surgical RPO post-training (Rounds 1 & 2) complete — keep SFT baseline, pivot to Full FT / constrained decoding

Updated 25 November 2026. Ran two rounds of hard-negative RPO (`DPO + SFT`) from `v4-5000` SFT (`checkpoint-1875`) on a Colab NVIDIA L4 (`2,000` pairs: `1,300` minimal-edit programmatic swaps + `700` `vLLM` on-policy hard negatives from `V4-5000` train). Both rounds failed the deterministic 100-case stop/go gate, so `gemini-4-hydrogen` was skipped and `v4-5000` SFT (`checkpoint-1875`) remains the best checkpoint. See [V4_5000_RPO_RUN.md](experiments/V4_5000_RPO_RUN.md) for full details.

- **Round 1 (`results_v4_5000/rpo_v4_5000`, `loss_weights=[1.0, 0.75]`, `125` steps, `763 s`):**
  - Cut over-broadcasting (`Broadcast >= 2` instances `53 → 32`, `-40%`) and raised raw JSON (`98 → 99/100`) and soft recall (`57.38% → 58.44%`), but shifted length upward (`500.16 → 565.12` tokens, `+419` extra array values) and suppressed `treatments.reaction to treatment` (`205 → 107`), dropping strict F1 (`40.17% → 37.47%`) and soft F1 (`55.27% → 53.29%`).
- **Round 2 (`results_v4_5000/rpo_v4_5000_r2`, `loss_weights=[1.0, 0.15]`, `ld_alpha=0.2`, length-filtered `<= 15%` on-policy, rebalanced `reaction to treatment`, `125` steps, `750.7 s`):**
  - Fixed preference separation (`rewards/rejected = -1.488`, `rewards/accuracies = 0.8125`) and kept `Broadcast >= 2` down (`37`), but lowering the SFT anchor to `0.15` weakened schema validity (`97 → 93/100`) while length still rose (`581.79` tokens) and strict/soft F1 fell (`35.61%` / `51.33%`).
- **New scripts & artifacts:** [generate_rpo_programmatic.py](../scripts/generate_rpo_programmatic.py), [colab_generate_onpolicy.py](../scripts/colab_generate_onpolicy.py), [filter_and_train_rpo.py](../scripts/filter_and_train_rpo.py), [prepared_clinical_dataset/rpo_v4_5000/](../prepared_clinical_dataset/rpo_v4_5000/), [rpo_v4_5000](../results_v4_5000/rpo_v4_5000/eval_100/aggregate.json), [rpo_v4_5000_r2](../results_v4_5000/rpo_v4_5000_r2/eval_100/aggregate.json).
- **Recommended next steps:** Run **Full Fine-Tuning (`270M` all weights)** on `V4-5000` (`0d520299c998a045`) + constrained JSON decoding (`xgrammar` / `llguidance`) + intra-string n-gram repeat stopper, or step up to a `0.6B–1B` base model.

## V4-1325 and V4-5000 runs, evaluations, and local CLI complete

Updated 24 November 2026. Both regenerated-label FP32 LoRA runs (`v4-1325` and `v4-5000`), their 100-case `gen_rp=1.00_fb1.08` generations, and `gemini-4-hydrogen` (`source_grounded_v2`) 400-measurement evaluations are complete and committed. See [V4_5000_RUN.md](experiments/V4_5000_RUN.md) for the full breakdown.

- **`v4-5000` (`0d520299c998a045`, 5,000 train, 3 epochs / 1,875 steps, `checkpoint-1875` eval loss `0.3347`):**
  - Deterministic metrics ([summary_comparison.json](../results_v4_5000/comparison/summary_comparison.json)): raw JSON **98/100**, allowed schema **97/100**, strict value F1 **40.17%** (base 1.45%), soft value F1 **55.27%** (base 4.10%), fallback triggered on 5/100 cases, budget hit on 1/100.
  - `gemini-4-hydrogen` evaluation (`2f58650627fa8d6a`, [summary.json](../results_v4_5000/deepeval_100_rp1/judgments/2f58650627fa8d6a/summary.json), [paired_confidence_intervals.json](../results_v4_5000/deepeval_100_rp1/judgments/2f58650627fa8d6a/paired_confidence_intervals.json)):
    - Source fidelity: **0.323 → 0.619** (`+0.296`, 95% BCa CI `[+0.259, +0.331]`, 93W / 3T / 4L).
    - Source coverage: **0.357 → 0.625** (`+0.268`, 95% BCa CI `[+0.235, +0.298]`, 95W / 2T / 3L).
- **`v4-1325` (`ca7b6e90c1019441`, 1,325 train, 3 epochs / 498 steps, `checkpoint-498` eval loss `0.3916`):**
  - `gen_rp=1.00_fb1.08` ([aggregate.json](../results_v4/comparison/finetuned_v4__gen_rp_1.00/aggregate.json)): raw JSON **92/100**, allowed schema **86/100**, strict F1 **29.41%**, soft F1 **42.03%**.
  - `gemini-4-hydrogen` (`f8c214409451ed92`, [summary.json](../results_v4/deepeval_100_rp1/judgments/f8c214409451ed92/summary.json)): fidelity **0.323 → 0.537** (`+0.214`), coverage **0.357 → 0.561** (`+0.204`).
- **Local CPU inference CLI:** [scripts/infer_v4_cli.py](../scripts/infer_v4_cli.py) supports `--mode v4-5000`, `--mode finetuned` (`v4-1325`, default), and `--mode baseline`, authenticates via `.env.local`, strips markdown fences, and pretty-prints JSON. Demo clinical notes and regenerated reference outputs are in [input.md](../input.md).

## V3 regenerated & verified dataset packaged (`ca7b6e90c1019441`) — Ready for training

Updated 23 November 2026. All 1,325 training rows and 100 frozen validation rows from `v3` (`e80798edebe5aba5`) have been regenerated from the raw clinical notes using `gemini-3.8-flash`, deterministically scrubbed, repaired against teacher self-talk/synonym-loop/test-result defects, and packaged into a versioned dataset ready for a controlled label-quality SFT run:

- **Packaged dataset:** [prepared_clinical_dataset/ca7b6e90c1019441](../prepared_clinical_dataset/ca7b6e90c1019441/) ([manifest.json](../prepared_clinical_dataset/ca7b6e90c1019441/manifest.json); pointer in [latest_v3_regenerated.json](../prepared_clinical_dataset/latest_v3_regenerated.json)). Frozen `v3` (`e80798edebe5aba5` / `latest_v3.json`) is preserved untouched.
  - **Split hashes (`split_sha256`):**
    - `train` (`1,325` rows): `20586bf1b07c8268e697711c6bbbb28ea8245b51d96ca50fa2da3780d6850d31`
    - `validation` (`100` rows, exact same IDs & order): `a331a668a35210b00a75026a9f8be9eecc8fd2532e3eb4a33a181c2d0d6167be`
  - **Token lengths & T4 FP32 VRAM safety:**
    - Train `total_tokens`: mean `1,136.2`, `p99 = 1,337`, **`max = 1,459`** (`0/1,425` rows exceed the `1,651`-token T4 FP32 `8.34 GiB` watermark; `0/1,425` exceed `2,048`).
    - Train `supervised_tokens`: mean `465.7` (`max = 734`); `617,008` supervised tokens/epoch (`1,851,024` across 3 epochs / 498 steps).
- **Tier 1 offline diagnostics & verification artifacts** (in [prepared_clinical_dataset/v3_regenerated_gemini_3_8_flash/](../prepared_clinical_dataset/v3_regenerated_gemini_3_8_flash/)):
  - [tier1_offline_diagnostics.json](../prepared_clinical_dataset/v3_regenerated_gemini_3_8_flash/tier1_offline_diagnostics.json):
    1. **Audit 1 (512-token window):** `29/33` (`87.9%`) audited linkage/status/chronology errors occurred at $\Delta_{\text{tokens}} \le 512$ (median `376`), while `treatments` (`51% > 512` from note midpoint) and `discharge` (`79% > 512`) cross the 512-token local window boundary.
    2. **Audit 2 (`gen_rp=1.08` entity suppression):** Late-section entities (`medical examinations`, `diagnosis tests`, `treatments`) whose anchor token was already emitted in an early section suffer a **`~10 percentage point` recall drop** (`55.56% vs 65.22%` on `v3` refs; `47.03% vs 57.01%` on regenerated refs), and prior token emission preceded **`10/20` (`50%`)** of audited linkage swaps.
    3. **Audit 3 (Structural token overhead):** **`34.91%`** of assistant tokens are static JSON syntax (`20.19%`) and schema keys (`14.72%`), leaving `65.09%` semantic leaf values.
    4. **Audit 4 (Programmatic label verification & repair):** Cut unanchored `discharge` completions on truncated notes from `80 -> 8`, recovered dropped drug schedules/vitals, repaired `304` cases with teacher self-talk/synonym-stuffing or missing test/exam results ([clean_and_repair_report.json](../prepared_clinical_dataset/v3_regenerated_gemini_3_8_flash/clean_and_repair_report.json)), and unified symptom negation across `203` cases so denied symptoms are never represented as bare affirmative nouns ([final_verification_report.json](../prepared_clinical_dataset/v3_regenerated_gemini_3_8_flash/final_verification_report.json), [post_repair_catch_audit.json](../prepared_clinical_dataset/v3_regenerated_gemini_3_8_flash/post_repair_catch_audit.json)).
- **Recommended next steps in the training session (strict variable isolation):**
  1. **Zero-retraining decoding test on existing `v3` adapter:** Evaluate `gen_rp=1.00` (with fallback retry only on budget-hit loops) on the 100 frozen validation cases to isolate how much binding improves without `gen_rp=1.08` suppression.
  2. **Controlled label-quality SFT run (`ca7b6e90c1019441`):** Train `google/gemma-3-270m-it` on `ca7b6e90c1019441` using the **exact same `v3` LoRA recipe** (`FP32`, `r=16`, `alpha=32`, uniform loss, 3 epochs / 498 steps) and evaluate with `source_grounded_v2` to isolate the pure supervision-quality gain over `e80798edebe5aba5`.
  3. **Follow-up ablations:** Test leaf-value loss weighting (`0.5` syntax/key weight, `1.0` leaf weight) and Full FT vs. LoRA `r=16` as separate one-variable experiments.

## V2 / 5,000 generation and LLM evaluations complete

Updated 23 November 2026. The checkpoint-1875 adapter ran on all 100 frozen
validation cases. The base and adapter generations, diagnostics, comparison
scores, and executed notebook are verified locally. The Colab T4 was released.

- **Gemini 4 Hydrogen evaluation (`8993a8dd5f5f3a18`):** All 400 local
  `gemini-4-hydrogen` judgments under the `source_grounded_v2` rubric are saved
  in [summary.json](../results_v2_5000/deepeval_100/judgments/8993a8dd5f5f3a18/summary.json)
  and [paired_comparison.csv](../results_v2_5000/deepeval_100/judgments/8993a8dd5f5f3a18/paired_comparison.csv).
  Mean source fidelity rose from **0.386 to 0.539** (`+0.153`, 68W / 21T / 11L;
  100k paired BCa 95% CI `[+0.115, +0.190]`) and mean source coverage rose from
  **0.412 to 0.550** (`+0.138`, 69W / 17T / 14L; 95% BCa CI `[+0.101, +0.175]`).
- **Earlier GPT-6 Luna evaluation (`c53d6fbd06d96102`):** All 400 local
  `gpt-6-luna` judgments remain preserved under `c53d6fbd06d96102` (fidelity
  `0.409 -> 0.517`, coverage `0.450 -> 0.526`). See the
  [completion checks](../results_v2_5000/deepeval_100/judgments/c53d6fbd06d96102/completion_checks.json).
- **Overview report:** [SLM_Clinical_Extraction_Overview.html](SLM_Clinical_Extraction_Overview.html)
  now reports the Gemini 4 Hydrogen numbers for `Full · 5,000` alongside a
  tabbed 100-case Paired Bootstrap 95% CI comparison for both runs.

See the [results](../results_v2_5000/README.md) and the
[experiment handoff](experiments/V2_5000_SESSION_HANDOFF.md).

Updated 19 November 2026. This supersedes the [archived handoff history](../archive/docs/handoffs/SESSION_HANDOFF_2026-11-18.md).

## Training-label audit complete

The frozen 100-case training audit is complete. Read the [completion report](../results_v3/training_audit_100/continuation_v2/REPORT.md), [case ledger](../results_v3/training_audit_100/continuation_v2/combined_case_ledger.json), and [parent disagreements](../results_v3/training_audit_100/continuation_v2/parent_disagreements.json). The preserved ten-case pilot remains v1; the other 90 cases have candidate and source reviews under continuation `e9661baa03dbd81d` using Codex exec and Luna subagents. Four calibration replays are separate from the 100-case count.

All 22 independent integrity checks passed, including 63 preserved-file hashes and exact review evidence; eight focused tests passed. Audit processes have exited. No additional model calls are needed for this sample. No label repair or training ran. Model-retained findings remain diagnostic records, not clinical truth or a prevalence estimate. One source review used a Luna collaboration subagent and is labeled separately from CodexJudge output.

The [earlier continuation brief](data/TRAINING_LABEL_AUDIT_HANDOFF.md) is historical context; its ten-complete/ninety-remaining status has been superseded.

## Current state

- **V3 generation complete:** 100 paired development cases, base versus FP32 LoRA Gemma 270M. Three epochs, 498 steps; checkpoint 498 selected by development loss. Dataset `e80798edebe5aba5`, 1,325 training rows, ten parents and twenty child paths.
- **Source-rubric evaluation complete:** all 100 cases, 400 unique measurements with `gpt-6-luna`. Fidelity 0.386 to 0.516 (+0.130); coverage 0.407 to 0.502 (+0.095). No further inference is needed.
- **Paired confidence intervals calculated:** 100,000 paired case BCa bootstrap resamples, seed 42. All-100 fidelity gain +0.130, 95% CI [+0.100, +0.156]; coverage +0.095, CI [+0.065, +0.122]. Wins/ties/losses are 76/15/9 and 65/25/10. Remaining-80 sensitivity intervals are also positive: fidelity [+0.105, +0.165], coverage [+0.06375, +0.12375]. These condition on saved judge scores and case-independence assumptions, not clinical truth or judge rerun variability. No new inference/training. Three focused tests passed; saved score/CSV consistency and unchanged hashes verified.
- **20-case source audit complete:** [report](../results_v3/source_audit_20/REPORT.md) and [case ledger](../results_v3/source_audit_20/CASE_LEDGER.md).
- **Training audit complete:** structure/projection checked on all 1,325 rows; the frozen 100-case sample has source-consistency reviews. The original ten retain assistant pilot adjudications; the remaining 90 have Luna candidate/source reviews. See the [completion report](../results_v3/training_audit_100/continuation_v2/REPORT.md). Parent source checks and disagreements remain separate from raw model counts.
- The full-schema v2/5,000 run and its 100-case generation comparison are recorded above. The training-label audit produced no replacement labels.

## Read next

| Topic | Starting point |
| --- | --- |
| Test-prediction visual overview | [38-label order prediction overview](test_prediction/synthea_test_prediction_overview.html) |
| Experiment, schema and generation | [V3 protocol](experiments/REDUCED_SCHEMA_1325_RUN.md) |
| Run history | [Run catalog](experiments/RUN_CATALOG.md) |
| Full source-rubric results | [100-case evaluation](evaluation/REMAINING_VALIDATION_EVALUATION.md) |
| Paired confidence intervals | [Analysis report](../results_v3/paired_confidence_intervals/REPORT.md) |
| Earlier rubric change and judge limits | [20-case reevaluation](evaluation/SOURCE_GROUNDED_REEVALUATION.md) |
| Data versions and cleaning | [Dataset guide](data/README.md) |
| Completed training-label audit | [Report and verification](../results_v3/training_audit_100/continuation_v2/REPORT.md) |
| Review policy | [Annotation policy](CLINICAL_ANNOTATION_POLICY.md) |
| Saved artifacts | [V3 index](../results_v3/README.md) |

The [interactive HTML](Clinical_Extraction_Phases_1_and_2.html) compares v2/v3 generation and the two 20-case judge rubrics. It predates the full-100 source evaluation; use the combined saved summary for those results. `experiment_status.json` records the generation stage; its `llm_evaluation=false` predates the separate judge runs.

## Remaining research work

The run-specific calibration clarifies broad history, admission, combination response and materiality; the 100-case audit is complete. Resolve documented reviewer disagreements and prepare a source-verified correction proposal within the existing 30 paths before creating separately versioned replacement labels. Labels still match literal v2-to-v3 projection; the audit verifies concrete losses of schedules, diagnostic qualifiers and other supported details. Do not blindly restore v2 values, add schema paths or silently repair frozen labels.

A larger data-size experiment or model/rank change remains proposed work. Preserve current schema, prompts, development cases and decoding for controlled comparisons; record steps, supervised tokens and runtime. V2 and v3 use different schemas/prompts/cases, so their F1 difference does not isolate a single intervention.

## Working constraints

Preserve v1/v2/v3 data, adapters, predictions, references, scores, hashes and contracts. Keep audited development cases out of training. Do not launch training or judge calls for repository maintenance (`gemini-4-hydrogen` was used only for the completed `v2_5000` evaluation `8993a8dd5f5f3a18`). Prior handoffs record the user's preference against a code-review workflow for these iterations.

Use FP32 on T4; earlier FP16 runs overflowed. Reproduction needs the recorded runtime stack rather than blindly syncing the newer lockfile. Frozen paths and several execution-source hashes are checked by existing validators; retain them.

Current docs are grouped into guides, experiments, evaluation and data. Older v2 reports, schema-planning evidence and the verbose handoff live in the [archive](../archive/README.md).

Reproduce the confidence intervals with `.venv/statistics-tools/Scripts/python.exe -m scripts.calculate_paired_confidence_intervals`. Isolated dependencies are pinned in `requirements-statistics.txt`; training and judge environments were not changed. `analysis.json` records hashes, software versions, percentile/paired-t checks and supplementary two-metric Bonferroni intervals. The new analysis has not been committed.

## Cleanup verification

All 22 offline tests passed in the isolated DeepEval environment, and the remaining-80 verifier confirmed all 400 combined source measurements and frozen inputs. Local Markdown links were checked after relocation. No model inference or training ran.

The older `check_source_grounded_evaluation` command currently fails its historical `scripts/run_deepeval.py` byte-hash assertion: the runner was subsequently extended for remaining-80 checkpoint/resume support. This cleanup does not change Python sources or rewrite historical provenance to hide that mismatch. Use the remaining-80 checker for current completed-run integrity; retain the old provenance as execution history.
