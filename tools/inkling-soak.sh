#!/bin/bash
# Real-workload soak: Inkling-2-Mini (vLLM, 4 x ~131K-token closed-loop clients) with fans
# pinned at 100% by controller.py --mode full. Phase A: inference only. Phase B: inference
# + all-core CPU load. No throttle backstop (we want the raw trend); independent guard
# stops everything at GUARD_C. Run as root.
# usage: inkling-soak.sh OUTDIR [PHASE_A_S=1200] [PHASE_B_S=600]
set -u
OUT=$1; A=${2:-1200}; B=${3:-600}; GUARD_C=${GUARD_C:-88}
HERE=$(cd "$(dirname "$0")/.." && pwd)
KO=${KO:-$HERE/kernel/dgx_spark_fan.ko}
MODELS=${MODELS:?set MODELS to an HF cache dir containing Inkling-2-Mini}
SNAP=hub/models--thinkingmachines--Inkling-2-Mini/snapshots/c9d028302cd0f035fdf8e7e91f089a4ce94d2195
IMAGE=vllm/vllm-openai@sha256:d24e5fc73f0b859bd76c9d2f6f6fa4da3001afd7637f2610876420f3027ea6c7
NAME=spark-chill-inkling; PORT=8010; URL=http://127.0.0.1:$PORT
DEV=/sys/bus/arm_ffa/devices/arm-ffa-17
PROMPTS=${PROMPTS:-$OUT/../prompts}
mkdir -p "$OUT" "$OUT/../cache"; cd "$OUT"; rm -f stop.flag guard.json kill.flag abort.request load-stopped.ack phase
CTLP=""; SAMP=""; CLIENT=""; CPUP=()
log(){ echo "$(date -u +%H:%M:%S) $*" | tee -a soak.log; }
stop_load(){ touch stop.flag; [ ${#CPUP[@]} -gt 0 ] && kill "${CPUP[@]}" 2>/dev/null; CPUP=()
  [ -n "$CLIENT" ] && { kill $CLIENT 2>/dev/null; wait $CLIENT 2>/dev/null; CLIENT=""; }
  docker stop -t 10 $NAME >/dev/null 2>&1; touch load-stopped.ack; }
cleanup(){ stop_load; docker logs $NAME > server.log 2>&1; docker rm $NAME >/dev/null 2>&1
  echo cool > phase; log "observing cooldown 150 s"; sleep 150
  [ -n "$CTLP" ] && kill -0 $CTLP 2>/dev/null && { kill -TERM $CTLP; wait $CTLP; log "controller rc=$?"; }
  touch kill.flag; [ -n "$SAMP" ] && wait $SAMP
  [ -f $DEV/policy_deci_c ] && echo 0 > $DEV/policy_deci_c
  sleep 1; rmmod dgx_spark_fan; log "module unloaded rc=$?"; }
trap cleanup EXIT
docker ps -a --format '{{.Names}}' | grep -qx $NAME && { log "container $NAME exists"; exit 1; }
# --- capacity snapshot: stock clocks, no caps
{ for p in /sys/devices/system/cpu/cpufreq/policy*; do echo "$p gov=$(cat $p/scaling_governor) max=$(cat $p/scaling_max_freq) hwmax=$(cat $p/cpuinfo_max_freq)"; done
  nvidia-smi -q -d CLOCK,PERFORMANCE,POWER; } > capacity-before.txt
# --- fans: module + controller pinned at 100%
for c in 0 1; do echo 0 > /sys/class/thermal/cooling_device$c/cur_state; done; sleep 1
lsmod | grep -q dgx_spark_fan || insmod $KO expected_serial="$(cat /sys/class/dmi/id/product_serial)" \
  expected_uuid="$(cat /sys/class/dmi/id/product_uuid)" expected_bios="$(cat /sys/class/dmi/id/bios_version)" || { log INSMOD_FAIL; exit 1; }
for i in 1 2 3 4 5; do [ -f $DEV/status ] && break; sleep 1; done
echo boot > phase
python3 $HERE/tools/soak_sampler.py samples.csv stop.flag guard.json kill.flag $GUARD_C $URL/metrics phase & SAMP=$!
python3 $HERE/controller/controller.py run --mode full --duration 3600 --limit 89 --log controller.jsonl \
  --abort-file abort.request --load-stopped-file load-stopped.ack > controller.out 2>&1 & CTLP=$!
sleep 5; kill -0 $CTLP || { log "controller failed: $(cat controller.out)"; CTLP=""; exit 1; }
log "fans pinned 100%; starting server"
docker run -d --name $NAME --gpus all --shm-size 16g --memory 110g --memory-swap 110g \
  -p 127.0.0.1:$PORT:8000 -e HF_HUB_OFFLINE=1 -e TRANSFORMERS_OFFLINE=1 \
  -v $MODELS:/models:ro -v $OUT/../cache:/root/.cache $IMAGE /models/$SNAP \
  --served-model-name inkling2-mini --tensor-parallel-size 1 --max-model-len 262144 \
  --max-num-seqs 4 --gpu-memory-utilization 0.75 --reasoning-parser inkling \
  --enable-auto-tool-choice --tool-call-parser inkling \
  --speculative-config '{"method":"dspark","num_speculative_tokens":7,"draft_sample_method":"probabilistic"}' > /dev/null || { log "docker run failed"; exit 1; }
for i in $(seq 1 300); do curl -sf $URL/health >/dev/null && break
  docker ps --format '{{.Names}}' | grep -qx $NAME || { log "server exited"; exit 1; }
  [ -f abort.request ] && { log "controller abort during boot"; exit 1; }; sleep 4; done
curl -sf $URL/health >/dev/null || { log "server not healthy after 20 min"; exit 1; }
log "server healthy; phase A (inference only) ${A}s"
echo A > phase; START=$(date +%s)
python3 $HERE/tools/inkling_client.py $URL inkling2-mini "$PROMPTS" requests.jsonl $((A+B)) stop.flag > client.log 2>&1 & CLIENT=$!
while :; do sleep 2; EL=$(( $(date +%s) - START ))
  [ -f guard.json ] && { log "GUARD tripped: $(cat guard.json)"; break; }
  [ -f abort.request ] && { log "controller abort: $(cat abort.request)"; break; }
  kill -0 $CLIENT 2>/dev/null || { log "client ended at ${EL}s"; break; }
  if [ $EL -ge $A ] && [ "$(cat phase)" = A ]; then
    echo B > phase; log "phase B: + all-core CPU load ${B}s"
    for i in $(seq 1 $(nproc)); do timeout $B nice -n 5 sha256sum /dev/zero & CPUP+=($!); done; fi
  [ $EL -ge $((A+B)) ] && { log "load complete"; break; }
done
log "requests: $(wc -l < requests.jsonl) done, errors $(grep -c '"error": "' requests.jsonl)"
