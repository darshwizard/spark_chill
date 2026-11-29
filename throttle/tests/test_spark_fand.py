"""Hardware-free tests for spark-fand's tracking check and firmware gate.

Run: python3 -m unittest discover -s tests -v   (from the spark-fand directory)
"""
import csv
import importlib.machinery
import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "spark-fand")
loader = importlib.machinery.SourceFileLoader("spark_fand", SRC)
spec = importlib.util.spec_from_loader("spark_fand", loader)
sf = importlib.util.module_from_spec(spec)
loader.exec_module(sf)


class FakeFans:
    def __init__(self, level):
        self.level = level
        self.last_write = 0.0


def make_daemon(level):
    d = object.__new__(sf.Daemon)
    d.cfg = sf.DEFAULTS
    d.fans = FakeFans(level)
    d.faults = set()
    d.stall_since = None
    d.track_model = None
    d.track_bad_since = None
    d.track_good_since = None
    sf.log = lambda *_: None
    return d


def run(d, samples, dt=1.0, t0=100.0):
    """samples: iterable of (level, [rpm0, rpm1]). Returns first fault time or None."""
    t = t0
    for level, rpm in samples:
        if level != d.fans.level:
            d.fans.level, d.fans.last_write = level, t
        s = {"rpm": rpm}
        d.check_stall(s, t)
        d.check_tracking(s, t, dt)
        if d.faults:
            return t - t0
        t += dt
    return None


def ramp(a, b, rate, n):
    out, v = [], float(a)
    for _ in range(n):
        v = min(b, v + rate) if b > v else max(b, v - rate)
        out.append(int(v))
    return out


class Tracking(unittest.TestCase):
    def test_target_formula_matches_dsdt(self):
        d = make_daemon(0)
        self.assertEqual(d.target_rpm(0), 975)
        self.assertEqual(d.target_rpm(100), 4350)
        self.assertAlmostEqual(d.target_rpm(35), 2156.25)

    def test_steady_state_measured_values_ok(self):
        # Measured on this machine: 35% -> 2070/2025, 60% -> 2970/2970, 100% -> 4320/4320 (and 4140 dips)
        for level, rpm in ((35, [2070, 2025]), (60, [2970, 2970]), (100, [4320, 4140])):
            d = make_daemon(level)
            self.assertIsNone(run(d, [(level, rpm)] * 120), level)

    def test_healthy_ramp_down_and_up(self):
        d = make_daemon(100)
        down = ramp(4320, 2050, 100, 60)          # observed ~100-270 RPM/s down
        up = ramp(2050, 4320, 300, 30)            # faster up
        seq = [(100, [4320, 4320])] * 10 + [(35, [r, r]) for r in down] + [(100, [r, r]) for r in up]
        self.assertIsNone(run(d, seq))

    def test_ignored_increase_detected(self):
        d = make_daemon(35)
        seq = [(35, [2070, 2025])] * 10 + [(100, [2070, 2025])] * 60
        t = run(d, seq)
        self.assertIsNotNone(t)
        self.assertIn("tracking", d.faults)
        self.assertLess(t, 10 + 25)

    def test_ignored_decrease_detected(self):
        d = make_daemon(100)
        seq = [(100, [4320, 4320])] * 10 + [(35, [4320, 4320])] * 60
        self.assertIsNotNone(run(d, seq))
        self.assertIn("tracking", d.faults)

    def test_one_fan_stalled_detected(self):
        d = make_daemon(35)
        seq = [(35, [2070, 0])] * 30
        self.assertIsNotNone(run(d, seq))

    def test_fault_clears_after_recovery(self):
        d = make_daemon(35)
        run(d, [(35, [2070, 2025])] * 5 + [(100, [2070, 2025])] * 40)
        self.assertIn("tracking", d.faults)
        # fans finally respond and stay in band
        t = 300.0
        for r in ramp(2070, 4320, 300, 10) + [4320] * 40:
            d.check_tracking({"rpm": [r, r]}, t, 1.0)
            t += 1
        self.assertNotIn("tracking", d.faults)

    def test_replay_real_ab_recording_has_no_false_alarm(self):
        # Real 2-second samples of 100% <-> 35% transitions under constant load.
        with open(os.path.join(HERE, "data", "ab-gpu1400-100-35.csv")) as f:
            rows = list(csv.DictReader(f))
        self.assertGreater(len(rows), 200)
        d = make_daemon(int(rows[0]["level"]))
        seq = [(int(r["level"]), [int(r["rpm0"]), int(r["rpm1"])]) for r in rows]
        self.assertIsNone(run(d, seq, dt=2.0))


class FanDecayAfterFault(unittest.TestCase):
    def test_fans_decay_after_fault_clears_at_idle(self):
        d = make_daemon(42)
        d.fan_cmd, d.fan_set_temp, d.throttle = 42.0, 46.0, 0.0
        s = {"soc": 46.1, "soc_failed": 0, "nvme": 41.0, "nic": 49.0}
        d.faults = {"tracking"}
        self.assertEqual(d.update_fan(s, 1.0), 100.0)
        d.faults = set()                      # fault cleared, temperature unchanged
        for _ in range(30):
            d.update_fan(s, 1.0)
        self.assertLess(d.fan_cmd, 75)        # decaying at 1%/s, not pinned at 100

    def test_hot_curve_still_holds_after_fault(self):
        d = make_daemon(100)
        d.fan_cmd, d.fan_set_temp, d.throttle = 100.0, None, 0.0
        s = {"soc": 76.0, "soc_failed": 0, "nvme": 41.0, "nic": 49.0}
        for _ in range(30):
            d.update_fan(s, 1.0)
        self.assertEqual(d.fan_cmd, 100.0)    # curve demands 100% at >= 75C


class Firmware(unittest.TestCase):
    def test_esrt_decode(self):
        self.assertEqual(sf.esrt_version(0x03000D08), "3.13.8")
        self.assertEqual(sf.esrt_version(0x03000508), "3.5.8")
        self.assertEqual(sf.esrt_version(0x02009E0F), "2.158.15")

    def test_gate(self):
        fw = sf.DEFAULTS["firmware"]
        ok = {"board": "P4242", "bios": "5.36_0ACUM028", "ec": "3.5.8", "soc": "2.158.15"}
        self.assertEqual(sf.firmware_problems(fw, ok), [])
        self.assertTrue(sf.firmware_problems(fw, dict(ok, ec="3.13.7")))
        self.assertTrue(sf.firmware_problems(fw, dict(ok, ec=None)))       # unreadable -> refuse
        self.assertTrue(sf.firmware_problems(fw, dict(ok, bios="5.40_0ACUM030")))


if __name__ == "__main__":
    unittest.main()
