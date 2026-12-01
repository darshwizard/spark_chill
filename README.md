# spark_chill

**Keeps an NVIDIA DGX Spark cool under heavy load by actually using its fans.**

On recent DGX Spark firmware (EC 3.13.7), the built-in fan control barely reacts to heat.
The fans sit at about a third of their speed until the chip is already above 80 °C, and
there is no supported way to change that. Under a full CPU + GPU load our Spark went from
62 °C to 84.6 °C in 44 seconds.

spark_chill fixes this with two layers:

1. **Fan control.** It reads the real temperatures every 2 seconds and tells the fan
   controller to speed up early, from 40% at 50 °C to full speed at 75 °C.
2. **A safety net.** If the machine still reaches 85 °C, it gently lowers CPU and GPU clock
   speeds until it cools to 82 °C, then restores them.

| Workload (room at 25.6 °C / 78 °F) | Stock firmware | With spark_chill |
|---|---|---|
| AI inference (long-context LLM serving, 20 min) | — | steady **~70 °C**, full speed |
| Full CPU + GPU load (10 min) | **overheated in 44 s** | levels off **~81 °C**, full speed |

More numbers, including a 30-minute real inference test: [test results](docs/results.md).

## What it does and how it works

The Spark's fans are run by a small controller chip (the "EC") with its own temperature
rules. Linux can't set the fan speed directly on this firmware. The EC does accept a
temperature reading, though, and sets the fans to match it. spark_chill uses that:

1. **Every 2 seconds** it reads every temperature sensor in the machine and takes the hottest one.
2. **It picks a fan speed** from the policy below. To get that speed, it hands the EC the
   temperature that triggers it. That's never cooler than the real one, so the fans can
   only ever run faster than stock, not slower.
3. **The EC sets the fans.** Linux, `nvidia-smi` and the firmware's own protections still see
   the real temperatures. Only the fan speed changes.
4. **It speeds up immediately and slows down cautiously.** It steps down only after the
   machine has been 3 °C cooler for a full minute, so the fans don't keep revving up and down.
5. **If spark_chill stops or crashes**, the EC goes back to its own fan rules within
   20 seconds.

A separate **thermal throttle** watches the same sensors. If the fans alone can't hold the
machine below 85 °C (for example, every CPU core and the GPU maxed out for a long time), it
gradually lowers CPU and GPU clock speeds, then restores them below 82 °C. In our tests it
never had to act during AI inference.

### The fan policy

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/fan-policy-dark.svg">
  <img alt="Step chart of fan duty versus hottest sensor temperature from 40 to 105 °C. Stock firmware holds 30% until 80 °C, then 40%, 54% at 90 °C, 75% at 95 °C and 100% only at 101 °C. spark_chill steps to 40% at 50 °C, 54% at 60 °C, 75% at 68 °C and 100% at 75 °C. A bar marks spark_chill's CPU/GPU throttle from 85 °C (starts) to 98 °C (full). A shaded band at 95 to 98 °C marks where users report hard power-offs." src="docs/img/fan-policy-light.svg">
</picture>

| Hottest sensor | Stock firmware | spark_chill fans | spark_chill CPU/GPU throttle |
|---|---|---|---|
| below 50 °C | 30% (~2,050 RPM) | 30%: stock behavior, quiet at idle | off |
| 50–60 °C | 30% | **40%** (~2,525 RPM) | off |
| 60–68 °C | 30% | **54%** (~3,075 RPM) | off |
| 68–75 °C | 30% | **75%** (~3,730 RPM) | off |
| 75–80 °C | 30% | **100%** (~4,390 RPM) | off |
| 80–85 °C | 40% | 100% | off |
| 85–90 °C | 40% | 100% | **starts: clocks lowered gradually** |
| 90–95 °C | 54% | 100% | ramps faster |
| 95–98 °C | 75% | 100% | **emergency: at least 80% throttle** |
| 98–101 °C | 75% | 100% | **full throttle** |
| 101 °C and up | 100% | 100% | full throttle |

Two things to notice:

- **The fans come first.** spark_chill reaches full fan speed at 75 °C, 10 °C before it
  ever touches clock speeds. Clocks are only lowered if full fans aren't enough. The
  throttle eases off again below 82 °C.
- **The stock firmware waits far too long.** Its fans only reach full speed at 101 °C, but
  owners report hard power-offs at 95–98 °C. A stock Spark can shut itself off before its
  fans ever run flat out.

The EC only offers these five fan speeds, so both policies are staircases. The stock
table is the EC's built-in "Profile A", as documented in
[Z841973620/dgx-spark-fan-override](https://github.com/Z841973620/dgx-spark-fan-override);
our own measurements on EC 3.13.7 match it step for step.

### What actually happens under load

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/fan-vs-temp-measured-dark.svg">
  <img alt="Scatter chart of measured fan speed versus hottest sensor temperature. Stock readings from our earlier runs stay between about 2,000 and 3,100 RPM all the way up to 91 °C. Forum reports from another EC 3.13.7 owner show 92 °C at about 3,135 RPM and past 95 °C at about 2,500 RPM. spark_chill readings reach about 4,390 RPM, full speed, from 75 °C." src="docs/img/fan-vs-temp-measured-light.svg">
</picture>

Real readings, not the policy:

- **Stock (our runs):** about 34,000 samples from 15 LLM benchmark runs on this
  Spark (Nov 2–3, 2026), with automatic fans. The machine reached 91 °C while the fans
  never went above ~3,100 RPM, about 70% of what they can do. Those runs stopped at our
  own 90–95 °C safety limits, so we have no stock data above that.
- **Stock (other users):** another EC 3.13.7 owner reported 92 °C at ~3,135 RPM, and
  "past 95 °C" with fans at ~2,500 RPM. Other owners report hard power-offs at 95–98 °C.
  Sources are in [`results/forum-reports.csv`](results/forum-reports.csv).
- **spark_chill:** full fan speed from 75 °C, so it never gets near that range.

Stock fans also stay up long after the machine cools (the dots at ~2,500 and ~3,100 RPM
around 50–70 °C): the firmware only steps down after the temperature falls 20–30 °C.

### Full load, side by side

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/full-load-temp-dark.svg">
  <img alt="Line chart of hottest sensor temperature under full load. Stock firmware climbs from 62 °C to 84.6 °C in 44 seconds and the test was stopped. spark_chill climbs more slowly and levels off around 81 °C for ten minutes, below the 85 °C throttle line." src="docs/img/full-load-temp-light.svg">
</picture>

The same full CPU + GPU load on both. Stock firmware let the temperature shoot to 84.6 °C
in 44 seconds; we stopped that run before it could go higher. spark_chill levels off
around 81 °C, about 4 °C below the point where it would start throttling. (The stock run
started ~7 °C warmer. Raw data is in [`results/`](results/README.md); charts come from
[`tools/make_charts.py`](tools/make_charts.py).)

More detail: [how it works](docs/how-it-works.md).

## Is this for my Spark?

Yes, if you have a **DGX Spark (board P4242)**. Check your EC firmware with:

```sh
fwupdmgr get-devices | grep -A3 'Embedded Controller'
```

| `Current version` | Firmware | What the installer sets up |
|---|---|---|
| `0x03000d07` | EC 3.13.7 | Fan control and the CPU/GPU throttle (everything on this page) |
| `0x03000508` | EC 3.5.8 | The CPU/GPU throttle only. NVIDIA's fan curve stays; no driver or signing key needed. [Why](docs/ec-3.5.8.md) |

The installer detects the firmware itself, and refuses to run on anything else.

## Install

```sh
git clone https://github.com/darshwizard/spark_chill.git
cd spark_chill
sudo ./install.sh
```

The installer builds a small kernel driver, then sets up three background services. It
installs `dkms` and kernel headers if they're missing.

**Kernels 7.0.0-1024 and 7.0.0-1025 break fan control on EC 3.13.7.** A built-in NVIDIA
driver in those kernels takes the firmware device spark_chill's driver needs. Stay on
7.0.0-1019 (or a 6.17 kernel) and hold kernel upgrades for now.
[Details and the commands](docs/troubleshooting.md).

**If Secure Boot is on** (the default on DGX OS), the driver has to be signed with a key
your machine trusts. The first run sets that up and asks you to reboot once, with a
monitor and keyboard attached. **[Step-by-step Secure Boot guide](docs/secure-boot.md)**.
In short: `sudo ./make-signing-key.sh`, reboot and approve the key on the blue screen, then
`sudo ./install.sh`. The key is created on your machine and stays there.
[How to look after it](docs/key-management.md).

Want an AI coding agent to walk you through it? Point it at [AGENTS.md](AGENTS.md).

## Check that it's working

```sh
systemctl status spark-chill-fan spark-chill-throttle
cat /run/spark-chill/status.json     # temperatures (SoC, drive, network card), fan request, RPM
```

Under load you should hear the fans ramp up well before the machine gets hot. To watch
live, run `journalctl -fu spark-chill-fan`.

## Uninstall

```sh
sudo ./uninstall.sh
```

The fans go straight back to the firmware's own control.

## Learn more

- [How it works](docs/how-it-works.md): what's wrong with the stock fan control, what we tried, and how spark_chill drives the fans
- [Test results](docs/results.md): before/after measurements, the 3-hour inference soak, and raw data
- [EC 3.5.8](docs/ec-3.5.8.md): what's different on the older firmware, and why it gets the throttle only
- [Secure Boot guide](docs/secure-boot.md): creating and enrolling your signing key
- [Key management](docs/key-management.md): where the key lives, what it can do, rotating and removing it
- [Troubleshooting](docs/troubleshooting.md)
- [Testing tools](docs/testing.md): the scripts used to measure all of this
- [AGENTS.md](AGENTS.md): instructions for AI agents helping a user install
- [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md): readability is a project goal

## Status and safety

Tested on two DGX Sparks (Nov–Dec 2026), including crash recovery and a 3-hour real
inference load on each. This is experimental, community software and is not affiliated with NVIDIA. If
spark_chill stops for any reason, the fans return to the firmware's own control within
20 seconds. It does not disable or replace the firmware's own thermal protection.

## Credits

Thank you to the people whose work made this possible:

- **pandamask2023**, [dgx-spark-fan-control-suite](https://github.com/pandamask2023/dgx-spark-fan-control-suite):
  the `dgx_spark_fan` kernel driver in [`kernel/`](kernel/README.md) (GPL-2.0-only,
  module 0.4.1 from the v0.3.0 release, included unmodified), and the method it uses:
  feeding the EC's fan policy a temperature, the approach that works on EC 3.13.7.
- **Z841973620**, [dgx-spark-fan-override](https://github.com/Z841973620/dgx-spark-fan-override)
  (GPL-2.0): the first public fan control for the DGX Spark, and its documentation of the
  EC's fan tables ("Profile A" and "Profile B") used in our docs.
- **christopherowen**, [dgx-spark-fan-control](https://github.com/christopherowen/dgx-spark-fan-control)
  (GPL-2.0): its `dgx_ec_fan_control` driver, used for the EC 3.5.8 full-speed tests in
  [docs/ec-3.5.8.md](docs/ec-3.5.8.md).

## License

GPL-2.0-only. The kernel driver in [`kernel/`](kernel/) is third-party GPL-2.0-only code,
included unmodified. See [kernel/README.md](kernel/README.md).
