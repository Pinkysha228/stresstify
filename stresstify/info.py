from typing import Any, Dict, Optional

import cpuinfo
import psutil

from . import platforms
from .telemetry import cpu_freqs


def get_cpu_temperature() -> Optional[float]:
    """Average CPU temperature in °C, or None if the system doesn't provide it."""
    temps = platforms.current.cpu_temps()
    return round(sum(temps) / len(temps), 1) if temps else None


def get_fan_speeds() -> Dict[str, float]:
    """Fan speeds in RPM by name; empty if the system doesn't provide them."""
    return platforms.current.fan_speeds()


def cpu_info() -> Dict[str, Any]:
    """CPU name, core counts, frequencies, per-core load and temperature."""
    try:
        freq = psutil.cpu_freq()
    except Exception:   # some VMs and ARM Macs
        freq = None
    return {
        'cpu_name': cpuinfo.get_cpu_info().get('brand_raw', 'Unknown CPU'),
        'physical_cores': psutil.cpu_count(logical=False),
        'logical_cores': psutil.cpu_count(logical=True),
        'max_frequency': (freq.max or None) if freq else None,
        'min_frequency': (freq.min or None) if freq else None,
        'current_frequency': (freq.current or None) if freq else None,
        'frequency_per_core': cpu_freqs() or None,
        'cpu_percent': psutil.cpu_percent(interval=1, percpu=True),
        'temperature_celsius': get_cpu_temperature(),
    }


def memory_info() -> Dict[str, Any]:
    """Total, used and free RAM in GB, and the percentage in use."""
    vm = psutil.virtual_memory()
    return {
        'Total_GB': vm.total / (1024 ** 3),
        'Used_GB': vm.used / (1024 ** 3),
        'Free_GB': vm.free / (1024 ** 3),
        'Percent': vm.percent,
    }


def disk_info() -> Dict[str, Dict[str, Any]]:
    """Size and usage by mountpoint, skipping partitions that can't be read."""
    result: Dict[str, Dict[str, Any]] = {}
    try:
        partitions = psutil.disk_partitions()
    except OSError:   # Windows: one unusual volume can fail the whole listing
        return result
    for partition in partitions:
        try:
            usage = psutil.disk_usage(partition.mountpoint)
        except OSError:   # e.g. an empty CD drive on Windows
            continue
        result[partition.mountpoint] = {
            'device': partition.device,
            'total_size_GB': round(usage.total / (1024 ** 3), 2),
            'used_size_GB': round(usage.used / (1024 ** 3), 2),
            'free_size_GB': round(usage.free / (1024 ** 3), 2),
            'usage_percent': usage.percent,
        }
    return result
