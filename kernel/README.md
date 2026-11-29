# Kernel driver: `dgx_spark_fan`

This directory contains a small Linux driver that lets software set the temperature the
DGX Spark's embedded controller uses for its fan policy. It is **third-party code under
GPL-2.0-only**, included **unmodified** as the corresponding source required by that
license (`COPYING`). spark_chill builds it with DKMS through
[`packaging/dkms.conf`](../packaging/dkms.conf).

Source: the GPL kernel component (module 0.4.1) of the
[dgx-spark-fan-control-suite](https://github.com/pandamask2023/dgx-spark-fan-control-suite)
v0.3.0 release. See `UPSTREAM-SOURCE.txt`. SHA256 checksums are in `SHA256SUMS`. Only
this driver is used. The rest of spark_chill is independently written.

What it exposes, under `/sys/bus/arm_ffa/devices/arm-ffa-17/`:

- `policy_deci_c`: write a temperature in tenths of °C (300–1700), or 0 to clear
- `status`: driver state, fan RPM and duty

The driver renews the value every 500 ms. It clears it 20 s after the last write, on
unload, and on reboot. It only loads on the exact machine whose DMI serial, UUID and BIOS
version are passed as module parameters, which
[`controller/load_driver.py`](../controller/load_driver.py) does.

`dgx_spark_fan_probe.c` is a read-only diagnostic module from the same release. It's
built but not used.
