# Model Routing Gate: Matched-Effort Small-to-Strong Routing Benchmarks

This repository holds two empirical studies of small-to-strong LLM routing:

1. **[Wave 3 Matched-Effort Study (`wave3-matched-effort/`, `n = 100` balanced Easy/Hard MATH, `Qwen3-1.7B → Qwen3-14B` NF4)](#wave-3-matched-effort-routing-study-n--100-math)** — removes the effort/ceiling confounds of the initial pilot by testing a genuine `+22.0 pp` accuracy gap (`56%` vs `78%`) under strictly matched `thinking_budget = 0`, greedy decoding (`temperature = 0`), identical prompts, and `10,000`-draw paired bootstrap CIs.
2. **[Initial CLI Pilot (`claude-routing-gate/`, `n = 10` SUITE14 coding tasks, Haiku → Opus)](claude-routing-gate/)** — where Haiku already solved `10/10` and the gate labeled `10/10` `EASY`, exposing the ceiling-task confound that motivated the Wave 3 matched-effort replication.

---

## Wave 3 Matched-Effort Routing Study (`n = 100` MATH)

### Executive Summary

When you test small-model routing on a benchmark where the strong model genuinely beats the small model by **`+22.0 pp`** (`Qwen3-14B`: **78.0%** vs `Qwen3-1.7B`: **56.0%**, 95% CI `[+12.0, +31.0]`, matched `thinking_budget = 0` and identical NF4 quantization), **both standard small-model routing architectures fail in two completely different ways**:

1. **The strong model actually wrote `100` FEWER completion tokens than the small model:** `Qwen3-14B` averaged **`237.2` completion tokens** (`21.68 s`) vs `Qwen3-1.7B`'s **`337.2` completion tokens** (`19.12 s`; `−100.0 tok` `[−138.8, −62.9]`), because small models ramble when stuck.
2. **Router A (Upfront Small-Model `EASY` / `HARD` Gate) broke on instruction following (`95/100` unparseable):** **`85/100`** calls ignored the one-word routing instruction and immediately began solving the math problem (`"We are given $ a = 8..."`), hitting the 8-token classifier cap (`9/100` emitted Markdown `**HARD**`, `1/100` embedded `HARD` in a sentence, and only `5/100` returned clean `EASY`). Fail-safe routing therefore escalated **`95%`** of problems to `14B`—yielding identical accuracy (`78.0%`) at **`+0.43 s`** higher latency and **`+110.6`** extra prompt tokens (**`99%–104%`** of always-strong API cost).
3. **Router B (Self-Confidence Cascade: `1.7B` solves first, escalates if verbalized confidence `< 80%` or missing) leaked `−11.0 pp` accuracy AND ran `+8.37 s` SLOWER than calling `14B` directly:**
   - **`63/100`** `1.7B` attempts claimed **`≥80%` confidence** (mean claimed confidence: **`96.9%`**!), yet actual accuracy was only **`63.5%` (`40/63`)**—so **`23` wrong answers sailed right past the escalation gate claiming ~97% confidence**.
   - **`35/100`** omitted the `Confidence:` line completely (`45.7%` actual accuracy) and triggered fail-safe escalation **by format error rather than calibrated uncertainty**.
   - Only **`2/100`** actually admitted low confidence (`<80%`, `0/2` accurate).
   - Net result on 50/50 traffic: **`67.0%` accuracy** (`−11.0 pp` `[−18.0, −4.0]` vs `14B`), **`457.0` completion tokens** (`+219.8` MORE tokens than `14B`!), and **`30.05 s` wall latency** (`+8.37 s` SLOWER than `14B`!). Even at a `10×` strong-to-small API token price ratio, Router B's apparent `41%–49%` dollar discount comes mostly from format-failure escalations while silently dropping `−8.6` to `−11.0 pp` accuracy.

![Matched-effort accuracy, latency, and 10x API cost frontier](wave3-matched-effort/figures/r35_accuracy_latency_cost.png)

![Why both small-model routers failed: Router A instruction collapse and Router B overconfidence](wave3-matched-effort/figures/r35_router_failure_anatomy.png)

---

## Headline Results (`n = 100` Paired MATH Problems, `10,000` Bootstrap Draws)

| Policy | Accuracy (95% CI) | Easy (`n=50`) | Hard (`n=50`) | Escalated to 14B | Prompt Tok | Completion Tok | Wall Latency (s) | Rel. API Cost (`10×` ratio) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Always Small (`Qwen3-1.7B`)** | 56.0% `[49.0, 64.0]` | 44/50 (88%) | 12/50 (24%) | 0% | 142.6 | 337.2 | **19.12 s** | 12.6% |
| **Router B (`1.7B` Conf. Cascade `<80%`)** | 67.0% `[59.0, 75.0]` | 45/50 (90%) | 22/50 (44%) | 37% | 199.6 | 457.0 | 30.05 s | 59.2% |
| **Router A (`1.7B` Upfront Gate)** | **78.0%** `[71.0, 85.0]` | **49/50 (98%)** | **29/50 (58%)** | 95% | 253.3 | 246.8 | 22.11 s | 100.8% |
| **Always Strong (`Qwen3-14B`)** | **78.0%** `[71.0, 85.0]` | **49/50 (98%)** | **29/50 (58%)** | 100% | **142.6** | **237.2** | 21.68 s | 100.0% |

### Key Paired Contrasts (`10,000` Bootstrap Resamples)

| Contrast | Δ Accuracy (95% CI) | Δ Completion Tokens (95% CI) | Δ Wall Latency (95% CI) |
|---|---:|---:|---:|
| **Always Strong − Always Small** | **+22.0 pp** `[+12.0, +31.0]` | **−100.0** `[−138.8, −62.9]` | +2.56 s `[−0.20, +5.42]` |
| **Router A − Always Strong** | 0.0 pp `[0.0, 0.0]` | +9.7 `[+7.7, +12.5]` | **+0.43 s** `[+0.27, +0.56]` |
| **Router B − Always Strong** | **−11.0 pp** `[−18.0, −4.0]` | **+219.8** `[+162.5, +278.5]` | **+8.37 s** `[+4.37, +12.40]` |
| **Router B − Always Small** | +11.0 pp `[+4.0, +18.0]` | +119.8 `[+80.7, +163.3]` | +10.93 s `[+7.38, +14.88]` |

### Traffic-Mix Sensitivity (`10%`, `30%`, `50%` Hard Share)

| Hard Share | Arm | Accuracy | Strong Rate | Mean Wall (s) | Rel. API Cost (`5×`) | Rel. API Cost (`10×`) | Rel. API Cost (`20×`) |
|---:|---|---:|---:|---:|---:|---:|---:|
| **10% Hard** | Always Small (`1.7B`) | 81.6% | 0.0% | 11.39 s | 24.4% | 12.2% | 6.1% |
| **10% Hard** | Router B (Cascade) | 85.4% | 29.8% | 17.42 s | 63.5% | 51.3% | 45.2% |
| **10% Hard** | Router A (Upfront Gate) | 94.0% | 92.6% | 13.53 s | 103.9% | 99.4% | 97.1% |
| **10% Hard** | Always Strong (`14B`) | **94.0%** | 100.0% | 13.04 s | 100.0% | 100.0% | 100.0% |
| **30% Hard** | Always Small (`1.7B`) | 68.8% | 0.0% | 15.26 s | 24.9% | 12.4% | 6.2% |
| **30% Hard** | Router B (Cascade) | 76.2% | 33.4% | 23.74 s | 68.3% | 55.9% | 49.7% |
| **30% Hard** | Router A (Upfront Gate) | 86.0% | 93.8% | 17.82 s | 104.1% | 100.2% | 98.3% |
| **30% Hard** | Always Strong (`14B`) | **86.0%** | 100.0% | 17.36 s | 100.0% | 100.0% | 100.0% |

---

## Repository Structure

```text
model-routing-gate/
├── README.md                                  # This report
├── editorial/
│   └── substack_221297801_v4.md               # Substack essay (matched-effort findings)
├── wave3-matched-effort/
│   ├── r35_routing_colab.py                   # Standalone Colab T4 runner (matched effort, 10K bootstrap)
│   ├── r35_problems_100.jsonl                 # Frozen 100 balanced Easy/Hard MATH problems
│   ├── results/
│   │   ├── full_analysis.json                 # All 4 policies, paired CIs, calibration, traffic sensitivity
│   │   ├── full_results.json                  # Full 100-problem raw traces & grading
│   │   ├── pilot_analysis.json                # 6-problem smoke check summary
│   │   └── manifest.json                      # Pinned revisions, prompts, quantization & hardware
│   └── figures/
│       ├── r35_accuracy_latency_cost.png      # Accuracy, latency & 10x API cost across traffic mixes
│       └── r35_router_failure_anatomy.png     # Router A instruction collapse & Router B overconfidence
└── claude-routing-gate/                       # Original n=10 Haiku→Opus CLI pilot (ceiling benchmark)
```

---

## Reproducing on Colab GPU (T4 / L4 / A100)

```bash
pip install -q bitsandbytes sympy
python wave3-matched-effort/r35_routing_colab.py --pilot    # 6-problem smoke check (~8 min)
python wave3-matched-effort/r35_routing_colab.py            # Full 100-problem matched-effort sweep (~75 min on T4)
```

Pinned revisions: `Qwen/Qwen3-1.7B@70d244cc...`, `Qwen/Qwen3-14B@40c06982...`, NF4 double-quant FP16, `temperature = 0`, `do_sample = False`, `thinking_budget = 0`, `max_new_tokens = 1024`.

---

## Scope & Limitations

- **Single model family & math domain:** Tests `Qwen3-1.7B → Qwen3-14B` on competition math (MATH). Trained classifier routers (e.g., DeBERTa/embedding difficulty classifiers or logit-entropy gates) avoid Router A's instruction-following failure and Router B's verbalized overconfidence.
- **No constrained decoding on Router A:** Guided decoding / JSON grammar forcing `{"EASY","HARD"}` would fix the `85%` "started solving" failure, though it still wouldn't guarantee accurate difficulty discrimination without calibration data.
- **Pricing ratio is parameterized:** Because both models ran locally in NF4 on Colab T4, API dollar comparisons are shown parametrically at `5×`, `10×`, and `20×` strong-to-small token price ratios alongside raw token counts and wall-clock latency.
