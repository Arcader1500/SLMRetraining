"""Fast batched on-policy generation for V4-5000 dense training notes (run on Colab GPU)."""
import argparse
import json
import time
from pathlib import Path

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer, StoppingCriteria, StoppingCriteriaList

MODEL_ID = "google/gemma-3-270m-it"


class NGramRepeatStopper(StoppingCriteria):
    """Stop early if a 12-token span repeats 3x consecutively in the tail."""

    def __init__(self, prompt_len: int, ngram: int = 12, repeats: int = 3):
        self.prompt_len = prompt_len
        self.ngram = ngram
        self.repeats = repeats

    def __call__(self, input_ids: torch.LongTensor, scores: torch.FloatTensor, **kwargs) -> bool:
        gen_len = input_ids.shape[1] - self.prompt_len
        need = self.ngram * self.repeats
        if gen_len < need:
            return False
        # Check if every sequence in the batch has hit EOS or a repeat tail
        for row in input_ids:
            tail = row[-need:].tolist()
            chunk = tail[: self.ngram]
            if tail != chunk * self.repeats:
                return False
        return True


def run_transformers_batched(args):
    tokenizer = AutoTokenizer.from_pretrained(MODEL_ID)
    tokenizer.padding_side = "left"
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token

    dtype = torch.bfloat16 if torch.cuda.is_available() and torch.cuda.is_bf16_supported() else torch.float16
    base = AutoModelForCausalLM.from_pretrained(MODEL_ID, torch_dtype=dtype, device_map="auto")
    model = PeftModel.from_pretrained(base, str(args.adapter))
    model = model.merge_and_unload()  # Zero LoRA overhead during batched inference
    model.eval()
    if args.compile:
        model = torch.compile(model, mode="reduce-overhead")

    with args.prompts.open(encoding="utf-8") as fh:
        prompts = [json.loads(l) for l in fh if l.strip()]
    done_ids = set()
    if args.output.exists():
        with args.output.open(encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    done_ids.add(json.loads(line)["case_id"])
    remaining = [p for p in prompts if p["case_id"] not in done_ids]
    print(f"Total prompts: {len(prompts)} | Already done: {len(done_ids)} | Remaining: {len(remaining)}")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    written = 0
    with args.output.open("a", encoding="utf-8") as out_fh, torch.inference_mode():
        for start in range(0, len(remaining), args.batch_size):
            batch = remaining[start : start + args.batch_size]
            texts = [b["prompt_text"] for b in batch]
            enc = tokenizer(texts, return_tensors="pt", padding=True, truncation=False).to(model.device)
            prompt_len = enc["input_ids"].shape[1]
            stopper = StoppingCriteriaList([NGramRepeatStopper(prompt_len)])
            gen_ids = model.generate(
                **enc,
                max_new_tokens=args.max_new_tokens,
                do_sample=False,
                repetition_penalty=args.repetition_penalty,
                pad_token_id=tokenizer.pad_token_id,
                eos_token_id=tokenizer.eos_token_id,
                stopping_criteria=stopper,
            )
            for row, out_seq in zip(batch, gen_ids):
                completion = tokenizer.decode(out_seq[prompt_len:], skip_special_tokens=True).strip()
                out_fh.write(
                    json.dumps(
                        {
                            "case_id": row["case_id"],
                            "density_score": row["density_score"],
                            "prompt_text": row["prompt_text"],
                            "prompt_messages": row["prompt_messages"],
                            "reference": row["reference"],
                            "prediction": completion,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                written += 1
            out_fh.flush()
            elapsed = time.time() - t0
            rate = written / max(elapsed, 1e-6)
            print(f"[{written}/{len(remaining)}] {rate:.2f} samples/s ({elapsed:.1f}s elapsed)", flush=True)


def run_vllm(args):
    from vllm import LLM, SamplingParams

    merged_dir = args.output.parent / "_merged_for_vllm"
    if not merged_dir.exists():
        base = AutoModelForCausalLM.from_pretrained(MODEL_ID, torch_dtype=torch.bfloat16)
        tok = AutoTokenizer.from_pretrained(MODEL_ID)
        model = PeftModel.from_pretrained(base, str(args.adapter)).merge_and_unload()
        merged_dir.mkdir(parents=True, exist_ok=True)
        model.save_pretrained(merged_dir)
        tok.save_pretrained(merged_dir)
        del model, base
        torch.cuda.empty_cache()

    with args.prompts.open(encoding="utf-8") as fh:
        prompts = [json.loads(l) for l in fh if l.strip()]
    llm = LLM(model=str(merged_dir), dtype="bfloat16", max_model_len=3072)
    params = SamplingParams(temperature=0.0, max_tokens=args.max_new_tokens, repetition_penalty=args.repetition_penalty)
    outputs = llm.generate([p["prompt_text"] for p in prompts], params)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as out_fh:
        for row, out in zip(prompts, outputs):
            out_fh.write(
                json.dumps(
                    {
                        "case_id": row["case_id"],
                        "density_score": row["density_score"],
                        "prompt_text": row["prompt_text"],
                        "prompt_messages": row["prompt_messages"],
                        "reference": row["reference"],
                        "prediction": out.outputs[0].text.strip(),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    print(f"vLLM wrote {len(prompts)} predictions to {args.output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompts", type=Path, default=Path("prepared_clinical_dataset/rpo_v4_5000/dense_train_prompts_1500.jsonl"))
    parser.add_argument("--adapter", type=Path, default=Path("results_v4_5000/finetuned_v4_5000/adapter"))
    parser.add_argument("--output", type=Path, default=Path("prepared_clinical_dataset/rpo_v4_5000/onpolicy_raw_1500.jsonl"))
    parser.add_argument("--backend", choices=("transformers", "vllm"), default="transformers")
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--max-new-tokens", type=int, default=1024)
    parser.add_argument("--repetition-penalty", type=float, default=1.0)
    parser.add_argument("--compile", action="store_true")
    args = parser.parse_args()

    if args.backend == "vllm":
        run_vllm(args)
    else:
        run_transformers_batched(args)


if __name__ == "__main__":
    main()
