# AGENTS.md: guiding a user through a spark_chill install

You are helping someone install spark_chill on their NVIDIA DGX Spark. It's a fan controller
plus a thermal throttle; [README.md](README.md) explains what it does. Work through the steps
below **in order**. Run the read-only checks yourself, explain what you found in plain
language, and **ask before** each step marked ⚠. Those change the machine or need the user
in person.

## Ground rules

- **Never** copy, print, upload or paste the contents of a private key (`MOK.priv` or any
  `*.priv`/`*.key`). Paths are fine; contents are not.
- **Never** disable Secure Boot as a shortcut. Use the signing flow in step 3.
- **Never** write `/sys/class/thermal/cooling_device*/cur_state` by hand, and don't start
  other fan tools while spark_chill runs. Either one trips the driver's safety check
  (`dmesg` shows `error -116`).
- Don't run synthetic stress tests unless the user asks. Normal workloads are enough to verify.
- If any check fails, stop and explain. Don't work around the installer's checks with `--force`.
- The DMI serial number and UUID are read locally by the driver loader. Never send them anywhere.

## Step 1: Is this the right machine? (read-only)

```sh
cat /sys/class/dmi/id/board_name                         # must be P4242 (DGX Spark)
fwupdmgr get-devices | grep -A3 'Embedded Controller'    # 0x03000d07 = EC 3.13.7, 0x03000508 = EC 3.5.8
python3 --version                                        # needs 3.11+
mokutil --sb-state                                       # Secure Boot on/off
```

- **EC 3.13.7** (`0x03000d07`): the full install, fan control plus throttle. Follow every step.
- **EC 3.5.8** (`0x03000508`): the installer sets up only the CPU/GPU throttle; NVIDIA's fan
  curve stays in charge ([why](docs/ec-3.5.8.md)). There's no driver, so **skip step 3**
  (no Secure Boot key needed). In step 5 only `spark-chill-throttle` exists.
- Any other version: **stop**. It's untested, and the installer will refuse.
- On EC 3.13.7, check the kernel with `uname -r`. **7.0.0-1024 and 7.0.0-1025 don't work**: their
  built-in `nvidia-ffa-ec` driver holds the device spark_chill needs. 7.0.0-1019 works, and
  6.17 kernels should. If the user is on 1024 or 1025, explain this and point them to
  [docs/troubleshooting.md](docs/troubleshooting.md). Changing kernels needs a reboot, so
  ask first.
- Check for other fan-control software: `systemctl list-units --all | grep -iE 'fan'` and
  `dpkg -l | grep -i fan`. If you find another DGX Spark fan controller, the user should
  remove it first. Ask them; don't remove it yourself.

Tell the user what you found. On EC 3.13.7 the install builds a kernel driver and adds three
background services; on EC 3.5.8 it adds one background service and no driver.

## Step 2: Get the code (read-only)

```sh
git clone https://github.com/darshwizard/spark_chill.git && cd spark_chill
```

## Step 3: Secure Boot key (EC 3.13.7 with Secure Boot enabled only)

Full guide for you and the user: [docs/secure-boot.md](docs/secure-boot.md). Before
creating a key, explain to the user what it is: a key on their machine that the firmware
will trust to sign kernel drivers. Point them to [docs/key-management.md](docs/key-management.md).

1. Check for an existing key (read-only):
   ```sh
   sudo ls -la /var/lib/spark-chill/mok/ /var/lib/shim-signed/mok/ 2>/dev/null
   sudo mokutil --test-key /var/lib/spark-chill/mok/MOK.der
   sudo mokutil --test-key /var/lib/shim-signed/mok/MOK.der
   mokutil --list-enrolled | grep 'Subject:'
   ```
   - Either key "is already enrolled": go to step 4. The installer finds it by itself.
   - The user has a different enrolled key they want to use: note its paths and use
     `--sign-key/--sign-cert` in step 4.
2. ⚠ No key yet: `sudo ./make-signing-key.sh`. It creates a root-only key in
   `/var/lib/spark-chill/mok/` and runs `mokutil --import`, and the user picks a one-time
   password. If it says `a key already exists`, don't use `--rotate` unless the user asks.
   Enroll the existing key instead.
3. ⚠ **Enrollment needs the user in person.** Before the reboot, confirm that they have a
   monitor and USB keyboard connected to the Spark. Explain the blue MokManager screen:
   - It appears early in boot and **only waits about 10 seconds**. Press any key.
   - Choose **Enroll MOK**, then **Continue**, then **Yes**.
   - Type the one-time password. Nothing shows while typing.
   - Choose **Reboot**.

   You'll lose the session during the reboot. Afterwards, re-check with
   `sudo mokutil --test-key /var/lib/spark-chill/mok/MOK.der`.

## Step 4: ⚠ Install

```sh
sudo ./install.sh                     # uses the enrolled key from step 3
# or, with the user's own enrolled key:
sudo ./install.sh --sign-key /path/MOK.priv --sign-cert /path/MOK.der
```

Success looks like:

- `signed by: <key name>`
- three services `active`
- a `fan status` line

If it fails, read the error and see [docs/troubleshooting.md](docs/troubleshooting.md).

## Step 5: Verify (read-only) and explain

```sh
systemctl is-active spark-chill-module spark-chill-fan spark-chill-throttle
cat /run/spark-chill/status.json      # hottest_c, nvme_c, nic_c, demand_c, policy_deci_c (0 = stock), duty_percent, rpm
cat /run/spark-chill/throttle.json    # throttle 0.0 = clocks untouched; nvme_c, nic_c, hot (warnings)
journalctl -u spark-chill-fan -n 20
```

Explain the result to the user:

- **At idle, below 50 °C:** `policy_deci_c` is 0 and the fans run on the stock curve (~2050 RPM).
- **Under load:** fans step to 40/54/75/100% at 50/60/68/75 °C.
- **Throttle:** clocks are only reduced at 85 °C or above, and restored below 82 °C.
- **Failure:** if spark_chill fails or is stopped, the firmware takes the fans back within 20 seconds.

If the user wants proof under load, have them run their normal workload and watch
`journalctl -fu spark-chill-fan`. They should hear the fans speed up.

## Step 6: Hand-off

Tell the user:

- **Status:** `systemctl status spark-chill-fan`, plus the two status files above.
- **Remove:** `sudo ./uninstall.sh` from the clone. Add `--purge` to also remove the config
  and any copied signing key.
- **Kernel updates:** DKMS rebuilds and re-signs the driver automatically.
- **Signing key:** it lives in `/var/lib/spark-chill/mok/` (root only). It must never leave
  the machine. Rotation and removal are in [docs/key-management.md](docs/key-management.md).
- **Settings:** throttle settings are in `/etc/spark-chill/throttle.toml`, and the
  installer keeps them on reinstall. The fan steps are fixed in
  `controller/controller.py` (`POLICY`).
- **Firmware updates:** after an EC firmware update, re-check step 1 and run
  `./install.sh` again; it picks what fits the new firmware. The services refuse to run on
  untested firmware (exit status 78).

## If you're changing spark_chill itself

Follow [CONTRIBUTING.md](CONTRIBUTING.md). Keep docs and code readable for the next
person or agent, and record every change in [CHANGELOG.md](CHANGELOG.md). Use
**Improved readability** for changes that only make things clearer.
