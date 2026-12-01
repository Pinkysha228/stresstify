"""
stresstify: lightweight CPU, RAM and disk stress testing that also checks results.

A stress test is only useful if it notices when the hardware gets an answer wrong,
so every test here compares its results against a known reference:
  * CPU  - chained hashes from a fixed seed must always give the same digest;
  * RAM  - memory is filled with known patterns and read back;
  * disk - the file read back must match the data written.

Works on Windows, Linux and macOS. On Windows and macOS, call the multi-process
tests from inside an `if __name__ == '__main__':` block.
"""

import ctypes
import errno
import gc
import glob
import hashlib
import math
import multiprocessing
import os
import sys
import tempfile
import time
import warnings
from threading import Thread
from typing import Any, Dict, Iterable, List, Optional, Union

import cpuinfo
import plotext as plt
import psutil

__version__ = '0.2.0'

__all__ = [
    'StressTest', 'plot', 'plot_metrics', 'get_fan_speeds', 'cpu_info', 'memory_info', 'disk_info',
    'get_cpu_temperature', 'cpu_calculation', 'DiskResult',
]

_MB = 1024 * 1024
_SEED = b'stresstify'
_INVERT = bytes(range(255, -1, -1))   # bytes.translate table that flips every bit

# A 64 KiB block fits in the L2 cache, so the hash test loads the cores rather than RAM.
_HASH_BLOCK_SIZE = 64 * 1024
_HASH_ROUNDS = 64                     # chained hashes per batch, 4 MiB of data


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _mean(values: Iterable[float]) -> float:
    values = list(values)
    return round(sum(values) / len(values), 2) if values else 0.0


def _status(failed: bool, inconclusive_reason: Optional[str]) -> str:
    """'failed' if errors were found, 'inconclusive' if the test couldn't check what it
    promises, otherwise 'passed'."""
    if failed:
        return 'failed'
    return 'inconclusive' if inconclusive_reason else 'passed'


class DiskResult(tuple):
    """Short disk_test() result: a (write MB/s, read MB/s, write time) tuple
    that also has `status`, `stable` and `errors`."""

    def __new__(cls, values, status: str, errors: int):
        self = super().__new__(cls, values)
        self.status = status
        self.stable = status == 'passed'
        self.errors = errors
        return self

    def __reduce__(self):
        return DiskResult, (tuple(self), self.status, self.errors)


def _swapped_bytes() -> Optional[int]:
    """How much of this process is in swap, or None where the OS doesn't say (not Linux)."""
    try:
        with open('/proc/self/status') as f:
            for line in f:
                if line.startswith('VmSwap:'):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError):
        pass
    return None


def _lock_memory(block: bytearray, unlock: bool = False) -> bool:
    """Keeps a block out of swap (or lets it go). False if the OS refuses, usually
    because of the `ulimit -l` limit."""
    if os.name != 'posix':
        return False
    try:
        libc = ctypes.CDLL(None)
        view = (ctypes.c_char * len(block)).from_buffer(block)
        func = libc.munlock if unlock else libc.mlock
        return func(ctypes.c_void_p(ctypes.addressof(view)), ctypes.c_size_t(len(block))) == 0
    except (OSError, AttributeError):
        return False


_DRIVE_ERRNOS = {getattr(errno, name) for name in
                 ('EIO', 'ENXIO', 'ENODEV', 'ENODATA', 'EREMOTEIO', 'EUCLEAN', 'EBADMSG', 'EROFS')
                 if hasattr(errno, name)}
_DRIVE_WINERRORS = {21, 23, 29, 30, 483, 1117}   # not ready, CRC, write/read fault, device/I/O error


def _is_drive_error(exc: OSError) -> bool:
    # EROFS too: Linux remounts a filesystem read-only after the drive fails.
    return exc.errno in _DRIVE_ERRNOS or getattr(exc, 'winerror', None) in _DRIVE_WINERRORS


def _mp_context():
    # 'fork' on Linux lets scripts run without an `if __name__ == '__main__':` guard.
    # Windows and macOS use 'spawn', which needs the guard.
    if sys.platform.startswith('linux'):
        return multiprocessing.get_context('fork')
    return multiprocessing.get_context()


def _usable_cores() -> List[int]:
    try:
        return sorted(psutil.Process().cpu_affinity())
    except (AttributeError, psutil.Error, OSError):   # macOS has no affinity API
        return list(range(psutil.cpu_count(logical=True) or os.cpu_count() or 1))


def _pin_to_core(core: int):
    try:
        psutil.Process().cpu_affinity([core])
    except (AttributeError, psutil.Error, OSError, ValueError):
        pass  # macOS: the scheduler spreads the workers itself


def _require_numpy():
    try:
        import numpy
    except ImportError:
        raise ImportError("cpu_test() needs numpy: pip install stresstify[legacy]") from None
    return numpy


def _read_int(path: str) -> Optional[int]:
    try:
        with open(path) as f:
            return int(f.read())
    except (OSError, ValueError):
        return None


def _sensors() -> Dict[str, list]:
    try:
        return psutil.sensors_temperatures() if hasattr(psutil, 'sensors_temperatures') else {}
    except Exception:
        return {}


# Only real CPU sensors: an SSD or Wi-Fi temperature must never pass for the CPU's.
_CPU_SENSORS = ('coretemp', 'k10temp', 'zenpower', 'cpu_thermal', 'cpu-thermal', 'soc_thermal', 'acpitz')


def _cpu_temps(sensors: Dict[str, list]) -> List[float]:
    for name in _CPU_SENSORS:
        values = [e.current for e in sensors.get(name, []) if e.current and e.current > 0]
        if values:
            return values
    return []


def _drive_temp(sensors: Dict[str, list]) -> Optional[float]:
    values = [e.current for name in ('nvme', 'drivetemp') for e in sensors.get(name, [])
              if e.current and e.current > 0]
    return round(max(values), 1) if values else None


class _Telemetry:
    """Collects load, frequency, temperature, fan, power and throttling samples.
    Metrics this machine doesn't provide simply stay empty."""

    def __init__(self):
        self.load: Dict[int, float] = {}
        self.per_core: Dict[int, List[float]] = {}
        self.freq: Dict[int, float] = {}
        self.freq_per_core: Dict[int, List[float]] = {}
        self.temp: Dict[int, float] = {}
        self.temp_max: Dict[int, float] = {}
        self.drive_temp: Dict[int, float] = {}
        self.fans: Dict[str, Dict[int, float]] = {}
        self.power: Dict[int, float] = {}
        self.throttle: Dict[int, float] = {}
        self.ram: Dict[int, float] = {}
        # RAPL package energy counters; recent kernels let only root read them.
        self._rapl = [p for p in glob.glob('/sys/class/powercap/intel-rapl:*/energy_uj')
                      if p.split('/')[4].count(':') == 1 and _read_int(p) is not None]
        self._rapl_range = [_read_int(os.path.join(os.path.dirname(p), 'max_energy_range_uj')) or 0
                            for p in self._rapl]
        self._throttle_files = glob.glob(
            '/sys/devices/system/cpu/cpu[0-9]*/thermal_throttle/package_throttle_total_time_ms')
        self._counters = self._read_counters()
        psutil.cpu_percent(interval=None, percpu=True)  # first call only starts the counters

    def _read_counters(self):
        return (time.perf_counter(), [_read_int(p) for p in self._rapl],
                [_read_int(p) for p in self._throttle_files])

    def sample(self, key: int, interval: Optional[float] = None):
        per_core = psutil.cpu_percent(interval=interval, percpu=True)
        self.per_core[key] = per_core
        self.load[key] = _mean(per_core)
        try:
            freqs = psutil.cpu_freq(percpu=True) or []
        except Exception:   # some VMs and ARM Macs
            freqs = []
        self.freq_per_core[key] = [round(f.current, 2) for f in freqs]
        self.freq[key] = _mean(self.freq_per_core[key])
        sensors = _sensors()
        temps = _cpu_temps(sensors)
        if temps:
            self.temp[key] = round(sum(temps) / len(temps), 1)
            self.temp_max[key] = round(max(temps), 1)
        drive = _drive_temp(sensors)
        if drive is not None:
            self.drive_temp[key] = drive
        for name, rpm in get_fan_speeds().items():
            self.fans.setdefault(name, {})[key] = rpm
        self.ram[key] = psutil.virtual_memory().percent

        old_time, old_energy, old_throttle = self._counters
        self._counters = now, energy, throttle = self._read_counters()
        passed = max(now - old_time, 1e-6)
        if energy and None not in energy and None not in old_energy:
            joules = 0.0
            for new, old, limit in zip(energy, old_energy, self._rapl_range):
                joules += (new - old if new >= old else new - old + limit) / 1e6   # the counter wraps
            self.power[key] = round(joules / passed, 2)
        deltas = [new - old for new, old in zip(throttle, old_throttle)
                  if new is not None and old is not None]
        if deltas:
            self.throttle[key] = round(min(100.0, max(0, *deltas) / passed / 10), 2)

    def summary(self) -> Dict[str, Any]:
        return {
            'average_cpu_load': _mean(self.load.values()),
            'average_cpu_freq': _mean(self.freq.values()),
            'average_temperature': _mean(self.temp.values()) if self.temp else None,
            'max_temperature': max(self.temp_max.values()) if self.temp_max else None,
            'average_fan_rpm': {name: _mean(v.values()) for name, v in self.fans.items()},
            'average_power_w': _mean(self.power.values()) if self.power else None,
            'average_throttled_percent': _mean(self.throttle.values()) if self.throttle else None,
            'cpu_load_dict': self.load,
            'cpu_load_per_core_dict': self.per_core,
            'cpu_freq_dict': self.freq,
            'cpu_freq_per_core_dict': self.freq_per_core,
            'temperature_dict': self.temp,
            'max_temperature_dict': self.temp_max,
            'drive_temperature_dict': self.drive_temp,
            'fan_rpm_dict': self.fans,
            'power_dict': self.power,
            'throttled_percent_dict': self.throttle,
            'ram_percent_dict': self.ram,
        }


# ---------------------------------------------------------------------------
# System information and plotting
# ---------------------------------------------------------------------------

def get_cpu_temperature() -> Optional[float]:
    """Average CPU temperature in °C, or None where psutil has no CPU sensors (Windows, macOS)."""
    values = _cpu_temps(_sensors())
    return round(sum(values) / len(values), 1) if values else None


def get_fan_speeds() -> Dict[str, float]:
    """Fan speeds in RPM by name; empty where psutil has no fan sensors (Windows, macOS)."""
    try:
        chips = psutil.sensors_fans() if hasattr(psutil, 'sensors_fans') else {}
    except Exception:
        return {}
    return {f'{chip} {fan.label or n}': fan.current
            for chip, fans in chips.items() for n, fan in enumerate(fans, 1)}


def _check_plot_type(plot_type: str):
    valid_types = ['console', 'window']
    if plot_type not in valid_types:
        raise ValueError(f"Invalid type '{plot_type}'. Possible types: {', '.join(valid_types)}")


def plot(x: List[Union[int, float]], y: List[Union[int, float]], x_label: str = '',
         y_label: str = '', title: str = '', plot_type: str = 'window',
         save_path: Optional[str] = None):
    """
    Draws a line plot in a window (needs matplotlib: pip install stresstify[gui])
    or in the terminal. Falls back to the terminal if matplotlib is missing.
    """
    _check_plot_type(plot_type)

    if plot_type == 'window':
        try:
            import matplotlib.pyplot as mplt
        except ImportError:
            warnings.warn("matplotlib is not installed (pip install stresstify[gui]), "
                          "drawing the plot in the console instead.", RuntimeWarning, stacklevel=2)
        else:
            fig, ax = mplt.subplots(figsize=(10, 5))
            ax.plot(x, y, marker='o', linewidth=2, markersize=4)
            ax.set_xlabel(x_label)
            ax.set_ylabel(y_label)
            ax.set_title(title)
            ax.grid(True, linestyle='--', alpha=0.6)
            fig.tight_layout()
            if save_path:
                fig.savefig(save_path, dpi=150)
            mplt.show()
            return

    plt.clf()
    plt.plot(x, y, marker='*', color='red')
    plt.xlabel(x_label)
    plt.ylabel(y_label)
    plt.title(title)
    plt.show()


def _panels(result: Dict[str, Any]):
    """(title, unit, {series name: {x: y}}) for every metric the result has data for."""
    def per_core(key):
        series: Dict[str, Dict[Any, float]] = {}
        for x, values in result.get(key, {}).items():
            for core, value in enumerate(values):
                series.setdefault(f'CPU {core}', {})[x] = value
        return series

    def one(key, name=''):
        return {name: result.get(key)}

    candidates = [
        ('Hash rate', 'hashes/s', one('hash_rate_dict')),
        ('RAM test throughput', 'MB/s', one('throughput_dict')),
        ('Speed', 'MB/s', {'write': result.get('write_speed_dict') or result.get('write_dict'),
                           'read': result.get('read_speed_dict') or result.get('read_dict')}),
        ('CPU load', '%', one('cpu_load_dict')),
        ('Temperature', '°C', {'CPU hottest': result.get('max_temperature_dict'),
                               'CPU average': result.get('temperature_dict'),
                               'drive': result.get('drive_temperature_dict')}),
        ('Fans', 'RPM', result.get('fan_rpm_dict', {})),
        ('CPU frequency', 'MHz', one('cpu_freq_dict')),
        ('Thermal throttling', '% of time', one('throttled_percent_dict')),
        ('CPU power', 'W', one('power_dict')),
        ('RAM usage', '%', one('ram_percent_dict')),
        ('Frequency per core', 'MHz', per_core('cpu_freq_per_core_dict')),
        ('Load per core', '%', per_core('cpu_load_per_core_dict')),
    ]
    panels = []
    for title, unit, series in candidates:
        series = {name: data for name, data in series.items() if data}
        if series:
            panels.append((title, unit, series))
    return panels


def plot_metrics(result: Dict[str, Any], title: str = '', plot_type: str = 'window',
                 save_path: Optional[str] = None, x_label: str = 'Time (s)', show: bool = True):
    """
    Draws every metric in a debug=True test result: one window with a panel per metric,
    or one plot after another in the terminal. Metrics without data are skipped.
    `show=False` with `save_path` only saves the picture (matplotlib, no display needed).
    """
    _check_plot_type(plot_type)
    panels = _panels(result)
    if not panels:
        return
    if plot_type == 'window':
        try:
            import matplotlib.pyplot as mplt
            from matplotlib.figure import Figure
        except ImportError:
            warnings.warn("matplotlib is not installed (pip install stresstify[gui]), "
                          "drawing the plots in the console instead.", RuntimeWarning, stacklevel=2)
        else:
            columns = min(3, len(panels))
            rows = math.ceil(len(panels) / columns)
            size = (5.5 * columns, 3.2 * rows + 0.5)
            fig = mplt.figure(figsize=size) if show else Figure(figsize=size)
            for n, (name, unit, series) in enumerate(panels, 1):
                ax = fig.add_subplot(rows, columns, n)
                if len(series) > 6:   # per core: lines would be a mess, so draw a heatmap
                    xs = sorted({x for data in series.values() for x in data})
                    grid = [[data.get(x, float('nan')) for x in xs] for data in series.values()]
                    image = ax.imshow(grid, aspect='auto', origin='lower', cmap='inferno', vmin=0,
                                      vmax=100 if unit == '%' else None, interpolation='nearest',
                                      extent=(xs[0] - 0.5, xs[-1] + 0.5, -0.5, len(grid) - 0.5))
                    fig.colorbar(image, ax=ax, label=unit)
                    ax.set_title(name)
                    ax.set_xlabel(x_label)
                    ax.set_ylabel('CPU')
                    continue
                for label, data in series.items():
                    ax.plot(list(data), list(data.values()), label=label, linewidth=1.5,
                            marker='o' if len(data) < 3 else None)
                ax.set_title(name)
                ax.set_xlabel(x_label)
                ax.set_ylabel(unit)
                top = max(max(data.values()) for data in series.values())
                ax.set_ylim(0, top * 1.1 or 1)
                if unit.startswith('%'):
                    ax.set_ylim(0, 105)
                ax.grid(True, linestyle='--', alpha=0.5)
                if len(series) > 1:
                    ax.legend(fontsize=8, loc='lower right')
            fig.suptitle(title)
            fig.tight_layout()
            if save_path:
                fig.savefig(save_path, dpi=120)
            if show:
                mplt.show()
                mplt.close(fig)
            return

    if not show:
        return
    for name, unit, series in panels:
        if len(series) > 6:
            continue   # a dozen per-core lines are unreadable in a terminal
        plt.clf()
        for label, data in series.items():
            plt.plot(list(data), list(data.values()), label=label or None)
        plt.title(f'{title}: {name}' if title else name)
        plt.xlabel(x_label)
        plt.ylabel(unit)
        plt.plotsize(None, 18)
        plt.show()


def cpu_info() -> Dict[str, Any]:
    """CPU name, core counts, frequencies, per-core load and (if available) temperature."""
    info: Dict[str, Any] = {}
    info['cpu_name'] = cpuinfo.get_cpu_info().get('brand_raw', 'Unknown CPU')
    info['physical_cores'] = psutil.cpu_count(logical=False)
    info['logical_cores'] = psutil.cpu_count(logical=True)
    freq = psutil.cpu_freq()
    info['max_frequency'] = freq.max if freq else None
    info['min_frequency'] = freq.min if freq else None
    info['current_frequency'] = freq.current if freq else None
    info['cpu_percent'] = psutil.cpu_percent(interval=1, percpu=True)
    temp = get_cpu_temperature()
    if temp is not None:
        info['temperature_celsius'] = temp
    return info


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
    """Size and usage of every mounted partition, skipping ones that can't be read."""
    disk_info_dict = {}
    for partition in psutil.disk_partitions():
        try:
            usage = psutil.disk_usage(partition.mountpoint)
        except OSError:   # e.g. an empty CD drive on Windows
            continue
        disk_info_dict[partition.device] = {
            'mountpoint': partition.mountpoint,
            'total_size_GB': round(usage.total / (1024 ** 3), 2),
            'used_size_GB': round(usage.used / (1024 ** 3), 2),
            'free_size_GB': round(usage.free / (1024 ** 3), 2),
            'usage_percent': usage.percent,
        }
    return disk_info_dict


# ---------------------------------------------------------------------------
# Worker processes
# ---------------------------------------------------------------------------

def _hash_chain(algo: str, block: bytes, rounds: int) -> bytes:
    """Hashes `block` `rounds` times, feeding each digest into the next round.
    The same input always gives the same digest, so a different one is a hardware error."""
    digest = b''
    for _ in range(rounds):
        h = hashlib.new(algo, block)
        h.update(digest)
        digest = h.digest()
    return digest


def _hash_worker(index: int, core: Optional[int], algo: str, block: bytes, expected: bytes,
                 stop, batches, errors):
    if core is not None:
        _pin_to_core(core)
    while not stop.is_set():
        if _hash_chain(algo, block, _HASH_ROUNDS) != expected:
            errors[index] += 1
        batches[index] += 1


def cpu_calculation(i, size=5000, max_retries=3):
    """Matrix multiplication worker used by the legacy cpu_test()."""
    np = _require_numpy()
    for _ in range(max_retries):
        try:
            start_time = time.time()
            a = np.random.rand(size, size)
            b = np.random.rand(size, size)

            cpu_load_samples = []
            cpu_freq_samples = []
            result_holder = {}

            def do_multiplication():
                result_holder["result"] = np.dot(a, b)

            t = Thread(target=do_multiplication)
            t.start()

            while t.is_alive():
                cpu_load_samples.append(psutil.cpu_percent(interval=1))
                freq = psutil.cpu_freq()
                cpu_freq_samples.append(freq.current if freq else 0.0)

            t.join()
            elapsed_time = round(time.time() - start_time, 2)

            result_holder.pop("result", None)
            gc.collect()

            return i, elapsed_time, cpu_load_samples, cpu_freq_samples
        except MemoryError:
            time.sleep(0.5)
    return i, None, None, None


# ---------------------------------------------------------------------------
# Disk helpers
# ---------------------------------------------------------------------------

def _write_all(f, data: bytes):
    view = memoryview(data)
    while view:
        view = view[f.write(view):]


def _read_all(f, buf: bytearray) -> int:
    view = memoryview(buf)
    total = 0
    while total < len(buf):
        n = f.readinto(view[total:])
        if not n:
            break
        total += n
    return total


def _bypass_cache(f):
    """macOS: don't keep this file's data in the page cache."""
    if sys.platform == 'darwin':
        import fcntl
        fcntl.fcntl(f.fileno(), getattr(fcntl, 'F_NOCACHE', 48), 1)


def _flush_to_disk(f) -> bool:
    """Forces written data onto the drive. Returns True if the next read will come from
    the drive too, False if it may still be served from the OS cache (Windows)."""
    if sys.platform == 'darwin':
        import fcntl
        fcntl.fcntl(f.fileno(), getattr(fcntl, 'F_FULLFSYNC', 51))
        return True
    os.fsync(f.fileno())
    if hasattr(os, 'posix_fadvise'):   # Linux: drop the now-clean pages from the cache
        os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        return True
    return False


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class StressTest:
    """CPU, RAM and disk stress tests with error detection and live telemetry."""

    def __init__(self, debug: bool = False):
        self.default_debug = debug

    def _resolve_debug(self, debug: Optional[bool]) -> bool:
        return self.default_debug if debug is None else debug

    # ---- CPU ----------------------------------------------------------------

    def cpu_hash_test(self, duration_sec: float = 60, cores: Optional[int] = None,
                      hash_algo: str = 'sha256', debug: Optional[bool] = None,
                      visualize: bool = False, plot_type: str = 'window',
                      x_label: str = 'Time (s)', y_label: str = '',
                      title: str = 'CPU Hash Stress Test') -> Dict[str, Any]:
        """
        Loads every logical CPU with chained hashing and checks each result.

        Every worker repeats the same hash chain from a fixed seed, so each batch must
        produce the reference digest computed before the test, while the CPU was cool.
        A different digest means the CPU made a calculation error under load
        (unstable overclock or undervolt, overheating, weak power delivery).
        Workers are pinned one per core where the OS allows it (Windows, Linux),
        so errors are reported per core.
        `visualize` draws every metric; `y_label` is kept for old code and ignored.
        """
        debug = self._resolve_debug(debug)
        _check_plot_type(plot_type)
        try:
            hashlib.new(hash_algo).digest()
        except (ValueError, TypeError):
            raise ValueError(f"Unsupported hash algorithm '{hash_algo}'") from None

        usable = _usable_cores()
        workers = cores or len(usable)
        pinned = workers <= len(usable)
        block = hashlib.shake_256(_SEED).digest(_HASH_BLOCK_SIZE)
        expected = _hash_chain(hash_algo, block, _HASH_ROUNDS)

        ctx = _mp_context()
        stop = ctx.Event()
        batches = ctx.Array('Q', workers, lock=False)
        errors = ctx.Array('Q', workers, lock=False)
        procs = [
            ctx.Process(target=_hash_worker, daemon=True,
                        args=(i, usable[i] if pinned else None, hash_algo, block, expected,
                              stop, batches, errors))
            for i in range(workers)
        ]
        for p in procs:
            p.start()

        telemetry = _Telemetry()
        hash_rate: Dict[int, int] = {}
        done = 0
        measured = 0.0
        start = time.perf_counter()
        try:
            second = 1
            while time.perf_counter() - start < duration_sec:
                telemetry.sample(second, interval=1.0)
                now_done = sum(batches)
                now = time.perf_counter() - start
                # A sample takes a bit over a second, so divide by the real interval.
                hash_rate[second] = round((now_done - done) * _HASH_ROUNDS / (now - measured), 2)
                done = now_done
                measured = now
                second += 1
        finally:
            stop.set()
            for p in procs:
                p.join(timeout=5)
                if p.is_alive():
                    p.terminate()
                    p.join()

        # A worker that died or hung instead of stopping cleanly is a failure too.
        crashed = [i for i, p in enumerate(procs) if p.exitcode != 0]
        label = (lambda i: usable[i]) if pinned else (lambda i: i)
        errors_per_core = {label(i): errors[i] for i in range(workers)}
        failed = sorted({label(i) for i in range(workers) if errors[i] or i in crashed})
        total_errors = sum(errors)
        total_hashes = done * _HASH_ROUNDS
        measured = max(measured, 1e-6)
        idle = sum(1 for count in batches if count == 0)
        reason = f'{idle} of {workers} workers checked nothing' if idle else None
        status = _status(bool(total_errors or crashed), reason)

        summary = telemetry.summary()
        if visualize:
            plot_metrics({'hash_rate_dict': hash_rate, **summary}, title=title,
                         plot_type=plot_type, x_label=x_label)
        result = {
            'duration_sec': round(measured, 2),
            'hashes_per_second': round(total_hashes / measured, 2),
            'average_cpu_load': summary['average_cpu_load'],
            'average_temperature': summary['average_temperature'],
            'max_temperature': summary['max_temperature'],
            'errors': total_errors,
            'stable': status == 'passed',
            'status': status,
        }
        if not debug:
            return result
        result.update({
            'cores_used': workers,
            'hash_algorithm': hash_algo,
            'total_hashes': total_hashes,
            'inconclusive_reason': reason,
            'crashed_workers': len(crashed),
            'errors_per_core': errors_per_core,
            'failed_cores': failed,
            'hash_rate_dict': hash_rate,
        })
        result.update(summary)
        return result

    def cpu_test(self, size: int = 11585, iterations: int = 11, debug: Optional[bool] = None,
                 visualize: bool = False, x_label: str = '', y_label: str = '',
                 title: str = '', plot_type: str = 'window') -> Any:
        """
        Legacy matrix multiplication load test. Deprecated: use cpu_hash_test(),
        which also detects calculation errors. Needs numpy (pip install stresstify[legacy]).
        """
        warnings.warn("cpu_test() is deprecated, use cpu_hash_test()", DeprecationWarning, stacklevel=2)
        _require_numpy()
        debug = self._resolve_debug(debug)

        start_cpu_load = psutil.cpu_percent(interval=1)
        freq = psutil.cpu_freq()
        cpu_load_dict: Dict[Any, Any] = {'start': start_cpu_load}
        cpu_freq_dict: Dict[Any, Any] = {'start': freq.current if freq else 0.0}
        time_dict = {}

        # Each task holds three size x size float64 matrices; run only as many at once
        # as fit in free memory, so the OS doesn't kill the test for running out of RAM.
        per_task = 3 * size * size * 8
        fit = int(psutil.virtual_memory().available * 0.8 // per_task)
        processes = max(1, min(os.cpu_count() or 1, iterations, fit))

        with _mp_context().Pool(processes=processes) as pool:
            results = pool.starmap(cpu_calculation, [(i, size) for i in range(1, iterations + 1)])

        for i, elapsed_time, cpu_load_list, cpu_freq_list in results:
            if cpu_load_list is None or cpu_freq_list is None:
                i, elapsed_time, cpu_load_list, cpu_freq_list = cpu_calculation(i, size)
            if cpu_load_list is not None:
                cpu_load_dict[i] = cpu_load_list
            if cpu_freq_list is not None:
                cpu_freq_dict[i] = cpu_freq_list
            if elapsed_time is not None:
                time_dict[i] = elapsed_time

        if not debug:
            return results[0][1] if results and results[0][1] is not None else 0

        loads = [_mean(v) for v in cpu_load_dict.values() if isinstance(v, list) and v]
        freqs = [_mean(v) for v in cpu_freq_dict.values() if isinstance(v, list) and v]
        if visualize and isinstance(cpu_load_dict.get(1), list):
            y = cpu_load_dict[1]
            plot(list(range(1, len(y) + 1)), y, x_label=x_label, y_label=y_label,
                 title=title, plot_type=plot_type)
        return {
            'average_cpu_load': _mean(loads),
            'average_cpu_freq': _mean(freqs),
            'average_time': _mean(time_dict.values()),
            'cpu_load_dict': cpu_load_dict,
            'cpu_freq_dict': cpu_freq_dict,
            'time_dict': time_dict,
        }

    # ---- RAM ----------------------------------------------------------------

    def ram_test(self, size_mb: int = 8, duration_sec: float = 30, debug: Optional[bool] = None,
                 visualize: bool = False, plot_type: str = 'window',
                 max_ram_percent: float = 90.0) -> Dict[str, Any]:
        """
        Fills RAM with known patterns in `size_mb` blocks until `max_ram_percent` of system
        memory is in use, then keeps reading every block back and rewriting it with the
        inverted pattern until `duration_sec` runs out. A block that doesn't match its
        pattern is a memory error.

        Every block is checked with both patterns, even if that takes longer than
        `duration_sec`. If nothing could be tested, or the tested memory ended up in swap,
        the status is 'inconclusive' and `stable` is False.

        The cap keeps the OS from killing this or other programs for lack of memory.
        """
        debug = self._resolve_debug(debug)
        _check_plot_type(plot_type)
        block_size = int(size_mb * _MB)
        if block_size < 4096:
            raise ValueError("size_mb is too small: a block must be at least 4096 bytes")
        # Pseudo-random data, so memory compression (macOS, zram) can't shrink it.
        # Block N uses the pattern shifted by N bytes, so blocks differ from each other and
        # an addressing fault that mixes two of them up is noticed.
        # The second pattern is the bitwise inverse: every bit gets checked as 0 and as 1.
        spare = psutil.virtual_memory().total // block_size + 1
        base = hashlib.shake_256(_SEED).digest(block_size + spare)
        patterns = (memoryview(base), memoryview(base.translate(_INVERT)))

        blocks: List[bytearray] = []
        phases: List[int] = []
        ram_stats: Dict[float, str] = {}
        error_details: List[Dict[str, Any]] = []
        errors = 0
        passes = 0
        locked = 0
        swap_before = _swapped_bytes()
        swapped = 0
        telemetry = _Telemetry()
        start = time.perf_counter()
        next_sample = 1.0
        second = 1
        throughput: Dict[int, float] = {}
        processed = 0        # bytes read or written since the last sample
        last_sample = start

        def check_swap():
            nonlocal swapped
            now = _swapped_bytes()
            if now is not None and swap_before is not None:
                swapped = max(swapped, now - swap_before)

        def time_left() -> bool:
            nonlocal next_sample, second, processed, last_sample
            elapsed = time.perf_counter() - start
            if elapsed >= next_sample:
                second = int(elapsed)   # after a stall skip the missed seconds, don't make them up
                telemetry.sample(second)
                now = time.perf_counter()
                throughput[second] = round(processed / _MB / max(now - last_sample, 1e-6), 2)
                processed = 0
                last_sample = now
                ram_stats[round(elapsed, 2)] = f'{telemetry.ram[second]:.2f}%'
                check_swap()
                next_sample = second + 1.0
            return elapsed < duration_sec

        def pattern(index: int):
            offset = index % spare
            return patterns[phases[index]][offset:offset + block_size]

        def check(index: int):
            nonlocal errors, processed
            processed += block_size
            block = blocks[index]
            expected = pattern(index)
            if block != expected:
                errors += 1
                if len(error_details) < 10:
                    bad = sum(1 for got, want in zip(block, expected) if got != want)
                    error_details.append({'block': index, 'bad_bytes': bad,
                                          'time_s': round(time.perf_counter() - start, 2)})

        def check_and_flip(index: int):
            nonlocal processed
            processed += block_size
            check(index)
            phases[index] ^= 1
            memoryview(blocks[index])[:] = pattern(index)

        try:
            try:
                # 1. Fill memory, alternating patterns between neighbouring blocks.
                can_lock = True
                while time_left() and psutil.virtual_memory().percent < max_ram_percent:
                    index = len(blocks)
                    block = bytearray(block_size)
                    phases.append(index % 2)
                    memoryview(block)[:] = pattern(index)
                    blocks.append(block)
                    processed += block_size
                    can_lock = can_lock and _lock_memory(block)
                    locked += can_lock
            except MemoryError:
                pass

            # 2. Check and invert every block until the time is up.
            flipped = 0   # blocks inverted at least once
            while blocks and time_left():
                for index in range(len(blocks)):
                    check_and_flip(index)
                    flipped = max(flipped, index + 1)
                    if index + 1 < len(blocks) and not time_left():
                        break
                else:
                    passes += 1

            # 3. Even past the deadline, finish the first pass, then read back the last
            #    data written: only then was every bit checked as both 0 and 1.
            if flipped < len(blocks):
                for index in range(flipped, len(blocks)):
                    check_and_flip(index)
                    time_left()
                passes = 1
            for index in range(len(blocks)):
                check(index)
                time_left()
            if blocks:
                passes += 1
            check_swap()
        finally:
            for block in blocks[:locked]:
                _lock_memory(block, unlock=True)

        elapsed_time = round(time.perf_counter() - start, 2)
        block_count = len(blocks)
        allocated_mb = round(block_count * block_size / _MB, 2)
        blocks.clear()
        gc.collect()

        # A little swap is the interpreter's own idle pages, more means tested blocks.
        reason = None
        if not block_count:
            reason = 'no memory could be tested (max_ram_percent reached, no free memory or no time)'
        elif swapped > _MB:
            reason = 'part of the tested memory was swapped out'
        status = _status(errors > 0, reason)

        if visualize:
            plot_metrics({'throughput_dict': throughput, **telemetry.summary()},
                         title='RAM Stress Test', plot_type=plot_type)

        result: Dict[str, Any] = {
            'elapsed_time': elapsed_time,
            'ram_used': ram_stats if debug else None,
            'errors': errors,
            'stable': status == 'passed',
            'status': status,
        }
        if debug:
            result.update({
                'allocated_mb': allocated_mb,
                'passes': passes,
                'throughput_dict': throughput,
                'inconclusive_reason': reason,
                'locked_mb': round(locked * block_size / _MB, 2),
                'swapped_mb': None if swap_before is None else round(swapped / _MB, 2),
                'error_details': error_details,
            })
            result.update(telemetry.summary())
        return result

    def ram_benchmark(self, size: int = 128 * _MB, iterations: int = 5,
                      duration_sec: Optional[float] = None, debug: Optional[bool] = None,
                      visualize: bool = False, plot_type: str = 'window') -> Any:
        """
        Measures sequential RAM write speed (memset) and read speed (full scan) in MB/s.
        Runs `iterations` times, or for `duration_sec` seconds if given.
        """
        debug = self._resolve_debug(debug)
        _check_plot_type(plot_type)
        buf = bytearray(size)
        view = (ctypes.c_char * size).from_buffer(buf)
        address = ctypes.addressof(view)
        ctypes.memset(address, 1, size)   # touch every page once so the timings skip page faults

        writes: Dict[int, float] = {}
        reads: Dict[int, float] = {}
        telemetry = _Telemetry()
        start = last_sample = time.perf_counter()
        i = 1
        while (i <= iterations) if duration_sec is None else (time.perf_counter() - start < duration_sec):
            t = time.perf_counter()
            ctypes.memset(address, i % 255 + 1, size)
            write_time = time.perf_counter() - t

            t = time.perf_counter()
            buf.find(b'\x00')   # never matches, so it scans the whole buffer
            read_time = time.perf_counter() - t

            writes[i] = round(size / _MB / max(write_time, 1e-9), 2)
            reads[i] = round(size / _MB / max(read_time, 1e-9), 2)
            # Sensors read dozens of times a second give only noise.
            if time.perf_counter() - last_sample >= 0.5:
                telemetry.sample(i)
                last_sample = time.perf_counter()
            i += 1
        if i > 1 and not telemetry.load:
            telemetry.sample(i - 1)

        del view, buf
        gc.collect()

        if visualize:
            plot_metrics({'write_speed_dict': writes, 'read_speed_dict': reads, **telemetry.summary()},
                         title='RAM Benchmark', plot_type=plot_type, x_label='Iteration')

        if not debug:
            return _mean(writes.values()), _mean(reads.values())
        result = {
            'average_write_speed_mb': _mean(writes.values()),
            'average_read_speed_mb': _mean(reads.values()),
            'write_speed_dict': writes,
            'read_speed_dict': reads,
        }
        result.update(telemetry.summary())
        return result

    # ---- Disk ---------------------------------------------------------------

    def disk_test(self, debug: Optional[bool] = None, size: int = 128 * _MB,
                  iterations: int = 10, duration_sec: Optional[float] = None,
                  path: Optional[str] = None, visualize: bool = False,
                  plot_type: str = 'window') -> Any:
        """
        Writes `size` bytes of random data to a temporary file, reads it back and checks
        it matches. Runs `iterations` times, or for `duration_sec` seconds if given.
        The file goes in `path` (default: the current directory) and is always deleted.

        Writes are flushed to the drive. On Linux and macOS reads bypass the OS cache;
        on Windows they may come from the cache (see `read_cache_bypassed`).
        """
        debug = self._resolve_debug(debug)
        _check_plot_type(plot_type)
        if size <= 0:
            raise ValueError("size must be positive")
        buf = bytearray(size)
        fd, filename = tempfile.mkstemp(prefix='stresstify-', suffix='.bin', dir=path or os.getcwd())
        os.close(fd)

        write_dict: Dict[int, float] = {}
        read_dict: Dict[int, float] = {}
        write_time_dict: Dict[int, float] = {}
        read_time_dict: Dict[int, float] = {}
        error_details: List[Dict[str, Any]] = []
        errors = 0
        io_failures_in_a_row = 0
        telemetry = _Telemetry()
        cache_bypassed = True
        start = time.perf_counter()
        i = 1
        try:
            while (i <= iterations) if duration_sec is None else (time.perf_counter() - start < duration_sec):
                # New data every run: if a write is lost, the stale data won't match.
                data = os.urandom(size)
                stage = 'write'
                try:
                    t = time.perf_counter()
                    with open(filename, 'wb', buffering=0) as f:
                        _bypass_cache(f)
                        _write_all(f, data)
                        cache_bypassed = _flush_to_disk(f) and cache_bypassed
                    write_time = max(time.perf_counter() - t, 1e-9)

                    stage = 'read'
                    t = time.perf_counter()
                    with open(filename, 'rb', buffering=0) as f:
                        _bypass_cache(f)
                        read = _read_all(f, buf)
                    read_time = max(time.perf_counter() - t, 1e-9)
                except OSError as exc:
                    if not _is_drive_error(exc):
                        raise   # disk full, no permission...: not the drive's fault
                    errors += 1
                    error_details.append({'run': i, 'stage': stage, 'error': str(exc)})
                    i += 1
                    io_failures_in_a_row += 1
                    if io_failures_in_a_row >= 3:
                        break
                    continue
                io_failures_in_a_row = 0

                if read != size or buf != data:
                    errors += 1
                    error_details.append({'run': i, 'stage': 'compare', 'error': 'data mismatch'})

                write_dict[i] = round(size / _MB / write_time, 2)
                read_dict[i] = round(size / _MB / read_time, 2)
                write_time_dict[i] = round(write_time, 4)
                read_time_dict[i] = round(read_time, 4)
                telemetry.sample(i)
                i += 1
        finally:
            try:
                os.remove(filename)
            except OSError:
                pass

        runs = i - 1
        reason = None if runs else 'no runs were made'
        status = _status(errors > 0, reason)
        if errors:
            # A fresh registry, so Python doesn't hide the warning as a repeat.
            frame = sys._getframe(1)
            warnings.warn_explicit(f"disk_test: {errors} of {runs} runs failed",
                                   RuntimeWarning, frame.f_code.co_filename, frame.f_lineno, registry={})

        if visualize:
            plot_metrics({'write_dict': write_dict, 'read_dict': read_dict, **telemetry.summary()},
                         title='Disk Test', plot_type=plot_type, x_label='Run')

        if not debug:
            return DiskResult((_mean(write_dict.values()), _mean(read_dict.values()),
                               _mean(write_time_dict.values())), status, errors)
        return {
            'average_write_speed_mb': _mean(write_dict.values()),
            'average_write_time_s': _mean(write_time_dict.values()),
            'average_read_speed_mb': _mean(read_dict.values()),
            'read_average_time_s': _mean(read_time_dict.values()),
            'write_dict': write_dict,
            'read_dict': read_dict,
            'write_time_dict': write_time_dict,
            'read_time_dict': read_time_dict,
            'errors': errors,
            'error_details': error_details,
            'stable': status == 'passed',
            'status': status,
            'inconclusive_reason': reason,
            'read_cache_bypassed': cache_bypassed,
            **telemetry.summary(),
        }

    def memory_test(self, debug: Optional[bool] = None, size: int = 128 * _MB) -> Any:
        """Deprecated name of disk_test(): despite the name, it has always tested the disk."""
        warnings.warn("memory_test() tests the disk and is deprecated, use disk_test()",
                      DeprecationWarning, stacklevel=2)
        debug = self._resolve_debug(debug)
        # 0.1.x returned the first run without debug and the average of 10 runs with it.
        return self.disk_test(debug=debug, size=size, iterations=10 if debug else 1)
