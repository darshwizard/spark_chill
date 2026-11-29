# Managing your signing key

[← back to README](../README.md) · [creating and enrolling it](secure-boot.md)

## What the key is and why it matters

Secure Boot keeps unsigned or untrusted code out of the kernel. When you enroll your
spark_chill key, you tell your Spark's firmware: **"trust any kernel driver signed by
this key."** That's what lets the fan driver load, but it also means:

- **Whoever has `MOK.priv` can sign kernel code your machine will load.** Treat it like a
  root password for your kernel.
- **It only affects machines where the certificate is enrolled.** Enrolling it on one
  Spark gives it no power on any other machine.
- **The firmware keeps trusting it until you remove it**, even if you delete the files or
  uninstall spark_chill.

## Where it lives

| File | What | Who can read it |
|---|---|---|
| `/var/lib/spark-chill/mok/MOK.priv` | private key | root only (`0600`, folder `0700`) |
| `/var/lib/spark-chill/mok/MOK.der` | certificate (public, safe to share) | everyone |
| `/etc/dkms/framework.conf.d/spark-chill.conf` | tells DKMS to sign with this key | everyone |
| firmware MOK list (`mokutil --list-enrolled`) | the enrolled certificate | — |

**DKMS signs every driver it builds with this key**, not just spark_chill's. Its signing
setting is global. That's normal on Ubuntu, but be aware that any DKMS package you install
later will also be signed with your key and loaded without question.

## Rules

- **Never copy `MOK.priv` off the machine**: no git repos, chats, pastebins, cloud backups
  or AI agents. The repo's [AGENTS.md](../AGENTS.md) forbids agents from reading it.
- **Keep one key per machine.** Don't reuse a key across Sparks. If one leaks, only that
  machine is affected.
- **Don't keep extra copies** in home directories or `/tmp`. If a tool created one there,
  delete it once the key is safely in `/var/lib/spark-chill/mok/`.
- **Only sign code you trust.** Anything signed with this key runs in the kernel. spark_chill's
  driver source is in [`kernel/`](../kernel/README.md) for review.
- **Backups are optional.** If you lose the key you can simply make a new one (below).
  You don't need a backup to recover. If you do back it up, encrypt it.

## Checking your key

```sh
sudo ls -la /var/lib/spark-chill/mok/                           # MOK.priv must be -rw------- root
openssl x509 -inform der -in /var/lib/spark-chill/mok/MOK.der -noout -subject -fingerprint -sha256
sudo mokutil --test-key /var/lib/spark-chill/mok/MOK.der        # enrolled?
mokutil --list-enrolled | grep 'Subject:'                       # everything your firmware trusts
modinfo -F signer dgx_spark_fan                                 # who signed the installed driver
```

## Rotating the key

Do this if the key may have been exposed, if it was created somewhere you're not happy
with, or just periodically. It takes two reboots with a monitor and keyboard.

```sh
# 1. Make a new key (the old one is kept as MOK.*.old-DATE) and queue it for enrollment
sudo ./make-signing-key.sh --rotate
sudo reboot                              # enroll the NEW key on the blue screen

# 2. Rebuild and re-sign the driver with the new key
sudo ./install.sh

# 3. Tell the firmware to stop trusting the OLD key, then reboot and confirm on the blue screen
sudo mokutil --delete /var/lib/spark-chill/mok/MOK.der.old-<DATE>
sudo reboot                              # MokManager: Delete MOK -> Yes -> password

# 4. Remove the old files
sudo rm /var/lib/spark-chill/mok/MOK.*.old-*
```

**Keep the order: enroll the new key and rebuild before deleting the old one.**
Otherwise the driver won't load and the fans fall back to stock control until you
finish.

## Removing it completely

`sudo ./uninstall.sh --purge` removes spark_chill, the key files and the DKMS setting. The
firmware **still trusts the certificate** after that, so the uninstaller saves a copy of
it to `/root/spark-chill-MOK.der` and prints the command to remove that trust:

```sh
sudo mokutil --delete /root/spark-chill-MOK.der
sudo reboot                     # MokManager: Delete MOK -> Yes -> password
```

If the certificate file is gone: `mokutil --export` writes every enrolled certificate to
`MOK-000N.der` files in the current folder. Find yours with
`openssl x509 -inform der -in MOK-0001.der -noout -subject`, then run
`sudo mokutil --delete` on that file.
