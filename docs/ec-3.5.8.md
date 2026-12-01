# EC firmware 3.5.8

[← back to README](../README.md)

Some DGX Sparks run the older EC firmware 3.5.8 (`0x03000508`). On that firmware the
installer sets up **only the CPU/GPU throttle**. NVIDIA's own fan curve stays in charge,
no kernel driver is built, and no Secure Boot key is needed.

## Why not control the fans?

EC 3.5.8 does obey the standard Linux fan control (`/sys/class/thermal/cooling_device*`).
But its maximum isn't the fans' maximum:

- **Level 100 asks for 4,350 RPM.** The firmware scales its fans to 9,000 and 13,500 RPM, so
  that's only about **48% and 32% duty**.
- **The stock curve already gets close.** Under load it ran the fans at 40% duty.
- **The useful range is small.** Stock idle is 30% duty. The first fan only beats that above
  level 51, the second only above level 91. Level 0 stops both fans.
- **No hand-back.** A level, once written, replaces the stock curve until the next reboot.

We measured it. The same 20-core CPU load was run with the stock curve and with fan level
100:

| CPU load on all 20 cores | +5 s | +10 s | +15 s | +20 s | +25 s | +30 s |
|---|---|---|---|---|---|---|
| Stock fan curve | 79.4 | 82.7 | 85.5 | 86.9 | 88.6 | 89.4 °C |
| Fan level 100 | 77.4 | 81.3 | 84.0 | 86.3 | 87.7 | 88.7 °C |

Level 100 is at most about 1.5 °C cooler. Both reached 90 °C within about 35 s, where the
runs stopped. Taking over the fans isn't worth the risks above, so spark_chill leaves
them alone on this firmware.

The fan speeds the EC reports on 3.5.8 come from the target it was given, not from a
tachometer. Only temperatures show what the fans really do.

## What the throttle does instead

The same load, with spark_chill's throttle installed and the stock fan curve:

| | Without spark_chill | With the throttle |
|---|---|---|
| Hottest | 89.4 °C after 30 s and still rising (stopped) | peak **87.2 °C**, then steady around **84 °C** for 5 minutes |
| Clocks | full | performance cores 3.9 → 3.5–3.7 GHz (throttle level 0.06–0.14) |

The 87.2 °C peak is a brief overshoot while the throttle takes hold. In total the machine
spent 21 s at 85 °C or above. Clocks came back as soon as the load stopped.

The throttle also watches the NVMe drive and network card temperatures and logs a warning
if either gets hot (80 °C and 95 °C). On this firmware nothing can raise the fan speed for
them, so the warning is all it can do.

The throttle is the same one used on EC 3.13.7 (starts at 85 °C, releases below 82 °C).
See [how it works](how-it-works.md#the-thermal-throttle-throttlethrottlepy).

## Full fan speed with christopherowen's driver

[christopherowen/dgx-spark-fan-control](https://github.com/christopherowen/dgx-spark-fan-control)
is a GPL driver written for EC 3.5.8. It sets a *minimum* fan speed up to the firmware's
9,000/13,500 RPM scale, so full duty, while the stock curve keeps running underneath. We
tested version 0.1.4 (commit d121e06) by hand on 2026-12-01, signed with an enrolled
Secure Boot key, at its highest setting (state 12), with the same 20-core load:

| | +10 s | +30 s | +60 s | +120 s | +180 s | Result |
|---|---|---|---|---|---|---|
| Stock fan curve | 82.7 | 89.4 | | | | stopped at 90 °C after ~35 s |
| Full speed, no throttle | 74.5 | 81.1 | 85.7 | 88.2 | 89.7 | stopped at 90 °C after 200 s |
| Full speed + throttle | 78.4 | 84.6 | 82.2 | 82.7 | 82.7 | held ~83 °C for 5 min, peak 86.8 |
| Stock curve + throttle | | | | | | held ~84 °C, peak 87.2 |

- **It really does give full cooling.** The same machine later moved to EC 3.13.7 with
  spark_chill's fans at a measured 100%, and ran the same test about the same (mean 84.1 °C
  after 60 s; see [results](results.md#two-sparks-same-load-2026-12-01)).
- **Full fans mostly spare the clocks.** With them the throttle stayed at its lightest level
  (performance cores 3.8 GHz). On the stock curve it needed levels 0.06–0.14 (3.5–3.7 GHz).
- **After a warm reboot the driver can refuse to load** with status 5 in the kernel log
  (the firmware's fan mailbox failed). A full power-off fixed it.
- It loads on kernel 7.0.0-1025, unlike spark_chill's EC 3.13.7 driver (see
  [troubleshooting](troubleshooting.md)).

spark_chill doesn't install it yet. Support is written but hasn't been through a full
install on an EC 3.5.8 machine.

## Changing EC firmware

The EC can be moved between versions with `fwupdmgr`. LVFS offers NVIDIA's signed 3.13.7,
3.5.8, 3.3.2 and 2.x packages, and the firmware accepts either direction. Our second
Spark went 3.13.7 → 3.5.8 (`fwupdmgr downgrade`) and later back to 3.13.7. Two things to
know:

- After a downgrade someone had added the EC to fwupd's `DisabledDevices` (in
  `/var/etc/fwupd/fwupd.conf` on this system) so it wouldn't be upgraded again. While
  it's there, fwupd doesn't list the EC at all.
- After any firmware change, run `./install.sh` again. It picks the method for the new
  firmware.

## Raw data

[`results/ec-3.5.8/`](../results/README.md): `stock.jsonl`, `acpi100.jsonl` and
`throttle300.jsonl` (2026-11-29/30), `floor12.jsonl` and `floor12-throttle.jsonl`
(2026-12-01), recorded with
[`tools/cpu-load-test.py`](../tools/cpu-load-test.py) (the stock run used an earlier
version of the same test).
