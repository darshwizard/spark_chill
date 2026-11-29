#!/bin/bash
# Failure-mode tests for the INSTALLED spark_chill services, under full CPU+GPU load.
# With fans at 100%: freeze the controller, stop it, restart it, unload the driver.
# Expectation each time: the EC takes the fans back within ~20 s (driver lease) and
# the services recover cleanly. Independent guard stops the load at GUARD_C. Run as root.
# usage: failure-tests.sh OUTDIR
set -u
OUT=${1:?usage: failure-tests.sh OUTDIR}; GUARD_C=${GUARD_C:-88}
HERE=$(cd "$(dirname "$0")/.." && pwd); BURN=${BURN:-$HERE/tools/burn}
DEV=/sys/bus/arm_ffa/devices/arm-ffa-17
mkdir -p "$OUT"; CSV=$OUT/samples.csv; EV=$OUT/events.log
LOADP=(); SAMP=""; T0=$(date +%s.%N)
el(){ printf '%.1f' "$(echo "$(date +%s.%N) - $T0" | bc)"; }
ev(){ echo "$(el) $*" | tee -a "$EV"; }
field(){ grep -oE " $1=[^ ]+" "$DEV/status" 2>/dev/null | head -1 | cut -d= -f2; }
sample(){ echo "t,hottest_c,fan_svc,active,policy_deci_c,lease_ms,duty,rpm,last_error,throttle" > "$CSV"
  while :; do H=$(cat /sys/class/thermal/thermal_zone*/temp | sort -n | tail -1)
    TH=$(python3 -c 'import json;print(json.load(open("/run/spark-chill/throttle.json"))["throttle"])' 2>/dev/null || echo -)
    echo "$(el),$((H/100)),$(systemctl is-active spark-chill-fan),$(field active),$(field policy_deci_c),$(field lease_ms),$(field duty_percent | tr , /),$(field rpm | tr , /),$(field last_error),$TH" >> "$CSV"
    if [ "$H" -ge $((GUARD_C*1000)) ]; then echo "$(el) GUARD $H" >> "$EV"; stop_load; fi
    sleep 1; done; }
stop_load(){ [ ${#LOADP[@]} -gt 0 ] && kill "${LOADP[@]}" 2>/dev/null; pkill -x burn; pkill -f 'sha256sum /dev/zero'; LOADP=(); }
cleanup(){ stop_load; P=$(systemctl show -p MainPID --value spark-chill-fan); [ "$P" != 0 ] && kill -CONT "$P" 2>/dev/null
  systemctl start spark-chill-module spark-chill-fan spark-chill-throttle; sleep 3; ev "cleanup: services $(systemctl is-active spark-chill-module spark-chill-fan spark-chill-throttle | tr '\n' ' ')"
  [ -n "$SAMP" ] && kill "$SAMP" 2>/dev/null; }
trap cleanup EXIT
wait_s(){ sleep "$1"; }
sample & SAMP=$!
ev "start load (burn + $(nproc) x sha256sum)"
"$BURN" 900 >/dev/null & LOADP+=($!); for i in $(seq 1 "$(nproc)"); do timeout 900 sha256sum /dev/zero & LOADP+=($!); done
wait_s 120; ev "fans should be at 100%: active=$(field active) policy=$(field policy_deci_c) duty=$(field duty_percent)"

P=$(systemctl show -p MainPID --value spark-chill-fan); ev "A: SIGSTOP controller pid $P"; kill -STOP "$P"
wait_s 40; ev "A: after 40 s frozen: active=$(field active) lease_ms=$(field lease_ms) duty=$(field duty_percent)"
kill -CONT "$P"; ev "A: SIGCONT"; wait_s 30
ev "A: after resume: svc=$(systemctl is-active spark-chill-fan) pid=$(systemctl show -p MainPID --value spark-chill-fan) restarts=$(systemctl show -p NRestarts --value spark-chill-fan) active=$(field active) policy=$(field policy_deci_c)"

ev "B: systemctl stop spark-chill-fan"; systemctl stop spark-chill-fan
wait_s 2; ev "B: 2 s after stop: active=$(field active) policy=$(field policy_deci_c)"; wait_s 38
ev "B: 40 s after stop: duty=$(field duty_percent) rpm=$(field rpm)"
systemctl start spark-chill-fan; ev "B: started"; wait_s 25
ev "B: after start: svc=$(systemctl is-active spark-chill-fan) active=$(field active) policy=$(field policy_deci_c) duty=$(field duty_percent)"

ev "C: systemctl restart spark-chill-fan at policy=$(field policy_deci_c)"; systemctl restart spark-chill-fan; wait_s 15
ev "C: after restart: svc=$(systemctl is-active spark-chill-fan) active=$(field active) policy=$(field policy_deci_c) last_error=$(field last_error)"

ev "D: systemctl stop spark-chill-module (unloads driver; fan service stops with it)"; systemctl stop spark-chill-module
wait_s 3; ev "D: module loaded? $(lsmod | grep -c '^dgx_spark_fan') fan svc=$(systemctl is-active spark-chill-fan)"
wait_s 37; ev "D: hwmon rpm after 40 s: $(cat /sys/class/hwmon/hwmon0/fan1_input)/$(cat /sys/class/hwmon/hwmon1/fan1_input)"
systemctl start spark-chill-module spark-chill-fan; ev "D: started module + fan"; wait_s 25
ev "D: after start: module=$(systemctl is-active spark-chill-module) fan=$(systemctl is-active spark-chill-fan) active=$(field active) policy=$(field policy_deci_c) duty=$(field duty_percent)"

stop_load; ev "load stopped"; wait_s 60; ev "end"
