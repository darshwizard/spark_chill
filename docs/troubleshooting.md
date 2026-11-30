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
| Fans back on stock control after a kernel update | Check `dkms status spark-chill`. DKMS should have rebuilt the driver. If the build failed, install the matching `linux-headers-$(uname -r)` and run `sudo dkms autoinstall`. |
| Clocks seem capped | Check `cat /run/spark-chill/throttle.json`. The throttle only acts at 85 °C or above and lifts its caps below 82 °C. Stopping `spark-chill-throttle` restores full clocks immediately. |
| Fans loud at idle | They step down only after 60 s at a lower temperature, then slow by about 1% per second. If they stay at 100% at idle, check the controller journal. |

To hand the fans back to the firmware at any time:

```sh
sudo systemctl stop spark-chill-fan spark-chill-module    # or: sudo ./uninstall.sh
```
