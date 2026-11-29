# Secure Boot: setting up a module signing key

DGX OS ships with **Secure Boot on**. With it on, Linux only loads kernel drivers signed by
a key your machine trusts. spark_chill's fan driver is built on your machine, so it has to
be signed by a key that you create and **enroll** once. After that, DKMS signs the driver
automatically, including after every kernel update.

You need:

- about 10 minutes
- a **monitor and USB keyboard** plugged into the Spark for one reboot. The DGX Spark has
  no remote console, and the enrollment screen only appears on the local display.

## 1. Is Secure Boot on?

```sh
mokutil --sb-state
```

- `SecureBoot disabled`: you don't need a key. Run `sudo ./install.sh` and you're done.
- `SecureBoot enabled`: continue.

## 2. Do you already have an enrolled key?

Ubuntu and DGX OS keep a DKMS signing key here:

```sh
ls /var/lib/shim-signed/mok/            # MOK.der (certificate) and MOK.priv (private key)
sudo mokutil --test-key /var/lib/shim-signed/mok/MOK.der
```

- `... is already enrolled`: run `sudo ./install.sh` and you're done.
- `... is not enrolled`: go to step 4.
- No such file: go to step 3.

If you enrolled some other key earlier (for example for another driver), you can use that
key instead. See [Using your own key](#using-your-own-key).

## 3. Create a key (only if none exists)

```sh
sudo update-secureboot-policy --new-key     # Ubuntu/DGX OS tool; or: sudo dkms generate_mok
```

This creates `/var/lib/shim-signed/mok/MOK.der` and `MOK.priv`. The private key stays
readable by root only. Never copy or share `MOK.priv`.

## 4. Ask the firmware to enroll it

The simplest way is to run the installer. When it finds the key isn't enrolled yet, it
runs this step for you and stops:

```sh
sudo ./install.sh
```

Or do it by hand:

```sh
sudo mokutil --import /var/lib/shim-signed/mok/MOK.der
```

You'll be asked to make up a **one-time password**. You only need it once, on the next
boot, so something short is fine. Remember it.

## 5. Reboot and enroll (needs monitor + keyboard)

```sh
sudo reboot
```

Watch the screen. A blue **"Perform MOK management"** screen appears early in boot. **It
only waits about 10 seconds**, so press any key when you see it.

1. Choose **Enroll MOK**.
2. Choose **Continue** (or **View key 0** first to check it).
3. Choose **Yes** to enroll the key.
4. Type the one-time password from step 4. Nothing shows on screen while you type.
5. Choose **Reboot**.

If you miss the screen, the machine just boots normally and the key isn't enrolled. Run
the `mokutil --import` command again and reboot again.

## 6. Check it worked and install

```sh
sudo mokutil --test-key /var/lib/shim-signed/mok/MOK.der   # -> "is already enrolled"
sudo ./install.sh
```

The installer prints `signed by: <your key name>` after building the driver.

## Using your own key

If a different key is already enrolled (`mokutil --list-enrolled` lists them all), you can
point the installer at it instead of the DKMS key:

```sh
sudo ./install.sh --sign-key /path/to/MOK.priv --sign-cert /path/to/MOK.der
```

The installer:

- checks that the certificate is enrolled
- copies both files to `/var/lib/spark-chill/mok/`, readable by root only
- tells DKMS to use that key in `/etc/dkms/framework.conf.d/spark-chill.conf`

That DKMS setting applies to **every** DKMS-built driver on the machine. That's fine as
long as the key stays enrolled. `sudo ./uninstall.sh --purge` removes it.

To create a key yourself with OpenSSL instead of step 3:

```sh
openssl req -new -x509 -newkey rsa:2048 -nodes -days 36500 -outform DER \
  -keyout MOK.priv -out MOK.der -subj "/CN=$(hostname) module signing/"
chmod 600 MOK.priv
```

Then enroll `MOK.der` as in steps 4 and 5, and install with `--sign-key MOK.priv --sign-cert MOK.der`.

## Common problems

| Symptom | Fix |
|---|---|
| `modprobe: ERROR ... Key was rejected by service` | The driver is signed by a key that isn't enrolled. Redo steps 4 and 5 for the key the installer reported. |
| The blue screen never appeared | It shows only after a `mokutil --import`, and only on a local display. Plug in a monitor before rebooting. |
| Forgot the one-time password | Boot normally, run `sudo mokutil --revoke-import`, then start step 4 again. |
| Kernel updated, fans back on stock control | DKMS rebuilds and signs automatically. Check `dkms status spark-chill` and `journalctl -u spark-chill-module`. |
