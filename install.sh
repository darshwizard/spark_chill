#!/bin/bash
# spark_chill installer: installs the fan controller and the CPU/GPU throttle backstop as
# systemd services. Run from a clone of the repo as root. What it installs depends on the
# EC firmware, detected automatically:
#   EC 3.13.7: DKMS-builds the GPL fan driver (signed for Secure Boot), the fan controller
#              that feeds the EC's fan policy a temperature through it, and the throttle.
#   EC 3.5.8:  the throttle only. NVIDIA's fan curve stays in charge (docs/ec-3.5.8.md).
#
#   sudo ./install.sh                         # Secure Boot (EC 3.13.7): uses /var/lib/spark-chill/mok
#                                             # (from ./make-signing-key.sh) or else the system DKMS key
#   sudo ./install.sh --sign-key K --sign-cert C.der   # sign with a key already enrolled in MOK
set -euo pipefail
cd "$(dirname "$0")"
SRC=$PWD; VER=$(cat VERSION); PREFIX=/opt/spark-chill; ETC=/etc/spark-chill; STATE=/var/lib/spark-chill
SIGN_KEY=""; SIGN_CERT=""
while [ $# -gt 0 ]; do case $1 in
  --sign-key) SIGN_KEY=$2; shift 2 ;; --sign-cert) SIGN_CERT=$2; shift 2 ;;
  -h|--help) sed -n 2,12p "$0"; exit 0 ;;
  *) echo "unknown option $1" >&2; exit 2 ;; esac; done
enrolled(){ local out; out=$(mokutil --test-key "$1" 2>&1 || true); [[ $out == *"already enrolled"* ]]; }
say(){ printf '\n==> %s\n' "$*"; }
die(){ echo "ERROR: $*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || die "run as root (sudo ./install.sh)"

say "Checking hardware and firmware"
python3 -c 'import sys, tomllib; assert sys.version_info >= (3, 11)' 2>/dev/null || die "python3 >= 3.11 required"
[ "$(cat /sys/class/dmi/id/board_name 2>/dev/null)" = P4242 ] || die "not a DGX Spark (board P4242)"
EC=""; for e in /sys/firmware/efi/esrt/entries/*; do
  [ "$(cat $e/fw_class)" = 3d13c989-e6a8-4ead-95ee-921f09868f65 ] && EC=$(cat $e/fw_version); done
printf '    EC firmware: 0x%08x\n' "$((EC))"
# The controller decides (one list of tested firmware, in controller.py).
METHOD=$(python3 controller/controller.py method) || die "untested firmware; spark_chill only runs on EC 3.13.7 or EC 3.5.8 with SoC 2.158.15"
case $METHOD in
  policy)        echo "    EC 3.13.7: fan control through the GPL driver, plus the CPU/GPU throttle" ;;
  throttle-only) echo "    EC 3.5.8: CPU/GPU throttle only; NVIDIA's fan curve stays in charge (see docs/ec-3.5.8.md)" ;;
esac
for u in dgx-spark-fan-full dgx-spark-fan-guard dgx-spark-fan-agent dgx-fan-control; do
  systemctl is-active --quiet $u 2>/dev/null && die "conflicting fan service active: $u (stop/remove it first)"; done
dpkg -s dgx-spark-fan-control >/dev/null 2>&1 && die "another fan-control package (dgx-spark-fan-control) is installed; remove it first"

if [ $METHOD = policy ]; then   # EC 3.13.7 only: build, sign and load the GPL driver
say "Installing build dependencies"
NEED=(); dpkg -s dkms >/dev/null 2>&1 || NEED+=(dkms)
dpkg -s linux-headers-$(uname -r) >/dev/null 2>&1 || NEED+=(linux-headers-$(uname -r))
if [ ${#NEED[@]} -gt 0 ]; then apt-get update -q && apt-get install -y "${NEED[@]}"; else echo "    dkms and kernel headers present"; fi

say "Module signing"
SB=$(mokutil --sb-state 2>/dev/null || true)
if [[ $SB == *enabled* ]]; then
  use_key(){  # point DKMS at the spark_chill key in $STATE/mok
    install -d /etc/dkms/framework.conf.d
    printf '# spark_chill: sign DKMS modules with this MOK-enrolled key\nmok_signing_key=%s\nmok_certificate=%s\n' \
      $STATE/mok/MOK.priv $STATE/mok/MOK.der > /etc/dkms/framework.conf.d/spark-chill.conf
    echo "    DKMS will sign with $(openssl x509 -inform der -in $STATE/mok/MOK.der -noout -subject 2>/dev/null)"
    echo "    (this applies to all DKMS modules on this machine; see docs/key-management.md)"
  }
  not_enrolled(){
    echo "    $1 is not enrolled yet. If you haven't already, run: sudo mokutil --import $1"
    echo "    Then REBOOT with a monitor+keyboard attached, choose 'Enroll MOK' on the blue MokManager"
    echo "    screen, enter the one-time password, and re-run ./install.sh. Guide: docs/secure-boot.md"
    exit 3
  }
  if [ -n "$SIGN_KEY" ]; then
    [ -f "$SIGN_KEY" ] && [ -f "$SIGN_CERT" ] || die "--sign-key and --sign-cert must both exist"
    enrolled "$SIGN_CERT" || die "$SIGN_CERT is not enrolled in MOK"
    install -d -m 0700 $STATE/mok
    if [ "$(realpath "$SIGN_KEY")" != "$(realpath -m $STATE/mok/MOK.priv)" ]; then
      install -m 0600 "$SIGN_KEY" $STATE/mok/MOK.priv; install -m 0644 "$SIGN_CERT" $STATE/mok/MOK.der
      echo "    copied the key to $STATE/mok (root-only)"
    fi
    use_key
  elif [ -f $STATE/mok/MOK.der ] && [ -f $STATE/mok/MOK.priv ]; then
    # Key created by ./make-signing-key.sh (or kept from a previous install).
    enrolled $STATE/mok/MOK.der || not_enrolled $STATE/mok/MOK.der
    use_key
  else
    CERT=/var/lib/shim-signed/mok/MOK.der
    if [ ! -f $CERT ]; then
      echo "    No signing key found. Create one with: sudo ./make-signing-key.sh  (guide: docs/secure-boot.md)"
      exit 3
    fi
    if ! enrolled $CERT; then
      echo "    Using the system DKMS key $CERT."
      echo "    You will be asked for a one-time password. Then REBOOT, choose 'Enroll MOK' on the"
      echo "    blue MokManager screen (needs a monitor+keyboard), enter that password, and re-run ./install.sh."
      mokutil --import $CERT
      exit 3
    fi
    echo "    DKMS key enrolled: $CERT"
  fi
else
  echo "    Secure Boot off: no signing needed"
fi

say "Building the driver with DKMS (spark-chill/$VER)"
for old in $(dkms status spark-chill 2>/dev/null | sed -n 's#^spark-chill/\([^,:]*\).*#\1#p' | sort -u); do
  dkms remove -q spark-chill/$old --all || true; done
rm -rf /usr/src/spark-chill-$VER; install -d /usr/src/spark-chill-$VER
install -m 0644 kernel/dgx_spark_fan.c kernel/dgx_spark_fan_probe.c kernel/Makefile kernel/COPYING /usr/src/spark-chill-$VER/
sed "s/@VERSION@/$VER/" packaging/dkms.conf > /usr/src/spark-chill-$VER/dkms.conf
dkms add -q spark-chill/$VER
dkms build -q spark-chill/$VER || die "DKMS build failed (see /var/lib/dkms/spark-chill/$VER/build/make.log)"
dkms install -q --force spark-chill/$VER
modinfo -F signer dgx_spark_fan 2>/dev/null | sed 's/^/    signed by: /'

fi   # end of the EC 3.13.7 driver steps

say "Installing controller and throttle to $PREFIX"
systemctl stop spark-chill-fan spark-chill-throttle spark-chill-module 2>/dev/null || true
rm -rf $PREFIX; install -d $PREFIX/controller $PREFIX/throttle
install -m 0644 controller/controller.py controller/load_driver.py controller/LICENSE $PREFIX/controller/
install -m 0755 throttle/throttle.py $PREFIX/throttle/
install -m 0644 VERSION README.md $PREFIX/
install -d $ETC
if [ -f $ETC/throttle.toml ]; then echo "    keeping existing $ETC/throttle.toml"
else install -m 0644 throttle/throttle.toml $ETC/throttle.toml; fi
if [ $METHOD = policy ]; then
  UNITS=(spark-chill-module spark-chill-fan spark-chill-throttle)
else
  UNITS=(spark-chill-throttle)
  systemctl disable spark-chill-fan.service spark-chill-module.service 2>/dev/null || true
  rm -f /etc/systemd/system/spark-chill-{module,fan}.service
fi
for u in "${UNITS[@]}"; do install -m 0644 packaging/systemd/$u.service /etc/systemd/system/; done
systemctl daemon-reload

say "Starting services"
systemctl enable --now "${UNITS[@]/%/.service}"
sleep 6
FAIL=0
for u in "${UNITS[@]}"; do
  s=$(systemctl is-active $u); printf '    %-24s %s\n' $u "$s"; [ "$s" = active ] || FAIL=1; done
[ -f /run/spark-chill/status.json ] && echo "    fan status: $(cat /run/spark-chill/status.json)"
[ -f /run/spark-chill/throttle.json ] && echo "    throttle status: $(cat /run/spark-chill/throttle.json)"
[ $FAIL = 0 ] || die "a service failed to start: journalctl -u spark-chill-module -u spark-chill-fan -u spark-chill-throttle"
say "spark_chill $VER installed. Logs: journalctl -f$(printf ' -u %s' "${UNITS[@]}"). Remove: sudo ./uninstall.sh"
