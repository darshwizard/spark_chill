#!/usr/bin/env python3
"""CPU-only heat test: one busy process per core, sampled every 0.5 s, with a temperature cutoff.

Phases: 10 s idle, LOAD_S of load on every core, 60 s cooldown. Writes OUTDIR/LABEL.jsonl
with the hottest ACPI zone, the ACPI fan readings and level, and the spark_chill throttle
state (if installed). Read-only apart from the load; no root needed. Used for the
EC 3.5.8 measurements in docs/ec-3.5.8.md.

usage: cpu-load-test.py OUTDIR LABEL [LOAD_S=60] [CUTOFF_C=90]
"""
import glob
import json
import os
import subprocess
import sys
import time
from pathlib import Path

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
label = sys.argv[2]
load_s = float(sys.argv[3]) if len(sys.argv) > 3 else 60
cutoff_c = float(sys.argv[4]) if len(sys.argv) > 4 else 90

zones = sorted(glob.glob('/sys/class/thermal/thermal_zone*/temp'))
fans = [h + '/fan1_input' for h in sorted(glob.glob('/sys/class/hwmon/hwmon*'))
        if Path(h, 'name').read_text().strip() == 'acpi_fan']
fan_levels = [p for p in sorted(glob.glob('/sys/class/thermal/cooling_device*'))
              if Path(p, 'type').read_text().strip() == 'Fan']
throttle_file = Path('/run/spark-chill/throttle.json')
# Each worker spins on floating-point math until its deadline.
worker = ('import time, math\nend = time.monotonic() + %d\nx = 1.1\n'
          'while time.monotonic() < end:\n    for i in range(10000): x = math.sin(x) + 1.1') % (load_s + 5)

t0 = time.monotonic()
log = (out / f'{label}.jsonl').open('w')


def sample(phase):
    throttle = json.loads(throttle_file.read_text()) if throttle_file.exists() else {}
    row = {'s': round(time.monotonic() - t0, 2), 'phase': phase,
           'hottest': max(float(Path(p).read_text()) / 1000 for p in zones),
           'rpm': [int(Path(p).read_text()) for p in fans],
           'state': [int(Path(p, 'cur_state').read_text()) for p in fan_levels],
           'throttle': throttle.get('throttle'), 'caps': throttle.get('caps')}
    log.write(json.dumps(row) + '\n')
    log.flush()
    return row


workers = []
try:
    for phase, duration, n in (('idle', 10, 0), ('cpu', load_s, os.cpu_count()), ('cool', 60, 0)):
        for p in workers:
            p.kill()
        workers = [subprocess.Popen([sys.executable, '-c', worker]) for _ in range(n)]
        end = time.monotonic() + duration
        last_print = 0
        while time.monotonic() < end:
            row = sample(phase)
            if row['hottest'] >= cutoff_c:
                raise RuntimeError(f'{cutoff_c} C cutoff')
            if time.monotonic() - last_print >= 5:
                print(row, flush=True)
                last_print = time.monotonic()
            time.sleep(.5)
    print('COMPLETE')
except Exception as error:
    print('ABORT', repr(error), flush=True)
finally:
    for p in workers:
        p.kill()
