# How it works

[← back to README](../README.md)

## The problem

The DGX Spark's fans are run by its **embedded controller (EC)**, a small microcontroller
separate from the main CPU. On EC firmware 3.13.7 its fan policy is very relaxed:

- about 30% fan speed (~2080 RPM) until the hottest sensor reaches **80 °C**
- 40% at 80 °C, 54% at 90 °C, 75% at 95 °C, and **full speed only at 101 °C**
- after stepping up, it only steps back down once the temperature falls 20–30 °C

This is the EC's built-in "Profile A" table, documented by
[Z841973620/dgx-spark-fan-override](https://github.com/Z841973620/dgx-spark-fan-override)
and matching our measurements on EC 3.13.7. The firmware also has a faster "Profile B"
table (45% at 40 °C, 70% at 70 °C, 100% at 85 °C). Some units reportedly use it, but there is no known way to switch to it.
Owners report hard power-offs at 95–98 °C, before the stock table ever reaches full speed.

Under heavy load the chip heats faster than this curve reacts. With a full CPU + GPU load
our machine went from 62 °C to 84.6 °C in 44 seconds. The fans can spin at more than twice
that speed. The firmware just never asks for it.

## What we tried

| Approach | Result on EC 3.13.7 |
|---|---|
| Standard Linux/ACPI fan control (`/sys/class/thermal/cooling_device*/cur_state`) | **Ignored.** The value is accepted but the fans never change. (On the older EC 3.5.8 it works but can't go much faster than stock; see [EC 3.5.8](ec-3.5.8.md).) |
| Minimum-RPM "floors" through the firmware's fan service ([christopherowen/dgx-spark-fan-control](https://github.com/christopherowen/dgx-spark-fan-control) PR #5) | **Rejected.** The EC answers every floor request with an error. Details in [findings/](../findings/README.md). |
| Feeding the EC's fan policy a temperature (the [`kernel/`](../kernel/README.md) driver) | **Works.** This is what spark_chill uses. |

## How spark_chill drives the fans

The EC has an input meant for a temperature reading that its fan policy follows. The
kernel driver writes a temperature into that input, and the EC sets the fans as if the
chip were that hot. This only changes the fans:

- **Linux still sees the real temperatures.** Thermal zones and `nvidia-smi` are untouched.
- **The firmware's own thermal protection is untouched.** No extra throttling was seen
  even with the input set to 101 °C.
- **The fan speed readings are real tachometer values.**

The EC responds in fixed steps rather than a smooth curve. We measured each one:

| Temperature fed to the EC | Fan duty | Fan speed |
|---|---|---|
| 78 °C or less (stock idle) | 30% | ~2050 RPM |
| 81–87 °C | 40% | ~2525 RPM |
| 90–93 °C | 54% | ~3075 RPM |
| 96–99 °C | 75% | ~3730 RPM |
| 101 °C | 100% | ~4390 RPM |

100% is the top of the range the firmware allows (4350 RPM nominal).

### The fan controller (`controller/controller.py`)

Every 2 seconds it reads all ACPI thermal zones plus the GPU temperature, takes the
hottest, and picks a step:

| Hottest real temperature | Fed to the EC | Fans |
|---|---|---|
| below 50 °C | nothing (stock behavior) | 30% |
| 50–60 °C | 83 °C | 40% |
| 60–68 °C | 91 °C | 54% |
| 68–75 °C | 97 °C | 75% |
| 75 °C and above | 101 °C | 100% |

Rules:

- **Never cooler than reality.** The value fed to the EC is never below the real hottest
  temperature.
- **The drive and network card count too.** The NVMe drive and the ConnectX-7 network
  card aren't in the ACPI zones, so they're read separately. Each has its own thresholds
  for the same four steps, and whichever of the SoC, drive and network card asks for the
  most airflow wins:

  | Step (fans) | 40% | 54% | 75% | 100% |
  |---|---|---|---|---|
  | NVMe drive (warns at 82.85 °C) | 60 °C | 65 °C | 70 °C | 75 °C |
  | ConnectX-7 (critical at 105 °C) | 70 °C | 80 °C | 87 °C | 95 °C |

  They rarely matter: a full-speed disk read for 2.5 minutes took the drive to only 51 °C at
  30% fans. An unreadable drive or network card sensor is skipped, not treated as a fault.
- **Fast up, slow down.** It steps up immediately. It steps down only after the
  temperature has dropped 3 °C and stayed there for 60 seconds, so the fans don't cycle.
- **Fails safe.** If anything looks wrong (a sensor missing, a driver error, a fan reading
  zero), it requests full speed and exits, and systemd restarts it.
- **Watchdog.** The controller checks in with systemd every 2 seconds. If it hangs,
  systemd restarts it within about 40 seconds (30 s watchdog + 10 s to stop the hung process).
- **Brief GPU-reading gaps are tolerated.** If `nvidia-smi` fails (for example while the
  GPU driver stops during shutdown), it keeps going on the ACPI zones, which include the
  GPU, for up to 30 seconds before treating it as a fault.
- **Lease.** The driver renews the temperature every 0.5 s and drops it 20 s after the
  last update from the controller. If the controller dies, the EC goes back to its own
  curve within 20 seconds. The same happens when the driver is unloaded or the machine
  reboots.

After the input is cleared the EC slows the fans gradually, about 1% per second.

### The thermal throttle (`throttle/throttle.py`)

Fans alone are enough for AI inference, but not for a sustained full CPU + GPU load,
which creeps up toward 85 °C even at 100% fans ([results](results.md)). The throttle is
the second layer:

- It does nothing below **85 °C**.
- At 85 °C and above it slowly lowers the CPU frequency ceilings and the GPU clock range,
  faster the hotter it gets: emergency at 95 °C, full throttle at 98 °C.
- Below **82 °C** it lifts the limits again.
- It never touches the fans, and it restores full clocks when it stops.
- A light touch goes a long way: its lightest level only trims the performance cores from
  3.9 to 3.8 GHz, but that lowers the hottest sensor by about 3 °C within seconds
  ([measured](results.md#what-a-light-throttle-does-2026-12-01)).
- It reports the NVMe drive and network card temperatures in `throttle.json` and logs a
  warning when the drive reaches 80 °C or the network card 95 °C. They don't trigger the
  throttle, because lower CPU/GPU clocks do little for either. Airflow does, which is why
  the fan controller takes them into account.

Settings are in `/etc/spark-chill/throttle.toml` ([defaults](../throttle/throttle.toml)).

### The services

| Service | What it does |
|---|---|
| `spark-chill-module` | At boot, loads the kernel driver, tied to this machine's identity. Stopping it unloads the driver and the fans return to stock. |
| `spark-chill-fan` | Runs the fan controller. Restarts automatically on failure. |
| `spark-chill-throttle` | Runs the thermal throttle. |

The driver also has a safety check: it refuses to load unless the standard ACPI fan
setting is at its lowest value (state 0). The `spark-chill-module` service sets that
first. That setting has no effect on the fans on EC 3.13.7. On EC 3.5.8 it would stop the
fans, which is one reason the driver is never installed or loaded there. Don't run other
tools that write it while spark_chill is running.

## Repository layout

| Path | What |
|---|---|
| [`controller/`](../controller/) | Fan controller, driver loader, unit tests |
| [`throttle/`](../throttle/) | Thermal throttle, default config, unit tests |
| [`kernel/`](../kernel/README.md) | The GPL kernel driver (third-party, unmodified) |
| [`packaging/`](../packaging/) | DKMS config and systemd units |
| [`install.sh`](../install.sh), [`uninstall.sh`](../uninstall.sh) | Installer and uninstaller |
| [`make-signing-key.sh`](../make-signing-key.sh) | Creates your Secure Boot signing key ([guide](secure-boot.md), [management](key-management.md)) |
| [`tools/`](../tools/) | Test harnesses ([testing](testing.md)) |
| [`results/`](../results/README.md) | Raw data behind [results](results.md) |
| [`findings/`](../findings/README.md) | Notes on approaches that didn't work |
