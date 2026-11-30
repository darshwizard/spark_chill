"""Offline behavior checks. No sysfs, firmware calls, or GPU load."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import subprocess

import controller as c


class ServiceTests(unittest.TestCase):
    def test_bad_fan_feedback_forces_maximum(self):
        curve = c.Curve()
        self.assertEqual(c.service_target(curve, {'tach_error': 0}, {'hottest_c': 40}, 0), 0)
        self.assertEqual(c.service_target(curve, {'tach_error': -5}, {'hottest_c': 40}, 1), 1010)

    def test_curve_drives_service(self):
        curve = c.Curve()
        self.assertEqual(c.service_target(curve, {'tach_error': 0}, {'hottest_c': 70.2}, 0), 970)


class ComponentTests(unittest.TestCase):
    def test_component_thresholds_line_up_with_policy_steps(self):
        for name, starts in c.COMPONENTS.items():
            for start, (threshold, _) in zip(starts, c.POLICY):
                self.assertAlmostEqual(c.equivalent_temp(name, start), threshold)

    def test_cool_components_do_not_raise_demand(self):
        sample = {'hottest_c': 45.0, 'components_c': {'nvme': 42.0, 'mlx5': 49.0}}
        self.assertEqual(c.demand_temp(sample), 45.0)
        self.assertEqual(c.service_target(c.Curve(), {'tach_error': 0}, sample, 0), 0)

    def test_hot_nvme_raises_fan_step(self):
        sample = {'hottest_c': 45.0, 'components_c': {'nvme': 71.0, 'mlx5': None}}
        self.assertEqual(c.service_target(c.Curve(), {'tach_error': 0}, sample, 0), 970)

    def test_hot_nic_raises_fan_step(self):
        sample = {'hottest_c': 45.0, 'components_c': {'nvme': None, 'mlx5': 96.0}}
        self.assertEqual(c.service_target(c.Curve(), {'tach_error': 0}, sample, 0), 1010)

    def test_missing_components_ignored(self):
        self.assertEqual(c.demand_temp({'hottest_c': 52.0}), 52.0)
        self.assertEqual(c.demand_temp({'hottest_c': 52.0, 'components_c': {'nvme': None}}), 52.0)

    def test_sensor_discovery_and_bad_reading(self):
        with tempfile.TemporaryDirectory() as root:
            for hw, name, value in (('hwmon3', 'nvme', '41850'), ('hwmon4', 'mlx5', '49000'),
                                    ('hwmon5', 'mlx5', 'garbage'), ('hwmon0', 'acpi_fan', None)):
                Path(root, hw).mkdir()
                Path(root, hw, 'name').write_text(name + '\n')
                if value:
                    Path(root, hw, 'temp1_input').write_text(value + '\n')
            paths = c.component_paths(Path(root))
            self.assertEqual((len(paths['nvme']), len(paths['mlx5'])), (1, 2))
            self.assertEqual(c.read_components(paths), {'nvme': 41.85, 'mlx5': 49.0})


class PolicyTests(unittest.TestCase):
    def test_idle_auto_and_immediate_ramp(self):
        curve = c.Curve()
        self.assertEqual(curve.target(40, 0), 0)
        self.assertEqual(curve.target(49.9, 1), 0)
        self.assertEqual(curve.target(50, 2), 830)
        self.assertEqual(curve.target(60, 3), 910)
        self.assertEqual(curve.target(68, 4), 970)
        self.assertEqual(curve.target(75, 5), 1010)

    def test_cooldown_requires_both_time_and_hysteresis(self):
        curve = c.Curve()
        curve.target(77, 0)
        self.assertEqual(curve.target(74, 100), 1010)
        self.assertEqual(curve.target(71, 101), 1010)
        self.assertEqual(curve.target(71, 160), 1010)
        self.assertEqual(curve.target(71, 161), 970)
        self.assertEqual(curve.target(40, 162), 970)
        self.assertEqual(curve.target(40, 222), 0)

    def test_rewarming_cancels_cooldown(self):
        curve = c.Curve()
        curve.target(77, 0)
        curve.target(71, 1)
        curve.target(74, 50)
        self.assertEqual(curve.target(71, 61), 1010)
        self.assertEqual(curve.target(71, 121), 970)

    def test_override_never_lower_than_measured_temperature(self):
        curve = c.Curve()
        for temp in range(50, 131):
            self.assertGreaterEqual(curve.target(temp, temp), temp * 10)


class TelemetryTests(unittest.TestCase):
    def gpu(self, value='43, 0, 6.1, 300\n'):
        return subprocess.CompletedProcess([], 0, value, '')

    def test_independent_gpu_can_be_hottest(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'temp'
            p.write_text('41000')
            with patch.object(c, 'command', return_value=self.gpu('85, 90, 60, 2402\n')):
                data = c.read_telemetry([p])
            self.assertEqual(data['hottest_c'], 85)

    def test_disappearing_cpu_sensor_is_not_silently_ignored(self):
        with self.assertRaises(FileNotFoundError):
            c.read_telemetry([Path('/nonexistent/spark-controller-test/temp')])

    def test_invalid_gpu_temperature_fails(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'temp'
            p.write_text('41000')
            with patch.object(c, 'command', return_value=self.gpu('nan, 0, N/A, N/A\n')):
                with self.assertRaises(RuntimeError):
                    c.read_telemetry([p])

    def test_brief_gpu_failure_falls_back_to_acpi_zones(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'thermal_zone5' / 'temp'
            p.parent.mkdir()
            p.write_text('71500')
            failed = subprocess.CompletedProcess([], 9, '', 'driver unloading')
            with patch.object(c, 'command', return_value=failed):
                sample, n = c.sample_tolerating_gpu([p], 0)
                self.assertEqual((sample['hottest_c'], sample['gpu_c'], n), (71.5, None, 1))
                with self.assertRaises(c.GpuTelemetryError):
                    c.sample_tolerating_gpu([p], c.GPU_FAILURES_TOLERATED)
            with patch.object(c, 'command', return_value=self.gpu('60, 90, 50, 2400\n')):
                self.assertEqual(c.sample_tolerating_gpu([p], 7)[1], 0)

    def test_missing_acpi_zone_is_never_tolerated(self):
        failed = subprocess.CompletedProcess([], 9, '', 'x')
        with patch.object(c, 'command', return_value=failed):
            with self.assertRaises(Exception):
                c.sample_tolerating_gpu([Path('/nonexistent/thermal_zone0/temp')], 0)

    def test_invalid_optional_power_does_not_hide_valid_temperature(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'temp'
            p.write_text('41000')
            with patch.object(c, 'command', return_value=self.gpu('43, N/A, N/A, N/A\n')):
                data = c.read_telemetry([p])
            self.assertEqual(data['hottest_c'], 43)
            self.assertIsNone(data['gpu']['power_w'])


class DriverTests(unittest.TestCase):
    text = ('active=0 changed=0 policy_deci_c=0 tach_error=0 '
            'restore_error=0 last_error=0 lease_ms=0 rpm=2000,2010')

    def test_serial_not_logged(self):
        self.assertNotIn('serial', c.parse_status('serial=PRIVATE ' + self.text))

    def test_truncated_status_rejected(self):
        with self.assertRaises(RuntimeError):
            c.parse_status('active=0')

    def test_raw_zero_and_error_remain_distinct(self):
        result = c.parse_status(self.text.replace('tach_error=0', 'tach_error=-74').replace('2000,2010', '0,0'))
        self.assertEqual(result['rpm'], [0, 0])
        self.assertEqual(result['tach_error'], -74)

    def test_release_rejects_driver_remaining_changed(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / 'status').write_text(self.text.replace('changed=0', 'changed=1'))
            with self.assertRaises(RuntimeError):
                c.Driver(p).release()

    def test_foreign_active_override_refused(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / 'status').write_text(self.text.replace('active=0', 'active=1'))
            with self.assertRaises(RuntimeError):
                c.require_idle_owner(c.Driver(p))

    def test_waits_for_supervisor_before_release(self):
        with tempfile.TemporaryDirectory() as td:
            abort, ack = Path(td) / 'abort', Path(td) / 'stopped'
            actions = []
            class Fake:
                def write(self, v): actions.append(v)
                def release(self):
                    self_outer.assertTrue(ack.exists())
                    actions.append('release')
                    return {}
            self_outer = self
            def sleep(n): ack.touch()
            result = c.restore_after_stop(Fake(), abort, ack, lambda **kw: None,
                                          clock=lambda: 0, sleep=sleep)
            self.assertTrue(result)
            self.assertTrue(abort.exists())
            self.assertEqual(actions, [1010, 'release'])

    def test_missing_ack_is_not_success(self):
        with tempfile.TemporaryDirectory() as td:
            now = [0]
            events = []
            class Fake:
                def write(self, v): pass
                def release(self): return {}
            def sleep(n): now[0] += n
            result = c.restore_after_stop(Fake(), Path(td) / 'abort', Path(td) / 'ack',
                                          lambda **kw: events.append(kw['event']),
                                          clock=lambda: now[0], sleep=sleep)
            self.assertFalse(result)
            self.assertIn('workload_stop_unconfirmed', events)


if __name__ == '__main__':
    unittest.main()


class FirmwareTests(unittest.TestCase):
    def test_method_follows_ec_firmware(self):
        self.assertEqual(c.method_for({c.EC: 0x03000D07, c.SOC: c.SOC_VERSION}), 'policy')
        self.assertEqual(c.method_for({c.EC: 0x03000508, c.SOC: c.SOC_VERSION}), 'throttle-only')

    def test_unknown_firmware_refused(self):
        with self.assertRaisesRegex(RuntimeError, 'Unsupported EC'):
            c.method_for({c.EC: 0x03000D08, c.SOC: c.SOC_VERSION})
        with self.assertRaisesRegex(RuntimeError, 'SoC'):
            c.method_for({c.EC: 0x03000508, c.SOC: 0x02009E10})

    def test_fan_control_refused_on_ec_358(self):
        # load_driver.py relies on this: its ACPI level-0 write stops the fans on EC 3.5.8.
        with patch.object(c, 'control_method', return_value='throttle-only'):
            with self.assertRaisesRegex(RuntimeError, '3.13.7'):
                c.check_platform()
