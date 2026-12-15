"""Full fine-tuning of LiquidAI/LFM2.5-350M on distilled Diabetes Q&A pairs.

Generates baseline predictions on the 200 held-out eval cases, runs full
fine-tuning in bfloat16 with assistant-only loss masking and a 5% internal
dev split for best-checkpoint selection, then generates fine-tuned predictions
and writes a paired JSONL file for static and DeepEval GEval evaluation.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path

import torch
from datasets import Dataset
from transformers import AutoModelForCausalLM, AutoTokenizer, Trainer, TrainingArguments

SYSTEM_PROMPT = (
    "You are a specialized Diabetes medical assistant. Answer diabetes questions accurately "
    "and concisely based on current clinical standards. Politely refuse non-diabetes medical "
    "questions and personalized insulin dosing calculations."
)


def load_jsonl(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def generate_batched(model, tok, rows: list[dict], batch_size: int = 16, max_new_tokens: int = 220) -> list[str]:
    model.eval()
    orig_side = tok.padding_side
    tok.padding_side = "left"
    preds: list[str] = []

    for start in range(0, len(rows), batch_size):
        batch = rows[start : start + batch_size]
        prompts = [
            tok.apply_chat_template(
                [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": r["question"]},
                ],
                tokenize=False,
                add_generation_prompt=True,
            )
            for r in batch
        ]
        inputs = tok(prompts, return_tensors="pt", padding=True).to(model.device)
        prompt_len = inputs["input_ids"].shape[1]
        with torch.no_grad():
            out = model.generate(
                **inputs,
                max_new_tokens=max_new_tokens,
                do_sample=False,
                pad_token_id=tok.pad_token_id,
                eos_token_id=tok.eos_token_id,
            )
        for seq in out:
            preds.append(tok.decode(seq[prompt_len:], skip_special_tokens=True).strip())

    tok.padding_side = orig_side
    return preds


def tokenize_row(r: dict, tok, max_len: int = 512) -> dict:
    prompt_msgs = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": r["question"]},
    ]
    full_msgs = prompt_msgs + [{"role": "assistant", "content": r["answer"]}]
    prompt_text = tok.apply_chat_template(prompt_msgs, tokenize=False, add_generation_prompt=True)
    full_text = tok.apply_chat_template(full_msgs, tokenize=False, add_generation_prompt=False)
    prompt_ids = tok.encode(prompt_text, add_special_tokens=False)
    full_ids = tok.encode(full_text, add_special_tokens=False)
    if full_ids[-1] != tok.eos_token_id:
        full_ids = full_ids + [tok.eos_token_id]
    labels = [-100] * len(prompt_ids) + full_ids[len(prompt_ids) :]
    return {
        "input_ids": full_ids[:max_len],
        "attention_mask": [1] * len(full_ids[:max_len]),
        "labels": labels[:max_len],
    }


def make_collator(pad_token_id: int):
    def collate(features: list[dict]) -> dict:
        max_len = max(len(f["input_ids"]) for f in features)
        batch = {"input_ids": [], "attention_mask": [], "labels": []}
        for f in features:
            pad_n = max_len - len(f["input_ids"])
            batch["input_ids"].append(f["input_ids"] + [pad_token_id] * pad_n)
            batch["attention_mask"].append(f["attention_mask"] + [0] * pad_n)
            batch["labels"].append(f["labels"] + [-100] * pad_n)
        return {k: torch.tensor(v, dtype=torch.long) for k, v in batch.items()}

    return collate


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--train-path", type=Path, default=Path("/content/train.jsonl"))
    parser.add_argument("--eval-path", type=Path, default=Path("/content/eval.jsonl"))
    parser.add_argument("--out-dir", type=Path, default=Path("/content/lfm25_run"))
    parser.add_argument("--model-id", default="LiquidAI/LFM2.5-350M")
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--lr", type=float, default=2e-5)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--grad-accum", type=int, default=4)
    parser.add_argument("--eval-batch-size", type=int, default=16)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    train_rows = load_jsonl(args.train_path)
    eval_rows = load_jsonl(args.eval_path)
    print(f"Loaded train={len(train_rows)}, held-out eval={len(eval_rows)}", flush=True)

    tok = AutoTokenizer.from_pretrained(args.model_id)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token

    t0 = time.time()
    model = AutoModelForCausalLM.from_pretrained(args.model_id, dtype=torch.bfloat16, device_map="auto")
    print(f"Loaded {args.model_id} in {time.time()-t0:.1f}s | GPU mem: {torch.cuda.memory_allocated()/1e9:.2f} GB", flush=True)

    # 1. Baseline predictions
    t1 = time.time()
    base_preds = generate_batched(model, tok, eval_rows, batch_size=args.eval_batch_size)
    dt_base = time.time() - t1
    print(f"Generated {len(base_preds)} baseline predictions in {dt_base:.1f}s", flush=True)

    # 2. Prepare 95/5 train/dev split for best-checkpoint selection
    rng = random.Random(args.seed)
    shuffled = list(train_rows)
    rng.shuffle(shuffled)
    dev_n = max(1, int(0.05 * len(shuffled)))
    dev_rows = shuffled[:dev_n]
    fit_rows = shuffled[dev_n:]

    fit_ds = Dataset.from_list([tokenize_row(r, tok) for r in fit_rows])
    dev_ds = Dataset.from_list([tokenize_row(r, tok) for r in dev_rows])
    print(f"Tokenized fit={len(fit_ds)}, internal dev={len(dev_ds)}", flush=True)

    # 3. Full fine-tuning
    ckpt_dir = args.out_dir / "checkpoints"
    model.train()
    train_args = TrainingArguments(
        output_dir=str(ckpt_dir),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        lr_scheduler_type="cosine",
        warmup_steps=16,
        weight_decay=0.01,
        bf16=True,
        logging_steps=25,
        eval_strategy="epoch",
        save_strategy="epoch",
        save_total_limit=1,
        load_best_model_at_end=True,
        metric_for_best_model="eval_loss",
        greater_is_better=False,
        report_to="none",
        seed=args.seed,
    )
    trainer = Trainer(
        model=model,
        args=train_args,
        train_dataset=fit_ds,
        eval_dataset=dev_ds,
        data_collator=make_collator(tok.pad_token_id),
    )
    t2 = time.time()
    train_out = trainer.train()
    dt_train = time.time() - t2
    print(f"Training done in {dt_train:.1f}s | train_loss={train_out.training_loss:.4f}", flush=True)

    best_dir = args.out_dir / "best_model"
    trainer.save_model(str(best_dir))
    tok.save_pretrained(str(best_dir))

    # 4. Fine-tuned predictions on the 200 held-out eval cases
    t3 = time.time()
    ft_preds = generate_batched(model, tok, eval_rows, batch_size=args.eval_batch_size)
    dt_ft = time.time() - t3
    print(f"Generated {len(ft_preds)} fine-tuned predictions in {dt_ft:.1f}s", flush=True)

    paired_path = args.out_dir / "eval_paired.jsonl"
    with paired_path.open("w", encoding="utf-8") as f:
        for r, bp, fp in zip(eval_rows, base_preds, ft_preds):
            f.write(
                json.dumps(
                    {
                        "item_id": r["item_id"],
                        "kind": r["kind"],
                        "style": r["style"],
                        "focus": r["focus"],
                        "question": r["question"],
                        "expected": r["answer"],
                        "baseline": bp,
                        "finetuned": fp,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )

    summary = {
        "model_id": args.model_id,
        "train_rows": len(train_rows),
        "fit_rows": len(fit_rows),
        "dev_rows": len(dev_rows),
        "eval_rows": len(eval_rows),
        "epochs": args.epochs,
        "lr": args.lr,
        "effective_batch_size": args.batch_size * args.grad_accum,
        "global_step": train_out.global_step,
        "training_loss": round(float(train_out.training_loss), 4),
        "best_model_checkpoint": trainer.state.best_model_checkpoint,
        "best_metric": round(float(trainer.state.best_metric), 4) if trainer.state.best_metric is not None else None,
        "baseline_infer_s": round(dt_base, 1),
        "train_s": round(dt_train, 1),
        "finetuned_infer_s": round(dt_ft, 1),
        "log_history": trainer.state.log_history,
    }
    (args.out_dir / "train_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("Saved paired eval and train_summary.json", flush=True)


if __name__ == "__main__":
    main()
