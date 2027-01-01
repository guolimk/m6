# Design & Validation Notes

## Pipeline (P0–P7)

- **P0 Parse** — read labels (`A-B.conf`, baseline `period_hl.conf`) and 49-number rankings (`.yaml` training, `.log` unlabeled). Convert each ranking to a `{number: rank}` map.
- **P1 Features** — per (period, number): normalized rank under each of the 9 methods.
- **P2 Signal check** — per method: mean/median winner rank, "kept-half" ratio (rank > 24.5), mutual information between high-rank and winner.
- **P3 Scoring** — pointwise logistic regression (pure Python; class-balanced, L2) over selected methods. `select` uses greedy forward selection to drop redundant methods.
- **P4 Conformal calibration** — collect winner "score-ranks" from walk-forward, take the empirical quantile to get the smallest pool size `k` reaching a target coverage (P50, P90).
- **P5 Adaptive** — online drift controller: expand `k` when recent-window coverage < target, shrink when above target + slack.
- **P6 Walk-forward backtest** — rolling origin; only data before `t` trains the model for `t`.
- **P7 Online iteration** — reflux real labels, re-verify each period with only earlier labels, re-calibrate, and roll back if live coverage degrades or the baseline beats the model.

## Rank fusion (portfolio)

`Fused(w)` blends LR and ztotal in **rank space**:

```
score(n) = w * rank_LR(n) + (1 - w) * rank_ztotal(n)      # lower is better
```

`w = 0.5` is the neutral default. Small pools favor LR (`w` high); coverage favors the fusion, which hedges model risk.

## Dual recipe (default)

- **Compact pool** = LR(`ztotal,total`) top-`k`, `k` from P50 calibration → smallest set, best small-pool hit rate.
- **Conservative pool** = Fused(w=0.5) top-`k`, `k` from P90 calibration → high coverage.

## Validation on 258–267 (trained on 208–257)

Real draws: 258:46 259:22 260:20 261:24 262:30 263:9 264:21 265:49 266:8 267:40.

Online (each period uses only earlier real labels):

| model | k=1 | k=2 | k=5 | k=10 | k=15 | k=16 | k=20 |
|---|---|---|---|---|---|---|---|
| ztotal | 10% | 20% | 30% | 60% | 80% | 100% | 100% |
| LR(ztotal,total) | 30% | 50% | 60% | 70% | 80% | 80% | 100% |
| Fused(w=0.5) | 30% | 30% | 40% | 70% | 90% | 100% | 100% |

Dual recipe online result: compact 5/10 = 50%; conservative Fused@16 = **10/10 = 100%** (rollback: none).

Honest caveats:
- The frozen model (trained only on 208–257, no reflux) got conservative 8/10 = 80%; it missed 261 and 262 at 15 codes. Online reflux (re-training on 258–261 real labels) is what recovered them — this is why P7 matters.
- 10 periods is a small sample; keep the live monitor running on each new batch.
- The best guaranteed coverage needs ~16 codes here, just above the 15-code cap; `w=0.45` reached 100% at 15 codes on this batch but base calibration still labels k=16, so the default stays `w=0.5` to avoid tuning to the test batch.
