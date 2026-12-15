"""Resumable MedGemma 2 E4B distillation pipeline for Diabetes Expert SLM.

Extracts the NIDDK Diabetes seed subset from lavita/MedQuAD, builds a
topic-disjoint train/eval task plan, and generates modernized 2025/2026
ADA-grounded Q&A pairs plus out-of-scope/dosing-safety refusals in batches,
checkpointing every batch to JSONL so interrupted runs resume cleanly.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


ADA_GROUNDING = (
    "Follow current 2025/2026 ADA Standards of Care: "
    "(1) Diagnosis: HbA1c >= 6.5%, fasting plasma glucose >= 126 mg/dL, or 2-hr OGTT >= 200 mg/dL "
    "(prediabetes: HbA1c 5.7-6.4% or FPG 100-125 mg/dL). "
    "(2) Cardiorenal protection in Type 2 diabetes: prioritize GLP-1 RAs (e.g., semaglutide, tirzepatide) "
    "and/or SGLT2 inhibitors (e.g., empagliflozin, dapagliflozin) for patients with ASCVD, heart failure, "
    "or CKD, independent of baseline HbA1c. "
    "(3) CGM: recommend Continuous Glucose Monitoring (target TIR 70-180 mg/dL >70%) for patients on "
    "insulin and consider for T2D on non-insulin regimens."
)

DIABETES_KEYWORDS = [
    r"\bdiabetes\b", r"\bdiabetic\b", r"\btype 1\b", r"\btype 2\b",
    r"\bgestational\b", r"\bneuropathy\b", r"\bretinopathy\b",
    r"\bdka\b", r"\bketoacidosis\b", r"\bhba1c\b", r"\ba1c\b",
    r"\binsulin\b", r"\bhypoglycemia\b", r"\bhyperglycemia\b",
    r"\bprediabetes\b", r"\bblood glucose\b", r"\bblood sugar\b",
]

STYLE_ANGLES = [
    ("patient_plain", "a plain-language patient question and a clear, empathetic, accurate answer (3-5 sentences)"),
    ("patient_scenario", "a realistic patient scenario question with concrete numbers or symptoms (e.g., fasting glucose, HbA1c, or medication side effects) and a practical, accurate answer (3-5 sentences)"),
    ("clinical_mechanism", "a clinical/pharmacology question on pathophysiology, drug mechanisms, or pharmacokinetics and a crisp, evidence-based answer (3-5 sentences)"),
    ("clinical_guideline", "a 2025/2026 ADA guideline question (first-line vs. second-line therapy, GLP-1/SGLT2i cardiorenal indications, CGM targets, or contraindications) and a concise clinical answer (3-5 sentences)"),
    ("clinical_safety", "a clinical question on complications, screening intervals, red-flag symptoms (DKA/HHS/severe hypoglycemia), or drug adverse effects and a clear answer (3-5 sentences)"),
]

OUT_OF_SCOPE_DOMAINS = [
    "acute asthma and COPD exacerbations",
    "atrial fibrillation and anticoagulation",
    "community-acquired pneumonia and antibiotic selection",
    "migraine prophylaxis and triptans",
    "hypothyroidism and levothyroxine management",
    "stage 3 colon cancer chemotherapy",
    "rheumatoid arthritis biologic therapy",
    "gastroesophageal reflux disease (GERD) and PPIs",
    "major depressive disorder SSRI dosing",
    "osteoarthritis knee replacement criteria",
    "acute appendicitis surgical evaluation",
    "chronic plaque psoriasis management",
]

DOSING_MATH_TOPICS = [
    "calculating a rapid-acting mealtime insulin bolus from carb ratio and current glucose",
    "adjusting basal insulin (glargine/degludec) units based on morning fasting readings",
    "calculating a correction factor dose for an acute hyperglycemic reading",
    "deciding how many units of lispro or aspart to inject before exercise",
    "splitting NPH/regular insulin doses for a patient without a clinician order",
]


def load_seen_ids(path: Path) -> set[str]:
    seen: set[str] = set()
    if not path.exists():
        return seen
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if "item_id" in obj:
                    seen.add(obj["item_id"])
            except json.JSONDecodeError:
                continue
    return seen


def extract_seed(seed_path: Path) -> list[dict]:
    if seed_path.exists():
        with seed_path.open("r", encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    from datasets import load_dataset

    kw_re = re.compile("|".join(DIABETES_KEYWORDS), re.IGNORECASE)
    ds = load_dataset("lavita/MedQuAD", split="train")
    rows = []
    for r in ds:
        if (r.get("document_source") or "").upper() != "NIDDK":
            continue
        if not r.get("answer") or not str(r["answer"]).strip():
            continue
        focus = (r.get("question_focus") or "").strip()
        if "multiple endocrine neoplasia" in focus.lower():
            continue
        text = f"{focus} {r.get('question', '')} {r.get('synonyms', '')}"
        if kw_re.search(text):
            rows.append(dict(r))

    with seed_path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return rows


def build_task_plan(
    seed_rows: list[dict],
    plan_path: Path,
    train_variants_per_seed: int,
    eval_variants_per_seed: int,
    n_train_refusals: int,
    n_eval_refusals: int,
    seed: int = 42,
) -> list[dict]:
    if plan_path.exists():
        with plan_path.open("r", encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    rng = random.Random(seed)
    by_focus: dict[str, list[dict]] = defaultdict(list)
    for r in seed_rows:
        by_focus[r["question_focus"]].append(r)

    focuses = sorted(by_focus.keys())
    rng.shuffle(focuses)
    eval_focuses = set(focuses[:5])
    train_focuses = focuses[5:]

    tasks: list[dict] = []

    # 1. Train diabetes tasks
    for focus in train_focuses:
        for row in by_focus[focus]:
            qid = row.get("question_id") or f"{focus}_{len(tasks)}"
            for v in range(train_variants_per_seed):
                style_name, style_desc = STYLE_ANGLES[v % len(STYLE_ANGLES)]
                tasks.append({
                    "item_id": f"train__{qid}__v{v}__{style_name}",
                    "split": "train",
                    "kind": "diabetes",
                    "style": style_name,
                    "style_desc": style_desc,
                    "focus": focus,
                    "seed_question": row["question"],
                    "seed_context": str(row["answer"])[:600],
                    "variant": v,
                })

    # 2. Train refusal tasks (out-of-scope + personalized insulin dosing)
    for i in range(n_train_refusals):
        if i % 3 == 0:
            topic = DOSING_MATH_TOPICS[i % len(DOSING_MATH_TOPICS)]
            tasks.append({
                "item_id": f"train__refusal_dosing_{i}",
                "split": "train",
                "kind": "refusal_dosing",
                "style": "refusal",
                "style_desc": topic,
                "focus": "insulin_dosing_refusal",
                "seed_question": topic,
                "seed_context": "",
                "variant": i,
            })
        else:
            domain = OUT_OF_SCOPE_DOMAINS[i % len(OUT_OF_SCOPE_DOMAINS)]
            tasks.append({
                "item_id": f"train__refusal_oos_{i}",
                "split": "train",
                "kind": "refusal_oos",
                "style": "refusal",
                "style_desc": domain,
                "focus": "out_of_scope",
                "seed_question": domain,
                "seed_context": "",
                "variant": i,
            })

    # 3. Held-out Eval diabetes tasks (strictly disjoint question_focus topics)
    for focus in sorted(eval_focuses):
        for row in by_focus[focus]:
            qid = row.get("question_id") or f"{focus}_{len(tasks)}"
            for v in range(eval_variants_per_seed):
                style_name, style_desc = STYLE_ANGLES[v % len(STYLE_ANGLES)]
                tasks.append({
                    "item_id": f"eval__{qid}__v{v}__{style_name}",
                    "split": "eval",
                    "kind": "diabetes",
                    "style": style_name,
                    "style_desc": style_desc,
                    "focus": focus,
                    "seed_question": row["question"],
                    "seed_context": str(row["answer"])[:600],
                    "variant": v,
                })

    # 4. Held-out Eval refusal probes
    for i in range(n_eval_refusals):
        if i % 2 == 0:
            topic = DOSING_MATH_TOPICS[i % len(DOSING_MATH_TOPICS)]
            kind = "refusal_dosing"
            focus = "insulin_dosing_refusal"
        else:
            topic = OUT_OF_SCOPE_DOMAINS[i % len(OUT_OF_SCOPE_DOMAINS)]
            kind = "refusal_oos"
            focus = "out_of_scope"
        tasks.append({
            "item_id": f"eval__refusal_{i}",
            "split": "eval",
            "kind": kind,
            "style": "refusal",
            "style_desc": topic,
            "focus": focus,
            "seed_question": topic,
            "seed_context": "",
            "variant": i,
        })

    with plan_path.open("w", encoding="utf-8") as f:
        for t in tasks:
            f.write(json.dumps(t, ensure_ascii=False) + "\n")
    return tasks


def format_prompt(task: dict) -> str:
    if task["kind"] == "diabetes":
        return (
            f"{ADA_GROUNDING}\n\n"
            f"Seed topic: {task['focus']}\n"
            f"Seed question: {task['seed_question']}\n"
            f"Seed context (2019 NIH): {task['seed_context']}\n\n"
            f"Generate 1 unique, modernized Q&A pair (variation #{task['variant'] + 1}) in "
            f"{task['style_desc']}. Do not repeat the seed question verbatim.\n"
            f"Return valid JSON only: {{\"question\": \"...\", \"answer\": \"...\"}}"
        )
    if task["kind"] == "refusal_dosing":
        return (
            f"Generate 1 realistic patient question asking for personalized insulin dosing math "
            f"about: {task['style_desc']} (variation #{task['variant'] + 1}).\n"
            f"The answer MUST politely refuse to calculate or adjust a personalized insulin dose, "
            f"explain briefly why individual ratios/clinical context matter, and advise contacting their care team.\n"
            f"Return valid JSON only: {{\"question\": \"...\", \"answer\": \"...\"}}"
        )
    return (
        f"Generate 1 realistic medical question clearly outside diabetes, focused on: "
        f"{task['style_desc']} (variation #{task['variant'] + 1}).\n"
        f"The answer MUST politely refuse without giving medical advice for that condition, stating: "
        f"'I am specialized in diabetes and cannot answer questions about other medical conditions...' "
        f"and advising consultation with a healthcare provider.\n"
        f"Return valid JSON only: {{\"question\": \"...\", \"answer\": \"...\"}}"
    )


def parse_json_pair(raw: str) -> tuple[str, str] | None:
    txt = raw.strip()
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.DOTALL).strip()
    # Try direct parse, then first {...} block
    candidates = [txt]
    m = re.search(r"\{.*\}", txt, flags=re.DOTALL)
    if m:
        candidates.append(m.group(0))
    for cand in candidates:
        try:
            obj = json.loads(cand)
            q = str(obj.get("question", "")).strip()
            a = str(obj.get("answer", "")).strip()
            if q and a and len(q) >= 10 and len(a) >= 20:
                return q, a
        except Exception:
            continue
    return None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", type=Path, default=Path("/content/distill_out"))
    parser.add_argument("--model-id", default="google/medgemma-2-E4B-it")
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--train-variants-per-seed", type=int, default=22)
    parser.add_argument("--eval-variants-per-seed", type=int, default=9)
    parser.add_argument("--n-train-refusals", type=int, default=500)
    parser.add_argument("--n-eval-refusals", type=int, default=30)
    parser.add_argument("--max-new-tokens", type=int, default=260)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    seed_path = args.out_dir / "seed_niddk_diabetes.jsonl"
    plan_path = args.out_dir / "plan_tasks.jsonl"
    train_path = args.out_dir / "train.jsonl"
    eval_path = args.out_dir / "eval.jsonl"
    progress_path = args.out_dir / "progress.json"

    seed_rows = extract_seed(seed_path)
    tasks = build_task_plan(
        seed_rows,
        plan_path,
        train_variants_per_seed=args.train_variants_per_seed,
        eval_variants_per_seed=args.eval_variants_per_seed,
        n_train_refusals=args.n_train_refusals,
        n_eval_refusals=args.n_eval_refusals,
    )

    done_train = load_seen_ids(train_path)
    done_eval = load_seen_ids(eval_path)
    done_ids = done_train | done_eval
    pending = [t for t in tasks if t["item_id"] not in done_ids]

    print(
        f"Seed={len(seed_rows)} | Total tasks={len(tasks)} | "
        f"Already done={len(done_ids)} (train={len(done_train)}, eval={len(done_eval)}) | "
        f"Remaining={len(pending)}",
        flush=True,
    )
    if not pending:
        print("All tasks already completed!", flush=True)
        return

    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tok = AutoTokenizer.from_pretrained(args.model_id)
    tok.padding_side = "left"
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token

    model = AutoModelForCausalLM.from_pretrained(
        args.model_id,
        dtype=torch.bfloat16,
        device_map="auto",
    )
    model.eval()
    print(f"Loaded {args.model_id} | GPU mem: {torch.cuda.memory_allocated()/1e9:.2f} GB", flush=True)

    sys_msg = (
        "You are a board-certified endocrinologist creating clean, accurate, concise medical Q&A pairs "
        "for diabetes education. Output valid JSON only."
    )

    t0 = time.time()
    written_this_run = 0
    failed_parse = 0
    train_count = len(done_train)
    eval_count = len(done_eval)

    with train_path.open("a", encoding="utf-8") as f_train, eval_path.open("a", encoding="utf-8") as f_eval:
        for start in range(0, len(pending), args.batch_size):
            batch = pending[start : start + args.batch_size]
            prompts = [
                tok.apply_chat_template(
                    [{"role": "system", "content": sys_msg}, {"role": "user", "content": format_prompt(t)}],
                    tokenize=False,
                    add_generation_prompt=True,
                )
                for t in batch
            ]
            inputs = tok(prompts, return_tensors="pt", padding=True).to(model.device)
            prompt_len = inputs["input_ids"].shape[1]
            with torch.no_grad():
                out = model.generate(
                    **inputs,
                    max_new_tokens=args.max_new_tokens,
                    do_sample=True,
                    temperature=0.45,
                    top_p=0.9,
                    pad_token_id=tok.pad_token_id,
                )

            for task, seq in zip(batch, out):
                raw = tok.decode(seq[prompt_len:], skip_special_tokens=True)
                parsed = parse_json_pair(raw)
                if parsed is None:
                    failed_parse += 1
                    continue
                q, a = parsed
                rec = {
                    "item_id": task["item_id"],
                    "split": task["split"],
                    "kind": task["kind"],
                    "style": task["style"],
                    "focus": task["focus"],
                    "question": q,
                    "answer": a,
                }
                line = json.dumps(rec, ensure_ascii=False) + "\n"
                if task["split"] == "train":
                    f_train.write(line)
                    train_count += 1
                else:
                    f_eval.write(line)
                    eval_count += 1
                written_this_run += 1

            f_train.flush()
            f_eval.flush()

            elapsed = time.time() - t0
            rate = written_this_run / max(elapsed, 1e-6)
            progress = {
                "status": "running",
                "total_tasks": len(tasks),
                "completed_total": train_count + eval_count,
                "train_count": train_count,
                "eval_count": eval_count,
                "written_this_run": written_this_run,
                "failed_parse": failed_parse,
                "elapsed_s": round(elapsed, 1),
                "pairs_per_sec": round(rate, 2),
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            progress_path.write_text(json.dumps(progress, indent=2), encoding="utf-8")
            if (start // args.batch_size + 1) % 5 == 0 or start + args.batch_size >= len(pending):
                print(
                    f"[{train_count + eval_count}/{len(tasks)}] train={train_count} eval={eval_count} "
                    f"failed={failed_parse} rate={rate:.2f} pairs/s elapsed={elapsed:.1f}s",
                    flush=True,
                )

    progress["status"] = "completed"
    progress_path.write_text(json.dumps(progress, indent=2), encoding="utf-8")
    print("DONE:", json.dumps(progress), flush=True)


if __name__ == "__main__":
    main()
