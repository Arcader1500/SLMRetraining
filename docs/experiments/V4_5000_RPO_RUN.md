# V4-5000 Surgical Hard-Negative RPO Post-Training (Rounds 1 & 2)

- **Date:** 2026-11-24 – 2026-11-25
- **Base checkpoint:** `V4-5000` SFT (`0d520299c998a045`, `google/gemma-3-270m-it` + LoRA `r=16, alpha=32`, `checkpoint-1875`)
- **Hardware / stack:** Colab **NVIDIA L4**, `bfloat16`, `trl==1.18.2` (`DPOTrainer` / `DPOConfig`), `vLLM` for fast generation
- **Eval set:** Same 100 frozen validation cases (`a331a668a35210b00a75026a9f8be9eecc8fd2532e3eb4a33a181c2d0d6167be`), `gen_rp=1.00_fb1.08`

---

## 1. Motivation & Pipeline

Following [V4_5000_TARGETED_MISSES_AUDIT.md](V4_5000_TARGETED_MISSES_AUDIT.md) (`6/9` misses driven by relation/attribute misbinding, over-broadcasting, timeline shifts, and polarity flips), we built a 3-script RPO pipeline:

1. [scripts/generate_rpo_programmatic.py](../../scripts/generate_rpo_programmatic.py) — Exports the `1,500` densest `V4-5000` training prompts (`dense_train_prompts_1500.jsonl`) and generates `1,300` minimal-edit programmatic negative pairs (`325` each of `timeline_swap`, `over_broadcast`, `polarity_flip`, `section_role_swap`).
2. [scripts/colab_generate_onpolicy.py](../../scripts/colab_generate_onpolicy.py) — Merges the `V4-5000` LoRA adapter (`merge_and_unload()`) and runs `vLLM` (`bfloat16`, `max_new_tokens=1024`, `temperature=0.0`) over the `1,500` dense training notes (`1,472/1,500` valid JSON, `28` invalid JSON dropped).
3. [scripts/filter_and_train_rpo.py](../../scripts/filter_and_train_rpo.py) — Deterministically scores the valid-JSON on-policy outputs against `V4-5000` ground truth (no LLM judge needed: ranks by over-broadcasting, numeric/date mismatches, and `1 - F1`), selects the top `700` hard negatives, merges with the `1,300` programmatic pairs (`2,000` total), and trains RPO (`DPO + SFT`).

---

## 2. Round 1 vs. Round 2 Configurations

| Setting | Round 1 (`rpo_v4_5000`) | Round 2 (`rpo_v4_5000_r2`) |
| --- | --- | --- |
| **Dataset** | `rpo_pairs.jsonl` (`2,000` pairs: `1,300` dense programmatic + `700` on-policy) | `rpo_pairs_r2.jsonl` (`2,000` pairs: 70/30 dense/mid-density programmatic, rebalanced `reaction to treatment` `zero->nonzero=0`, on-policy filtered to `\|len_w - len_l\| / len_w <= 0.15` from `1,027` candidates) |
| **Loss (`trl 1.18.2`)** | `loss_type=["sigmoid", "sft"]`, `loss_weights=[1.0, 0.75]` | `loss_type=["sigmoid", "sft"]`, `loss_weights=[1.0, 0.15]`, `ld_alpha=0.2` |
| **Schedule** | `beta=0.1`, `lr=5e-6` cosine, `1` epoch (`125` steps), batch `2 × 8` | Same (`125` steps) |
| **Train runtime** | `763 s` (~12.7 min) | `750.7 s` (~12.5 min) |
| **Final train loss** | `0.75` | `0.5897` |
| **`rewards/chosen` / `rejected`** | `+0.6829` / `-0.07262` | `-0.7928` / **`-1.488`** |
| **`rewards/margins` / `accuracies`** | `+0.7555` / `0.7125` | `+0.6957` / **`0.8125`** |
| **`mean_token_accuracy`** | `0.9193` | `0.9228` |

---

## 3. 100-Case Frozen Validation Results (`gen_rp=1.00_fb1.08`)

| Metric (100 frozen cases) | `V4-5000 SFT` | `RPO Round 1` | `RPO Round 2` | Round 2 Gate |
| --- | ---: | ---: | ---: | --- |
| Raw-valid JSON | `98/100` | **`99/100`** | `98/100` | — |
| Allowed schema valid | **`97/100`** | **`97/100`** | `93/100` | `>= 97/100` (Missed) |
| Exact key match | **`13/100`** | **`13/100`** | `10/100` | — |
| Reached 2,048-token budget | `1/100` | `1/100` | `1/100` | — |
| Mean generated tokens | **`500.16`** | `565.12` | `581.79` | `480–525` (Missed) |
| Generated values (vs. `3,856` ref) | `4,044` | `4,463` | `4,422` | — |
| Matched values | **`1,636`** | `1,594` | `1,522` | — |
| Mean strict value precision / recall | `0.3979` / `0.4157` | `0.3519` / `0.4106` | `0.3332` / `0.3936` | — |
| **Mean strict value F1** | **`40.17%`** | `37.47%` | `35.61%` | `>= 40.17%` (Missed) |
| Mean soft value precision / recall | `0.5463` / `0.5738` | `0.5004` / **`0.5844`** | `0.4805` / `0.5682` | — |
| **Mean soft value F1** | **`55.27%`** | `53.29%` | `51.33%` | `>= 55.27%` (Missed) |
| `treatments.reaction to treatment` | `205` | `107` | `120` | `170–210` (Missed) |
| `Broadcast >= 2` instances | `53` | **`32`** | `37` | — |

---

## 4. Key Takeaways & Gate Decision

1. **Both RPO rounds cut over-broadcasting (`53 → 32` in R1, `37` in R2)**, confirming that preference pairs reach the binding-repetition failure mode.
2. **However, both rounds traded away precision and length calibration:**
   - Round 1's `0.75` SFT weight on dense notes caused array-item over-extraction (`+419` extra values across `symptoms` `+97`, `diagnosis tests` `+73`, `treatments` `+61`, `medical examinations` `+46`, `surgeries` `+40`) while suppressing `treatments.reaction to treatment` (`205 → 107`).
   - Round 2 fixed `rewards/rejected` (`-0.0726 → -1.488`) and `rewards/accuracies` (`0.7125 → 0.8125`), and partially recovered `reaction to treatment` (`107 → 120`), but lowering the SFT anchor to `0.15` dropped schema validity (`97 → 93/100`) and still pushed mean length up (`581.79` tokens) and strict F1 down (`35.61%`).
3. **`gemini-4-hydrogen` skipped:** Because neither round cleared the deterministic stop/go gate, no `gemini-4-hydrogen` batch evaluation was run.
4. **Next recommended lever:** **Full Fine-Tuning (`270M` all weights)** on `V4-5000` (`0d520299c998a045`) to unfreeze the 3 global attention layers beyond `r=16` LoRA, paired with constrained JSON decoding (`xgrammar` / `llguidance`) — or scaling to a `0.6B–1B` base model.

---

## 5. Saved Artifacts

- **Datasets & prompts:** [prepared_clinical_dataset/rpo_v4_5000/](../../prepared_clinical_dataset/rpo_v4_5000/) (`dense_train_prompts_1500.jsonl`, `onpolicy_raw_1500.jsonl`, `programmatic_pairs_1300.jsonl`, `rpo_pairs.jsonl`, `rpo_pairs_r2.jsonl`)
- **Round 1 adapter & eval:** [results_v4_5000/rpo_v4_5000/adapter/](../../results_v4_5000/rpo_v4_5000/adapter/), [results_v4_5000/rpo_v4_5000/eval_100/aggregate.json](../../results_v4_5000/rpo_v4_5000/eval_100/aggregate.json)
- **Round 2 adapter & eval:** [results_v4_5000/rpo_v4_5000_r2/adapter/](../../results_v4_5000/rpo_v4_5000_r2/adapter/), [results_v4_5000/rpo_v4_5000_r2/eval_100/aggregate.json](../../results_v4_5000/rpo_v4_5000_r2/eval_100/aggregate.json)
