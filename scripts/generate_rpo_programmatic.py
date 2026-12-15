"""Generate ~1,300 surgical minimal-edit programmatic RPO pairs and export top 1,500 dense train prompts."""
import argparse
import copy
import json
import random
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_KEYS = (
    "visit motivation",
    "admission",
    "patient information",
    "patient medical history",
    "surgeries",
    "symptoms",
    "medical examinations",
    "diagnosis tests",
    "treatments",
    "discharge",
)

POLARITY_SWAPS = [
    (re.compile(r"\bnot eligible\b", re.I), "eligible"),
    (re.compile(r"\beligible\b", re.I), "not eligible"),
    (re.compile(r"\brefused\b", re.I), "accepted"),
    (re.compile(r"\bdeclined\b", re.I), "completed"),
    (re.compile(r"\bdiscontinued\b", re.I), "continued"),
    (re.compile(r"\bwithheld\b", re.I), "administered"),
    (re.compile(r"\bnegative\b", re.I), "positive"),
    (re.compile(r"\bpositive\b", re.I), "negative"),
    (re.compile(r"\bnormal\b", re.I), "abnormal"),
    (re.compile(r"\babnormal\b", re.I), "normal"),
    (re.compile(r"\babsent\b", re.I), "present"),
    (re.compile(r"\bno evidence of\b", re.I), "evidence of"),
    (re.compile(r"\bwithout\b", re.I), "with"),
    (re.compile(r"\bdenied\b", re.I), "reported"),
    (re.compile(r"\bno\s+([a-z]{3,})", re.I), r"\1"),
]


def density_score(ref: dict) -> int:
    score = 0
    for key in ("treatments", "diagnosis tests", "surgeries", "symptoms", "medical examinations"):
        items = ref.get(key)
        if isinstance(items, list):
            score += len(items) * 2
            for item in items:
                if isinstance(item, dict):
                    if item.get("time") and str(item["time"]).lower() != "none":
                        score += 2
                    if item.get("reaction to treatment") or item.get("result"):
                        score += 1
    return score


def _dump(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def corrupt_timeline_swap(ref: dict, rng: random.Random) -> dict | None:
    obj = copy.deepcopy(ref)
    # 1. Swap or copy `time` across items in the same or different sections
    timed_slots = []
    for sec in ("treatments", "surgeries", "symptoms"):
        items = obj.get(sec)
        if isinstance(items, list):
            for idx, item in enumerate(items):
                if isinstance(item, dict) and item.get("time") and str(item["time"]).lower() != "none":
                    timed_slots.append((sec, idx, str(item["time"])))

    if len(timed_slots) >= 2:
        distinct = {t for _, _, t in timed_slots}
        if len(distinct) >= 2:
            a, b = rng.sample(timed_slots, 2)
            if a[2] != b[2]:
                if rng.random() < 0.6:
                    obj[a[0]][a[1]]["time"], obj[b[0]][b[1]]["time"] = b[2], a[2]
                else:
                    obj[a[0]][a[1]]["time"] = b[2]
                return obj

    # 2. Shift a numeric milestone inside a `time` field or `patient information.age`
    if timed_slots:
        sec, idx, tval = rng.choice(timed_slots)
        m = re.search(r"\b(\d{1,3})\b", tval)
        if m:
            num = int(m.group(1))
            delta = rng.choice([-2, -1, 1, 2, 3])
            new_num = max(0, num + delta)
            if new_num != num:
                obj[sec][idx]["time"] = tval[: m.start(1)] + str(new_num) + tval[m.end(1) :]
                return obj

    pi = obj.get("patient information")
    if isinstance(pi, dict) and pi.get("age"):
        age_str = str(pi["age"])
        m = re.search(r"\b(\d{1,3})\b", age_str)
        if m:
            num = int(m.group(1))
            delta = rng.choice([-3, -2, -1, 1, 2, 3])
            new_num = max(1, num + delta)
            if new_num != num:
                pi["age"] = age_str[: m.start(1)] + str(new_num) + age_str[m.end(1) :]
                return obj
    return None


def corrupt_over_broadcast(ref: dict, rng: random.Random) -> dict | None:
    obj = copy.deepcopy(ref)
    # 1. Broadcast an existing reaction across sibling treatments (only when chosen already has >=1 reaction),
    #    or occasionally drop an existing reaction so DPO never learns to suppress valid reactions.
    treatments = obj.get("treatments")
    if isinstance(treatments, list) and len(treatments) >= 2:
        rx_indices = [
            idx for idx, t in enumerate(treatments)
            if isinstance(t, dict) and t.get("reaction to treatment") and str(t["reaction to treatment"]).lower() != "none"
        ]
        if rx_indices:
            if len(rx_indices) == len(treatments) and rng.random() < 0.25:
                # Wrongly drop a source-supported reaction to balance omission bias
                drop_idx = rng.choice(rx_indices)
                treatments[drop_idx].pop("reaction to treatment", None)
                return obj
            source_phrase = str(treatments[rng.choice(rx_indices)]["reaction to treatment"])
            changed = False
            for t in treatments:
                if isinstance(t, dict) and t.get("reaction to treatment") != source_phrase:
                    t["reaction to treatment"] = source_phrase
                    changed = True
            if changed:
                return obj

    # 2. Broadcast one test/exam result onto sibling items
    for sec in ("diagnosis tests", "medical examinations"):
        items = obj.get(sec)
        if isinstance(items, list) and len(items) >= 2:
            results = [
                str(it["result"])
                for it in items
                if isinstance(it, dict) and it.get("result") and str(it["result"]).lower() != "none"
            ]
            if results and len({str(it.get("result", "")) for it in items if isinstance(it, dict)}) >= 2:
                chosen_res = rng.choice(results)
                for it in items:
                    if isinstance(it, dict):
                        it["result"] = chosen_res
                return obj
    return None


def corrupt_polarity_flip(ref: dict, rng: random.Random) -> dict | None:
    obj = copy.deepcopy(ref)
    candidates = []

    def _collect(node, setter):
        if isinstance(node, str) and node.lower() != "none":
            for pat, repl in POLARITY_SWAPS:
                if pat.search(node):
                    candidates.append((node, pat, repl, setter))
                    break

    for sec in ("treatments", "diagnosis tests", "medical examinations", "symptoms", "surgeries"):
        items = obj.get(sec)
        if isinstance(items, list):
            for idx, it in enumerate(items):
                if isinstance(it, dict):
                    for k, v in it.items():
                        _collect(v, lambda val, s=sec, i=idx, key=k: obj[s][i].__setitem__(key, val))
    if isinstance(obj.get("discharge"), dict) and obj["discharge"].get("discharge summary"):
        _collect(obj["discharge"]["discharge summary"], lambda val: obj["discharge"].__setitem__("discharge summary", val))

    if not candidates:
        return None
    text, pat, repl, setter = rng.choice(candidates)
    new_text = pat.sub(repl, text, count=1)
    if new_text != text:
        setter(new_text)
        return obj
    return None


def corrupt_section_role_swap(ref: dict, rng: random.Random) -> dict | None:
    obj = copy.deepcopy(ref)
    actions = []

    if isinstance(obj.get("diagnosis tests"), list) and obj["diagnosis tests"] and isinstance(obj.get("symptoms"), list):
        def move_diag_to_symp():
            item = obj["diagnosis tests"].pop(rng.randrange(len(obj["diagnosis tests"])))
            sym = {"name of symptom": str(item.get("test", "finding"))}
            if item.get("result"):
                sym["details"] = str(item["result"])
            obj["symptoms"].append(sym)
        actions.append(move_diag_to_symp)

    if isinstance(obj.get("medical examinations"), list) and obj["medical examinations"] and isinstance(obj.get("symptoms"), list):
        def move_exam_to_symp():
            item = obj["medical examinations"].pop(rng.randrange(len(obj["medical examinations"])))
            sym = {"name of symptom": str(item.get("name", "examination"))}
            if item.get("result"):
                sym["details"] = str(item["result"])
            obj["symptoms"].append(sym)
        actions.append(move_exam_to_symp)

    if isinstance(obj.get("symptoms"), list) and obj["symptoms"] and isinstance(obj.get("diagnosis tests"), list):
        def move_symp_to_diag():
            item = obj["symptoms"].pop(rng.randrange(len(obj["symptoms"])))
            diag = {"test": str(item.get("name of symptom", "symptom"))}
            if item.get("details"):
                diag["result"] = str(item["details"])
            obj["diagnosis tests"].append(diag)
        actions.append(move_symp_to_diag)

    pmh = obj.get("patient medical history")
    if isinstance(pmh, dict) and pmh.get("physiological context") and isinstance(obj.get("treatments"), list):
        def move_pmh_to_tx():
            ctx = str(pmh.pop("physiological context"))
            obj["treatments"].append({"name": ctx[:80]})
        actions.append(move_pmh_to_tx)

    if not actions:
        return None
    rng.choice(actions)()
    return obj


CORRUPTORS = {
    "timeline_swap": corrupt_timeline_swap,
    "over_broadcast": corrupt_over_broadcast,
    "polarity_flip": corrupt_polarity_flip,
    "section_role_swap": corrupt_section_role_swap,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target-count", type=int, default=1300)
    parser.add_argument("--dense-prompts", type=int, default=1500)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "prepared_clinical_dataset/rpo_v4_5000")
    args = parser.parse_args()

    rng = random.Random(args.seed)
    version = json.loads((ROOT / "prepared_clinical_dataset/latest_v4_5000.json").read_text(encoding="utf-8"))["version"]
    train_path = ROOT / "prepared_clinical_dataset" / version / "train.jsonl"

    rows = []
    with train_path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                row = json.loads(line)
                ref_obj = json.loads(row["reference"])
                row["_ref_obj"] = ref_obj
                row["_density"] = density_score(ref_obj)
                rows.append(row)

    rows_by_density = sorted(rows, key=lambda r: (-r["_density"], r["case_id"]))

    args.out_dir.mkdir(parents=True, exist_ok=True)
    prompts_path = args.out_dir / f"dense_train_prompts_{args.dense_prompts}.jsonl"
    with prompts_path.open("w", encoding="utf-8") as fh:
        for row in rows_by_density[: args.dense_prompts]:
            fh.write(
                json.dumps(
                    {
                        "case_id": row["case_id"],
                        "density_score": row["_density"],
                        "prompt_text": row["prompt_text"],
                        "prompt_messages": row["messages"][:1],
                        "reference": row["reference"],
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )

    per_type_target = args.target_count // len(CORRUPTORS)
    remainder = args.target_count - per_type_target * len(CORRUPTORS)
    targets = {k: per_type_target + (1 if i < remainder else 0) for i, k in enumerate(CORRUPTORS)}

    pairs = []
    counts = Counter()
    seen_keys = set()

    # Mix ~70% dense notes and ~30% average-density notes so the SFT anchor stays length-calibrated
    dense_pool = list(rows_by_density[:1500])
    mid_pool = list(rows_by_density[1500:4000])
    for ctype, fn in CORRUPTORS.items():
        rng.shuffle(dense_pool)
        rng.shuffle(mid_pool)
        mixed = []
        di, mi = 0, 0
        while di < len(dense_pool) or mi < len(mid_pool):
            for _ in range(7):
                if di < len(dense_pool):
                    mixed.append(dense_pool[di]); di += 1
            for _ in range(3):
                if mi < len(mid_pool):
                    mixed.append(mid_pool[mi]); mi += 1
        for row in mixed:
            if counts[ctype] >= targets[ctype]:
                break
            corrupted = fn(row["_ref_obj"], rng)
            if corrupted is None:
                continue
            rejected_str = _dump(corrupted)
            if rejected_str == row["reference"]:
                continue
            if tuple(corrupted.keys()) != REQUIRED_KEYS:
                continue
            dedup_key = (row["case_id"], rejected_str)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            pairs.append(
                {
                    "case_id": row["case_id"],
                    "source": "programmatic",
                    "corruption_type": ctype,
                    "prompt_text": row["prompt_text"],
                    "prompt_messages": row["messages"][:1],
                    "chosen": row["reference"],
                    "rejected": rejected_str,
                }
            )
            counts[ctype] += 1

    rng.shuffle(pairs)
    pairs_path = args.out_dir / f"programmatic_pairs_{len(pairs)}.jsonl"
    with pairs_path.open("w", encoding="utf-8") as fh:
        for p in pairs:
            fh.write(json.dumps(p, ensure_ascii=False) + "\n")

    summary = {
        "dataset_version": version,
        "total_train_rows": len(rows),
        "dense_prompts_exported": args.dense_prompts,
        "dense_prompts_path": str(prompts_path.relative_to(ROOT)),
        "programmatic_pairs_total": len(pairs),
        "programmatic_pairs_path": str(pairs_path.relative_to(ROOT)),
        "counts_by_type": dict(counts),
    }
    (args.out_dir / "programmatic_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
