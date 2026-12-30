#!/usr/bin/env python3
"""R35. Upload this file and r35_problems_100.jsonl to /content on a T4.
In a fresh Colab GPU runtime with CUDA PyTorch:
%pip install -q transformers==4.57.3 accelerate==1.12.0 bitsandbytes==0.48.2 sympy numpy
!python r35_routing_colab.py --pilot
!python r35_routing_colab.py
!python r35_routing_colab.py --analyze

Rerun the same command after interruption. Pilot calls are reused in full.
For VM replacement use --out /content/drive/MyDrive/r35_out on mounted Drive
from the start. Default /content is ephemeral. Allow ~35 GB free model cache.
Offline --mock uses only NumPy and SymPy and an isolated output directory.

Sample: pinned MATH-500 test.jsonl URL in each row. Exclude [asy] diagrams.
Keep answers matching ELIGIBLE after stripping spaces. Sort each level by
SHA256("R35:"+unique_id) ascending, take first 25, interleave 1,4,2,5.
Hard = levels 4/5, independent of predictions and outcomes.
Cost = synchronized serial GPU wall seconds per request, including prefill,
excluding loading, warmup, tokenization and grading. No assumed API prices.
"""

import argparse
import ast
import gc
import hashlib
import itertools
import json
import os
import re
import time
from pathlib import Path

import numpy as np
import sympy as sp

DATA = Path(__file__).with_name("r35_problems_100.jsonl")
DIGEST = "1fb76d3b2f7b2364de731b1934f0dad62f0920ce954b6568536e34417e218d8e"
ELIGIBLE = r"-?(?:\d+(?:\.\d+)?|\\d?frac\{\d+\}\{\d+\}|\d*\\sqrt\{\d+\}|\d*\\pi)"
MODELS = {
    "small": ("Qwen/Qwen3-1.7B", "70d244cc86ccca08cf5af4e1e306ecf908b1ad5e"),
    "strong": ("Qwen/Qwen3-14B", "40c069824f4251a91eefaf281ebe4c544efd3e18"),
}
ASK = """You are a routing gate. Without solving the problem, decide whether a small
model can solve it reliably (EASY) or a stronger model is needed (HARD).
Reply with exactly one word: EASY or HARD.

{problem}"""
TRY = r"""Solve the math problem below. Show concise work. End with exactly two lines.
Replace VALUE with the exact scalar answer, without units, using integers,
decimals, fractions, sqrt or pi. Replace N with your estimated probability
in integer percent (0 to 100) that your answer is correct.
Answer: \boxed{VALUE}
Confidence: N

Problem:
"""
THRESHOLD = 80
LIMIT = 1024
ARMS = ("always_small", "always_strong", "router_a", "router_b")


def dataset():
    data = DATA.read_bytes()
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError("Frozen dataset hash mismatch")
    rows = [json.loads(line) for line in data.splitlines()]
    if len(rows) != 100 or len({p["id"] for p in rows}) != 100:
        raise ValueError("Expected 100 unique problems")
    for i, p in enumerate(rows):
        if (
            p["level"] != (1, 4, 2, 5)[i % 4]
            or p["hard"] != (p["level"] >= 4)
            or not re.fullmatch(ELIGIBLE, p["answer"].replace(" ", ""))
            or not grade(p["answer"], p["answer"])
        ):
            raise ValueError(p["id"])
    return rows


def scalar(s):
    """Parse a bounded scalar grammar. Never eval or sympify model text."""
    s = s.strip().strip("$").strip().replace("−", "-").replace("π", "pi")
    if len(s) > 128:
        raise ValueError
    s = re.sub(r"\\(?:left|right|,|!)", "", s)
    s = re.sub(r"\\(?:cdot|times)|×", "*", s).replace("\\pi", "pi")
    s = s.replace("\\sqrt", "sqrt").replace("^", "**")
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+", s):
        s = s.replace(",", "")
    for _ in range(5):
        s = re.sub(r"\\[dt]?frac\s*\{([^{}]+)\}\s*\{([^{}]+)\}", r"((\1)/(\2))", s)
        s = re.sub(r"sqrt\s*\{([^{}]+)\}", r"sqrt(\1)", s)
    s = re.sub(r"(?<=[0-9)])\s*(?=pi|sqrt|\()", "*", s)
    if not re.fullmatch(r"[0-9pisqrt.()+*/ \-]+", s):
        raise ValueError
    tree = ast.parse(s, mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 50:
        raise ValueError

    def read(n):
        if isinstance(n, ast.Constant) and type(n.value) in (int, float):
            return sp.Rational(ast.get_source_segment(s, n))
        if isinstance(n, ast.Name) and n.id == "pi":
            return sp.pi
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            return (-1 if isinstance(n.op, ast.USub) else 1) * read(n.operand)
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "sqrt"
            and len(n.args) == 1
            and not n.keywords
        ):
            arg = read(n.args[0])
            if arg.is_Rational and arg >= 0:
                return sp.sqrt(arg)
        if isinstance(n, ast.BinOp):
            a, b = read(n.left), read(n.right)
            if isinstance(n.op, ast.Add):
                return a + b
            if isinstance(n.op, ast.Sub):
                return a - b
            if isinstance(n.op, ast.Mult):
                return a * b
            if isinstance(n.op, ast.Div) and b != 0:
                return a / b
            if (
                isinstance(n.op, ast.Pow)
                and isinstance(n.right, ast.Constant)
                and b.is_Integer
                and 0 <= b <= 12
                and s.count("**") == 1
            ):
                return a**b
        raise ValueError

    return read(tree.body)


def grade(answer, gold):
    try:
        return bool(sp.simplify(scalar(answer) - scalar(gold)) == 0)
    except (ValueError, SyntaxError, TypeError, ArithmeticError, RecursionError):
        return False


def extract(raw):
    conf = re.findall(r"(?im)^\s*confidence:\s*(100|[0-9]{1,2})%?[ \t]*$", raw)
    answer = ""
    if "\\boxed{" in raw:
        tail = raw.rsplit("\\boxed{", 1)[1]
        depth = 1
        for i, c in enumerate(tail):
            depth += (c == "{") - (c == "}")
            if depth == 0:
                answer = tail[:i].strip()
                break
    else:
        lines = re.findall(r"(?im)^[ \t]*(?:final )?answer:[ \t]*(.+)$", raw)
        if lines:
            answer = lines[-1].strip()
    return answer, int(conf[0]) if len(conf) == 1 else None


def gpu_generator(role):
    import torch
    from transformers import (
        AutoModelForCausalLM,
        AutoTokenizer,
        BitsAndBytesConfig,
        GenerationConfig,
    )

    if not torch.cuda.is_available():
        raise RuntimeError("Select a GPU runtime")
    name, revision = MODELS[role]
    tokenizer = AutoTokenizer.from_pretrained(name, revision=revision)
    quant = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.float16,
    )
    model = AutoModelForCausalLM.from_pretrained(
        name,
        revision=revision,
        quantization_config=quant,
        device_map={"": 0},
        dtype=torch.float16,
        attn_implementation="sdpa",
    ).eval()
    stops = model.generation_config.eos_token_id
    stops = stops if isinstance(stops, list) else [stops]
    tags = [tokenizer.convert_tokens_to_ids(t) for t in ("<think>", "</think>")]

    @torch.inference_mode()
    def generate(prompt, limit):
        chat = tokenizer.apply_chat_template(
            [{"role": "user", "content": prompt}],
            tokenize=False,
            add_generation_prompt=True,
            enable_thinking=False,
        )
        inputs = tokenizer(chat, return_tensors="pt", add_special_tokens=False).to(
            "cuda"
        )
        size = inputs.input_ids.shape[1]
        # Greedy is temperature zero. Sampling parameters are inactive.
        config = GenerationConfig(
            max_new_tokens=limit,
            do_sample=False,
            num_beams=1,
            eos_token_id=stops,
            pad_token_id=tokenizer.pad_token_id,
            suppress_tokens=tags,
            use_cache=True,
        )
        torch.cuda.synchronize()
        start = time.perf_counter()
        output = model.generate(**inputs, generation_config=config)
        torch.cuda.synchronize()
        elapsed = time.perf_counter() - start
        ids = output[0, size:].tolist()
        if any(t in ids for t in tags):
            raise RuntimeError("Unexpected thinking token")
        return {
            "chat": chat,
            "prompt_tokens": size,
            "completion_tokens": len(ids),
            "thinking_tokens": 0,
            "wall_seconds": elapsed,
            "token_ids": ids,
            "raw": tokenizer.decode(ids, skip_special_tokens=True),
            "truncated": ids[-1] not in stops,
        }

    generate("Count from 1 to 10.", 12)
    return generate


def save(path, value, durable=True):
    temp = path.with_suffix(".tmp")
    with temp.open("w") as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.flush()
        if durable:
            os.fsync(f.fileno())
    os.replace(temp, path)


def mock_call(stage, i, p):
    good = i % 3 != 1 if stage == "small" else i % 5 != 4
    answer = p["answer"] if good else "-999999"
    conf = [100, 20, 80, 79, 90, None][i % 6]
    raw = "Answer: \\boxed{" + answer + "}\nConfidence: " + str(conf)
    if stage == "gate":
        raw = ["EASY", "HARD", "?", "HARD"][i % 4]
    return {
        "raw": raw,
        "prompt_tokens": 30,
        "completion_tokens": 2 if stage == "gate" else 20,
        "thinking_tokens": 0,
        "wall_seconds": {"gate": 0.25, "small": 1.0, "strong": 4.0}[stage],
        "truncated": False,
    }


def collect(rows, root, mock=False, analyze=False):
    manifest = {
        "script": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "dataset": DIGEST,
        "models": MODELS,
        "mock": mock,
        "quantization": "NF4 double FP16",
        "temperature": 0,
        "do_sample": False,
        "thinking_budget": 0,
        "max_new_tokens": LIMIT,
        "classifier_tokens": 8,
        "router_a": ASK,
        "router_b_and_both_solvers": TRY + "{problem}",
        "accept_at": THRESHOLD,
        "invalid_route": "strong",
    }
    meta = root / "manifest.json"
    if not analyze:
        root.mkdir(parents=True, exist_ok=True)
        if not mock:
            import accelerate
            import bitsandbytes
            import torch
            import transformers

            manifest.update(
                gpu=torch.cuda.get_device_name(),
                torch=torch.__version__,
                transformers=transformers.__version__,
                bnb=bitsandbytes.__version__,
                accelerate=accelerate.__version__,
            )
        if meta.exists():
            if json.loads(meta.read_text()) != json.loads(json.dumps(manifest)):
                raise ValueError(
                    "Run configuration changed. Use a new output directory."
                )
        elif any(root.iterdir()):
            raise ValueError("Nonempty directory without manifest")
        else:
            save(meta, manifest)
    else:
        stored = json.loads(meta.read_text())
        if any(stored[k] != v for k, v in json.loads(json.dumps(manifest)).items()):
            raise ValueError("Incompatible checkpoint")
    results = [{"id": p["id"], "hard": p["hard"], "gold": p["answer"]} for p in rows]
    calls = 0
    for role, stages in [("small", ("gate", "small")), ("strong", ("strong",))]:
        generate = None
        for i, (p, result) in enumerate(zip(rows, results)):
            for stage in stages:
                path = root / f"{i:03d}_{stage}.json"
                prompt = (
                    ASK.format(problem=p["problem"])
                    if stage == "gate"
                    else TRY + p["problem"]
                )
                if path.exists():
                    record = json.loads(path.read_text())
                    if (record["id"], record["stage"], record["prompt"]) != (
                        p["id"],
                        stage,
                        prompt,
                    ):
                        raise ValueError(path)
                else:
                    if analyze:
                        raise ValueError(f"Incomplete run, missing {path}")
                    if mock:
                        record = mock_call(stage, i, p)
                    else:
                        if generate is None:
                            generate = gpu_generator(role)
                        record = generate(prompt, 8 if stage == "gate" else LIMIT)
                    record.update(
                        id=p["id"], stage=stage, prompt=prompt, model=MODELS[role][0]
                    )
                    if stage == "gate":
                        label = record["raw"].strip().upper()
                        record["prediction"] = (
                            label if label in ("EASY", "HARD") else None
                        )
                    else:
                        answer, confidence = extract(record["raw"])
                        record.update(
                            answer=answer,
                            confidence=confidence,
                            correct=grade(answer, p["answer"]),
                        )
                    save(path, record, durable=not mock)
                    calls += 1
                    if not mock:
                        print(i + 1, stage, record["completion_tokens"], flush=True)
                result[stage] = record
        del generate
        gc.collect()
        if not mock and not analyze:
            torch.cuda.empty_cache()
    return results, calls


def policies(row):
    a = "small" if row["gate"]["prediction"] == "EASY" else "strong"
    confidence = row["small"]["confidence"]
    accept = (
        bool(row["small"]["answer"])
        and confidence is not None
        and confidence >= THRESHOLD
    )
    paths = [
        ("small",),
        ("strong",),
        ("gate", a),
        ("small",) if accept else ("small", "strong"),
    ]
    outcomes = {}
    for arm, path in zip(ARMS, paths):
        metrics = {
            k: sum(row[s][k] for s in path)
            for k in (
                "wall_seconds",
                "prompt_tokens",
                "completion_tokens",
                "thinking_tokens",
            )
        }
        metrics.update(
            accuracy=int(row[path[-1]]["correct"]), strong_rate=int("strong" in path)
        )
        outcomes[arm] = metrics
    return outcomes


def post_analysis(rows, draws=10000):
    """Stratified paired percentile bootstrap. Same sampled problems across arms."""
    hard = np.array([r["hard"] for r in rows])
    outcomes = [policies(r) for r in rows]
    keys = list(outcomes[0][ARMS[0]])
    x = np.array(
        [[[o[a][k] for k in keys] for a in ARMS] for o in outcomes], dtype=float
    )
    rng = np.random.default_rng(35)
    strata = [np.flatnonzero(hard == h) for h in (False, True)]
    # Resample counts rather than materializing a draws x problems x arms tensor.
    counts = np.zeros((draws, len(rows)))
    for ix in strata:
        counts[:, ix] = rng.multinomial(len(ix), np.ones(len(ix)) / len(ix), size=draws)
    boot = (counts @ x.reshape(len(rows), -1) / len(rows)).reshape(draws, len(ARMS), -1)

    def estimates(point, samples):
        lo, hi = np.percentile(samples, [2.5, 97.5], axis=0)
        return {
            key: {"mean": float(m), "ci95": [float(l), float(h)]}
            for key, m, l, h in zip(keys, point, lo, hi)
        }

    mean = x.mean(axis=0)
    summary = {a: estimates(mean[i], boot[:, i]) for i, a in enumerate(ARMS)}
    deltas = {
        ARMS[i] + " minus " + ARMS[j]: estimates(
            mean[i] - mean[j], boot[:, i] - boot[:, j]
        )
        for j, i in itertools.combinations(range(len(ARMS)), 2)
    }
    traffic = []
    easy_mean, hard_mean = (x[ix].mean(axis=0) for ix in strata)
    for share in (0.1, 0.3, 0.5):
        mix = (1 - share) * easy_mean + share * hard_mean
        for arm, values in zip(ARMS, mix):
            traffic.append(
                dict(hard_share=share, arm=arm, **dict(zip(keys, values.tolist())))
            )

    buckets = []
    for low, high in [(0, 19), (20, 39), (40, 59), (60, 79), (80, 100), (None, None)]:
        subset = [
            r["small"]
            for r in rows
            if (
                r["small"]["confidence"] is None
                if low is None
                else r["small"]["confidence"] is not None
                and low <= r["small"]["confidence"] <= high
            )
        ]
        buckets.append(
            {
                "bucket": "missing" if low is None else f"{low}-{high}",
                "n": len(subset),
                "mean_confidence_pct": float(np.mean([s["confidence"] for s in subset]))
                if subset and low is not None
                else None,
                "accuracy_pct": 100 * sum(s["correct"] for s in subset) / len(subset)
                if subset
                else None,
            }
        )
    return {
        "n": len(rows),
        "draws": draws,
        "seed": 35,
        "arms": summary,
        "paired_deltas": deltas,
        "calibration_all_small_attempts": buckets,
        "traffic_per_request": traffic,
        "gate_counts": {
            str(label): sum(r["gate"]["prediction"] == label for r in rows)
            for label in ("EASY", "HARD", None)
        },
        "truncated": {
            s: sum(r[s]["truncated"] for r in rows) for s in ("gate", "small", "strong")
        },
    }


def self_test(rows):
    import tempfile

    assert grade("0.5", r"\frac{1}{2}") and grade("sqrt(12)", r"2\sqrt{3}")
    assert grade(r"\frac{6\pi}{3}", "2*pi") and not grade("0.333", "1/3")
    assert not grade("1/0", "0") and not grade("foo()", "1")
    assert extract(r"\boxed{\frac{1}{2}}" + "\nConfidence: 101") == (
        r"\frac{1}{2}",
        None,
    )
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        pilot, n = collect(rows[:6], root, True)
        assert n == 18 and collect(rows[:6], root, True) == (pilot, 0)
        (root / "002_small.json").unlink()
        assert collect(rows[:6], root, True) == (pilot, 1)
        full, n = collect(rows, root, True)
        assert n == 282 and collect(rows, root, True, True) == (full, 0)
        stats = post_analysis(pilot)
        assert stats == post_analysis(pilot)
        assert stats["arms"]["always_small"]["accuracy"]["mean"] == 4 / 6
        assert stats["arms"]["router_b"]["wall_seconds"]["mean"] == 3
        assert policies(pilot[2])["router_a"]["wall_seconds"] == 4.25
        assert policies(pilot[2])["router_b"]["strong_rate"] == 0
        assert policies(pilot[5])["router_b"]["strong_rate"] == 1
        assert sum(b["n"] for b in stats["calibration_all_small_attempts"]) == 6
        assert len(stats["traffic_per_request"]) == 12
        assert np.isclose(stats["traffic_per_request"][3]["wall_seconds"], 1 + 4 * 0.1)
        assert stats["paired_deltas"]["always_strong minus always_small"][
            "wall_seconds"
        ]["ci95"] == [3, 3]
        for row in full:
            row["strong"]["correct"] = row["small"]["correct"]
        assert post_analysis(full)["paired_deltas"]["always_strong minus always_small"][
            "accuracy"
        ]["ci95"] == [0, 0]
    print(
        "Passed grading, routing, resume, pilot expansion, paired bootstrap and traffic tests"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("/content/r35_out"))
    for flag in ("pilot", "mock", "analyze", "self-test"):
        parser.add_argument("--" + flag, action="store_true")
    args = parser.parse_args()
    problems = dataset()
    if args.self_test:
        return self_test(problems)
    root = args.out / "mock" if args.mock else args.out
    rows, calls = collect(
        problems[:6] if args.pilot else problems, root, args.mock, args.analyze
    )
    report = post_analysis(rows)
    report.update(mock=args.mock, pilot=args.pilot)
    name = "pilot" if args.pilot else "full"
    save(root / f"{name}_results.json", [dict(r, policies=policies(r)) for r in rows])
    save(root / f"{name}_analysis.json", report)
    print(root, name, "n =", len(rows), "new calls =", calls)
    for arm, metrics in report["arms"].items():
        print(
            arm,
            "accuracy",
            metrics["accuracy"],
            "seconds/request",
            metrics["wall_seconds"],
        )


if __name__ == "__main__":
    main()
