"""Deterministically filter on-policy generations into ~700 hard negatives, merge with programmatic pairs, and run RPO."""
import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path

MODEL_ID = "google/gemma-3-270m-it"


def strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```json"):
        text = text[7:]
    elif text.startswith("```"):
        text = text[3:]
    if text.rstrip().endswith("```"):
        text = text.rstrip()[:-3]
    return text.strip()


def _extract_numbers(obj: dict) -> Counter:
    nums = Counter()
    for sec in ("treatments", "surgeries", "symptoms", "patient information"):
        val = obj.get(sec)
        blob = json.dumps(val, ensure_ascii=False)
        for m in re.findall(r"\b\d+(?:\.\d+)?\b", blob):
            nums[m] += 1
    return nums


def _broadcast_count(pred: dict, ref: dict, section: str, field: str) -> int:
    p_items = pred.get(section)
    r_items = ref.get(section)
    if not isinstance(p_items, list) or len(p_items) < 2:
        return 0
    p_vals = [str(it.get(field, "")).strip().lower() for it in p_items if isinstance(it, dict) and it.get(field)]
    p_vals = [v for v in p_vals if v and v != "none"]
    if not p_vals:
        return 0
    r_vals = [str(it.get(field, "")).strip().lower() for it in (r_items or []) if isinstance(it, dict) and it.get(field)]
    max_p = max(Counter(p_vals).values())
    max_r = max(Counter(r_vals).values()) if r_vals else 0
    return max(0, max_p - max(1, max_r))


def _flat_tuples(obj: dict) -> set[tuple[str, str]]:
    out = set()
    for k, v in obj.items():
        if isinstance(v, list):
            for it in v:
                if isinstance(it, dict):
                    for sk, sv in it.items():
                        if sv and str(sv).lower() != "none":
                            out.add((f"{k}.{sk}", str(sv).strip().lower()))
        elif isinstance(v, dict):
            for sk, sv in v.items():
                if sv and str(sv).lower() != "none":
                    out.add((f"{k}.{sk}", str(sv).strip().lower()))
        elif v and str(v).lower() != "none":
            out.add((k, str(v).strip().lower()))
    return out


def score_onpolicy(pred_text: str, ref_text: str) -> dict:
    cleaned = strip_fences(pred_text)
    try:
        pred_obj = json.loads(cleaned)
    except Exception:
        return {"valid": False, "score": -1.0}
    if not isinstance(pred_obj, dict) or not pred_obj:
        return {"valid": False, "score": -1.0}

    ref_obj = json.loads(ref_text)
    norm_pred = json.dumps(pred_obj, ensure_ascii=False, separators=(",", ":"))
    if norm_pred == ref_text:
        return {"valid": True, "score": 0.0, "norm_pred": norm_pred}

    bc_rx = _broadcast_count(pred_obj, ref_obj, "treatments", "reaction to treatment")
    bc_diag = _broadcast_count(pred_obj, ref_obj, "diagnosis tests", "result")
    bc_exam = _broadcast_count(pred_obj, ref_obj, "medical examinations", "result")

    p_nums, r_nums = _extract_numbers(pred_obj), _extract_numbers(ref_obj)
    num_diff = sum((p_nums - r_nums).values()) + sum((r_nums - p_nums).values())

    p_tup, r_tup = _flat_tuples(pred_obj), _flat_tuples(ref_obj)
    inter = len(p_tup & r_tup)
    f1 = (2 * inter / (len(p_tup) + len(r_tup))) if (p_tup or r_tup) else 1.0

    # Prioritize clear binding/broadcast/date errors with high surface similarity
    error_score = 3.0 * (bc_rx + bc_diag + bc_exam) + 1.0 * min(num_diff, 5) + 2.0 * (1.0 - f1)
    return {
        "valid": True,
        "score": error_score,
        "f1": round(f1, 4),
        "broadcasts": bc_rx + bc_diag + bc_exam,
        "num_diff": num_diff,
        "norm_pred": norm_pred,
    }


def run_filter(args):
    with args.onpolicy.open(encoding="utf-8") as fh:
        raw_rows = [json.loads(l) for l in fh if l.strip()]
    with args.programmatic.open(encoding="utf-8") as fh:
        prog_rows = [json.loads(l) for l in fh if l.strip()]

    scored = []
    invalid_count = 0
    exact_match_count = 0
    len_filtered_count = 0
    for row in raw_rows:
        res = score_onpolicy(row["prediction"], row["reference"])
        if not res["valid"]:
            invalid_count += 1
            continue
        if res["score"] <= 0.0:
            exact_match_count += 1
            continue
        if args.max_len_diff is not None:
            rel_diff = abs(len(row["reference"]) - len(res["norm_pred"])) / max(len(row["reference"]), 1)
            if rel_diff > args.max_len_diff:
                len_filtered_count += 1
                continue
        scored.append((res["score"], res, row))

    scored.sort(key=lambda x: -x[0])
    selected = scored[: args.max_onpolicy]

    onpolicy_pairs = []
    for _, res, row in selected:
        onpolicy_pairs.append(
            {
                "case_id": row["case_id"],
                "source": "onpolicy",
                "corruption_type": "onpolicy_binding_error",
                "error_score": round(res["score"], 4),
                "prompt_text": row["prompt_text"],
                "prompt_messages": row["prompt_messages"],
                "chosen": row["reference"],
                "rejected": res["norm_pred"],
            }
        )

    merged = prog_rows + onpolicy_pairs
    random.Random(args.seed).shuffle(merged)
    args.out_pairs.parent.mkdir(parents=True, exist_ok=True)
    with args.out_pairs.open("w", encoding="utf-8") as fh:
        for item in merged:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")

    summary = {
        "onpolicy_raw": len(raw_rows),
        "onpolicy_invalid_json_dropped": invalid_count,
        "onpolicy_exact_match_dropped": exact_match_count,
        "onpolicy_len_filtered_dropped": len_filtered_count,
        "onpolicy_candidates": len(scored),
        "onpolicy_selected": len(onpolicy_pairs),
        "programmatic_pairs": len(prog_rows),
        "total_rpo_pairs": len(merged),
        "output_path": str(args.out_pairs),
    }
    args.out_pairs.with_suffix(".summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


def run_train(args):
    import torch
    from datasets import Dataset
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from trl import DPOConfig, DPOTrainer

    with args.rpo_data.open(encoding="utf-8") as fh:
        rows = [json.loads(l) for l in fh if l.strip()]
    records = [
        {
            "prompt": r["prompt_text"].removeprefix("<bos>"),
            "chosen": r["chosen"] + "<end_of_turn>\n",
            "rejected": r["rejected"] + "<end_of_turn>\n",
        }
        for r in rows
    ]
    dataset = Dataset.from_list(records)

    tokenizer = AutoTokenizer.from_pretrained(MODEL_ID)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token

    use_bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    dtype = torch.bfloat16 if use_bf16 else torch.float32
    base_model = AutoModelForCausalLM.from_pretrained(MODEL_ID, torch_dtype=dtype, device_map="auto")
    model = PeftModel.from_pretrained(base_model, str(args.adapter), is_trainable=True)
    model.print_trainable_parameters()

    config = DPOConfig(
        output_dir=str(args.output_dir),
        loss_type=[args.pref_loss, "sft"],
        loss_weights=[1.0, args.rpo_alpha],
        ld_alpha=args.ld_alpha,
        beta=args.beta,
        learning_rate=args.lr,
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        warmup_steps=12,
        lr_scheduler_type="cosine",
        bf16=use_bf16,
        logging_steps=10,
        save_strategy="epoch",
        max_length=2560,
        report_to="none",
        seed=args.seed,
    )

    trainer = DPOTrainer(
        model=model,
        ref_model=None,  # Uses disabled-adapter reference automatically with PEFT
        args=config,
        train_dataset=dataset,
        processing_class=tokenizer,
    )
    trainer.train()
    final_adapter = args.output_dir / "adapter"
    trainer.save_model(str(final_adapter))
    tokenizer.save_pretrained(str(final_adapter))
    print(f"Saved RPO adapter to {final_adapter}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)

    p_filt = sub.add_parser("filter", help="Filter on-policy outputs and merge with programmatic pairs")
    p_filt.add_argument("--onpolicy", type=Path, default=Path("prepared_clinical_dataset/rpo_v4_5000/onpolicy_raw_1500.jsonl"))
    p_filt.add_argument("--programmatic", type=Path, default=Path("prepared_clinical_dataset/rpo_v4_5000/programmatic_pairs_1300.jsonl"))
    p_filt.add_argument("--out-pairs", type=Path, default=Path("prepared_clinical_dataset/rpo_v4_5000/rpo_pairs.jsonl"))
    p_filt.add_argument("--max-onpolicy", type=int, default=700)
    p_filt.add_argument("--max-len-diff", type=float, default=0.15)
    p_filt.add_argument("--seed", type=int, default=42)

    p_train = sub.add_parser("train", help="Run RPO (DPO + NLL) on Colab GPU")
    p_train.add_argument("--rpo-data", type=Path, default=Path("prepared_clinical_dataset/rpo_v4_5000/rpo_pairs.jsonl"))
    p_train.add_argument("--adapter", type=Path, default=Path("results_v4_5000/finetuned_v4_5000/adapter"))
    p_train.add_argument("--output-dir", type=Path, default=Path("results_v4_5000/rpo_v4_5000_r2"))
    p_train.add_argument("--pref-loss", default="sigmoid")
    p_train.add_argument("--rpo-alpha", type=float, default=0.15)
    p_train.add_argument("--ld-alpha", type=float, default=0.2)
    p_train.add_argument("--beta", type=float, default=0.1)
    p_train.add_argument("--lr", type=float, default=5e-6)
    p_train.add_argument("--epochs", type=int, default=1)
    p_train.add_argument("--batch-size", type=int, default=2)
    p_train.add_argument("--grad-accum", type=int, default=8)
    p_train.add_argument("--seed", type=int, default=42)

    args = parser.parse_args()
    if args.mode == "filter":
        run_filter(args)
    else:
        run_train(args)


if __name__ == "__main__":
    main()
