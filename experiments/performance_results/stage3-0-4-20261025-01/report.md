# Measured multi-UAV performance

Single worker, shortest only. Three independent seeded geographies per measured cell; repeats are not independent samples.
Wall times include initialization, 5-s history capture, audits and periodic durable saves; exclude final read/export validation. Timers overlap and must not be summed.
Peak working set is OS process peak including imports; tracemalloc/cProfile only in labelled diagnostic runs. Not browser FPS or concurrent API throughput.

| Workload | UAV | Orders | N | Wall mean s | Wall min–max s | Peak memory max MiB | Delivered mean | Pending max | Wait mean s | Wait P95 mean s | Delivered/sim h mean |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| normal | 1 | 20 | 3 | 4.939 | 4.730–5.056 | 75.082 | 20.000 | 0 | 2875.287 | 5446.733 | 11.893 |
| normal | 3 | 20 | 3 | 2.143 | 2.077–2.190 | 63.180 | 20.000 | 0 | 862.500 | 1812.067 | 33.964 |
| normal | 5 | 20 | 3 | 1.644 | 1.604–1.671 | 61.121 | 20.000 | 0 | 454.043 | 910.200 | 59.269 |
| normal | 10 | 20 | 3 | 1.322 | 1.237–1.449 | 60.199 | 20.000 | 0 | 151.377 | 304.933 | 118.099 |
| normal | 5 | 60 | 3 | 17.208 | 16.824–17.863 | 108.449 | 60.000 | 0 | 1666.167 | 3328.267 | 59.273 |
| normal | 10 | 120 | 3 | 69.320 | 69.004–69.796 | 248.418 | 120.000 | 0 | 1666.595 | 3329.200 | 118.551 |
| dynamic | 1 | 20 | 3 | 4.890 | 4.850–4.950 | 75.621 | 20.000 | 0 | 2830.287 | 5356.733 | 11.893 |
| dynamic | 3 | 60 | 3 | 23.199 | 23.014–23.491 | 115.930 | 60.000 | 0 | 2712.956 | 5147.867 | 35.589 |
| dynamic | 5 | 60 | 3 | 17.561 | 17.210–17.859 | 112.078 | 60.000 | 0 | 1501.167 | 2998.267 | 59.273 |
| dynamic | 10 | 120 | 3 | 71.781 | 70.211–73.707 | 261.277 | 120.000 | 0 | 1336.595 | 2671.267 | 117.666 |
| recovery | 1 | 20 | 3 | 0.062 | 0.058–0.066 | 41.516 | 0.000 | 0 | 0.000 | 0.000 | 0.000 |
| recovery | 3 | 20 | 3 | 6.608 | 6.516–6.683 | 84.469 | 19.000 | 0 | 2528.367 | 5054.733 | 11.891 |
| recovery | 5 | 60 | 3 | 27.753 | 27.657–27.909 | 130.992 | 59.000 | 0 | 2612.211 | 5130.200 | 35.032 |
| recovery | 10 | 120 | 3 | 83.593 | 82.723–84.296 | 265.199 | 119.000 | 0 | 1757.884 | 3561.333 | 93.607 |
| recovery | 16 | 60 | 3 | 16.263 | 16.132–16.492 | 131.891 | 59.000 | 0 | 350.648 | 670.667 | 140.180 |

## Coverage and caveats

Measured 49 executions; distinct configuration/seed observations: 45 (paired across fleet sizes; not that many independent random samples).
Naturally completed: 48; resource/time-limited: 1. Limited diagnostic runs are excluded from the main table.
Failed or budget-unrun: 0. Exact requested/supplemental coverage: matrix.json.
20 UAV is unsupported by the current validated model (max 16). 16 UAV is supplementary, not a substituted successful 20-UAV test.
Same load/seed/mode shares orders and releases across fleet sizes; aircraft IDs/heights and recovery fault count differ. One-UAV recovery cannot succeed without a healthy replacement.
Waiting metrics cover first observed departure per order. not_departed_count/pending_count keep excluded observations visible. P95 is nearest rank; averaged per-run P95 is not pooled P95.
Busy fraction integrates start-to-return/cancellation attempt intervals over fleet*observed simulation seconds, including service/return, excluding charging/emergency.
No Wh estimate. No statistical significance claim from three seeds. No frontend frame-rate acceptance inferred from backend measurements.

## Deterministic rechecks

```json
[
  {
    "name": "normal-u10-o120-s42-r1",
    "baseline": "normal-u10-o120-s42-r0",
    "business_equal": true,
    "diagnostic": false,
    "save_interval": 60,
    "comparison_status": "PAIRED_COMPLETE"
  },
  {
    "name": "recovery-u5-o60-s42-r1",
    "baseline": "recovery-u5-o60-s42-r0",
    "business_equal": true,
    "diagnostic": false,
    "save_interval": 60,
    "comparison_status": "PAIRED_COMPLETE"
  },
  {
    "name": "recovery-u5-o60-s42-r2",
    "baseline": "recovery-u5-o60-s42-r0",
    "business_equal": null,
    "diagnostic": true,
    "save_interval": 60,
    "comparison_status": "CUTOFF_NOT_COMPARABLE"
  },
  {
    "name": "recovery-u5-o60-s42-r3",
    "baseline": "recovery-u5-o60-s42-r0",
    "business_equal": true,
    "diagnostic": false,
    "save_interval": 30,
    "comparison_status": "PAIRED_COMPLETE"
  }
]
```
