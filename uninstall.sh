#!/bin/bash
# Remove spark_chill. Fans return to the EC's own curve; clocks are restored.
#   sudo ./uninstall.sh           # keeps /etc/spark-chill and any copied signing key
#   sudo ./uninstall.sh --purge   # also removes config, copied key and DKMS signing config
set -uo pipefail
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
systemctl disable --now spark-chill-fan.service spark-chill-throttle.service spark-chill-module.service 2>/dev/null
rm -f /etc/systemd/system/spark-chill-{module,fan,throttle}.service
systemctl daemon-reload
lsmod | grep -q '^dgx_spark_fan ' && rmmod dgx_spark_fan
for v in $(dkms status spark-chill 2>/dev/null | sed -n 's#^spark-chill/\([^,:]*\).*#\1#p' | sort -u); do
  dkms remove -q spark-chill/$v --all; rm -rf /usr/src/spark-chill-$v; done
rm -rf /opt/spark-chill /run/spark-chill
if [ "${1:-}" = --purge ]; then
  out=$( [ -f /var/lib/spark-chill/mok/MOK.der ] && mokutil --test-key /var/lib/spark-chill/mok/MOK.der 2>&1 || true)
  if [[ $out == *"already enrolled"* ]]; then
    keep=/root/spark-chill-MOK.der; cp /var/lib/spark-chill/mok/MOK.der $keep
    echo "Note: the firmware still trusts the spark_chill signing certificate. To remove that trust:"
    echo "  sudo mokutil --delete $keep && sudo reboot   (confirm on the blue screen; see docs/key-management.md)"
  fi
  rm -rf /etc/spark-chill /var/lib/spark-chill /etc/dkms/framework.conf.d/spark-chill.conf
fi
echo "spark_chill removed; fans are back on the EC's automatic curve."
