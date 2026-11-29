#!/usr/bin/env python3
"""2 s sampler + independent guard for soak runs. Writes CSV; touches STOP_FILE and
GUARD_FILE if any thermal zone reaches GUARD_C. Runs until KILL_FILE exists."""
import json, subprocess, sys, time, urllib.request
from pathlib import Path

CSV, STOP_FILE, GUARD_FILE, KILL_FILE, GUARD_C, METRICS_URL, PHASE_FILE = (
    Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]), float(sys.argv[5]), sys.argv[6], Path(sys.argv[7]))
DEV = Path('/sys/bus/arm_ffa/devices/arm-ffa-17/status')
zones = sorted(Path('/sys/class/thermal').glob('thermal_zone*/temp'))
pol = sorted(Path('/sys/devices/system/cpu/cpufreq').glob('policy*'))


def cpu_times():
    v = [int(x) for x in Path('/proc/stat').read_text().splitlines()[0].split()[1:]]
    return sum(v), v[3] + v[4]


def metric(text, name):
    tot = 0.0; hit = False
    for line in text.splitlines():
        if line.startswith(name) and not line.startswith('#'):
            try:
                tot += float(line.rsplit(' ', 1)[1]); hit = True
            except ValueError:
                pass
    return tot if hit else ''


cols = ['epoch', 't', 'phase', 'hottest_c'] + [f'z{i}_c' for i in range(len(zones))] + [
    'gpu_c', 'gpu_util', 'gpu_w', 'gpu_sm_mhz', 'gpu_throttle', 'cpu_util', 'cpu_max_mhz_avg', 'cpu_cap_ok',
    'policy_deci_c', 'duty', 'rpm0', 'rpm1', 'vllm_running', 'vllm_waiting', 'prompt_tok_total', 'gen_tok_total',
    'throttle', 'cap_pcore_mhz', 'cap_gpu_mhz']
with CSV.open('w') as f:
    f.write(','.join(cols) + '\n')
t0 = time.time(); prev = cpu_times()
while not KILL_FILE.exists():
    time.sleep(2)
    z = [int(p.read_text()) / 1000 for p in zones]
    hot = max(z)
    g = subprocess.run(['nvidia-smi', '--query-gpu=temperature.gpu,utilization.gpu,power.draw,clocks.sm,clocks_throttle_reasons.active',
                        '--format=csv,noheader,nounits'], capture_output=True, text=True, timeout=5).stdout.strip().split(', ')
    cur = cpu_times(); dt, di = cur[0] - prev[0], cur[1] - prev[1]; prev = cur
    util = round(100 * (1 - di / dt), 1) if dt else ''
    freqs = [int((p / 'scaling_cur_freq').read_text()) for p in pol]
    cap_ok = all(int((p / 'scaling_max_freq').read_text()) == int((p / 'cpuinfo_max_freq').read_text()) for p in pol)
    st = {}
    if DEV.exists():
        for w in DEV.read_text().split():
            if '=' in w:
                k, v = w.split('=', 1); st[k] = v
    rpm = st.get('rpm', ',').split(',')
    try:
        m = urllib.request.urlopen(METRICS_URL, timeout=3).read().decode()
    except Exception:
        m = ''
    phase = PHASE_FILE.read_text().strip() if PHASE_FILE.exists() else ''
    row = [round(time.time(), 1), round(time.time() - t0), phase, hot] + z + g + [
        util, round(sum(freqs) / len(freqs) / 1000), int(cap_ok), st.get('policy_deci_c', ''),
        st.get('duty_percent', '').split(',')[0], rpm[0], rpm[-1],
        metric(m, 'vllm:num_requests_running'), metric(m, 'vllm:num_requests_waiting'),
        metric(m, 'vllm:prompt_tokens_total'), metric(m, 'vllm:generation_tokens_total')]
    try:   # spark_chill throttle state, if the service is running
        thr = json.loads(Path('/run/spark-chill/throttle.json').read_text())
        caps = thr.get('caps') or {}
        row += [thr.get('throttle', ''), caps.get('pcore_mhz', ''), caps.get('gpu_mhz', '')]
    except (OSError, ValueError):
        row += ['', '', '']
    with CSV.open('a') as f:
        f.write(','.join(str(x) for x in row) + '\n')
    if hot >= GUARD_C and not GUARD_FILE.exists():
        GUARD_FILE.write_text(json.dumps({'epoch': time.time(), 'hottest_c': hot}))
        STOP_FILE.touch()
