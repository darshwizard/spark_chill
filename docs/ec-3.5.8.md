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

## Full fan speed on 3.5.8: possible later

[christopherowen/dgx-spark-fan-control](https://github.com/christopherowen/dgx-spark-fan-control)
is a GPL driver written for EC 3.5.8. It sets a *minimum* fan speed up to the firmware's
9,000/13,500 RPM scale, so full duty, while the stock curve keeps running underneath. It
would work like spark_chill's EC 3.13.7 path: a signed kernel driver plus our controller.

We haven't added it yet, because:

- it needs a Secure Boot key enrolled at the console, like the 3.13.7 install
- we haven't yet confirmed with temperatures that its full-speed setting cools better than
  level 100

## Raw data

[`results/ec-3.5.8/`](../results/README.md): `stock.jsonl`, `acpi100.jsonl` and
`throttle300.jsonl`, recorded on 2026-11-29/30 with
[`tools/cpu-load-test.py`](../tools/cpu-load-test.py) (the stock run used an earlier
version of the same test).
