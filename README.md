# spark_chill — fan control for DGX Spark on EC 3.13.7

On current DGX Spark firmware (EC **3.13.7**, SoC 2.158.15, BIOS 5.36_0ACUM028) the
embedded controller keeps the fans at ~30% duty (~2080 RPM) until the hottest sensor
reaches ~81 °C, then steps to only ~40%. Under a full CPU+GPU load the box went from
62 °C to **84.6 °C in 44 s** on the stock curve. The fans can do more than twice that
speed; the firmware just never asks.

spark_chill drives the fans from Linux using the EC's own temperature-input path, with
a clock-throttle backstop:

| Load (room 25.6 °C / 78 °F) | Stock EC curve | spark_chill |
|---|---|---|
| GPU-only burn | — | steady **69.7 °C**, fans 75% (~3750 RPM) |
| Full CPU+GPU, 10 min | aborted at **84.6 °C after 44 s** | plateau **~80.8 °C**, peak 82.7 °C, fans 100%, no throttling, full clocks |

Status: tested in supervised runs on one unit (2026-11-29), including a 30-minute
real inference soak (below). Not yet run as an unattended service.
**Experimental — you are writing to your EC's fan policy input.**

## Install

Requirements: DGX Spark (board P4242) on EC 3.13.7, Ubuntu/DGX OS with Python ≥ 3.11.
The installer pulls in `dkms` and kernel headers if missing.

```sh
git clone https://github.com/darshwizard/spark_chill.git
cd spark_chill
sudo ./install.sh
```

What it does: builds the GPL driver with DKMS (rebuilt automatically on kernel updates),
copies the controller and throttle to `/opt/spark-chill`, writes `/etc/spark-chill/throttle.toml`,
and enables three services:

| Service | Role |
|---|---|
| `spark-chill-module` | Sets ACPI cooling state 0, loads `dgx_spark_fan` with this machine's DMI identity (inactive). Stopping it unloads the driver → fans back to the EC curve. |
| `spark-chill-fan` | `controller.py service`: the step curve above, every 2 s. Restarts on failure; if it dies the driver's 20 s lease hands control back to the EC. |
| `spark-chill-throttle` | spark-fand throttle-only: caps CPU/GPU clocks from 85 °C, releases below 82 °C. |

**Secure Boot.** The module must be signed by a key enrolled in MOK. By default the installer
uses DKMS's key (`/var/lib/shim-signed/mok/MOK.der`); if it isn't enrolled yet, the installer
runs `mokutil --import`, you reboot, enroll it on the blue MokManager screen (monitor and
keyboard required) and run `./install.sh` again. If you already have an enrolled key:

```sh
sudo ./install.sh --sign-key /path/MOK.priv --sign-cert /path/MOK.der
```

(This copies the key to `/var/lib/spark-chill/mok` and points DKMS at it via
`/etc/dkms/framework.conf.d/spark-chill.conf`, which applies to all DKMS modules.)

Check it: `systemctl status spark-chill-fan`, `cat /run/spark-chill/status.json`,
`journalctl -fu spark-chill-fan -u spark-chill-throttle`. Remove: `sudo ./uninstall.sh`
(`--purge` also removes config and the copied key).

## Real-workload soak: does it creep at 100% fans?

Inkling-2-Mini on vLLM (262K context, 4 sequences, DSpark-7 speculative decoding), four
closed-loop clients each re-sending a fresh-prefix ~131K-token prompt (full prefill every
request, 768 output tokens max). Fans pinned at 100% (`controller.py --mode full`), stock
clocks verified (all CPU `scaling_max_freq` = hardware max, no GPU locked clocks), no
throttle backstop, room 25.6 °C. Phase A = inference only (20 min); phase B = the same
plus an all-core CPU load (10 min). Raw data: [`results/soak-inkling/`](results/soak-inkling/).

| | Phase A: inference only | Phase B: inference + all-core CPU |
|---|---|---|
| Hottest zone, steady | **~70.5 °C** (max 73.5) | **~83.5–84.5 °C** (max 84.7) |
| Creep (linear fit) | +0.4 °C / 10 min (min 5–20) | +0.5 °C / 10 min (last 5 min); still rising |
| GPU temp / power / SM clock | ~65 °C / ~66 W / ~2482 MHz | ~71 °C / ~57.6 W / ~2390 MHz |
| GPU throttle reasons | none | none |
| CPU utilization | ~6% | ~100% |
| Throughput (vLLM counters) | 1967 prompt tok/s, 4.78 gen tok/s | 1972 prompt tok/s, 4.71 gen tok/s |
| Requests | 26 completed, 0 errors, all verification codes correct | |

Findings:

- **Inference alone plateaus.** Long-context serving is GPU-bound and barely uses the CPU;
  at 100% fans it settles around 70 °C with ~15 °C of headroom. The residual drift is
  within what room warming could explain.
- **Adding full CPU load puts the box right at the edge.** It jumps to ~83 °C within two
  minutes and keeps creeping slowly (~0.25 °C/min early, ~0.05 °C/min by the end) to
  84.7 °C, 0.3 °C under the 85 °C throttle point. It had not clearly plateaued after
  10 minutes, so a longer combined load would cross 85 °C.
- **The GPU gives up ~4% clock (and ~8 W) when the CPU is saturated** with no thermal
  throttle flag set — the SoC shares its power budget. Inference throughput was unchanged.
- **Conclusion: fans alone are enough for inference, not for sustained CPU+GPU
  saturation.** The second policy layer — CPU/GPU clock restriction at high temperature
  (`throttle/`, engage 85 °C, release 82 °C) — is required for the permanent setup.
- Measurement notes for GB10: `nvidia-smi` `utilization.gpu` stuck at 96% even when idle
  after the run (use power and clocks instead), and `scaling_cur_freq` reports the policy
  maximum, not the actual CPU clock.

Reproduce: `sudo KO=... MODELS=/path/to/hf-cache tools/inkling-soak.sh OUTDIR 1200 600` (needs the vLLM image and
model snapshot named in the script; prompts are four ~131K-token synthetic archives).

## What works and what doesn't on EC 3.13.7

| Approach | Result |
|---|---|
| ACPI `_FSL` (`/sys/class/thermal/cooling_device0,1/cur_state`) | **Ignored.** Readback echoes the write; fans never change (even 0). Works on EC 3.5.8, not here. |
| [christopherowen/dgx-spark-fan-control](https://github.com/christopherowen/dgx-spark-fan-control) PR #5 (RPM floors via FF-A packet relay) | Binds and reads telemetry, but the EC **rejects every floor write** (op 5 → EC error) for 2700, 4350 and max state. The relay also caches a sticky EC-error that blocks further requests; see [`findings/`](findings/). |
| [pandamask](https://github.com/pandamask2023/dgx-spark-fan-control-suite) GPL kernel module (temperature-input injection) | **Works.** Used here with our own controller instead of their licensed userspace. |

### How the temperature-input path behaves

The kernel module writes a temperature (decikelvin frame) into the EC's policy-input
slot over the FF-A OEM service and rings a doorbell; the EC's fan policy then uses that
value instead of its own sensor reading. It does **not** change what Linux sees:
thermal zones and `nvidia-smi` stay real (they dropped as the fans sped up), and no
EC-initiated throttling was observed even with a fake 101 °C. The tach readings are real
(they lag on spin-up and the two fans differ slightly).

Measured EC response — a step table, not a curve:

| Policy input | Duty | RPM (fan0/fan1) |
|---|---|---|
| ≤ 78 °C (and stock idle) | 30% | ~2050 |
| 81–87 °C | 40% | ~2525 |
| 90–93 °C | 54% | ~3050/3100 |
| 96–99 °C | 75% | ~3700/3770 |
| 101 °C | 100% | ~4340/4440 |

100% is the top of the firmware's declared range (975–4350 RPM in the DSDT / EC caps).
After the input is cleared the EC ramps down ~1% duty per second (~70 s from 100% to 30%).
The module renews the input every 500 ms under a 20 s host lease and clears it on lease
expiry, unload or reboot.

## Components

| Path | What | License |
|---|---|---|
| [`controller/`](controller/) | `controller.py`: reads every thermal zone + GPU temp every 2 s and picks a fan step. Never sends a value below the real hottest reading; steps up immediately, steps down only after a 3 °C drop held for 60 s. | GPL-2.0-only |
| [`kernel/`](kernel/) | Unmodified GPL source of pandamask's `dgx_spark_fan` v0.3.0 module (SHA256 in `SHA256SUMS`, upstream headers kept). | GPL-2.0-only |
| [`throttle/`](throttle/) | `spark-fand` with a new throttle-only mode (`[fan] control = false`): caps CPU `scaling_max_freq` and GPU locked clocks from 85 °C, releases below 82 °C. `spark-fand-b.toml` is the EC 3.13.7 config. | — |
| [`install.sh`](install.sh), [`packaging/`](packaging/) | DKMS config and systemd units used by the installer. | — |
| [`tools/`](tools/) | `run-ctl.sh` supervised test harness (controller + backstop + load + independent 87 °C guard), `pm-sweep.sh` policy-input sweep, `burn.cu` GPU load. | — |
| [`results/`](results/) | Raw CSV/JSONL from every run in the tables above. | — |

### Controller policy

| Hottest real temperature | Policy input sent | Fans |
|---|---|---|
| < 50 °C | released to EC | 30% |
| 50–59.9 °C | 83 °C | 40% |
| 60–67.9 °C | 91 °C | 54% |
| 68–74.9 °C | 97 °C | 75% |
| ≥ 75 °C | 101 °C | 100% |

Backstop (required — see the soak above): spark-fand throttle-only engages at 85 °C. Verified by temporarily lowering
it to 78 °C under full load: it capped clocks and held ~76.7 °C, and restored clocks on exit.
With ~4 °C headroom at 25.6 °C room temperature, expect light throttling in rooms
above ~30 °C (86 °F) at sustained full load.

## Supervised testing

Requirements: DGX Spark P4242 on the firmware above, kernel headers, and — with Secure
Boot on — a Machine Owner Key enrolled in shim so you can sign the module.

```sh
# 1. Build and sign the module
make -C /lib/modules/$(uname -r)/build M=$PWD/kernel modules
/usr/src/linux-headers-$(uname -r)/scripts/sign-file sha256 MOK.priv MOK.der kernel/dgx_spark_fan.ko

# 2. Load it inactive (sets ACPI cooling state 0 first — required by the module's guard)
sudo python3 controller/load_driver.py kernel/dgx_spark_fan.ko

# 3. Supervised run: 10 min full load + 150 s cooldown
nvcc -O2 -o tools/burn tools/burn.cu
sudo tools/run-ctl.sh full full 600 150
```

`run-ctl.sh` starts spark-fand (throttle-only), the controller and the load, kills the
load at 87 °C regardless of the controller, and on exit clears the policy input,
restores clocks and unloads the module. Results land in `runs-local/NAME/`.

### Gotchas

- **Module probe fails with -116 (ESTALE)** if the ACPI fan slot isn't 975/975. Write `0`
  to both `cooling_device*/cur_state` before loading. Nothing else writes these on a stock
  kernel (no cooling devices are bound to thermal zones), but don't run another tool that does.
- `controller.py run` (testing) refuses to start above 45 °C or if another override is
  active, and requires an external supervisor (`--abort-file` / `--load-stopped-file`).
  `controller.py service` is the unattended mode used by the installer.
- Don't run the original `spark-fand.service` alongside: it writes the ACPI fan slot, which
  trips the driver's guard. The installed throttle unit never writes it.
- The 20 s lease is host-side. A hard hang or SIGKILL leaves the last input in place
  until the module's lease worker clears it — keep the host thermal watchdog.

## About pandamask

The pandamask suite (proprietary userspace + GPL kernel module) gates full-speed and
custom-curve control behind purchased activation codes tied to the machine and checked
online. As of 2026-11-29 no public price is listed ("payment integration is reserved but
not enabled; pricing is arranged separately"). Only the GPL kernel module is used here,
redistributed unmodified under its license; none of their userspace, activation logic or
policy is included. This project is not endorsed by NVIDIA or pandamask.
