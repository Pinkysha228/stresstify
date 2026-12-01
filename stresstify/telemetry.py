import time
from typing import Any, Dict, List, Optional

import psutil

from . import platforms
from ._common import mean

FIELDS = (
    'cpu_load_percent', 'cpu_load_per_core', 'cpu_freq_mhz', 'cpu_freq_per_core',
    'cpu_temp_c', 'cpu_temp_max_c', 'drive_temp_c', 'throttled_percent', 'cpu_power_w',
    'ram_percent',
)


def cpu_freqs() -> List[float]:
    try:
        freqs = psutil.cpu_freq(percpu=True) or []
    except Exception:   # some VMs and ARM Macs
        return []
    return [round(f.current, 2) for f in freqs if f.current]


class Telemetry:
    """Samples as columns: every list in `series` has one value per entry of time_s."""

    def __init__(self, *extra: str):
        self.platform = platforms.current
        self.series: Dict[str, List[Any]] = {name: [] for name in ('time_s', *extra, *FIELDS)}
        self.fans: Dict[str, List[Optional[float]]] = {}
        self.start = self.last = time.perf_counter()
        self._energy_range = self.platform.energy_range_uj()
        self._energy = self.platform.energy_uj()
        self._throttle = self.platform.throttle_ms()
        psutil.cpu_percent(interval=None, percpu=True)   # the first call only starts the counters

    def age(self) -> float:
        """Seconds since the last sample."""
        return time.perf_counter() - self.last

    def sample(self, **extra):
        now = time.perf_counter()
        passed = max(now - self.last, 1e-6)
        self.last = now
        platform = self.platform
        load = psutil.cpu_percent(interval=None, percpu=True)
        freqs = cpu_freqs()
        temps = platform.cpu_temps()
        row = {
            'time_s': round(now - self.start, 2),
            'cpu_load_percent': mean(load),
            'cpu_load_per_core': load,
            'cpu_freq_mhz': mean(freqs),
            'cpu_freq_per_core': freqs or None,
            'cpu_temp_c': round(sum(temps) / len(temps), 1) if temps else None,
            'cpu_temp_max_c': round(max(temps), 1) if temps else None,
            'drive_temp_c': platform.drive_temp(),
            'throttled_percent': self._throttled(passed),
            'cpu_power_w': self._power(passed),
            'ram_percent': psutil.virtual_memory().percent,
            **extra,
        }
        count = len(self.series['time_s'])
        for name, column in self.series.items():
            column.append(row.get(name))
        fans = platform.fan_speeds()
        for name in fans:
            self.fans.setdefault(name, [None] * count)
        for name, column in self.fans.items():
            column.append(fans.get(name))

    def _power(self, passed: float) -> Optional[float]:
        old, self._energy = self._energy, self.platform.energy_uj()
        if not old or None in old or None in self._energy:
            return None
        used = 0
        for new, before, limit in zip(self._energy, old, self._energy_range):
            used += new - before if new >= before else new - before + limit   # the counter wraps
        return round(used / 1e6 / passed, 2)

    def _throttled(self, passed: float) -> Optional[float]:
        old, self._throttle = self._throttle, self.platform.throttle_ms()
        deltas = [new - before for new, before in zip(self._throttle, old)
                  if new is not None and before is not None]
        if not deltas:
            return None
        return round(min(100.0, max(0, *deltas) / passed / 10), 2)

    def finish(self) -> Dict[str, Any]:
        # Ctrl+C in the middle of sample() leaves some columns one value longer: drop it.
        columns = [*self.series.values(), *self.fans.values()]
        count = min(len(c) for c in columns)
        for column in columns:
            del column[count:]
        if not self.series['time_s']:
            self.sample()
        s = self.series
        unavailable = [name for name in FIELDS if all(v is None for v in s[name])]
        if not self.fans:
            unavailable.append('fans_rpm')
        hottest = [t for t in s['cpu_temp_max_c'] if t is not None]
        return {
            'summary': {
                'cpu_load_percent': mean(s['cpu_load_percent']),
                'cpu_freq_mhz': mean(s['cpu_freq_mhz']),
                'cpu_temp_c': mean(s['cpu_temp_c']),
                'cpu_temp_max_c': max(hottest) if hottest else None,
                'throttled_percent': mean(s['throttled_percent']),
                'cpu_power_w': mean(s['cpu_power_w']),
                'fans_rpm': {name: mean(v) for name, v in self.fans.items()},
            },
            'series': {**s, 'fans_rpm': self.fans},
            'unavailable': unavailable,
        }
