# Test results

[← back to README](../README.md)

All tests ran on one DGX Spark (EC 3.13.7, SoC 2.158.15, BIOS 5.36_0ACUM028) in a room at
25.6 °C / 78 °F, on 2026-11-29. "Hottest" means the hottest of the seven ACPI thermal zones.
The raw data is in [`results/`](../results/README.md).

## Summary

| Test | Stock firmware | spark_chill |
|---|---|---|
| Full CPU + GPU load | **84.6 °C after 44 s** (stopped) | levels off **~81 °C**, peak 82.7 °C (10 min) |
| GPU-only load | — | steady **69.7 °C**, fans at 75% |
| AI inference, 4 long-context requests (20 min) | — | steady **~70.5 °C**, fans at 100% |
| AI inference + full CPU load (10 min) | — | **~84 °C** and still creeping slowly. The throttle is needed here. |

Clocks stayed at full speed in every test, and the throttle never had to act below 85 °C.

## Fan control under synthetic load

GPU load from a CUDA kernel ([`tools/burn.cu`](../tools/burn.cu)) plus `sha256sum` on all
20 CPU cores. The fan controller and throttle ran as they would in normal use.

| Load | Fans | Hottest | Throttle |
|---|---|---|---|
| GPU only, 6 min | stepped to 75% (~3750 RPM) | steady 69.7 °C | not needed |
| Full CPU + GPU, 10 min | 75% at 30 s, 100% by 60 s | ~80.8 °C, peaks 82.7 °C | not needed |
| Full CPU + GPU, throttle start lowered to 78 °C as a test | 100% | held ~76.7 °C | engaged and capped clocks, as designed |

After each run the fans returned to stock about 60–90 s after the load stopped.

## Real AI inference soak: does it keep heating up at full fan speed?

**Setup:**

- **Model and server:** Inkling-2-Mini on vLLM, 262K context, 4 concurrent sequences.
- **Requests:** four clients, each re-sending a fresh ~131K-token prompt as soon as the
  last one finished, so every request did a full prefill.
- **Machine settings:** fans fixed at 100%, stock clocks, throttle off.
- **Phases:** phase A ran 20 minutes of inference only. Phase B continued the inference
  for 10 minutes and added a full load on all CPU cores.

| | A: inference only | B: inference + full CPU |
|---|---|---|
| Hottest, steady | **~70.5 °C** (max 73.5) | **~83.5–84.5 °C** (max 84.7) |
| Trend | +0.4 °C per 10 min, effectively flat | still rising slowly at the end |
| GPU temperature / power / clock | 65 °C / 66 W / 2482 MHz | 71 °C / 58 W / 2390 MHz |
| CPU use | ~6% | ~100% |
| Throughput | 1967 prompt tokens/s, 4.8 generated tokens/s | 1972 prompt tokens/s, 4.7 generated tokens/s |
| Requests | 26 completed, 0 errors, all answers correct | |

**What this shows:**

- **AI inference alone is comfortable.** It's GPU-bound, barely uses the CPU, and settles
  around 70 °C with ~15 °C to spare.
- **Everything at once is borderline.** With the CPU also saturated it reached ~83 °C
  within two minutes and kept creeping up to 84.7 °C. A longer run would cross 85 °C,
  which is why the thermal throttle is part of the install.
- **The CPU and GPU share a power budget.** With the CPU busy, the GPU clocked about 4%
  lower, with no thermal throttling reported. Inference speed didn't change.

## Reliability checks

**Reboot (2026-11-29).** After a normal reboot:

- all three services started on their own, with no restarts
- the signed driver loaded 8 s after boot
- fan control was running at 14 s and had stepped to 40% by 16 s
- clocks were at full speed and the throttle was idle

**Failure modes under full CPU + GPU load** (fans at 100%,
[`tools/failure-tests.sh`](../tools/failure-tests.sh)):

| What we did | What happened | Peak |
|---|---|---|
| Froze the controller (`SIGSTOP`) | The driver dropped the fan input after **20.6 s** and the firmware took over. After unfreezing, control resumed in 0.7 s with no restart. | 82.0 °C |
| Stopped the fan service | Clean handover to the firmware within 2 s; took control again on start | 84.0 °C |
| Restarted the fan service at 100% | Clean takeover, no driver errors | — |
| Unloaded the driver | The fan service stopped with it and the firmware took over. At 85.5 °C the **throttle engaged on its own**. Both recovered on start. | 85.5 °C |
| `kill -9` on the controller | systemd restarted it within 3 s | — |

**Second Spark (2026-12-01),** same tests (GPU driver 595.99.02). All passed:

- **Frozen controller:** the driver dropped the fan input after 20.5 s, and the fans
  started slowing under firmware control. The systemd watchdog replaced the controller at
  30 s, and it was back in control 34 s after the freeze. Peak 78.3 °C.
- **Stopped fan service:** handed over within 2 s, and the fans had fallen to 61% 40 s
  later. Back to 100% on start. Peak 82.5 °C.
- **Restarted fan service:** clean, no driver errors. Peak 80.6 °C.
- **Unloaded driver:** the firmware took over and control came back on start. Peak 84.1 °C,
  so the throttle didn't need to act.

**Found and fixed:** at shutdown, `nvidia-smi` can fail just before systemd stops the
controller, which counted as a fault. The controller now tolerates up to 30 s of failed
GPU readings, using the ACPI zones (which include the GPU). A systemd watchdog now
restarts a hung controller within about 40 s.

**Throttle under real heat (2026-11-29).** Inkling-2-Mini inference with 4 long-context
clients plus an all-core CPU load for 40 minutes, then inference only for 10 minutes. The
installed services were in charge ([`tools/throttle-soak.sh`](../tools/throttle-soak.sh)).

| | Inference + full CPU, 40 min | Inference only, 10 min |
|---|---|---|
| Hottest | peak **85.0 °C**, steady ~83.5 °C, never above 85.5 °C | settled ~71 °C |
| Throttle | engaged 91% of the time at its lightest level (performance cores 3.9 → 3.8 GHz) | off; full clocks restored |
| Throughput | 2,071 prompt tokens/s, no measurable loss | — |
| Requests | 45 completed, 0 errors | |

The same combined load without the throttle was still climbing past 84.7 °C. A trim of
about 100 MHz on the performance cores was enough to stop it.

**3-hour inference soak (2026-11-29/30).** Inkling-2-Mini with 4 long-context clients for
3 hours, inference only, on the installed services
([`tools/throttle-soak.sh`](../tools/throttle-soak.sh) with phase 1 set to 0).

| | Hour 1 | Hour 2 | Hour 3 |
|---|---|---|---|
| Hottest, mean | 71.3 °C | 72.2 °C | 71.7 °C |
| Hottest, max | 75.4 °C | 75.9 °C | 75.9 °C |

- **No creep:** temperatures were flat from the first hour to the last.
- **Fans:** at 100% for 98% of the run. The fan setting changed only 3 times in 3 hours, so
  no cycling.
- **Throttle:** never engaged. Clocks stayed at full speed.
- **Requests:** 168 completed, 0 errors. 2,051 prompt tokens/s and 5.0 generated tokens/s.
- **Faults:** no fan-service restarts, faults or driver errors.

Raw data: [`results/soak-3h/`](../results/README.md).

**Same soak on the second Spark (2026-12-01).** Same model, clients and length:

| | Hour 1 | Hour 2 | Hour 3 |
|---|---|---|---|
| Hottest, mean | 70.2 °C | 70.9 °C | 70.5 °C |
| Hottest, max | 74.1 °C | 75.8 °C | 75.4 °C |

- **No creep.** It averaged about 1 °C cooler than the first Spark because its GPU drew
  about 10 W less (57 vs 67 W) at a slightly lower clock (2,406 vs 2,480 MHz) for the same
  throughput. This run used GPU driver 595.99.02 and the first Spark used 580.178.04, but
  a repeat on 580.178.04 drew the same power, so the gap is between the units, not the
  drivers. See [GPU driver 580 vs 595](#gpu-driver-580-vs-595-2026-12-02).
- **Fans:** this machine stayed below 75 °C almost the whole time, so the fans mostly ran at
  the 75% step (76% of the run) and at 100% for 23%. The fan setting changed 10 times in
  3 hours.
- **Throttle:** never engaged.
- **Requests:** 169 completed, 0 errors. 2,063 prompt tokens/s and 5.0 generated tokens/s.
- **Faults:** no fan-service restarts, faults or driver errors.

Raw data: `results/soak-3h-sparky2/`.

**Cold boot (2026-12-01).** A second Spark (EC 3.13.7, spark_chill 0.4.0) was powered off
for 23 minutes and switched back on. The driver loaded, and fan control and the throttle
were running within about 20 s of the first boot log line, with no restarts or errors.

**Not yet tested:** days of uptime.

## EC 3.5.8 (a second Spark)

On EC 3.5.8 spark_chill installs only the throttle. A 20-core CPU load that reached
90 °C in about 35 s on NVIDIA's fan curve held at about 84 °C with the throttle, peaking at
87.2 °C. Details, and why the fans are left alone there: [EC 3.5.8](ec-3.5.8.md).

## Two Sparks, same load (2026-12-01)

The second Spark was moved to EC 3.13.7 and given the same install. Both ran the same
5-minute, 20-core CPU test ([`tools/cpu-load-test.py`](../tools/cpu-load-test.py) with
`300 90`), one machine at a time. The fans really ran at 100% on both: about 4,300/4,400
RPM measured, against about 2,020 at idle.

| | Idle | +10 s | +60 s | Max | Mean after 60 s | Throttle on after 60 s |
|---|---|---|---|---|---|---|
| Spark 1 | 42.0 | 73.9 | 80.8 | 85.2 | 84.0 °C | 11% |
| Spark 2 | 44.8 | 81.4 | 82.8 | 86.9 | 84.1 °C | 100% |

- **Units differ.** Spark 2 heated faster in the first 10 s and needed the throttle
  almost all the time. A few degrees between two units of the same model is normal (chip,
  thermal paste); the fans weren't the difference.
- **Both stayed safe.** The throttle never went past level 0.05 on either machine.
- On Spark 2 the fan speed read 0 RPM for single half-second samples twice while the fans
  were at full speed. Speeds before and after were normal and the temperature didn't move,
  so these are bad sensor reads, not stops.

Raw data: [`results/ec-3.13.7/`](../results/README.md) and `results/ec-3.13.7-sparky2/`.

## GPU driver 580 vs 595 (2026-12-02)

The second Spark first ran Ubuntu's 595.99.02 driver, and its GPU drew about 10 W less
than the first Spark's on 580.178.04. We moved it to 580.178.04 and repeated the same tests
to see whether the driver was the cause.

**What NVIDIA documents** (checked 2026-12-02):

- The [DGX Spark release notes](https://docs.nvidia.com/dgx/dgx-spark/release-notes.html)
  (updated 2026-11-25) list the current Founders Edition software as DGX OS 7.6.0, GPU
  driver **580.178.04**, kernel **7.0.0-1019**, EC 3.13.7 and SoC 2.158.15. Partner GB10
  systems may get updates later.
- The [DGX OS 7 user guide](https://docs.nvidia.com/dgx/dgx-os-7-user-guide/additional_software.html)
  says DGX Spark requires the 580 driver family, and that DGX OS 8 is the validated stack
  for 595 and later. DGX OS 8 isn't released for DGX Spark yet, so 595 isn't a validated
  driver on a Spark.
- NVIDIA lists 580 as a long-term support branch (end of life June 2028) and 595 as a
  production branch (end of life March 2027)
  ([supported drivers](https://docs.nvidia.com/datacenter/tesla/drivers/supported-drivers-and-cuda-toolkit-versions.html)).
- Neither driver's notes mention GB10, power or clocks. NVIDIA's
  [580.178.04 notes](https://docs.nvidia.com/datacenter/tesla/tesla-release-notes-580-178-04/index.html)
  and 595 data-center notes cover server GPUs only. They point to the `NVIDIA_Changelog`
  file inside the `.run` installer for other changes. Ubuntu's package changelogs only say
  "New upstream version". GB10-specific fixes are listed per month in the DGX Spark release
  notes instead, not per driver.

**Same Spark, both drivers** (EC 3.13.7, kernel 7.0.0-1019, spark_chill 0.4.0 installed):

| | 595.99.02 | 580.178.04 |
|---|---|---|
| **3-hour inference soak** | | |
| Hottest, mean / max | 70.6 / 75.8 °C | 70.6 / 74.8 °C |
| GPU power, clock | 56.7 W, 2,406 MHz | 55.9 W, 2,395 MHz |
| Fans, mean duty | 81% (mostly the 75% step, sometimes 100%) | 75% (never reached 100%) |
| Prompt throughput | 2,063 tokens/s | 2,027 tokens/s |
| Requests | 169, 0 errors | 166, 0 errors |
| **Inference + 20-core CPU, 40 min** | | |
| Hottest, mean / max | 84.4 / 85.4 °C | 83.0 / 86.4 °C |
| GPU power, clock | 50.5 W, 2,298 MHz | 55.3 W, 2,343 MHz |
| Throttle on | 15% of the time | 88% of the time |
| Prompt throughput | 1,967 tokens/s | 2,022 tokens/s |
| **Then inference only, 10 min** | 68.1 °C mean, 56.0 W | 68.4 °C mean, 55.7 W |

Means skip the first 60 s of each phase. The combined test is
[`tools/throttle-soak.sh`](../tools/throttle-soak.sh) with `2400 600`. The soak sets
phase 1 to 0.

- **The driver isn't the 10 W gap.** On the same Spark, inference used the same power on
  both drivers. The first Spark draws 67 W at 2,480 MHz on 580.178.04 with the same clock
  limits (3,003 MHz maximum, 2,418 MHz default), GPU firmware (9A.0B.34.00.00) and BIOS
  (5.36_0ACUM028). So its GPU runs about 80 MHz faster and uses about 11 W more for the
  same throughput. That's a difference between the units.
- **Inference + CPU differed once.** On 580 the GPU drew about 5 W more at a higher clock
  for 3% more throughput, and the throttle was on most of the time instead of now and
  then. It stayed at its lightest level (0.02), and the peak was 86.4 °C. This is one
  40-minute run each, at different times of day, with room temperature not measured, so it
  isn't a confirmed driver difference.
- **No GPU errors on either driver**, and no service restarts.

Raw data: `results/soak-3h-sparky2/` (595), `results/soak-3h-sparky2-580/` and
`results/combined-sparky2/`.

## What a light throttle does (2026-12-01)

At its lightest level (0.02) the throttle only trims about 100 MHz: performance cores
3.9 → 3.8 GHz, efficiency cores 2.81 → 2.78 GHz. We measured whether that matters by
sampling the real core clocks (`cpuinfo_avg_freq`) every 2 s during the 20-core test
on Spark 1:

- **Without a cap,** all 20 cores really run at full speed under load: about 3.89 GHz
  (performance) and 2.81 GHz (efficiency).
- **Each time the cap engaged,** the hottest sensor dropped about **3 °C within 2 s**
  (85.1 → 82.1 °C). This repeated more than ten times in the same run.
- **The same trim held a machine that otherwise ran away.** On Spark 2 at full fan speed
  (EC 3.5.8, [details](ec-3.5.8.md#full-fan-speed-with-christopherowens-driver)), the load
  reached 88.2 °C at +120 s and the 90 °C cutoff at 200 s without the throttle. With it,
  the machine held about 82.7 °C for 5 minutes at level 0.02.

Why such a small trim works (our explanation; the Spark has no CPU power sensor to
confirm it): the top 100 MHz needs the highest voltage, and power grows with the square
of voltage, so it costs more power than its 3% share of the clock. At full fan speed the
chip runs about 60 °C above room temperature, roughly in proportion to its power, so a
cut of about 5% is worth about 3 °C. The hottest sensor sits at the cores, so it reacts
within seconds.

Two side findings:

- **The throttle switches on and off.** Below 82 °C the lightest level is gone within
  about a second, so the temperature climbs back to 85 °C and the cap returns, every 6–8
  s. The machine stays between 82 and 85.5 °C, so this is harmless, but "throttle on X%
  of the time" measures how often it switched on rather than how hard it worked.
- **The GPU cap does nothing at light levels.** The GPU's maximum is 3,003 MHz, so caps of
  2,900–3,000 MHz are effectively stock. In these CPU-only tests all of the effect came
  from the CPU.

Raw data: `results/ec-3.13.7/throttle-clocks.csv` and `throttle-clocks.jsonl`.

## Measurement notes

On GB10, `nvidia-smi`'s GPU utilization stayed at 96% even when the GPU was idle after
the run. Use power draw and clocks instead. `scaling_cur_freq` reports the CPU frequency
ceiling, not the actual clock. `cpuinfo_avg_freq` reports the actual clock, but reads
sometimes fail with "Resource temporarily unavailable"; retry or skip those.
