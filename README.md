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
- [Secure Boot guide](docs/secure-boot.md): creating and enrolling a signing key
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
