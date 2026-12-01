import glob
import multiprocessing
import os
from typing import Dict, List, Optional

import psutil

from .base import PosixPlatform


def _read_int(path: str) -> Optional[int]:
    try:
        with open(path) as f:
            return int(f.read())
    except (OSError, ValueError):
        return None


class LinuxPlatform(PosixPlatform):
    # Only real CPU sensors: an SSD or Wi-Fi temperature must never pass for the CPU's.
    CPU_SENSORS = ('coretemp', 'k10temp', 'zenpower', 'cpu_thermal', 'cpu-thermal',
                   'soc_thermal', 'acpitz')
    bypasses_cache = True

    def __init__(self):
        # Power of the whole package. Recent kernels let only root read it.
        self._rapl = [p for p in sorted(glob.glob('/sys/class/powercap/intel-rapl:*/energy_uj'))
                      if os.path.basename(os.path.dirname(p)).count(':') == 1 and _read_int(p) is not None]
        self._throttle = glob.glob(
            '/sys/devices/system/cpu/cpu[0-9]*/thermal_throttle/package_throttle_total_time_ms')

    def mp_context(self):
        # 'fork' lets scripts run without an `if __name__ == '__main__':` guard.
        return multiprocessing.get_context('fork')

    def _temps(self, names) -> List[float]:
        try:
            sensors = psutil.sensors_temperatures()
        except Exception:
            return []
        for name in names:
            values = [e.current for e in sensors.get(name, []) if e.current and e.current > 0]
            if values:
                return values
        return []

    def cpu_temps(self) -> List[float]:
        return self._temps(self.CPU_SENSORS)

    def drive_temp(self) -> Optional[float]:
        return max(self._temps(('nvme', 'drivetemp')), default=None)

    def fan_speeds(self) -> Dict[str, float]:
        try:
            chips = psutil.sensors_fans()
        except Exception:
            return {}
        return {f'{chip} {fan.label or n}': fan.current
                for chip, fans in chips.items() for n, fan in enumerate(fans, 1)}

    def throttle_ms(self) -> List[Optional[int]]:
        return [_read_int(p) for p in self._throttle]

    def energy_uj(self) -> List[Optional[int]]:
        return [_read_int(p) for p in self._rapl]

    def energy_range_uj(self) -> List[int]:
        return [_read_int(os.path.join(os.path.dirname(p), 'max_energy_range_uj')) or 0
                for p in self._rapl]

    def swapped_bytes(self) -> Optional[int]:
        try:
            with open('/proc/self/status') as f:
                for line in f:
                    if line.startswith('VmSwap:'):
                        return int(line.split()[1]) * 1024
        except (OSError, ValueError):
            pass
        return None

    def is_memory_fs(self, path: str) -> bool:
        try:
            device = os.stat(path).st_dev
            with open('/proc/self/mountinfo') as f:
                for line in f:
                    left, right = line.split(' - ', 1)
                    major, minor = left.split()[2].split(':')
                    if os.makedev(int(major), int(minor)) == device:
                        return right.split()[0] in ('tmpfs', 'ramfs')
        except (OSError, ValueError, IndexError):
            pass
        return False

    def _flush(self, f):
        os.fsync(f.fileno())
        os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)   # drop the now-clean pages
