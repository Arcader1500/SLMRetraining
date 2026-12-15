# Diabetes Expert SLM — Rough Task & Approach Draft

> **Status:** Draft / scoping note.  
> **Repo context:** Isolated new track under `SLMRetraining`. Existing frozen clinical-extraction artifacts (`v1`–`v4`) and the `test_prediction` Synthea track recorded in [SESSION_HANDOFF.md](SESSION_HANDOFF.md) remain untouched.

---

## 1. Goal & Why This Scope

Train a closed-book **"Diabetes Expert" Small Language Model (~0.5B parameters)** via full fine-tuning on a distilled dataset.

- **Why Diabetes:** Narrow enough for a ~0.5B model to absorb medical facts through full fine-tuning, yet broad enough (diagnosis, physiology, pharmacology, complications, monitoring, lifestyle) to demonstrate a clear before-and-after capability jump.
- **Why not train on raw MedQuAD alone:**
  1. **Small raw slice & encyclopedic style:** The public MedQuAD dataset (~16,400 pairs, after MedlinePlus answers were removed for copyright) contains only a few hundred Diabetes-specific pairs, mostly from the **NIDDK** subset. Those answers are long, raw copy-pastes from NIH web pages rather than crisp, usable Q&A.
  2. **2019 medical cutoff:** MedQuAD was compiled in 2019. Diabetes care has changed substantially since then—especially around **GLP-1 receptor agonists** (semaglutide, tirzepatide), **SGLT2 inhibitors** for heart and kidney protection, and modern **CGM (Continuous Glucose Monitor)** guidelines.

---

## 2. Proposed Approach: MedQuAD Seed + MedGemma 2 Distillation

Treat MedQuAD's Diabetes subset as a **seed topic/question bank**, and use **MedGemma 2 (26B)** to modernize, reformat, and expand it into a clean **3,000–5,000 pair** distillation dataset.

### Step 1 — Extract the Seed Subset
- Load public MedQuAD and filter for:
  - Source: **NIDDK** (primary source of diabetes entries).
  - Keywords: `Type 1`, `Type 2`, `gestational`, `diabetic neuropathy`, `retinopathy`, `DKA`, `HbA1c`, `insulin` (and closely related diabetes terms).
- Audit the extracted seed count and topics before expansion.

### Step 2 — Modernize & Expand with MedGemma 2 (26B)
For each seed topic, prompt MedGemma 2 to generate multiple Q&A styles:
- **Patient-style Q&A (plain language):**  
  *Example:* `"My fasting blood sugar is 135 mg/dL, does that mean I have diabetes?"`
- **Clinical / pharmacology Q&A:**  
  Mechanisms of action, first-line vs. second-line therapies, side effects, and contraindications.
- **Guideline Grounding (2025/2026 standards):**  
  Paste short summaries of current **ADA Standards of Care** into MedGemma 2's prompt when generating drug and guideline Q&As so the student distills 2025/2026 practice (GLP-1s, SGLT2is, CGM) rather than 2019 defaults.

### Step 3 — Add Out-of-Scope & Safety Refusal Data (10–15% of dataset)
Because full fine-tuning overwrites general capabilities, a ~0.5B model will readily hallucinate if asked about unrelated conditions. Mix **10–15%** refusal examples into training:
- **Out-of-scope medical/general questions** (e.g., asthma, cardiology, unrelated domains) → clean refusal:  
  `"I am specialized in diabetes and cannot answer questions about other conditions."`
- **Unsafe / personalized dosing requests** → clean refusal for personalized insulin dosing math.

### Step 4 — Student Model & Training
- **Student model:** **`LiquidAI/LFM2.5-350M`** (`LFM2.5-350M-Instruct` / base).
- **Training mode:** Full fine-tuning (all weights) on the distilled 3k–5k dataset.
- **Hardware note (from `SESSION_HANDOFF.md`):** On Colab T4, prefer FP32 if FP16 overflows; on L4/A100, `bfloat16` is available. Note also that `LFM2` conv fallback without `causal-conv1d` allocates extra VRAM buffers, so keep batch size conservative (`16` or smaller with grad accum).

### Step 5 — Held-Out Evaluation Set & Before/After Measurement
- Hold out **150–200 unseen diabetes questions** (plus a small out-of-scope / insulin-dosing refusal probe) **before** training, ensuring no topic/paraphrase leakage from the training set.
- Evaluate the **base student** vs. **distilled student** on the exact same held-out set to measure the before-and-after gain.

---

## 3. Suggested Repo Layout (To Confirm)

Keep this track isolated from `scripts/`, `test_prediction/`, and `prepared_clinical_dataset/`:
- Code: `diabetes_slm/` (seed extraction, MedGemma 2 distillation/generation, dataset validation & split, training, evaluation)
- Docs: `docs/diabetes_slm/`
- Tests: `tests/` (unit tests for seed filtering, schema/refusal ratio checks, and train/eval leakage checks)

---

## 4. Open Questions to Resolve Next

1. **MedGemma 2 26B execution via `colab-mcp`:** Use `L4` (4-bit quantized, `high_mem=True`) or `A100`/`H100` with incremental JSONL checkpointing so 5,000 generations can resume across Colab session limits.
2. **ADA Standards of Care grounding:** Which specific 2025/2026 ADA summary snippets (screening/diagnosis thresholds, pharmacotherapy algorithm, cardiorenal SGLT2i/GLP-1 indications, CGM targets) should be curated into the prompt templates?
3. **Evaluation rubric (DeepEval `GEval`):** Adapt the existing `.venv/deepeval-tools` `GEval` pipeline (`scripts/run_deepeval.py` + `scripts/calculate_paired_confidence_intervals.py`) for paired base vs. fine-tuned `LFM2.5-350M` scoring on clinical accuracy, 2025/2026 guideline currency, completeness/clarity, and out-of-scope refusal precision.
