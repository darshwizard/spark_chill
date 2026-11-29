# Secure Boot: creating and enrolling your signing key

[← back to README](../README.md)

DGX OS ships with **Secure Boot on**. With it on, Linux only loads kernel drivers signed by
a key your machine trusts. spark_chill's fan driver is built on your machine, so you create
your own signing key, once, and tell the firmware to trust it. After that, DKMS signs the
driver automatically, including after every kernel update.

The key is yours. It's generated on your Spark, the private half never leaves it, and
nobody else (including the spark_chill authors) has it. How to look after it:
[key management](key-management.md).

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

## 2. Create the key and queue it for enrollment

From the spark_chill folder:

```sh
sudo ./make-signing-key.sh
```

This:

1. Creates a new key pair in `/var/lib/spark-chill/mok/`:
   - `MOK.priv`: the private key, readable by root only
   - `MOK.der`: the certificate, the public half
   - Its name is `spark_chill module signing (<hostname>, <date>)`.
2. Prints the certificate's fingerprint. You can note it to recognize the key later.
3. Runs `mokutil --import`, which asks you to make up a **one-time password**. You only
   need it once, on the next boot, so something short is fine. Remember it.

([What the script does](../make-signing-key.sh): one `openssl req` command that makes a
2048-bit RSA key with module-signing usage flags, then `mokutil --import`.)

## 3. Reboot and enroll (needs monitor + keyboard)

```sh
sudo reboot
```

Watch the screen. A blue **"Perform MOK management"** screen appears early in boot. **It
only waits about 10 seconds**, so press any key when you see it.

1. Choose **Enroll MOK**.
2. Choose **View key 0** if you want to check the name and fingerprint, then **Continue**.
3. Choose **Yes** to enroll the key.
4. Type the one-time password from step 2. Nothing shows on screen while you type.
5. Choose **Reboot**.

If you miss the screen, the machine boots normally and the key isn't enrolled yet. Run
`sudo mokutil --import /var/lib/spark-chill/mok/MOK.der` and reboot again.

## 4. Check it worked and install

```sh
sudo mokutil --test-key /var/lib/spark-chill/mok/MOK.der   # -> "is already enrolled"
sudo ./install.sh
```

The installer finds the key in `/var/lib/spark-chill/mok/` automatically and prints
`signed by: spark_chill module signing (...)` after building the driver.

## Already have an enrolled key?

`mokutil --list-enrolled` lists every key your firmware trusts.

- **The Ubuntu/DGX OS DKMS key** (`/var/lib/shim-signed/mok/MOK.der`) works too. If it's
  enrolled and you haven't created a spark_chill key, the installer uses it automatically.
- **Any other enrolled key:**
  ```sh
  sudo ./install.sh --sign-key /path/to/MOK.priv --sign-cert /path/to/MOK.der
  ```
  The installer copies it into `/var/lib/spark-chill/mok/` (root-only) and signs with it.

## Common problems

| Symptom | Fix |
|---|---|
| `modprobe: ERROR ... Key was rejected by service` | The driver is signed by a key that isn't enrolled. Redo steps 2–3, or check `mokutil --test-key`. |
| The blue screen never appeared | It only shows after a `mokutil --import`, and only on a local display. Plug in a monitor before rebooting. |
| Forgot the one-time password | Boot normally, run `sudo mokutil --revoke-import`, then `sudo mokutil --import /var/lib/spark-chill/mok/MOK.der` again. |
| `a key already exists` | You already made one; just enroll and use it. To replace it, see [rotating the key](key-management.md#rotating-the-key). |
| Kernel updated, fans back on stock control | DKMS rebuilds and signs automatically. Check `dkms status spark-chill` and `journalctl -u spark-chill-module`. |
