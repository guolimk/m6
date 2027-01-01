---
name: lottery-pool-forecast
description: Forecast and verify minimal candidate-number pools likely to contain the winning draw, from historical kill-method ranking data. Use when asked to predict, backtest, verify pools against real draws, or tune the pool model.
---

# Lottery Pool Forecast

Build the smallest candidate-number pool (1–49) that is very likely to contain the next winning draw, from historical "kill-method" ranking data. The model is a walk-forward pipeline; never train on labels >= the period being predicted.

## Data layout (project root)

- `logs/period_hl.conf` — historical labels, one per line `period:winning_number` (e.g. `257:7`).
- `logs/208-257.yaml` — training features: per period, 9 kill-methods, each a 49-number ranking (front = most likely to be killed = least likely to draw).
- `logs/<range>.log` — unlabeled features for periods to predict (same 9-method format, line ends with `<period>_stats/cal/alllest/<method>(杀)`).
- `logs/<range>.conf` — real labels of previously-predicted periods, used for reflux verification.
- Engine: `tools/pool_forecast.py` (pure Python, no deps). Run it from `tools/`.

Semantics: a higher rank means the number was "less killed" and is more likely to be the winning draw. The winner tends toward the high-rank end (ztotal is the strongest single method).

## Actions

**Analyze** — signal strength per method and the coverage-vs-pool-size frontier:

```bash
python3 pool_forecast.py diagnose
```

**Optimize** — greedy de-redundancy of methods and honest walk-forward backtest:

```bash
python3 pool_forecast.py select --budget 15
python3 pool_forecast.py backtest
```

**Forecast** — the dual recipe: compact pool (P50 target, smallest) uses LR(`ztotal,total`); conservative pool (P90 target, high coverage) uses the fused rank portfolio Fused(w=0.5):

```bash
python3 pool_forecast.py predict --model dual --fuse-w 0.5 \
  --log ../logs/258-267.log --start 258 --end 267
```

To iterate after new draws are known, feed the reflowed features and labels back into training, then predict the next range:

```bash
python3 pool_forecast.py predict --model dual --fuse-w 0.5 \
  --extra-train ../logs/258-267.log --extra-labels ../logs/258-267.conf \
  --log ../logs/268-277.log --start 268 --end 277
```

**Verify (P7 online iteration)** — reflux real labels, re-verify each period using only labels before it, re-calibrate pool size, and trigger rollback when live coverage drops or the baseline beats the model:

```bash
python3 pool_forecast.py verify --fuse-w 0.5
```

Exit code is non-zero when a rollback is triggered. Compare `ztotal`, `LR`, and `Fused` online ranks in the candidate table before trusting a model.

## Rules

- Cover first, then minimize. Compact pool is 1–5 codes preferred; conservative pool aims ≤ 15–16 codes at ~90–100% coverage.
- Never calibrate or evaluate using labels of the period being predicted (that is leakage). The `verify` command already enforces walk-forward.
- Re-run `select`/`verify` after each new batch of real draws; if `Fused`/`LR` underperform `ztotal` on the new batch, fall back to `ztotal`.
- See `references/design.md` for the math (conformal calibration, rank fusion, drift control) and the 258–267 validation results.
