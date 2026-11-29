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
  <img alt="Step chart of fan duty versus hottest sensor temperature. Stock firmware holds 30% until 81 °C, then 40%. spark_chill steps to 40% at 50 °C, 54% at 60 °C, 75% at 68 °C and 100% at 75 °C." src="docs/img/fan-policy-light.svg">
</picture>

| Hottest sensor | Stock firmware | spark_chill |
|---|---|---|
| below 50 °C | 30% (~2,050 RPM) | 30%: stock behavior, quiet at idle |
| 50–60 °C | 30% | **40%** (~2,525 RPM) |
| 60–68 °C | 30% | **54%** (~3,075 RPM) |
| 68–75 °C | 30% | **75%** (~3,730 RPM) |
| 75–81 °C | 30% | **100%** (~4,390 RPM) |
| above 81 °C | 40% | **100%** |

The EC only offers these five fan speeds, so the policy is a staircase rather than a
smooth curve.

### What that looks like under full load

The same full CPU + GPU load on both: stock firmware vs spark_chill.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/full-load-temp-dark.svg">
  <img alt="Line chart of hottest sensor temperature under full load. Stock firmware climbs from 62 °C to 84.6 °C in 44 seconds and the test was stopped. spark_chill climbs more slowly and levels off around 81 °C for ten minutes, below the 85 °C throttle line." src="docs/img/full-load-temp-light.svg">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/full-load-rpm-dark.svg">
  <img alt="Line chart of fan speed under full load. Stock firmware stays near 2,100 RPM and only reaches about 2,580 RPM by 44 seconds. spark_chill steps up to about 3,100, 3,750 and then 4,380 RPM within the first minute." src="docs/img/full-load-rpm-light.svg">
</picture>

Stock firmware keeps the fans near idle speed while the temperature shoots up. spark_chill
ramps them to full within a minute, and the machine levels off about 4 °C below the
throttle point. (The stock run started ~7 °C warmer and was stopped at 84.6 °C. Raw data
is in [`results/`](results/README.md); charts come from
[`tools/make_charts.py`](tools/make_charts.py).)

More detail: [how it works](docs/how-it-works.md).

## Is this for my Spark?

Yes, if you have a **DGX Spark (board P4242) on EC firmware 3.13.7**. Check with:

```sh
fwupdmgr get-devices | grep -A3 'Embedded Controller'
```

`Current version: 0x03000d07` means EC 3.13.7.

On older EC firmware (3.5.8), the standard ACPI fan control still works and you don't need this.
The installer checks the firmware and refuses to run on anything it hasn't been tested on.

## Install

```sh
git clone https://github.com/darshwizard/spark_chill.git
cd spark_chill
sudo ./install.sh
```

The installer builds a small kernel driver, then sets up three background services. It
installs `dkms` and kernel headers if they're missing.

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
cat /run/spark-chill/status.json     # temperature, fan speed request, measured RPM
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
- [Test results](docs/results.md): before/after measurements, the 30-minute inference soak, and raw data
- [Secure Boot guide](docs/secure-boot.md): creating and enrolling your signing key
- [Key management](docs/key-management.md): where the key lives, what it can do, rotating and removing it
- [Troubleshooting](docs/troubleshooting.md)
- [Testing tools](docs/testing.md): the scripts used to measure all of this
- [AGENTS.md](AGENTS.md): instructions for AI agents helping a user install

## Status and safety

Tested on one DGX Spark (Nov 2026), including crash recovery and a 30-minute real inference
load. This is experimental, community software and is not affiliated with NVIDIA. If
spark_chill stops for any reason, the fans return to the firmware's own control within
20 seconds. It does not disable or replace the firmware's own thermal protection.

## License

GPL-2.0-only. The kernel driver in [`kernel/`](kernel/) is third-party GPL code, included
unmodified. See [kernel/README.md](kernel/README.md).
