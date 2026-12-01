"""
stresstify: CPU, RAM and disk stress testing that also checks results.

Every function only returns data: nothing is printed or drawn, and every result can be
passed straight to json.dumps(). The keys are the same on Linux, Windows and macOS;
what the system doesn't provide is None and is listed in result['unavailable'].

Ctrl+C ends the running test, which returns what it has with result['interrupted'] set.

On Windows and macOS call cpu_hash_test() from an `if __name__ == '__main__':` block.
"""

from .cpu import cpu_hash_test
from .disk import disk_test
from .info import cpu_info, disk_info, get_cpu_temperature, get_fan_speeds, memory_info
from .ram import ram_benchmark, ram_test

__version__ = '0.2.0'

__all__ = [
    'StressTest', 'cpu_hash_test', 'ram_test', 'ram_benchmark', 'disk_test',
    'cpu_info', 'memory_info', 'disk_info', 'get_cpu_temperature', 'get_fan_speeds',
]


class StressTest:
    """The same tests as methods."""

    cpu_hash_test = staticmethod(cpu_hash_test)
    ram_test = staticmethod(ram_test)
    ram_benchmark = staticmethod(ram_benchmark)
    disk_test = staticmethod(disk_test)
