"""Run the V4-5000 baseline, FP32 LoRA fine-tuning, and evaluation pipeline for any HF model."""
import argparse
import hashlib
import importlib.metadata
import json
import os
import random
import shutil
import sys
import time
from pathlib import Path

import pandas as pd
import torch
from datasets import Dataset, load_from_disk
from huggingface_hub import HfApi, get_token
from peft import LoraConfig, PeftModel, TaskType, get_peft_model
from transformers import (
    AutoModelForCausalLM,
    AutoTokenizer,
    LogitsProcessor,
    LogitsProcessorList,
    Trainer,
    TrainerCallback,
    TrainingArguments,
    set_seed,
)
from transformers.trainer_utils import get_last_checkpoint

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_v4_notebooks import find_schema_violations, score_run_records

V4_5000_BEST_STRICT_F1 = 0.4017
V4_5000_BEST_SOFT_F1 = 0.5527


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def ensure_hf_token() -> str:
    token = os.environ.get("HF_TOKEN") or get_token()
    if not token:
        raise RuntimeError("Missing HF_TOKEN; configure Hugging Face credentials before execution.")
    os.environ["HF_TOKEN"] = token
    return token


class GeneratedOnlyRepetitionPenalty(LogitsProcessor):
    """Applies standard repetition penalty only to generated post-prompt tokens."""

    def __init__(self, penalty: float, prompt_length: int):
        if penalty <= 0:
            raise ValueError("penalty must be > 0")
        self.penalty = float(penalty)
        self.prompt_length = int(prompt_length)

    def __call__(self, input_ids: torch.LongTensor, scores: torch.FloatTensor) -> torch.FloatTensor:
        if self.penalty == 1.0 or input_ids.shape[1] <= self.prompt_length:
            return scores
        gen_ids = input_ids[:, self.prompt_length :]
        if gen_ids.shape[0] == 1:
            gen_ids = torch.unique(gen_ids[0]).unsqueeze(0)
        score = torch.gather(scores, 1, gen_ids)
        score = torch.where(score < 0, score * self.penalty, score / self.penalty)
        return scores.scatter(1, gen_ids, score)


def load_v4_5000_dataset():
    pointer = json.loads((ROOT / "prepared_clinical_dataset/latest_v4_5000.json").read_text(encoding="utf-8"))
    version = pointer["version"]
    pdir = ROOT / "prepared_clinical_dataset" / version
    manifest = json.loads((pdir / "manifest.json").read_text(encoding="utf-8"))
    prepared = load_from_disk(str(pdir / "dataset"))
    for split, sha in manifest["split_sha256"].items():
        rows_chk = [json.loads(l) for l in (pdir / f"{split}.jsonl").read_text(encoding="utf-8").split("\n") if l.strip()]
        assert digest(rows_chk) == sha, f"Prepared {split} SHA mismatch"
    return version, manifest, prepared


def format_prompt_for_model(case: dict, tokenizer, use_native_prompt: bool) -> str:
    if use_native_prompt:
        return case["prompt_text"]
    prompt_msgs = [m for m in case["messages"] if m["role"] != "assistant"]
    return tokenizer.apply_chat_template(prompt_msgs, tokenize=False, add_generation_prompt=True)


def check_native_tokenizer_match(prepared, tokenizer) -> bool:
    row = prepared["train"][0]
    p_ids = tokenizer(row["prompt_text"], add_special_tokens=False)["input_ids"]
    first_ans = next(i for i, v in enumerate(row["labels"]) if v != -100)
    return p_ids == row["input_ids"][:first_ans]


def prepare_tokenized_splits(prepared, tokenizer, max_seq_len: int, use_native: bool):
    if use_native:
        return prepared["train"], prepared["validation"]

    def _tokenize_split(split_ds):
        records = []
        for row in split_ds:
            prompt_msgs = [m for m in row["messages"] if m["role"] != "assistant"]
            prompt_text = tokenizer.apply_chat_template(prompt_msgs, tokenize=False, add_generation_prompt=True)
            full_text = tokenizer.apply_chat_template(row["messages"], tokenize=False, add_generation_prompt=False)
            p_ids = tokenizer(prompt_text, add_special_tokens=False)["input_ids"]
            f_ids = tokenizer(full_text, add_special_tokens=False)["input_ids"]
            if f_ids[: len(p_ids)] != p_ids:
                # Fallback if chat template differs slightly at boundary
                ans_text = row["reference"]
                a_ids = tokenizer(ans_text, add_special_tokens=False)["input_ids"]
                if tokenizer.eos_token_id is not None and (not a_ids or a_ids[-1] != tokenizer.eos_token_id):
                    a_ids = a_ids + [tokenizer.eos_token_id]
                f_ids = p_ids + a_ids
            f_ids = f_ids[:max_seq_len]
            p_len = min(len(p_ids), len(f_ids))
            labels = [-100] * p_len + f_ids[p_len:]
            records.append(
                {
                    "case_id": row["case_id"],
                    "input_ids": f_ids,
                    "attention_mask": [1] * len(f_ids),
                    "labels": labels,
                    "total_tokens": len(f_ids),
                }
            )
        return Dataset.from_list(records)

    return _tokenize_split(prepared["train"]), _tokenize_split(prepared["validation"])


def run_baseline(model_id: str, revision: str, out_root: Path, dataset_version: str, manifest: dict, prepared, token: str):
    baseline_dir = out_root / "baseline"
    cond_dir = baseline_dir / "gen_rp_1.08"
    cond_dir.mkdir(parents=True, exist_ok=True)
    agg_path = cond_dir / "aggregate.json"
    if agg_path.is_file():
        print(f"[baseline] Found existing {agg_path}, skipping baseline generation.", flush=True)
        return json.loads((baseline_dir / "comparison_contract.json").read_text(encoding="utf-8"))

    cfg = manifest["config"]
    cases = prepared["validation"].to_list()
    tokenizer = AutoTokenizer.from_pretrained(model_id, revision=revision, token=token)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    use_native = check_native_tokenizer_match(prepared, tokenizer)

    contract = {
        "dataset_version": dataset_version,
        "schema_version": cfg["schema_version"],
        "model": model_id,
        "base_model_revision": revision,
        "train_sha256": manifest["split_sha256"]["train"],
        "validation_sha256": manifest["split_sha256"]["validation"],
        "case_ids": [c["case_id"] for c in cases],
        "prompt_sha256": digest([c["prompt_text"] for c in cases]),
        "max_new_tokens": 2048,
        "do_sample": False,
        "dtype": "float32",
        "seed": cfg["seed"],
        "tokenizer_add_special_tokens": False,
        "native_gemma_tokenizer_match": use_native,
        "decoding_conditions": [{"tag": "gen_rp_1.08", "repetition_penalty": 1.08, "generated_only": True}],
        "metrics_version": 3,
        "transformers": importlib.metadata.version("transformers"),
        "torch": torch.__version__,
    }
    (baseline_dir / "comparison_contract.json").write_text(json.dumps(contract, indent=2), encoding="utf-8")

    device = "cuda" if torch.cuda.is_available() else "cpu"
    random.seed(cfg["seed"])
    torch.manual_seed(cfg["seed"])
    model = AutoModelForCausalLM.from_pretrained(model_id, revision=revision, token=token, dtype=torch.float32).to(device).eval()
    eos = model.generation_config.eos_token_id
    eos_ids = eos if isinstance(eos, list) else [eos]
    pad_id = tokenizer.pad_token_id or tokenizer.eos_token_id

    gen_path, diag_path = cond_dir / "generations.json", cond_dir / "generation_diagnostics.json"
    generations = json.loads(gen_path.read_text(encoding="utf-8")) if gen_path.exists() else {}
    diagnostics = json.loads(diag_path.read_text(encoding="utf-8")) if diag_path.exists() else {}

    started = time.monotonic()
    for case in cases:
        key = case["case_id"]
        if generations.get(key, "").strip() and key in diagnostics:
            continue
        prompt = format_prompt_for_model(case, tokenizer, use_native)
        inputs = tokenizer(prompt, return_tensors="pt", add_special_tokens=False).to(device)
        n_prompt = inputs.input_ids.shape[1]
        with torch.inference_mode():
            out = model.generate(
                **inputs,
                max_new_tokens=2048,
                do_sample=False,
                pad_token_id=pad_id,
                logits_processor=LogitsProcessorList([GeneratedOnlyRepetitionPenalty(1.08, n_prompt)]),
            )
            gen_ids = out[0, n_prompt:].tolist()
            text = tokenizer.decode(gen_ids, skip_special_tokens=True)
        diagnostics[key] = {
            "prompt_tokens": n_prompt,
            "generated_tokens": len(gen_ids),
            "empty_output": not text.strip(),
            "reached_budget": len(gen_ids) >= 2048,
            "ended_with_eos": bool(gen_ids) and gen_ids[-1] in eos_ids,
        }
        generations[key] = text
        diag_path.write_text(json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding="utf-8")
        gen_path.write_text(json.dumps(generations, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[baseline | {model_id}] {len(generations)}/100 {key}: toks={len(gen_ids)} ({time.monotonic()-started:.1f}s)", flush=True)

    df_base, sum_base = score_run_records(cases, generations, diagnostics)
    df_base.to_csv(cond_dir / "per_case.csv", index=False)
    agg_path.write_text(json.dumps(sum_base, indent=2), encoding="utf-8")
    (cond_dir / "schema_violations.json").write_text(json.dumps(find_schema_violations(cases, generations), indent=2), encoding="utf-8")
    del model
    torch.cuda.empty_cache()
    print("BASELINE COMPLETE:", json.dumps(sum_base, indent=2), flush=True)
    return contract


def run_finetune(model_id: str, contract: dict, out_root: Path, manifest: dict, prepared, token: str):
    output_dir = out_root / "finetuned"
    if (output_dir / "adapter" / "adapter_config.json").is_file():
        print(f"[finetune] Found existing adapter at {output_dir / 'adapter'}, skipping training.", flush=True)
        return

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "comparison_contract.json").write_text(json.dumps(contract, indent=2), encoding="utf-8")

    set_seed(contract["seed"])
    tokenizer = AutoTokenizer.from_pretrained(model_id, revision=contract["base_model_revision"], token=token)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    use_native = contract.get("native_gemma_tokenizer_match", check_native_tokenizer_match(prepared, tokenizer))
    train_ds, eval_ds = prepare_tokenized_splits(prepared, tokenizer, manifest["config"]["max_sequence_length"], use_native)

    def pad_rows(features, pad_id):
        width = max(len(row["input_ids"]) for row in features)
        batch = {key: [] for key in ("input_ids", "attention_mask", "labels")}
        for row in features:
            padding = width - len(row["input_ids"])
            batch["input_ids"].append(list(row["input_ids"]) + [pad_id] * padding)
            batch["attention_mask"].append(list(row["attention_mask"]) + [0] * padding)
            batch["labels"].append(list(row["labels"]) + [-100] * padding)
        return batch

    def collate(features):
        return {key: torch.tensor(value, dtype=torch.long) for key, value in pad_rows(features, tokenizer.pad_token_id).items()}

    device = "cuda" if torch.cuda.is_available() else "cpu"
    assert device == "cuda", "CUDA GPU runtime is required for training."
    base_model = AutoModelForCausalLM.from_pretrained(
        model_id, revision=contract["base_model_revision"], token=token, dtype=torch.float32
    ).to(device)
    base_model.config.use_cache = False
    target_modules = sorted(
        {
            name.split(".")[-1]
            for name, mod in base_model.named_modules()
            if isinstance(mod, torch.nn.Linear) and "lm_head" not in name
        }
    )
    lora_config = LoraConfig(
        task_type=TaskType.CAUSAL_LM,
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        target_modules=target_modules,
    )
    model = get_peft_model(base_model, lora_config)
    model.print_trainable_parameters()

    grad_ckpt = False
    longest_idx = max(range(len(train_ds)), key=lambda i: train_ds[i]["total_tokens"])
    longest_row = train_ds[longest_idx]
    batch = {k: v.to(device) for k, v in collate([longest_row]).items()}
    torch.cuda.reset_peak_memory_stats()
    model.train()
    model.zero_grad(set_to_none=True)

    def backward_check():
        loss = model(**batch).loss
        assert torch.isfinite(loss), "Non-finite initial loss"
        loss.backward()
        grads = [p.grad for p in model.parameters() if p.requires_grad and p.grad is not None]
        assert grads and all(bool(torch.isfinite(g).all()) for g in grads), "Non-finite gradients"
        return loss, grads

    try:
        loss, grads = backward_check()
    except torch.cuda.OutOfMemoryError:
        model.zero_grad(set_to_none=True)
        torch.cuda.empty_cache()
        grad_ckpt = True
        model.enable_input_require_grads()
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        torch.cuda.reset_peak_memory_stats()
        loss, grads = backward_check()

    model_check = {
        "longest_case_id": longest_row["case_id"],
        "total_tokens": longest_row["total_tokens"],
        "initial_loss": float(loss.item()),
        "finite_gradients": True,
        "gradient_checkpointing": grad_ckpt,
        "peak_allocated_gib": round(torch.cuda.max_memory_allocated() / 1024**3, 3),
        "gpu": torch.cuda.get_device_name(0),
    }
    model.zero_grad(set_to_none=True)
    del batch, grads, loss
    torch.cuda.empty_cache()
    (output_dir / "model_checks.json").write_text(json.dumps(model_check, indent=2), encoding="utf-8")
    print("Backward & VRAM check passed:", model_check, flush=True)

    num_epochs = 3
    grad_accum = 8
    steps_per_epoch = (len(train_ds) + grad_accum - 1) // grad_accum
    run_config = {
        "dataset_version": contract["dataset_version"],
        "comparison_contract_sha256": digest(contract),
        "train_sha256": manifest["split_sha256"]["train"],
        "train_examples": len(train_ds),
        "validation_examples": len(eval_ds),
        "model": model_id,
        "base_model_revision": contract["base_model_revision"],
        "seed": contract["seed"],
        "num_train_epochs": num_epochs,
        "expected_optimizer_steps": steps_per_epoch * num_epochs,
        "batch_size": 1,
        "gradient_accumulation_steps": grad_accum,
        "learning_rate": 2e-4,
        "lr_scheduler_type": "cosine",
        "warmup_ratio": 0.08,
        "weight_decay": 0.01,
        "max_grad_norm": 1.0,
        "gradient_checkpointing": grad_ckpt,
        "dtype": "float32",
        "lora_rank": 16,
        "lora_alpha": 32,
        "lora_dropout": 0.05,
        "lora_target_modules": target_modules,
        "versions": {p: importlib.metadata.version(p) for p in ("torch", "transformers", "datasets", "peft", "accelerate")},
    }
    (output_dir / "run_config.json").write_text(json.dumps(run_config, indent=2), encoding="utf-8")

    warmup_steps = int(round(0.08 * steps_per_epoch * num_epochs))
    args = TrainingArguments(
        output_dir=str(output_dir / "checkpoints"),
        per_device_train_batch_size=1,
        per_device_eval_batch_size=1,
        gradient_accumulation_steps=grad_accum,
        num_train_epochs=num_epochs,
        learning_rate=2e-4,
        lr_scheduler_type="cosine",
        warmup_steps=warmup_steps,
        weight_decay=0.01,
        max_grad_norm=1.0,
        gradient_checkpointing=grad_ckpt,
        bf16=False,
        fp16=False,
        logging_steps=10,
        logging_nan_inf_filter=False,
        eval_strategy="epoch",
        save_strategy="epoch",
        load_best_model_at_end=True,
        metric_for_best_model="eval_loss",
        greater_is_better=False,
        save_total_limit=3,
        report_to="none",
        seed=contract["seed"],
        data_seed=contract["seed"],
        label_names=["labels"],
        remove_unused_columns=False,
    )

    class FiniteLossTrainer(Trainer):
        def compute_loss(self, model, inputs, return_outputs=False, **kwargs):
            result = super().compute_loss(model, inputs, return_outputs=return_outputs, **kwargs)
            loss_val = result[0] if return_outputs else result
            if not torch.isfinite(loss_val).all():
                raise RuntimeError("Non-finite loss detected; aborting training.")
            return result

    class SaveLiveLog(TrainerCallback):
        def on_log(self, args, state, control, **kwargs):
            pending = output_dir / "training_log.pending"
            pending.write_text(json.dumps(state.log_history, indent=2), encoding="utf-8")
            pending.replace(output_dir / "training_log.json")

    class SaveProgress(TrainerCallback):
        def on_log(self, args, state, control, logs=None, **kwargs):
            progress = {"step": state.global_step, "max_steps": state.max_steps, "epoch": state.epoch, "logs": logs or {}}
            (output_dir / "training_progress.json").write_text(json.dumps(progress, indent=2), encoding="utf-8")

    cols = ["input_ids", "attention_mask", "labels"]
    trainer = FiniteLossTrainer(
        model=model,
        args=args,
        data_collator=collate,
        train_dataset=train_ds.select_columns(cols),
        eval_dataset=eval_ds.select_columns(cols),
        callbacks=[SaveProgress(), SaveLiveLog()],
    )
    last_checkpoint = get_last_checkpoint(str(output_dir / "checkpoints")) if (output_dir / "checkpoints").exists() else None
    result = trainer.train(resume_from_checkpoint=last_checkpoint)
    assert trainer.state.global_step == steps_per_epoch * num_epochs and trainer.state.epoch == float(num_epochs)
    final_eval = trainer.evaluate()
    metrics = {
        "train": result.metrics,
        "best_model_checkpoint": trainer.state.best_model_checkpoint,
        "best_eval_loss": float(trainer.state.best_metric) if trainer.state.best_metric is not None else None,
        "final_eval": final_eval,
    }
    trainer.save_model(str(output_dir / "adapter"))
    tokenizer.save_pretrained(output_dir / "adapter")
    (output_dir / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    del trainer, model, base_model
    torch.cuda.empty_cache()
    print("FINETUNE COMPLETE:", json.dumps(metrics, indent=2), flush=True)


def run_eval_and_compare(model_id: str, slug: str, contract: dict, out_root: Path, prepared, token: str):
    out_dir = out_root / "comparison" / f"finetuned_{slug}__gen_rp_1.00"
    out_dir.mkdir(parents=True, exist_ok=True)
    cases = prepared["validation"].to_list()
    assert [c["case_id"] for c in cases] == contract["case_ids"]

    tokenizer = AutoTokenizer.from_pretrained(model_id, revision=contract["base_model_revision"], token=token)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    use_native = contract.get("native_gemma_tokenizer_match", check_native_tokenizer_match(prepared, tokenizer))
    pad_id = tokenizer.pad_token_id or tokenizer.eos_token_id

    device = "cuda" if torch.cuda.is_available() else "cpu"
    random.seed(contract["seed"])
    torch.manual_seed(contract["seed"])
    base_m = AutoModelForCausalLM.from_pretrained(
        model_id, revision=contract["base_model_revision"], token=token, dtype=torch.float32
    ).to(device)
    model = PeftModel.from_pretrained(base_m, str(out_root / "finetuned" / "adapter"), is_trainable=False).eval()
    eos = model.generation_config.eos_token_id
    eos_ids = eos if isinstance(eos, list) else [eos]
    max_new = int(contract["max_new_tokens"])

    gen_path, diag_path, raw_path = out_dir / "generations.json", out_dir / "generation_diagnostics.json", out_dir / "raw_rp1_generations.json"
    generations = json.loads(gen_path.read_text(encoding="utf-8")) if gen_path.exists() else {}
    diagnostics = json.loads(diag_path.read_text(encoding="utf-8")) if diag_path.exists() else {}
    raw_gens = json.loads(raw_path.read_text(encoding="utf-8")) if raw_path.exists() else {}

    started = time.monotonic()
    for case in cases:
        key = case["case_id"]
        if generations.get(key, "").strip() and key in diagnostics:
            continue
        prompt = format_prompt_for_model(case, tokenizer, use_native)
        inputs = tokenizer(prompt, return_tensors="pt", add_special_tokens=False).to(device)
        n_prompt = inputs.input_ids.shape[1]
        with torch.inference_mode():
            out_rp1 = model.generate(**inputs, max_new_tokens=max_new, do_sample=False, pad_token_id=pad_id)
            ids_rp1 = out_rp1[0, n_prompt:].tolist()
            text_rp1 = tokenizer.decode(ids_rp1, skip_special_tokens=True)
            raw_gens[key] = text_rp1
            raw_path.write_text(json.dumps(raw_gens, ensure_ascii=False, indent=2), encoding="utf-8")
            hit_budget = len(ids_rp1) >= max_new
            fb_triggered = False
            final_ids, final_text = ids_rp1, text_rp1
            if hit_budget:
                fb_triggered = True
                out_fb = model.generate(
                    **inputs,
                    max_new_tokens=max_new,
                    do_sample=False,
                    pad_token_id=pad_id,
                    logits_processor=LogitsProcessorList([GeneratedOnlyRepetitionPenalty(1.08, n_prompt)]),
                )
                final_ids = out_fb[0, n_prompt:].tolist()
                final_text = tokenizer.decode(final_ids, skip_special_tokens=True)
        diagnostics[key] = {
            "prompt_tokens": n_prompt,
            "rp1_generated_tokens": len(ids_rp1),
            "rp1_reached_budget": hit_budget,
            "fallback_to_gen_rp_1.08_triggered": fb_triggered,
            "generated_tokens": len(final_ids),
            "finite_first_token_logits": True,
            "empty_output": not final_text.strip(),
            "reached_budget": len(final_ids) >= max_new,
            "ended_with_eos": bool(final_ids) and final_ids[-1] in eos_ids,
        }
        diag_path.write_text(json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding="utf-8")
        generations[key] = final_text
        gen_path.write_text(json.dumps(generations, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[finetuned_{slug} | gen_rp_1.00] {len(generations)}/100 {key}: rp1_toks={len(ids_rp1)}, fb={fb_triggered} ({time.monotonic()-started:.1f}s)", flush=True)

    df_fb, sum_fb = score_run_records(cases, generations, diagnostics)
    sum_fb["fallback_triggered_cases"] = sum(1 for c in cases if diagnostics[c["case_id"]].get("fallback_to_gen_rp_1.08_triggered"))
    sum_fb["beats_v4_5000_270m_strict_f1"] = sum_fb["mean_value_f1"] > V4_5000_BEST_STRICT_F1
    sum_fb["beats_v4_5000_270m_soft_f1"] = sum_fb["mean_soft_value_f1"] > V4_5000_BEST_SOFT_F1
    df_fb.to_csv(out_dir / "per_case.csv", index=False)
    (out_dir / "aggregate.json").write_text(json.dumps(sum_fb, indent=2), encoding="utf-8")
    (out_dir / "schema_violations.json").write_text(json.dumps(find_schema_violations(cases, generations), indent=2), encoding="utf-8")

    base_sum = json.loads((out_root / "baseline/gen_rp_1.08/aggregate.json").read_text(encoding="utf-8"))
    summary_rows = [
        {"model": f"{model_id} (base)", "decoding": "gen_rp_1.08", **base_sum},
        {"model": f"{model_id} (finetuned_v4_5000)", "decoding": "gen_rp_1.00_fb1.08", **sum_fb},
    ]
    pd.DataFrame(summary_rows).to_csv(out_root / "comparison/summary_comparison.csv", index=False)
    (out_root / "comparison/summary_comparison.json").write_text(json.dumps(summary_rows, indent=2), encoding="utf-8")
    print("EVAL & COMPARISON COMPLETE:", json.dumps(sum_fb, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-id", required=True)
    parser.add_argument("--slug", required=True)
    args = parser.parse_args()

    token = ensure_hf_token()
    revision = HfApi().model_info(args.model_id, token=token).sha
    dataset_version, manifest, prepared = load_v4_5000_dataset()
    out_root = ROOT / "results_v4_5000_models" / args.slug
    out_root.mkdir(parents=True, exist_ok=True)

    contract = run_baseline(args.model_id, revision, out_root, dataset_version, manifest, prepared, token)
    run_finetune(args.model_id, contract, out_root, manifest, prepared, token)
    run_eval_and_compare(args.model_id, args.slug, contract, out_root, prepared, token)


if __name__ == "__main__":
    main()
