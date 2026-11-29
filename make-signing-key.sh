#!/bin/bash
# Create a Secure Boot module-signing key for spark_chill and queue it for enrollment.
# Walkthrough: docs/secure-boot.md. Key handling: docs/key-management.md.
#
#   sudo ./make-signing-key.sh              # create /var/lib/spark-chill/mok/MOK.{priv,der} + mokutil --import
#   sudo ./make-signing-key.sh --no-import  # create only; enroll later with: sudo mokutil --import <dir>/MOK.der
#   sudo ./make-signing-key.sh --rotate     # replace an existing key (old one is kept as MOK.*.old-DATE)
#   sudo ./make-signing-key.sh --dir DIR    # write somewhere else (for testing)
#
# The private key is created on this machine, readable by root only, and never leaves it.
set -euo pipefail
DIR=/var/lib/spark-chill/mok; IMPORT=1; ROTATE=0
while [ $# -gt 0 ]; do case $1 in
  --no-import) IMPORT=0; shift ;; --rotate) ROTATE=1; shift ;; --dir) DIR=$2; shift 2 ;;
  -h|--help) sed -n 2,10p "$0"; exit 0 ;; *) echo "unknown option $1" >&2; exit 2 ;; esac; done
die(){ echo "ERROR: $*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || die "run as root (sudo ./make-signing-key.sh)"
command -v openssl >/dev/null || die "openssl is required"

if [ -f "$DIR/MOK.priv" ]; then
  [ $ROTATE = 1 ] || die "a key already exists in $DIR. Use it, or pass --rotate to replace it (see docs/key-management.md)"
  stamp=$(date -u +%Y%m%d-%H%M%S)
  mv "$DIR/MOK.priv" "$DIR/MOK.priv.old-$stamp"; mv "$DIR/MOK.der" "$DIR/MOK.der.old-$stamp"
  echo "Old key kept as $DIR/MOK.*.old-$stamp. It stays trusted by the firmware until you remove it:"
  echo "  sudo mokutil --delete $DIR/MOK.der.old-$stamp   (after the new key is enrolled and the driver rebuilt)"
fi

umask 077
install -d -m 0700 "$DIR"
CN="spark_chill module signing ($(hostname -s), $(date -u +%Y-%m-%d))"
openssl req -new -x509 -newkey rsa:2048 -sha256 -nodes -days 36500 -outform DER \
  -keyout "$DIR/MOK.priv" -out "$DIR/MOK.der" -subj "/CN=$CN/" \
  -addext "basicConstraints=critical,CA:FALSE" -addext "keyUsage=digitalSignature" \
  -addext "extendedKeyUsage=codeSigning,1.3.6.1.4.1.2312.16.1.2" 2>/dev/null
chmod 0600 "$DIR/MOK.priv"; chmod 0644 "$DIR/MOK.der"
echo "Created signing key in $DIR"
openssl x509 -inform der -in "$DIR/MOK.der" -noout -subject -enddate -fingerprint -sha256 | sed 's/^/  /'

if [ $IMPORT = 1 ]; then
  if ! mokutil --sb-state 2>/dev/null | grep -q enabled; then
    echo "Secure Boot is off, so no enrollment is needed. Run: sudo ./install.sh"; exit 0
  fi
  echo
  echo "Queuing the certificate for enrollment. Choose a one-time password (you'll type it once at the next boot)."
  mokutil --import "$DIR/MOK.der"
  echo
  echo "Next: reboot with a monitor and keyboard attached. On the blue MokManager screen (it waits ~10 s,"
  echo "press any key): Enroll MOK -> Continue -> Yes -> type the password -> Reboot. Then run: sudo ./install.sh"
else
  echo "Enroll it later with: sudo mokutil --import $DIR/MOK.der   (then reboot; see docs/secure-boot.md)"
fi
