#!/usr/bin/env python3
"""Independent Spark fan-policy controller. GPL-2.0-only.

Drives the GPL dgx_spark_fan kernel driver (kernel/) through its sysfs interface.
"""
import argparse
import fcntl
import json
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

EC = "3d13c989-e6a8-4ead-95ee-921f09868f65"
SOC = "b488217b-3895-4fc0-b1bf-ab7005a2d45a"
SOC_VERSION = 0x02009E0F
# What spark_chill does depends on the EC firmware (both need SoC 2.158.15):
#   EC 3.13.7 "policy": feed the EC's fan policy a temperature through the GPL driver.
#   EC 3.5.8 "throttle-only": keep NVIDIA's fan curve and run only the CPU/GPU throttle.
#     Its ACPI fan control tops out near the stock curve's own load speed (measured
#     2026-11-30, see docs/ec-3.5.8.md), so taking over the fans gains nothing.
METHODS = {0x03000D07: 'policy', 0x03000508: 'throttle-only'}
OEM = "884a63a0-3285-4120-83aa-eec008a0a546"
MODULE = "dgx_spark_fan"
# Measured on a DGX Spark with EC 3.13.7, 2026-11-29: the EC fan policy is a step table
# on its temperature input: <=78C 30% (~2050 RPM), 81-87C 40% (~2530),
# 90-93C 54% (~3080), 96-99C 75% (~3730), 101C 100% (~4390). Requested inputs sit
# one notch inside each step for margin.
POLICY = ((50, 83), (60, 91), (68, 97), (75, 101))
# The NVMe drive and the ConnectX-7 network card also need airflow but aren't in the ACPI
# zones. Their temperature is translated onto the same scale, so each POLICY step starts at:
#   NVMe (warns at 82.85 C, critical 84.85 C):  60 / 65 / 70 / 75 C
#   ConnectX-7 (critical 105 C):                70 / 80 / 87 / 95 C
# The highest of the SoC, NVMe and NIC demands picks the step.
COMPONENTS = {'nvme': (60, 65, 70, 75), 'mlx5': (70, 80, 87, 95)}
# Other fan-control services that would fight over the same EC input.
CONFLICTS = (
    "dgx-spark-fan-full", "dgx-spark-fan-api", "dgx-spark-fan-web",
    "dgx-spark-fan-cloud", "dgx-spark-fan-guard", "dgx-spark-fan-agent",
    "dgx-fan-control", "nvfancontrol",
)


def command(args, timeout=5):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def firmware():
    found = {}
    for entry in Path('/sys/firmware/efi/esrt/entries').glob('*'):
        found[(entry / 'fw_class').read_text().strip().lower()] = int(
            (entry / 'fw_version').read_text().strip(), 0)
    return found


def control_method():
    """'policy' (EC 3.13.7) or 'throttle-only' (EC 3.5.8). Anything else raises."""
    dmi = Path('/sys/class/dmi/id')
    for name, expected in [('sys_vendor', 'NVIDIA'),
                           ('product_name', 'NVIDIA_DGX_Spark'),
                           ('board_name', 'P4242')]:
        if (dmi / name).read_text().strip() != expected:
            raise RuntimeError('Unsupported hardware: ' + name)
    return method_for(firmware())


def method_for(found):
    if found.get(SOC) != SOC_VERSION:
        raise RuntimeError('Requires SoC firmware 2.158.15')
    ec = found.get(EC)
    if ec not in METHODS:
        raise RuntimeError('Unsupported EC firmware ' + (f'0x{ec:08x}' if ec else '(not found)')
                           + '; tested: EC 3.13.7 (0x03000d07) and EC 3.5.8 (0x03000508)')
    return METHODS[ec]


def check_platform():
    """Fan control (and loading the driver) needs EC 3.13.7.

    On EC 3.5.8 this must refuse: load_driver.py writes ACPI fan level 0 for the
    driver's guard, which has no effect on 3.13.7 but STOPS the fans on 3.5.8.
    """
    method = control_method()
    if method != 'policy':
        raise RuntimeError(f'Fan control requires EC 3.13.7; this machine is {method}')


def thermal_paths():
    paths = sorted(Path('/sys/class/thermal').glob('thermal_zone*/temp'))
    if not paths:
        raise RuntimeError('No physical thermal zones found')
    return paths


def read_zones(paths):
    """Every ACPI thermal zone found at startup, in C. A missing or invalid zone is an error."""
    zones = {}
    for path in paths:
        value = int(path.read_text().strip()) / 1000
        if not math.isfinite(value) or not -10 <= value <= 130:
            raise RuntimeError('Invalid thermal reading: ' + str(path))
        zones[path.parent.name] = value
    return zones


def component_paths(root=Path('/sys/class/hwmon')):
    """{'nvme': [temp1_input, ...], 'mlx5': [...]} for the sensors present at startup."""
    found = {name: [] for name in COMPONENTS}
    for hwmon in sorted(root.glob('hwmon*')):
        try:
            name = (hwmon / 'name').read_text().strip()
        except OSError:
            continue
        if name in found and (hwmon / 'temp1_input').exists():
            found[name].append(hwmon / 'temp1_input')
    return found


def read_components(paths):
    """Hottest reading per component in C, or None. These are extra inputs, so an
    unreadable one is skipped; the ACPI zones still have to be complete."""
    result = {}
    for name, files in paths.items():
        values = []
        for path in files:
            try:
                value = int(path.read_text().strip()) / 1000
            except (OSError, ValueError):
                continue
            if math.isfinite(value) and -10 <= value <= 130:
                values.append(value)
        result[name] = max(values) if values else None
    return result


def equivalent_temp(name, value):
    """Map a component temperature onto the SoC scale used by POLICY (piecewise linear,
    slope 1 outside the table)."""
    points = list(zip(COMPONENTS[name], (threshold for threshold, _ in POLICY)))
    if value <= points[0][0]:
        return value - points[0][0] + points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if value <= x1:
            return y0 + (value - x0) * (y1 - y0) / (x1 - x0)
    return value - points[-1][0] + points[-1][1]


def demand_temp(sample):
    """Temperature that picks the fan step: the hottest SoC/GPU zone, or a component's
    equivalent if that is higher."""
    demand = sample['hottest_c']
    for name, value in sample.get('components_c', {}).items():
        if value is not None:
            demand = max(demand, equivalent_temp(name, value))
    return demand


class GpuTelemetryError(RuntimeError):
    """nvidia-smi failed or returned something unusable."""


def read_telemetry(paths):
    """Require every baseline thermal zone plus a fresh NVIDIA reading."""
    start = time.monotonic()
    zones = read_zones(paths)
    r = command(['nvidia-smi', '--query-gpu=temperature.gpu,utilization.gpu,power.draw,clocks.current.sm',
                 '--format=csv,noheader,nounits'], timeout=4)
    if r.returncode:
        raise GpuTelemetryError('NVIDIA telemetry failed: ' + r.stderr.strip())
    fields = r.stdout.strip().split(',')
    if len(fields) != 4 or '\n' in r.stdout.strip():
        raise GpuTelemetryError('Expected exactly one GPU')
    gpu = float(fields[0])
    if not math.isfinite(gpu) or not -10 <= gpu <= 130:
        raise GpuTelemetryError('Invalid GPU temperature')
    elapsed = time.monotonic() - start
    if elapsed > 5:
        raise RuntimeError('Telemetry collection exceeded freshness budget')
    optional = {}
    for name, value in zip(('utilization_pct', 'power_w', 'sm_mhz'), fields[1:]):
        try:
            value = float(value)
            optional[name] = value if math.isfinite(value) else None
        except ValueError:
            optional[name] = None
    return {'zones_c': zones, 'gpu_c': gpu, 'gpu': optional,
            'hottest_c': max(gpu, *zones.values()), 'collection_s': elapsed}


def parse_status(text):
    result = {}
    for word in text.split():
        if '=' not in word:
            continue
        k, v = word.split('=', 1)
        if k == 'serial':
            continue
        if k in ('rpm', 'duty_percent'):
            result[k] = [int(n) for n in v.split(',')]
        else:
            try:
                result[k] = int(v, 0)
            except ValueError:
                result[k] = v
    for key in ('active', 'changed', 'policy_deci_c', 'tach_error',
                'restore_error', 'last_error', 'lease_ms'):
        if not isinstance(result.get(key), int):
            raise RuntimeError('Missing/invalid driver status field: ' + key)
    return result


class Driver:
    def __init__(self, path):
        self.path = path

    @classmethod
    def discover(cls):
        matches = []
        for path in Path('/sys/bus/arm_ffa/devices').glob('*'):
            if (path / 'policy_deci_c').exists() and (path / 'status').exists():
                if (path / 'uuid').read_text().strip().lower() != OEM:
                    raise RuntimeError('Unexpected FF-A control service')
                matches.append(path)
        if len(matches) != 1:
            raise RuntimeError('Expected one qualified GPL fan driver, found ' + str(len(matches)))
        return cls(matches[0])

    def status(self):
        return parse_status((self.path / 'status').read_text())

    def write(self, value):
        if value != 0 and not 300 <= value <= 1700:
            raise ValueError('Policy input out of range')
        (self.path / 'policy_deci_c').write_text(str(value) + '\n')

    def release(self):
        self.write(0)
        status = self.status()
        if any(status[k] != 0 for k in ('active', 'changed', 'policy_deci_c', 'restore_error')):
            raise RuntimeError('Driver did not acknowledge automatic restoration')
        # This is protocol acknowledgement, not proof of physical automatic behavior.
        return status


class Curve:
    """Hottest physical temperature -> EC policy input (see POLICY)."""
    def __init__(self):
        self.level = -1
        self.down_since = None

    def target(self, temp, now):
        desired = max((i for i, (threshold, _) in enumerate(POLICY) if temp >= threshold), default=-1)
        if desired > self.level:
            self.level = desired
            self.down_since = None
        elif desired < self.level:
            threshold = POLICY[self.level][0] - 3
            if temp <= threshold:
                if self.down_since is None:
                    self.down_since = now
                elif now - self.down_since >= 60:
                    self.level = desired
                    self.down_since = None
            else:
                self.down_since = None
        else:
            self.down_since = None
        if self.level < 0:
            return 0
        return max(POLICY[self.level][1] * 10, math.ceil(temp * 10))


def require_idle_owner(driver):
    status = driver.status()
    if status['active'] or status['changed'] or status['policy_deci_c']:
        raise RuntimeError('Existing override detected; refusing takeover')
    if status['last_error'] or status['restore_error']:
        raise RuntimeError('Existing driver error; investigate before control')
    return status


def write_abort(path, reason):
    # A load supervisor must watch this file. This program never kills unrelated work.
    with open(path, 'a') as stream:
        stream.write(json.dumps({'epoch': time.time(), 'reason': reason}) + '\n')
        stream.flush()
        os.fsync(stream.fileno())


def restore_after_stop(driver, abort_file, stopped_file, emit,
                       clock=time.monotonic, sleep=time.sleep):
    """Ask the independent load supervisor to stop and wait for its acknowledgement.

    Retain maximum cooling for up to 30 seconds. If no acknowledgement arrives,
    restore native policy but report failure, never a successful test. The separate
    queue/host watchdog is still required; this is not a hardware fail-safe.
    """
    write_abort(abort_file, 'controller_exit')
    deadline = clock() + 30
    while not stopped_file.exists() and clock() < deadline:
        try:
            driver.write(1010)
        except Exception as error:
            emit(event='cooldown_request_failed', error=str(error))
            break
        sleep(2)
    stopped = stopped_file.exists()
    if not stopped:
        emit(event='workload_stop_unconfirmed', action='Independent supervisor must stop the workload')
    status = driver.release()
    emit(event='release_acknowledged', driver=status,
         limitation='Protocol acknowledgement; physical restoration needs observation')
    return stopped


def run(args):
    if os.geteuid() != 0:
        raise RuntimeError('Run with sudo for identity checks and driver control')
    check_platform()
    if not math.isfinite(args.duration) or args.duration <= 0 or args.duration > 3600:
        raise ValueError('Duration must be 1–3600 seconds')
    args.log.parent.mkdir(parents=True, exist_ok=True)
    paths = thermal_paths()
    check = read_telemetry(paths)
    driver = None
    lock = None
    if args.mode != 'observe':
        if not args.abort_file or not args.load_stopped_file:
            raise RuntimeError('--abort-file and --load-stopped-file are required for supervision')
        if args.abort_file == args.load_stopped_file:
            raise RuntimeError('Abort and acknowledgement files must be distinct')
        if args.abort_file.exists() or args.load_stopped_file.exists():
            raise RuntimeError('Supervision files already exist; use a fresh run directory')
        args.abort_file.parent.mkdir(parents=True, exist_ok=True)
        lock = open('/run/spark-fan-independent.lock', 'a')
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for unit in CONFLICTS:
            if command(['systemctl', 'is-active', '--quiet', unit]).returncode == 0:
                raise RuntimeError('Conflicting service active: ' + unit)
        driver = Driver.discover()
        require_idle_owner(driver)
        if check['hottest_c'] >= 45:
            raise RuntimeError('Start active qualification below 45C')

    stopped = False

    def stop(signum, frame):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    start = time.monotonic()
    curve = Curve()
    bad_tach_since = None
    exit_code = 0
    with args.log.open('a', buffering=1) as log:
        def emit(**values):
            log.write(json.dumps({'epoch': time.time(), 'elapsed_s': time.monotonic() - start, **values}) + '\n')
        emit(event='start', mode=args.mode, duration_s=args.duration,
             physical_limit_c=args.limit, thermal_sources=[str(p) for p in paths])
        try:
            while not stopped and time.monotonic() - start < args.duration:
                tick = time.monotonic()
                sample = read_telemetry(paths)
                if sample['hottest_c'] >= args.limit:
                    raise RuntimeError('Physical temperature limit reached')
                target = 0
                status = None
                if driver:
                    target = max(1010, math.ceil(sample['hottest_c'] * 10)) if args.mode == 'full' else curve.target(sample['hottest_c'], tick)
                    before = driver.status()
                    if before['last_error'] or before['restore_error']:
                        raise RuntimeError('Driver reports communication/restoration error')
                    if before.get('tach_error'):
                        if bad_tach_since is None:
                            bad_tach_since = tick
                        # Zero RPM alone is not a stop condition for this experiment.
                        # Keep requesting maximum cooling and use independent temps.
                        emit(event='fan_feedback_invalid', seconds=tick - bad_tach_since,
                             tach_error=before['tach_error'], rpm=before.get('rpm'))
                        target = max(1010, target)
                    else:
                        bad_tach_since = None
                    driver.write(target)
                    status = driver.status()
                    if status['policy_deci_c'] != target or status['active'] != int(target != 0):
                        raise RuntimeError('Policy acknowledgement mismatch')
                    if target and (status['last_error'] or status['restore_error'] or status['lease_ms'] <= 0):
                        raise RuntimeError('Invalid lease or driver error after write')
                emit(event='sample', telemetry=sample, requested_policy_deci_c=target, driver=status)
                # Short, interruptible sleep; collect NVIDIA telemetry on every iteration.
                until = tick + 2
                while not stopped and time.monotonic() < until:
                    time.sleep(min(.2, max(0, until - time.monotonic())))
        except Exception as error:
            exit_code = 1
            emit(event='fault', error=str(error))
            if args.abort_file:
                write_abort(args.abort_file, str(error))
        finally:
            if driver:
                try:
                    if not restore_after_stop(driver, args.abort_file, args.load_stopped_file, emit):
                        exit_code = 2
                except Exception as error:
                    exit_code = 2
                    emit(event='release_failed', error=str(error),
                         action='Keep module loaded; kernel worker may retry; inspect manually')
            emit(event='end', exit_code=exit_code, interrupted=stopped)
    return exit_code


EXIT_UNSUPPORTED = 78
STATUS_PATH = Path('/run/spark-chill/status.json')
# nvidia-smi can fail briefly (for example while the GPU driver stops at shutdown). The
# board's ACPI zones include the GPU (TGPU), so keep controlling on those for up to this
# many consecutive failed readings (2 s apart) before treating it as a fault.
GPU_FAILURES_TOLERATED = 15


def sd_notify(message):
    """Tell systemd we're alive (Type=notify + WatchdogSec in the unit). No-op outside systemd."""
    addr = os.environ.get('NOTIFY_SOCKET')
    if not addr:
        return
    if addr.startswith('@'):
        addr = '\0' + addr[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(message.encode(), addr)
    except OSError:
        pass


def sample_tolerating_gpu(paths, gpu_failures):
    """Read telemetry; on a GPU-reading failure fall back to the ACPI zones.

    Returns (sample, consecutive_gpu_failures). Raises once the GPU has been
    unreadable for more than GPU_FAILURES_TOLERATED readings in a row.
    """
    try:
        return read_telemetry(paths), 0
    except GpuTelemetryError as error:
        gpu_failures += 1
        if gpu_failures > GPU_FAILURES_TOLERATED:
            raise
        zones = read_zones(paths)
        if gpu_failures == 1:
            print(f'warning: {error}; using ACPI zones only for now', file=sys.stderr, flush=True)
        return {'zones_c': zones, 'gpu_c': None, 'gpu': {}, 'hottest_c': max(zones.values()),
                'collection_s': None}, gpu_failures


def service_target(curve, driver_status, sample, now):
    """One service decision: curve target, forced to maximum on bad fan feedback."""
    target = curve.target(demand_temp(sample), now)
    if driver_status.get('tach_error'):
        target = max(1010, target, math.ceil(sample['hottest_c'] * 10))
    return target


def service(interval=2.0):
    """Unattended mode for systemd. Runs until SIGTERM, then releases to the EC.

    Any fault requests maximum cooling, then exits non-zero so systemd restarts us.
    If the process dies, the kernel module's 20 s lease returns the EC to its own
    curve. CPU/GPU throttling is a separate service (spark-chill-throttle).
    """
    if os.geteuid() != 0:
        raise RuntimeError('Run as root')
    try:
        check_platform()
    except RuntimeError as error:
        print(f'unsupported platform, not controlling fans: {error}', file=sys.stderr, flush=True)
        return EXIT_UNSUPPORTED
    lock = open('/run/spark-fan-independent.lock', 'a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    driver = None
    for _ in range(30):
        try:
            driver = Driver.discover()
            break
        except RuntimeError:
            time.sleep(2)
    if driver is None:
        raise RuntimeError('GPL fan driver not bound (is spark-chill-module.service running?)')
    paths = thermal_paths()
    extra = component_paths()
    stopped = False

    def stop(signum, frame):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    curve = Curve()
    last = None
    gpu_failures = 0
    STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    print(f'spark-chill fan control started; policy {POLICY}; extra sensors '
          f"nvme={len(extra['nvme'])} nic={len(extra['mlx5'])}", flush=True)
    sd_notify('READY=1')
    try:
        while not stopped:
            tick = time.monotonic()
            sample, gpu_failures = sample_tolerating_gpu(paths, gpu_failures)
            sample['components_c'] = read_components(extra)
            before = driver.status()
            if before['last_error'] or before['restore_error']:
                raise RuntimeError(f"driver error last={before['last_error']} restore={before['restore_error']}")
            target = service_target(curve, before, sample, tick)
            driver.write(target)
            status = driver.status()
            if status['policy_deci_c'] != target:
                raise RuntimeError('policy acknowledgement mismatch')
            if target != last:
                comp = sample['components_c']
                print(f"hottest={sample['hottest_c']:.1f}C nvme={comp['nvme']} nic={comp['mlx5']} "
                      f"demand={demand_temp(sample):.1f}C policy={target / 10:.1f}C "
                      f"duty={status.get('duty_percent')} rpm={status.get('rpm')}", flush=True)
                last = target
            tmp = STATUS_PATH.with_suffix('.tmp')
            tmp.write_text(json.dumps({'epoch': time.time(), 'hottest_c': sample['hottest_c'],
                                       'gpu_c': sample['gpu_c'],
                                       'nvme_c': sample['components_c']['nvme'],
                                       'nic_c': sample['components_c']['mlx5'],
                                       'demand_c': round(demand_temp(sample), 1), 'policy_deci_c': target,
                                       'duty_percent': status.get('duty_percent'), 'rpm': status.get('rpm')}))
            tmp.replace(STATUS_PATH)
            sd_notify('WATCHDOG=1')
            until = tick + interval
            while not stopped and time.monotonic() < until:
                time.sleep(min(.2, max(0, until - time.monotonic())))
    except Exception as error:
        print(f'fault: {error}; requesting maximum cooling and exiting', file=sys.stderr, flush=True)
        try:
            driver.write(1010)
        except Exception:
            pass
        return 1
    driver.release()
    print('stopped; fan control returned to the EC', flush=True)
    return 0


def doctor():
    check_platform()
    sample = read_telemetry(thermal_paths())
    try:
        status = Driver.discover().status()
    except RuntimeError as error:
        status = {'available': False, 'reason': str(error)}
    return {'firmware_match': True, 'telemetry': sample, 'driver': status,
            'license_required': False,
            'note': 'Does not load modules or write fan policy'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('doctor')
    sub.add_parser('service', help='unattended curve control for systemd')
    sub.add_parser('method', help='print what spark_chill does on this firmware: policy or throttle-only')
    r = sub.add_parser('run')
    r.add_argument('--mode', choices=('observe', 'full', 'curve'), default='observe')
    r.add_argument('--duration', type=float, default=1200)
    r.add_argument('--limit', type=float, default=90)
    r.add_argument('--log', type=Path, required=True)
    r.add_argument('--abort-file', type=Path)
    r.add_argument('--load-stopped-file', type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'service':
            return service()
        if args.action == 'method':
            try:
                print(control_method())
                return 0
            except RuntimeError as error:
                print(error, file=sys.stderr)
                return EXIT_UNSUPPORTED
        if args.action == 'doctor':
            print(json.dumps(doctor(), indent=2))
            return 0
        if not math.isfinite(args.limit) or not 45 <= args.limit <= 90:
            raise ValueError('Physical limit must be between 45C and 90C')
        return run(args)
    except Exception as error:
        print(json.dumps({'error': str(error)}), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
