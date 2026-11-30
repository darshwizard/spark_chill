# Raw results (2026-11-29, room 25.6 °C)

| File | Run |
|---|---|
| `stock-full-load.csv` | Full CPU+GPU load on the stock EC curve; aborted at 84 °C after 44 s |
| `forced100-full-load.csv` | Full load, policy input pinned at 101 °C (fans 100%), 300 s |
| `policy-input-idle.log`, `policy-input-sweep.log` | Idle sweeps of the policy input (60–101 °C) → duty/RPM step table |
| `runs/gpu-*` | spark_chill controller + throttle backstop, GPU-only burn 360 s + 150 s cooldown |
| `runs/full-*` | Same, full CPU+GPU load 600 s + 150 s cooldown |
| `stock-fan-observations.csv` | Stock-firmware fan speed vs hottest temperature from 15 LLM benchmark runs on this Spark (Nov 2–3, 2026, EC 3.13.7, automatic fans), binned to 0.5 °C × 25 RPM with sample counts. Feeds the README's measured chart. |
| `forum-reports.csv` | Other owners' published readings and power-off temperatures, with firmware and source links. |
| `soak-inkling/` | 30-min real inference soak (Inkling-2-Mini, 4 x 131K clients), fans 100%; phase A inference only, phase B + all-core CPU. `samples.csv` here uses °C (not deci-°C) and per-zone columns. |
| `soak-3h/` | 3-hour inference soak on the installed services (Inkling-2-Mini, 4 x 131K clients), 2026-11-29/30. Same columns as `throttle-soak.sh` writes: `hottest_c` in °C, `policy_deci_c` in deci-°C. |
| `ec-3.5.8/` | A second Spark on EC 3.5.8, 20-core CPU load (`tools/cpu-load-test.py`, phase `cpu20`): `stock.jsonl` on NVIDIA's curve (stopped at 90 °C; an earlier version of the test with per-sensor temperatures), `acpi100.jsonl` with ACPI fan level 100, `throttle300.jsonl` 300 s with the spark_chill throttle. See [docs/ec-3.5.8.md](../docs/ec-3.5.8.md). |
| `runs/backstop-*` | Same, full load 300 s with throttle engage lowered to 78 °C to prove the backstop |

`runs/*-samples.csv` columns: `t` (s), `phase`, `hottest` (**deci-°C**, max of all ACPI
thermal zones), `gpuC`, `policy` (deci-°C sent to the EC, 0 = released), `duty` (%),
`rpm0`/`rpm1`, `throttle` (throttle level 0–1), `gpuMHz`, `gpuW`, `cpu0MHz`.
`runs/*-controller.jsonl` is the controller's own log (driver status with serial omitted).
