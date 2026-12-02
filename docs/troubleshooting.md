# Troubleshooting

[← back to README](../README.md)

Start with:

```sh
systemctl status spark-chill-module spark-chill-fan spark-chill-throttle
journalctl -b -u spark-chill-module -u spark-chill-fan -u spark-chill-throttle
cat /run/spark-chill/status.json /run/spark-chill/throttle.json
```

| Symptom | Likely cause and fix |
|---|---|
| Installer says `untested firmware` | spark_chill runs only on EC 3.13.7 and EC 3.5.8 with SoC 2.158.15. |
| On EC 3.5.8 only `spark-chill-throttle` is installed | Expected. On that firmware the fans stay on NVIDIA's curve. See [EC 3.5.8](ec-3.5.8.md). |
| Installer says `No signing key found` | Secure Boot is on and there's no key yet. Run `sudo ./make-signing-key.sh` and follow the [Secure Boot guide](secure-boot.md). |
| Installer stops after `mokutil --import` | Expected on first install with Secure Boot on. Follow the [Secure Boot guide](secure-boot.md), reboot and enroll, then run `./install.sh` again. |
| `Key was rejected by service` | The driver's signing key isn't enrolled. See the [Secure Boot guide](secure-boot.md). |
| `spark-chill-module` fails with `error -116` in `dmesg` | The driver's safety check found the ACPI fan setting changed. Something else wrote `/sys/class/thermal/cooling_device*/cur_state`. Stop that tool, then `sudo systemctl restart spark-chill-module spark-chill-fan`. |
| `spark-chill-module` fails: conflicting service active | Another fan-control package is running. Stop and remove it first. Two controllers would fight over the same input. |
| `spark-chill-fan` keeps restarting | Read the `fault:` line in its journal. Usually it's a missing sensor or a driver error. While it's down the fans run on the stock curve. |
| `spark-chill-fan` exits with status 78 | Unsupported hardware or firmware, for example after a firmware update. It deliberately doesn't retry. |
| `spark-chill-module` fails after upgrading to kernel 7.0.0-1024 or 7.0.0-1025 (EC 3.13.7) | Those kernels have a built-in NVIDIA driver (`nvidia-ffa-ec`) that takes the firmware device spark_chill's driver needs (`arm-ffa-17`), and it can't be unbound. In 7.0.0-1019 and the 6.17 kernels (1014, 1032) the same driver doesn't claim that device. 7.0.0-1019 is also the kernel in NVIDIA's current DGX Spark software ([release notes](https://docs.nvidia.com/dgx/dgx-spark/release-notes.html), checked 2026-12-02). Boot 7.0.0-1019 and hold the kernel metapackages until this is solved: `sudo apt-mark hold linux-nvidia-hwe-24.04 linux-image-nvidia-hwe-24.04 linux-headers-nvidia-hwe-24.04` (and the matching `linux-modules-nvidia-*` and `linux-tools-*` packages). Check which driver owns the device with `readlink /sys/bus/arm_ffa/devices/arm-ffa-17/driver`. Found 2026-12-01. |
| Installer says `untested firmware` after a firmware update | Check the EC version (`fwupdmgr get-devices`). You can move the EC back to 3.13.7 with `fwupdmgr`; see [changing EC firmware](ec-3.5.8.md#changing-ec-firmware). |
| A fan reads 0 RPM for a single sample at full speed | A bad sensor read, seen occasionally on one Spark. If the next reading is normal and temperatures don't jump, ignore it. |
| Fans back on stock control after a kernel update | Check `dkms status spark-chill`. DKMS should have rebuilt the driver. If the build failed, install the matching `linux-headers-$(uname -r)` and run `sudo dkms autoinstall`. |
| Clocks seem capped | Check `cat /run/spark-chill/throttle.json`. The throttle only acts at 85 °C or above and lifts its caps below 82 °C. Stopping `spark-chill-throttle` restores full clocks immediately. |
| Fans loud at idle | They step down only after 60 s at a lower temperature, then slow by about 1% per second. If they stay at 100% at idle, check the controller journal. |

To hand the fans back to the firmware at any time:

```sh
sudo systemctl stop spark-chill-fan spark-chill-module    # or: sudo ./uninstall.sh
```
