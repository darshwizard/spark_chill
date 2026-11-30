#!/usr/bin/python3 -I
"""spark_chill thermal throttle: caps CPU and GPU clocks when the DGX Spark runs too hot.

The fans are handled by controller/controller.py. This is the second layer: if the hottest
ACPI thermal zone reaches engage_c (85 C) anyway, it gradually lowers the CPU frequency
ceilings (cpufreq scaling_max_freq) and the GPU clock range (NVML locked clocks), and lifts
them again once the temperature falls below release_c (82 C). Below engage_c it does nothing.
It never touches the fans. Clocks are restored on exit and on start-up.

It also reports the NVMe drive and ConnectX-7 temperatures and logs a warning when one
reaches warn_nvme_c / warn_nic_c. They don't trigger the throttle: lowering CPU/GPU clocks
does little for a drive or network card. Airflow does, and on EC 3.13.7 the fan controller
feeds them into the fan curve.

GPL-2.0-only. Config: TOML at $SPARK_CHILL_THROTTLE_CONFIG (default
/etc/spark-chill/throttle.toml), [throttle] table; unset keys use DEFAULTS.
"""
import ctypes
import json
import os
import signal
import socket
import sys
import time
import tomllib

CONFIG_PATH = os.environ.get("SPARK_CHILL_THROTTLE_CONFIG", "/etc/spark-chill/throttle.toml")
STATUS_PATH = "/run/spark-chill/throttle.json"
CPUFREQ = "/sys/devices/system/cpu/cpufreq"
EXIT_UNSUPPORTED = 78

DEFAULTS = {
    "interval_s": 1.0,
    "throttle": {
        "engage_c": 85.0,          # never acts below this
        "release_c": 82.0,         # level decays only below this
        "up_mid_c": 87.0,          # ramp faster above these
        "up_fast_c": 89.0,
        "step_slow": 0.01,         # throttle level change per second (0 = none, 1 = max)
        "step_mid": 0.03,
        "step_fast": 0.08,
        "step_down": 0.02,
        "emergency_c": 95.0, "emergency_level": 0.8,
        "critical_c": 98.0,        # -> full throttle
        "pcore_min_mhz": 1400,     # clocks at throttle level 1.0
        "ecore_min_mhz": 1000,
        "gpu_min_mhz": 600,
        "gpu_lock_floor_mhz": 300, # lower bound of the GPU lock range (lets it idle)
        "quantum_mhz": 100,
        "warn_nvme_c": 80.0,       # drive's own warning is 82.85, critical 84.85
        "warn_nic_c": 95.0,        # ConnectX-7 critical is 105
    },
}


def rd(path):
    with open(path) as f:
        return f.read().strip()


def wr(path, val):
    with open(path, "w") as f:
        f.write(str(val))


def log(msg):
    print(msg, flush=True)


def sd_notify(msg):
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    if addr[0] == "@":
        addr = "\0" + addr[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(msg.encode(), addr)
    except OSError:
        pass


def load_config(path=CONFIG_PATH):
    cfg = {"interval_s": DEFAULTS["interval_s"], "throttle": dict(DEFAULTS["throttle"])}
    if os.path.exists(path):
        with open(path, "rb") as f:
            user = tomllib.load(f)
        cfg["interval_s"] = user.get("interval_s", cfg["interval_s"])
        unknown = set(user.get("throttle", {})) - set(cfg["throttle"])
        if unknown:
            raise ValueError(f"unknown [throttle] keys: {sorted(unknown)}")
        cfg["throttle"].update(user.get("throttle", {}))
    t = cfg["throttle"]
    if not t["release_c"] < t["engage_c"] <= t["up_mid_c"] <= t["up_fast_c"] < t["emergency_c"] < t["critical_c"]:
        raise ValueError("need release_c < engage_c <= up_mid_c <= up_fast_c < emergency_c < critical_c")
    return cfg


def next_level(level, temp, dt, t):
    """Throttle level 0..1 after dt seconds at hottest temperature temp."""
    if temp >= t["critical_c"]:
        level = 1.0
    elif temp >= t["emergency_c"]:
        level = max(level, t["emergency_level"])
    if temp >= t["up_fast_c"]:
        level += t["step_fast"] * dt
    elif temp >= t["up_mid_c"]:
        level += t["step_mid"] * dt
    elif temp >= t["engage_c"]:
        level += t["step_slow"] * dt
    elif temp < t["release_c"]:
        level -= t["step_down"] * dt
    return max(0.0, min(1.0, level))


def clock_targets(level, hi_mhz, lo_mhz, quantum):
    return int(round((hi_mhz - (hi_mhz - lo_mhz) * level) / quantum) * quantum)


class Zones:
    def __init__(self):
        self.paths = [f"/sys/class/thermal/{z}/temp" for z in sorted(os.listdir("/sys/class/thermal"))
                      if z.startswith("thermal_zone") and rd(f"/sys/class/thermal/{z}/type") == "acpitz"]
        if not self.paths:
            raise RuntimeError("no ACPI thermal zones found")

    def hottest(self):
        vals = []
        for p in self.paths:
            try:
                v = int(rd(p)) / 1000.0
                if -20 < v < 150:
                    vals.append(v)
            except (OSError, ValueError):
                pass
        # A missing zone is treated as hot rather than ignored.
        return max(vals) if len(vals) == len(self.paths) else None


class Components:
    """NVMe and ConnectX-7 temperatures (hwmon), for reporting and warnings only."""
    NAMES = {"nvme": "nvme", "mlx5": "nic"}

    def __init__(self, root="/sys/class/hwmon"):
        self.paths = {key: [] for key in self.NAMES.values()}
        for h in sorted(os.listdir(root)) if os.path.isdir(root) else []:
            try:
                name = rd(f"{root}/{h}/name")
            except OSError:
                continue
            if name in self.NAMES and os.path.exists(f"{root}/{h}/temp1_input"):
                self.paths[self.NAMES[name]].append(f"{root}/{h}/temp1_input")

    def read(self):
        result = {}
        for key, paths in self.paths.items():
            vals = []
            for p in paths:
                try:
                    v = int(rd(p)) / 1000.0
                    if -20 < v < 150:
                        vals.append(v)
                except (OSError, ValueError):
                    pass
            result[key] = max(vals) if vals else None
        return result


def hot_components(temps, t):
    """Names of components at or above their warning temperature."""
    limits = {"nvme": t["warn_nvme_c"], "nic": t["warn_nic_c"]}
    return sorted(k for k, v in temps.items() if v is not None and v >= limits[k])


class Gpu:
    def __init__(self):
        self.lib = None
        self.h = ctypes.c_void_p()
        self.max_mhz = 3003
        self.locked = None
        try:
            self.lib = ctypes.CDLL("libnvidia-ml.so.1")
            if self.lib.nvmlInit_v2() != 0:
                raise OSError("nvmlInit failed")
            if self.lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(self.h)) != 0:
                raise OSError("no GPU handle")
            mx = ctypes.c_uint()
            if self.lib.nvmlDeviceGetMaxClockInfo(self.h, 1, ctypes.byref(mx)) == 0 and mx.value:  # NVML_CLOCK_SM
                self.max_mhz = mx.value
        except OSError as e:
            log(f"WARN: NVML unavailable ({e}); GPU throttling disabled")
            self.lib = None

    def lock(self, lo, hi):
        if not self.lib or self.locked == (lo, hi):
            return
        rc = self.lib.nvmlDeviceSetGpuLockedClocks(self.h, ctypes.c_uint(lo), ctypes.c_uint(hi))
        if rc == 0:
            self.locked = (lo, hi)
        else:
            log(f"WARN: nvmlDeviceSetGpuLockedClocks({lo},{hi}) rc={rc}")

    def reset(self):
        if self.lib and self.lib.nvmlDeviceResetGpuLockedClocks(self.h) == 0:
            self.locked = None


class Cpu:
    def __init__(self):
        self.pol = {}
        for p in sorted(os.listdir(CPUFREQ)):
            if p.startswith("policy"):
                path = f"{CPUFREQ}/{p}"
                self.pol[path] = (int(rd(f"{path}/cpuinfo_min_freq")), int(rd(f"{path}/cpuinfo_max_freq")))
        self.top = max(mx for _, mx in self.pol.values())
        lower = [mx for _, mx in self.pol.values() if mx != self.top]
        self.second = max(lower) if lower else self.top
        self.applied = {}

    def cap(self, pcore_khz, ecore_khz):
        for path, (mn, mx) in self.pol.items():
            target = max(mn, min(mx, pcore_khz if mx == self.top else ecore_khz))
            if self.applied.get(path) != target:
                try:
                    wr(f"{path}/scaling_max_freq", target)
                    self.applied[path] = target
                except OSError as e:
                    log(f"WARN: {path}: {e}")

    def restore(self):
        for path, (_, mx) in self.pol.items():
            try:
                wr(f"{path}/scaling_max_freq", mx)
            except OSError:
                pass
        self.applied = {}


class Throttle:
    def __init__(self, cfg):
        self.cfg = cfg
        self.zones, self.cpu, self.gpu = Zones(), Cpu(), Gpu()
        self.components = Components()
        self.warned = []
        self.level = 0.0
        self.running = True
        self.cpu.restore()   # clear caps a previous instance may have left (e.g. after SIGKILL)
        self.gpu.reset()
        log(f"spark_chill throttle: zones={len(self.zones.paths)} cpu_policies={len(self.cpu.pol)} "
            f"gpu_max={self.gpu.max_mhz}MHz nvme={len(self.components.paths['nvme'])} "
            f"nic={len(self.components.paths['nic'])} engage={cfg['throttle']['engage_c']}C release={cfg['throttle']['release_c']}C")

    def apply(self):
        t = self.cfg["throttle"]
        if self.level <= 0:
            if self.cpu.applied:
                self.cpu.restore()
            if self.gpu.locked is not None:
                self.gpu.reset()
            return None
        q = t["quantum_mhz"]
        caps = {"pcore_mhz": clock_targets(self.level, self.cpu.top // 1000, t["pcore_min_mhz"], q),
                "ecore_mhz": clock_targets(self.level, self.cpu.second // 1000, t["ecore_min_mhz"], q),
                "gpu_mhz": clock_targets(self.level, self.gpu.max_mhz, t["gpu_min_mhz"], q)}
        self.cpu.cap(caps["pcore_mhz"] * 1000, caps["ecore_mhz"] * 1000)
        self.gpu.lock(t["gpu_lock_floor_mhz"], caps["gpu_mhz"])
        return caps

    def run(self):
        sd_notify("READY=1")
        prev = time.monotonic()
        last_bucket = -1
        while self.running:
            now = time.monotonic()
            dt, prev = min(5.0, now - prev), now
            temp = self.zones.hottest()
            effective = self.cfg["throttle"]["engage_c"] if temp is None else temp
            self.level = next_level(self.level, effective, dt, self.cfg["throttle"])
            caps = self.apply()
            comps = self.components.read()
            hot = hot_components(comps, self.cfg["throttle"])
            if hot != self.warned:
                log(f"WARN: hot {', '.join(hot)}: {comps}" if hot else f"components back below warning: {comps}")
                self.warned = hot
            bucket = int(self.level * 10)
            if bucket != last_bucket:
                log(f"throttle={self.level:.2f} hottest={temp}C caps={caps}")
                last_bucket = bucket
            try:
                os.makedirs(os.path.dirname(STATUS_PATH), exist_ok=True)
                with open(STATUS_PATH + ".tmp", "w") as f:
                    json.dump({"time": time.time(), "hottest_c": temp, "throttle": round(self.level, 3), "caps": caps,
                               "nvme_c": comps["nvme"], "nic_c": comps["nic"], "hot": hot}, f)
                os.replace(STATUS_PATH + ".tmp", STATUS_PATH)
            except OSError:
                pass
            sd_notify("WATCHDOG=1")
            time.sleep(max(0.05, self.cfg["interval_s"] - (time.monotonic() - now)))

    def shutdown(self):
        self.cpu.restore()
        self.gpu.reset()
        log("spark_chill throttle stopped: clocks restored")


def main():
    cfg = load_config()
    if "--check-config" in sys.argv:
        print(json.dumps(cfg, indent=2))
        return 0
    try:
        board = rd("/sys/class/dmi/id/board_name")
    except OSError:
        board = None
    if board != "P4242":
        log(f"not a DGX Spark (board {board!r}); exiting")
        return EXIT_UNSUPPORTED
    d = Throttle(cfg)

    def stop(*_):
        d.running = False
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        d.run()
    finally:
        d.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
