#!/bin/bash
# Supervised live test: spark-fan-controller (curve) + spark-fand throttle-only backstop + load.
# usage: run-ctl.sh NAME LOAD(full|gpu|cpuhalf|none) LOAD_S [COOL_S] [BACKSTOP_TOML]
# Independent guard: kills the load at >= GUARD_C (default 87) regardless of the controller.
set -u
NAME=$1; LOAD=$2; DUR=$3; COOL=${4:-150}; BTOML=${5:-$(cd "$(dirname "$0")/.." && pwd)/throttle/spark-fand-b.toml}
GUARD_C=${GUARD_C:-87}
HERE=$(cd "$(dirname "$0")/.." && pwd)
KO=${KO:-$HERE/kernel/dgx_spark_fan.ko}          # build + sign first (see README)
BURN=${BURN:-$HERE/tools/burn}                     # nvcc -O2 -o tools/burn tools/burn.cu
CTL=$HERE/controller/controller.py
FAND=$HERE/throttle/spark-fand
RUN=${RUN_ROOT:-$HERE/runs-local}/$NAME
mkdir -p "$RUN"; rm -f "$RUN"/*
DEV=/sys/bus/arm_ffa/devices/arm-ffa-17
LOADP=(); CTLP=""; FANDP=""
kill_load(){ [ ${#LOADP[@]} -gt 0 ] && { kill "${LOADP[@]}" 2>/dev/null; wait "${LOADP[@]}" 2>/dev/null; LOADP=(); }
  pgrep -f "sha256sum /dev/zero" >/dev/null && pkill -f "sha256sum /dev/zero"; pgrep -x burn >/dev/null && pkill -x burn
  touch "$RUN/load-stopped.ack"; }
cleanup(){
  kill_load
  [ -n "$CTLP" ] && kill -0 $CTLP 2>/dev/null && { kill -TERM $CTLP; wait $CTLP; }
  echo "controller rc=$? (0 ok)"
  [ -n "$FANDP" ] && kill -0 $FANDP 2>/dev/null && { kill -TERM $FANDP; wait $FANDP; }
  [ -f $DEV/policy_deci_c ] && echo 0 > $DEV/policy_deci_c 2>/dev/null
  sleep 1; [ -f $DEV/status ] && echo "final driver: $(grep -oE 'active=[0-9]+|restore_error=-?[0-9]+|last_error=-?[0-9]+' $DEV/status | tr '\n' ' ')"
  rmmod dgx_spark_fan 2>/dev/null; echo "unloaded rc=$?"
  echo "cpu max: $(cat /sys/devices/system/cpu/cpufreq/policy*/scaling_max_freq | sort -u | tr '\n' ' ')"
  nvidia-smi -q -d CLOCK | grep -A2 -i 'locked' | head -3 >/dev/null
}
trap cleanup EXIT
for c in 0 1; do echo 0 > /sys/class/thermal/cooling_device$c/cur_state; done; sleep 1
lsmod | grep -q dgx_spark_fan || insmod $KO expected_serial="$(cat /sys/class/dmi/id/product_serial)" \
  expected_uuid="$(cat /sys/class/dmi/id/product_uuid)" expected_bios="$(cat /sys/class/dmi/id/bios_version)" || { echo INSMOD_FAIL; exit 1; }
for i in 1 2 3 4 5; do [ -f $DEV/status ] && break; sleep 1; done
[ -f $DEV/status ] || { echo NOT_BOUND; exit 1; }
if [ "$BTOML" != none ]; then
  SPARK_FAND_CONFIG=$BTOML $FAND > "$RUN/fand.log" 2>&1 & FANDP=$!
fi
python3 $CTL run --mode curve --duration $((DUR+COOL+10)) --limit 88 --log "$RUN/controller.jsonl" \
  --abort-file "$RUN/abort.request" --load-stopped-file "$RUN/load-stopped.ack" > "$RUN/controller.out" 2>&1 & CTLP=$!
sleep 5; kill -0 $CTLP 2>/dev/null || { echo "CONTROLLER_EXITED"; cat "$RUN/controller.out"; CTLP=""; exit 1; }
case $LOAD in
  full) "$BURN" $DUR >/dev/null & LOADP+=($!); for i in $(seq 1 $(nproc)); do timeout $DUR sha256sum /dev/zero & LOADP+=($!); done ;;
  gpu)  "$BURN" $DUR >/dev/null & LOADP+=($!) ;;
  cpuhalf) for i in $(seq 1 $(( $(nproc)/2 ))); do timeout $DUR sha256sum /dev/zero & LOADP+=($!); done ;;
  none) ;;
esac
CSV="$RUN/samples.csv"; echo "t,phase,hottest,gpuC,policy,duty,rpm0,rpm1,throttle,gpuMHz,gpuW,cpu0MHz" > $CSV
t=0; END=$((DUR+COOL)); phase=load
while [ $t -lt $END ]; do
  sleep 2; t=$((t+2))
  M=$(cat /sys/class/thermal/thermal_zone*/temp | sort -n | tail -1)
  st=$(cat $DEV/status 2>/dev/null); P=$(echo "$st" | grep -oE 'policy_deci_c=[0-9]+' | cut -d= -f2)
  D=$(echo "$st" | grep -oE 'duty_percent=[0-9]+' | cut -d= -f2); R=$(echo "$st" | grep -oE ' rpm=[0-9,]+' | cut -d= -f2)
  TH=$(python3 -c 'import json;print(json.load(open("/run/spark-fand/status.json"))["throttle"])' 2>/dev/null || echo -)
  G=$(nvidia-smi --query-gpu=temperature.gpu,clocks.gr,power.draw --format=csv,noheader,nounits | tr -d ' ')
  GC=${G%%,*}; GR=${G#*,}
  echo "$t,$phase,$((M/100)),$GC,$P,$D,$R,$TH,$GR,$(( $(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq)/1000 ))" >> $CSV
  if [ $phase = load ]; then
    if [ $M -ge $((GUARD_C*1000)) ]; then echo "GUARD: hottest $M at t=$t, stopping load"; kill_load; phase=cool
    elif [ -f "$RUN/abort.request" ]; then echo "controller abort at t=$t: $(cat $RUN/abort.request)"; kill_load; phase=cool
    elif [ $t -ge $DUR ]; then kill_load; phase=cool; fi
  fi
  kill -0 $CTLP 2>/dev/null || { echo "controller exited at t=$t"; break; }
done
wait $CTLP; echo "controller exit rc=$?"; CTLP=""
echo DONE
