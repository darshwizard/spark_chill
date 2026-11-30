"""Offline checks for throttle.py. No sysfs writes, no GPU calls."""
import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('throttle', Path(__file__).with_name('throttle.py'))
t = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)
CFG = t.DEFAULTS['throttle']


class LevelTests(unittest.TestCase):
    def test_never_acts_below_engage(self):
        self.assertEqual(t.next_level(0.0, 84.9, 60, CFG), 0.0)

    def test_hold_band_between_release_and_engage(self):
        self.assertEqual(t.next_level(0.3, 83.0, 10, CFG), 0.3)

    def test_ramps_faster_when_hotter(self):
        slow = t.next_level(0, 85.5, 10, CFG)
        mid = t.next_level(0, 87.5, 10, CFG)
        fast = t.next_level(0, 89.5, 10, CFG)
        self.assertAlmostEqual(slow, 0.1)
        self.assertLess(slow, mid)
        self.assertLess(mid, fast)

    def test_releases_below_release(self):
        self.assertAlmostEqual(t.next_level(0.5, 81.0, 10, CFG), 0.3)
        self.assertEqual(t.next_level(0.01, 70.0, 10, CFG), 0.0)

    def test_emergency_and_critical(self):
        self.assertGreaterEqual(t.next_level(0.0, 95.0, 1, CFG), 0.8)
        self.assertEqual(t.next_level(0.0, 98.0, 1, CFG), 1.0)


class ClockTests(unittest.TestCase):
    def test_clock_targets(self):
        self.assertEqual(t.clock_targets(0.0, 3900, 1400, 100), 3900)
        self.assertEqual(t.clock_targets(1.0, 3900, 1400, 100), 1400)
        self.assertEqual(t.clock_targets(0.5, 3003, 600, 100), 1800)


class ConfigTests(unittest.TestCase):
    def write(self, text):
        f = tempfile.NamedTemporaryFile('w', suffix='.toml', delete=False)
        f.write(text); f.close()
        return f.name

    def test_shipped_config_loads(self):
        cfg = t.load_config(str(Path(__file__).with_name('throttle.toml')))
        self.assertEqual(cfg['throttle']['engage_c'], 85.0)
        self.assertEqual(cfg['throttle']['release_c'], 82.0)

    def test_unknown_key_rejected(self):
        with self.assertRaises(ValueError):
            t.load_config(self.write('[throttle]\nengage = 80\n'))

    def test_inverted_thresholds_rejected(self):
        with self.assertRaises(ValueError):
            t.load_config(self.write('[throttle]\nrelease_c = 86.0\n'))


if __name__ == '__main__':
    unittest.main()


class ComponentTests(unittest.TestCase):
    def test_reads_nvme_and_nic_from_hwmon(self):
        with tempfile.TemporaryDirectory() as root:
            for name, (hw, milli) in {'nvme': ('hwmon3', 41850), 'mlx5': ('hwmon4', 49000),
                                      'acpi_fan': ('hwmon0', None)}.items():
                Path(root, hw).mkdir()
                Path(root, hw, 'name').write_text(name + '\n')
                if milli is not None:
                    Path(root, hw, 'temp1_input').write_text(f'{milli}\n')
            Path(root, 'hwmon5').mkdir()
            Path(root, 'hwmon5', 'name').write_text('mlx5\n')
            Path(root, 'hwmon5', 'temp1_input').write_text('57000\n')
            self.assertEqual(t.Components(root).read(), {'nvme': 41.85, 'nic': 57.0})

    def test_missing_components_read_as_none(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(t.Components(root).read(), {'nvme': None, 'nic': None})

    def test_warning_thresholds(self):
        self.assertEqual(t.hot_components({'nvme': 79.9, 'nic': 94.9}, CFG), [])
        self.assertEqual(t.hot_components({'nvme': 80.0, 'nic': None}, CFG), ['nvme'])
        self.assertEqual(t.hot_components({'nvme': 85, 'nic': 96}, CFG), ['nic', 'nvme'])
