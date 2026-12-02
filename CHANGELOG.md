# Changelog

All notable changes to spark_chill. Each release is grouped as:

- **Added**: new features, tools or docs
- **Changed**: behavior changes
- **Fixed**: bugs
- **Removed**: things taken out
- **Improved readability**: changes made specifically so people and AI agents can
  understand the project more easily, with no change in behavior

Format based on [Keep a Changelog](https://keepachangelog.com/). Dates are UTC.

## [Unreleased]

### Added
- The fan controller also takes the NVMe drive and the ConnectX-7 network card into
  account (EC 3.13.7). Each has its own thresholds for the four fan steps (NVMe from
  60 °C, network card from 70 °C), and whichever part needs the most airflow sets the step.
  `status.json` now has `nvme_c`, `nic_c` and `demand_c`.
- The throttle reports the drive and network card temperatures in `throttle.json` and
  logs a warning at 80 °C (drive) or 95 °C (network card), on both firmware versions. They
  don't trigger the throttle, because lower clocks do little for them. New settings:
  `warn_nvme_c`, `warn_nic_c`.
- Results from a second Spark on EC 3.13.7: the same CPU test on both machines, and a
  cold boot. The two units differ in how often the throttle is needed. See
  [docs/results.md](docs/results.md#two-sparks-same-load-2026-12-01).
- The failure-mode tests and the 3-hour inference soak on the second Spark. Both passed:
  no errors and no throttling. Its GPU drew about 10 W less in the soak.
- A GPU driver comparison on the second Spark: the 3-hour soak and a 40-minute
  inference + CPU test on 595.99.02 and on 580.178.04. Inference power was the same on
  both, so the 10 W gap between the two Sparks comes from the units, not the driver. Also
  a summary of what NVIDIA documents: the current DGX Spark software uses 580.178.04 and
  kernel 7.0.0-1019, and 595 is validated only with DGX OS 8, not yet released for the
  Spark. See [docs/results.md](docs/results.md#gpu-driver-580-vs-595-2026-12-02).
- A measurement of what the lightest throttle level does: trimming the performance cores
  from 3.9 to 3.8 GHz lowers the hottest sensor about 3 °C within 2 s. Also found: at
  that level the throttle switches on and off every 6–8 s, and its GPU cap is effectively
  stock. See [docs/results.md](docs/results.md#what-a-light-throttle-does-2026-12-01).
- [docs/ec-3.5.8.md](docs/ec-3.5.8.md): full-fan-speed test results with christopherowen's
  `dgx_ec_fan_control` driver on EC 3.5.8 (not installed by spark_chill yet), and how to
  move the EC between firmware versions.
- Warning in the README, AGENTS.md and troubleshooting: kernels 7.0.0-1024 and 7.0.0-1025
  break fan control on EC 3.13.7, because their built-in `nvidia-ffa-ec` driver holds the
  device spark_chill needs. 7.0.0-1019 works; the 6.17 kernels don't claim the device.
- A Credits section in the README for the projects spark_chill builds on, with their
  licenses and what was used from each.

## [0.4.0] - 2026-11-30

### Added
- Support for EC firmware 3.5.8. The installer detects the firmware and picks what fits:
  - **EC 3.13.7:** fan control plus throttle, as before.
  - **EC 3.5.8:** the CPU/GPU throttle only, with NVIDIA's fan curve left in charge. No
    kernel driver and no Secure Boot key are needed.
  - Any other firmware: the installer refuses.
- [docs/ec-3.5.8.md](docs/ec-3.5.8.md): why the fans are left alone on EC 3.5.8 (its ACPI
  fan maximum is only about 1.5 °C better than stock under load), and the throttle results.
  On that firmware the throttle held a 20-core load at about 84 °C, where the stock curve
  reached 90 °C in 35 s.
- `controller.py method`: prints what spark_chill does on this firmware (`policy` or
  `throttle-only`). The installer uses it, so the list of tested firmware lives in one place.
- `tools/cpu-load-test.py`: quick all-core CPU heat test with a temperature cutoff.
- `tools/throttle-soak.sh`: real-workload throttle test and long soak on the installed
  services. The soak sampler also records the throttle level and clock caps.
- Results in [docs/results.md](docs/results.md):
  - throttle under real heat: peak 85.0 °C with the lightest throttle level and no
    throughput loss
  - 3-hour inference soak: hottest 71.7 °C on average, flat for 3 hours, 0 errors
  - raw data in `results/soak-3h/` and `results/ec-3.5.8/`

### Fixed
- The driver tools (`load_driver.py`, supervised runs) now refuse to run on EC 3.5.8.
  `load_driver.py` sets the ACPI fan level to 0 for the driver's safety check. That's
  harmless on EC 3.13.7 but would stop the fans on EC 3.5.8.

### Removed
- `install.sh --force`. It skipped only the installer's firmware check; the services
  refused untested firmware anyway.

### Improved readability
- README: a table of what the installer sets up on each firmware.
- AGENTS.md: separate paths for EC 3.13.7 and EC 3.5.8, including skipping the Secure Boot
  step on 3.5.8.

## [0.3.2] - 2026-11-29

### Added
- `tools/failure-tests.sh`: failure-mode tests for the installed services under load.
  It freezes, stops and restarts the controller and unloads the driver, then checks that
  the firmware takes over and the services recover.
- systemd watchdog for `spark-chill-fan`: a hung controller is restarted within about 40 s.

### Fixed
- A failed `nvidia-smi` reading, seen once while the GPU driver stopped at shutdown,
  stopped the controller with a fault. It now keeps controlling on the ACPI zones, which
  include the GPU, for up to 30 s of failed GPU readings.

### Improved readability
- [docs/results.md](docs/results.md) gains reboot and failure-mode results in one table.

## [0.3.1] - 2026-11-29

### Added
- [CHANGELOG.md](CHANGELOG.md), with an **Improved readability** category, and
  [CONTRIBUTING.md](CONTRIBUTING.md), with readability guidelines for docs, code and
  commit messages.
- Git tags `v0.1.0` to `v0.3.1`. The changelog links compare tags, so they stay valid.
- `make-signing-key.sh`: creates a root-only Secure Boot signing key in
  `/var/lib/spark-chill/mok/` and queues it for enrollment. Options: `--no-import`,
  `--rotate` (keeps the old key) and `--dir`.
- [docs/key-management.md](docs/key-management.md): what the signing key can do, where it
  lives, rules for handling it, how to check it, how to rotate it and how to remove it.
- README chart of **measured** fan speed vs temperature: about 34,000 stock-firmware
  readings from earlier runs, other owners' forum reports and spark_chill under load.
  The data is in `results/stock-fan-observations.csv` and `results/forum-reports.csv`,
  with sources.

### Changed
- `install.sh` finds a key in `/var/lib/spark-chill/mok/` automatically. If there's no key
  at all, it points the user to `make-signing-key.sh`.
- `uninstall.sh --purge` keeps a copy of an enrolled certificate and prints the
  `mokutil --delete` command. Firmware trust outlives the key files.
- The fan policy chart now covers 40–105 °C. It shows the full stock curve (full fan speed
  only at 101 °C), where the CPU/GPU throttle starts (85 °C) and goes full (98 °C), and
  the 95–98 °C range where owners report power-offs.

### Removed
- The full-load fan-speed timeline chart. The measured fan vs temperature chart shows the
  same thing more clearly.

### Improved readability
- README: new "What it does and how it works" section in plain language, with charts.
  The fan policy table now has a column for the throttle.
- [docs/secure-boot.md](docs/secure-boot.md) rewritten around a single script, one step
  per section.
- [docs/how-it-works.md](docs/how-it-works.md) explains the stock fan table ("Profile A")
  and links its source.
- Commit messages for all earlier commits reworded to be neutral and specific. Changes
  made only for clarity are now labelled "Improve ... readability". No files changed.

## [0.3.0] - 2026-11-29

### Added
- [AGENTS.md](AGENTS.md): a step-by-step guide for an AI agent walking a user through
  the install. It marks the steps that need the user's approval and lists safety rules,
  for example never handling private key contents.
- Docs: [how it works](docs/how-it-works.md), [test results](docs/results.md),
  [Secure Boot](docs/secure-boot.md), [troubleshooting](docs/troubleshooting.md) and
  [testing tools](docs/testing.md).
- [kernel/README.md](kernel/README.md): where the GPL driver comes from and its license.

### Changed
- New standalone thermal throttle, `throttle/throttle.py`. It uses the same algorithm and
  thresholds as before (starts at 85 °C, releases below 82 °C) without the old daemon's
  fan-control code, and comes with its own tests and config file.

### Improved readability
- The README is now a short overview: what the problem is, whether you need this,
  install, check, uninstall, and links to everything else.
- Detailed material moved out of the README into topic pages under `docs/`.

## [0.2.0] - 2026-11-29

### Added
- `install.sh` and `uninstall.sh`. They:
  - check the hardware and firmware
  - build the driver with DKMS, so it's rebuilt on kernel updates
  - sign it for Secure Boot
  - install three systemd services: `spark-chill-module`, `spark-chill-fan` and
    `spark-chill-throttle`
- `controller.py service`: unattended mode for systemd. A fault requests maximum cooling,
  then the controller exits so systemd restarts it.

### Fixed
- `install.sh` wrongly reported enrolled keys as not enrolled, because `mokutil` exits
  non-zero even for an enrolled key.
- The throttle no longer writes the ACPI fan setting when it fails. That write tripped
  the fan driver's safety check.

## [0.1.0] - 2026-11-29

### Added
- First release:
  - a fan controller for DGX Spark on EC 3.13.7, using the EC's temperature input through
    the GPL `dgx_spark_fan` driver
  - a fan policy calibrated to the EC's measured fan steps
  - a CPU/GPU throttle backstop at 85 °C
- Supervised test tools and raw results: synthetic full load, and a 30-minute real
  inference soak with Inkling-2-Mini.

[0.4.0]: https://github.com/darshwizard/spark_chill/compare/v0.3.2...v0.4.0
[0.3.2]: https://github.com/darshwizard/spark_chill/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/darshwizard/spark_chill/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/darshwizard/spark_chill/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/darshwizard/spark_chill/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/darshwizard/spark_chill/tree/v0.1.0
