# Raw results (2026-11-29, room 25.6 °C)

| File | Run |
|---|---|
| `stock-full-load.csv` | Full CPU+GPU load on the stock EC curve; aborted at 84 °C after 44 s |
| `forced100-full-load.csv` | Full load, policy input pinned at 101 °C (fans 100%), 300 s |
| `policy-input-idle.log`, `policy-input-sweep.log` | Idle sweeps of the policy input (60–101 °C) → duty/RPM step table |
| `runs/gpu-*` | spark_chill controller + throttle backstop, GPU-only burn 360 s + 150 s cooldown |
| `runs/full-*` | Same, full CPU+GPU load 600 s + 150 s cooldown |
| `soak-inkling/` | 30-min real inference soak (Inkling-2-Mini, 4 x 131K clients), fans 100%; phase A inference only, phase B + all-core CPU. `samples.csv` here uses °C (not deci-°C) and per-zone columns. |
| `runs/backstop-*` | Same, full load 300 s with throttle engage lowered to 78 °C to prove the backstop |

`runs/*-samples.csv` columns: `t` (s), `phase`, `hottest` (**deci-°C**, max of all ACPI
thermal zones), `gpuC`, `policy` (deci-°C sent to the EC, 0 = released), `duty` (%),
`rpm0`/`rpm1`, `throttle` (spark-fand level 0–1), `gpuMHz`, `gpuW`, `cpu0MHz`.
`runs/*-controller.jsonl` is the controller's own log (driver status with serial omitted).
