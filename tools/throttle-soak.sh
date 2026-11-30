#!/bin/bash
# Throttle test on the INSTALLED services: Inkling-2-Mini inference (4 x ~131K-token clients)
# plus an all-core CPU load, so the machine creeps past 85 C and the throttle has to act.
# Phase 1: inference + CPU load. Phase 2: inference only (throttle should release < 82 C).
# The installed spark-chill-fan/-throttle services stay in charge; this script only adds load
# and watches. Independent guard stops everything at GUARD_C. Run as root.
# usage: MODELS=/path/to/hf-cache throttle-soak.sh OUTDIR [PHASE1_S=2400] [PHASE2_S=600]
#        PHASE1_S=0 runs inference only (long soak on the installed fan curve).
set -u
OUT=$1; P1=${2:-2400}; P2=${3:-600}; GUARD_C=${GUARD_C:-89}
HERE=$(cd "$(dirname "$0")/.." && pwd)
MODELS=${MODELS:?set MODELS to an HF cache dir containing Inkling-2-Mini}
SNAP=hub/models--thinkingmachines--Inkling-2-Mini/snapshots/c9d028302cd0f035fdf8e7e91f089a4ce94d2195
IMAGE=vllm/vllm-openai@sha256:d24e5fc73f0b859bd76c9d2f6f6fa4da3001afd7637f2610876420f3027ea6c7
NAME=spark-chill-inkling; PORT=8010; URL=http://127.0.0.1:$PORT
PROMPTS=${PROMPTS:-$OUT/../prompts}
mkdir -p "$OUT" "$OUT/../cache"; cd "$OUT"; rm -f stop.flag guard.json kill.flag phase
SAMP=""; CLIENT=""; CPUP=()
log(){ echo "$(date -u +%H:%M:%S) $*" | tee -a soak.log; }
stop_cpu(){ [ ${#CPUP[@]} -gt 0 ] && kill "${CPUP[@]}" 2>/dev/null; pkill -f 'sha256sum /dev/zero'; CPUP=(); }
cleanup(){ touch stop.flag; stop_cpu
  [ -n "$CLIENT" ] && { kill $CLIENT 2>/dev/null; wait $CLIENT 2>/dev/null; }
  docker logs $NAME > server.log 2>&1; docker stop -t 10 $NAME >/dev/null 2>&1; docker rm $NAME >/dev/null 2>&1
  echo cool > phase; log "cooldown 180 s"; sleep 180; touch kill.flag; [ -n "$SAMP" ] && wait $SAMP
  log "services: $(systemctl is-active spark-chill-module spark-chill-fan spark-chill-throttle | tr '\n' ' ')"
  log "cpu max after: $(cat /sys/devices/system/cpu/cpufreq/policy*/scaling_max_freq | sort -u | tr '\n' ' ')"; }
trap cleanup EXIT
for u in spark-chill-module spark-chill-fan spark-chill-throttle; do
  systemctl is-active --quiet $u || { log "$u is not active; install spark_chill first"; exit 1; }; done
docker ps -a --format '{{.Names}}' | grep -qx $NAME && { log "container $NAME exists"; exit 1; }
echo boot > phase
python3 $HERE/tools/soak_sampler.py samples.csv stop.flag guard.json kill.flag $GUARD_C $URL/metrics phase & SAMP=$!
log "starting Inkling server"
docker run -d --name $NAME --gpus all --shm-size 16g --memory 110g --memory-swap 110g \
  -p 127.0.0.1:$PORT:8000 -e HF_HUB_OFFLINE=1 -e TRANSFORMERS_OFFLINE=1 \
  -v $MODELS:/models:ro -v $OUT/../cache:/root/.cache $IMAGE /models/$SNAP \
  --served-model-name inkling2-mini --tensor-parallel-size 1 --max-model-len 262144 \
  --max-num-seqs 4 --gpu-memory-utilization 0.75 --reasoning-parser inkling \
  --enable-auto-tool-choice --tool-call-parser inkling \
  --speculative-config '{"method":"dspark","num_speculative_tokens":7,"draft_sample_method":"probabilistic"}' > /dev/null || { log "docker run failed"; exit 1; }
for i in $(seq 1 300); do curl -sf $URL/health >/dev/null && break
  docker ps --format '{{.Names}}' | grep -qx $NAME || { log "server exited"; exit 1; }; sleep 4; done
curl -sf $URL/health >/dev/null || { log "server not healthy after 20 min"; exit 1; }
echo 1 > phase; START=$(date +%s)
python3 $HERE/tools/inkling_client.py $URL inkling2-mini "$PROMPTS" requests.jsonl $((P1+P2)) stop.flag > client.log 2>&1 & CLIENT=$!
if [ "$P1" -gt 0 ]; then
  log "phase 1: inference + all-core CPU load for ${P1}s"
  for i in $(seq 1 "$(nproc)"); do timeout $P1 nice -n 5 sha256sum /dev/zero & CPUP+=($!); done
else echo 2 > phase; log "PHASE1_S=0: inference only for ${P2}s"; fi
while :; do sleep 2; EL=$(( $(date +%s) - START ))
  [ -f guard.json ] && { log "GUARD tripped: $(cat guard.json)"; break; }
  kill -0 $CLIENT 2>/dev/null || { log "client ended at ${EL}s"; break; }
  if [ $EL -ge $P1 ] && [ "$(cat phase)" = 1 ]; then stop_cpu; echo 2 > phase; log "phase 2: inference only for ${P2}s"; fi
  [ $EL -ge $((P1+P2)) ] && { log "load complete"; break; }
done
log "requests: $(wc -l < requests.jsonl) done, errors $(grep -c '"error": "' requests.jsonl)"
