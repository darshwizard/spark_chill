#!/bin/bash
# Policy-input sweep at idle: sends 78..99 C to the EC for 25 s each and logs duty/RPM. Always clears input and unloads.
KO=${KO:-$(cd "$(dirname "$0")/.." && pwd)/kernel/dgx_spark_fan.ko}
DEV=""
acpi(){ for c in 0 1; do echo $1 > /sys/class/thermal/cooling_device$c/cur_state; done; }
cleanup(){ [ -n "$DEV" ] && echo 0 > $DEV/policy_deci_c 2>/dev/null; sleep 1; [ -n "$DEV" ] && echo "final: $(grep -oE 'active=[0-9]+ changed=[0-9]+|restore_error=-?[0-9]+' $DEV/status | tr '\n' ' ')"; rmmod dgx_spark_fan 2>&1; echo "unloaded rc=$?"; acpi 100; }
trap cleanup EXIT
acpi 0; sleep 1
dmesg -C
insmod $KO expected_serial="$(cat /sys/class/dmi/id/product_serial)" expected_uuid="$(cat /sys/class/dmi/id/product_uuid)" expected_bios="$(cat /sys/class/dmi/id/bios_version)" || { echo INSMOD_FAIL; dmesg | tail -5; exit 1; }
sleep 1; dmesg | grep -i 'dgx-spark-fan\|arm-ffa-17' | cut -c16-200
[ -f /sys/bus/arm_ffa/devices/arm-ffa-17/status ] && DEV=/sys/bus/arm_ffa/devices/arm-ffa-17
[ -z "$DEV" ] && { echo NOT_BOUND; exit 1; }
hot(){ cat /sys/class/thermal/thermal_zone*/temp | sort -n | tail -1; }
s(){ st=$(cat $DEV/status); g=$(nvidia-smi --query-gpu=temperature.gpu,clocks.gr,clocks_throttle_reasons.active --format=csv,noheader | tr -d ' ')
  echo "$1 $(echo "$st" | grep -oE ' (active|policy_c|rpm|duty_percent|native|last_error)=[^ ]+' | tr -d '\n') zones=$(cat /sys/class/thermal/thermal_zone*/temp | awk '{printf "%.1f/",$1/1000}') gpu=$g cpu0=$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq)"; }
for i in 1; do sleep 2.5; s "base t=$((i*5/2))"; done
for T in 780 810 840 870 930 960 990; do
  for i in $(seq 1 10); do
    H=$(hot); [ $H -gt 84000 ] && { echo "ABORT hot=$H"; exit 1; }
    V=$T; [ $((H/100+10)) -gt $V ] && V=$((H/100+10))
    echo $V > $DEV/policy_deci_c || echo "WRITE_FAIL $V"
    sleep 2.5; s "T=$V t=$((i*5/2))"; done; done
echo 0 > $DEV/policy_deci_c; echo "cleared rc=$?"
for i in $(seq 1 4); do sleep 2.5; s "clear t=$((i*5/2))"; done
