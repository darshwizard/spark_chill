#!/usr/bin/env python3
"""Load the qualified GPL driver inactive, after Secure Boot enrollment.

Does not write a fan policy, enroll keys, disable Secure Boot or stop services.
"""
import os
from pathlib import Path
import sys

from controller import check_platform, command, CONFLICTS, Driver, require_idle_owner


def main():
    if os.geteuid() != 0:
        raise RuntimeError('Run with sudo')
    check_platform()
    for unit in CONFLICTS:
        if command(['systemctl', 'is-active', '--quiet', unit]).returncode == 0:
            raise RuntimeError('Conflicting service active: ' + unit)
    if Path('/sys/module/dgx_spark_fan').exists():
        require_idle_owner(Driver.discover())
        print('Driver already loaded and inactive; no policy writes.')
        return
    # The driver's native-slot guard requires the ACPI fan slot at 975/975 RPM
    # (cooling state 0). On EC 3.13.7 these writes do not change the fans.
    for cdev in ('cooling_device0', 'cooling_device1'):
        Path('/sys/class/thermal', cdev, 'cur_state').write_text('0\n')
    dmi = Path('/sys/class/dmi/id')
    parameters = {'expected_serial': 'product_serial', 'expected_uuid': 'product_uuid',
                  'expected_bios': 'bios_version'}
    # Optional argument: path to a signed .ko (insmod); otherwise modprobe an installed module.
    args = ['insmod', sys.argv[1]] if len(sys.argv) > 1 else ['modprobe', 'dgx_spark_fan']
    args += [key + '=' + (dmi / file).read_text().strip() for key, file in parameters.items()]
    result = command(args, timeout=15)
    if result.returncode:
        raise RuntimeError('Module load failed: ' + result.stderr.strip())
    require_idle_owner(Driver.discover())
    print('GPL driver loaded inactive. No fan policy written; no license check.')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
