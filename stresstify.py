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
import gc
import hashlib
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
    'StressTest', 'plot', 'cpu_info', 'memory_info', 'disk_info',
    'get_cpu_temperature', 'cpu_calculation',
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


class _Telemetry:
    """Collects CPU load, frequency, temperature and RAM usage samples."""

    def __init__(self):
        self.load: Dict[int, float] = {}
        self.per_core: Dict[int, List[float]] = {}
        self.freq: Dict[int, float] = {}
        self.temp: Dict[int, float] = {}
        self.ram: Dict[int, float] = {}
        psutil.cpu_percent(interval=None, percpu=True)  # first call only starts the counters

    def sample(self, key: int, interval: Optional[float] = None):
        per_core = psutil.cpu_percent(interval=interval, percpu=True)
        self.per_core[key] = per_core
        self.load[key] = _mean(per_core)
        freq = psutil.cpu_freq()
        self.freq[key] = round(freq.current, 2) if freq else 0.0
        temp = get_cpu_temperature()
        if temp is not None:
            self.temp[key] = temp
        self.ram[key] = psutil.virtual_memory().percent

    def summary(self) -> Dict[str, Any]:
        return {
            'average_cpu_load': _mean(self.load.values()),
            'average_cpu_freq': _mean(self.freq.values()),
            'average_temperature': _mean(self.temp.values()) if self.temp else None,
            'cpu_load_dict': self.load,
            'cpu_load_per_core_dict': self.per_core,
            'cpu_freq_dict': self.freq,
            'temperature_dict': self.temp,
            'ram_percent_dict': self.ram,
        }


# ---------------------------------------------------------------------------
# System information and plotting
# ---------------------------------------------------------------------------

def get_cpu_temperature() -> Optional[float]:
    """Average CPU temperature in °C, or None where psutil has no sensors (Windows, macOS)."""
    try:
        temps = psutil.sensors_temperatures() if hasattr(psutil, 'sensors_temperatures') else {}
    except Exception:
        return None
    if not temps:
        return None
    preferred = ('coretemp', 'k10temp', 'zenpower', 'cpu_thermal', 'cpu-thermal', 'soc_thermal', 'acpitz')
    names = [n for n in preferred if n in temps] + [n for n in temps if n not in preferred]
    for name in names:
        values = [e.current for e in temps[name] if e.current and e.current > 0]
        if values:
            return round(sum(values) / len(values), 1)
    return None


def plot(x: List[Union[int, float]], y: List[Union[int, float]], x_label: str = '',
         y_label: str = '', title: str = '', plot_type: str = 'window',
         save_path: Optional[str] = None):
    """
    Draws a line plot in a window (needs matplotlib: pip install stresstify[gui])
    or in the terminal. Falls back to the terminal if matplotlib is missing.
    """
    valid_types = ['console', 'window']
    if plot_type not in valid_types:
        raise ValueError(f"Invalid type '{plot_type}'. Possible types: {', '.join(valid_types)}")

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
                      x_label: str = 'Time (s)', y_label: str = 'CPU Load (%)',
                      title: str = 'CPU Hash Stress Test') -> Dict[str, Any]:
        """
        Loads every logical CPU with chained hashing and checks each result.

        Every worker repeats the same hash chain from a fixed seed, so each batch must
        produce the reference digest computed before the test, while the CPU was cool.
        A different digest means the CPU made a calculation error under load
        (unstable overclock or undervolt, overheating, weak power delivery).
        Workers are pinned one per core where the OS allows it (Windows, Linux),
        so errors are reported per core.
        """
        debug = self._resolve_debug(debug)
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
                hash_rate[second] = (now_done - done) * _HASH_ROUNDS
                done = now_done
                measured = time.perf_counter() - start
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

        if visualize and telemetry.load:
            plot(list(telemetry.load), list(telemetry.load.values()),
                 x_label=x_label, y_label=y_label, title=title, plot_type=plot_type)

        summary = telemetry.summary()
        result = {
            'duration_sec': round(measured, 2),
            'hashes_per_second': round(total_hashes / measured, 2),
            'average_cpu_load': summary['average_cpu_load'],
            'average_temperature': summary['average_temperature'],
            'errors': total_errors,
            'stable': total_errors == 0 and not crashed,
        }
        if not debug:
            return result
        result.update({
            'cores_used': workers,
            'hash_algorithm': hash_algo,
            'total_hashes': total_hashes,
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

        The cap keeps the OS from killing this or other programs for lack of memory.
        """
        debug = self._resolve_debug(debug)
        block_size = int(size_mb * _MB)
        # Pseudo-random data, so memory compression (macOS, zram) can't shrink it.
        # The second pattern is the bitwise inverse: every bit gets checked as 0 and as 1.
        pattern_a = hashlib.shake_256(_SEED).digest(block_size)
        patterns = (pattern_a, pattern_a.translate(_INVERT))

        blocks: List[bytearray] = []
        phases: List[int] = []
        ram_stats: Dict[float, str] = {}
        error_details: List[Dict[str, Any]] = []
        errors = 0
        passes = 0
        telemetry = _Telemetry()
        start = time.perf_counter()
        next_sample = 1.0
        second = 1

        def time_left() -> bool:
            nonlocal next_sample, second
            elapsed = time.perf_counter() - start
            if elapsed >= next_sample:
                telemetry.sample(second)
                ram_stats[round(elapsed, 2)] = f'{telemetry.ram[second]:.2f}%'
                second += 1
                next_sample += 1.0
            return elapsed < duration_sec

        def check_and_flip(index: int):
            nonlocal errors
            block = blocks[index]
            expected = patterns[phases[index]]
            if block != expected:
                errors += 1
                if len(error_details) < 10:
                    bad = sum(1 for got, want in zip(block, expected) if got != want)
                    error_details.append({'block': index, 'bad_bytes': bad,
                                          'time_s': round(time.perf_counter() - start, 2)})
            phases[index] ^= 1
            block[:] = patterns[phases[index]]

        try:
            # 1. Fill memory, alternating patterns between neighbouring blocks.
            while time_left() and psutil.virtual_memory().percent < max_ram_percent:
                block = bytearray(block_size)
                phase = len(blocks) % 2
                block[:] = patterns[phase]
                blocks.append(block)
                phases.append(phase)
        except MemoryError:
            pass

        # 2. Check and invert every block until the time is up.
        while blocks and time_left():
            for index in range(len(blocks)):
                check_and_flip(index)
                if not time_left():
                    break
            else:
                passes += 1
        # Always check everything at least once, even if filling took all the time.
        if blocks and passes == 0:
            for index in range(len(blocks)):
                check_and_flip(index)
            passes = 1

        elapsed_time = round(time.perf_counter() - start, 2)
        allocated_mb = round(len(blocks) * block_size / _MB, 2)
        del blocks
        gc.collect()

        if visualize and ram_stats:
            plot(list(ram_stats), [float(v.rstrip('%')) for v in ram_stats.values()],
                 x_label='Time (s)', y_label='RAM Usage (%)', title='RAM Stress Test',
                 plot_type=plot_type)

        result: Dict[str, Any] = {
            'elapsed_time': elapsed_time,
            'ram_used': ram_stats if debug else None,
            'errors': errors,
            'stable': errors == 0,
        }
        if debug:
            result.update({
                'allocated_mb': allocated_mb,
                'passes': passes,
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
        buf = bytearray(size)
        view = (ctypes.c_char * size).from_buffer(buf)
        address = ctypes.addressof(view)
        ctypes.memset(address, 1, size)   # touch every page once so the timings skip page faults

        writes: Dict[int, float] = {}
        reads: Dict[int, float] = {}
        telemetry = _Telemetry()
        start = time.perf_counter()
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
            telemetry.sample(i)
            i += 1

        del view, buf
        gc.collect()

        if visualize and reads:
            plot(list(reads), list(reads.values()), x_label='Iteration',
                 y_label='Read speed (MB/s)', title='RAM Benchmark', plot_type=plot_type)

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
                  path: Optional[str] = None) -> Any:
        """
        Writes `size` bytes of random data to a temporary file, reads it back and checks
        it matches. Runs `iterations` times, or for `duration_sec` seconds if given.
        The file goes in `path` (default: the current directory) and is always deleted.

        Writes are flushed to the drive. On Linux and macOS reads bypass the OS cache;
        on Windows they may come from the cache (see `read_cache_bypassed`).
        """
        debug = self._resolve_debug(debug)
        data = os.urandom(size)
        buf = bytearray(size)
        fd, filename = tempfile.mkstemp(prefix='stresstify-', suffix='.bin', dir=path or os.getcwd())
        os.close(fd)

        write_dict: Dict[int, float] = {}
        read_dict: Dict[int, float] = {}
        write_time_dict: Dict[int, float] = {}
        read_time_dict: Dict[int, float] = {}
        errors = 0
        cache_bypassed = True
        start = time.perf_counter()
        i = 1
        try:
            while (i <= iterations) if duration_sec is None else (time.perf_counter() - start < duration_sec):
                t = time.perf_counter()
                with open(filename, 'wb', buffering=0) as f:
                    _bypass_cache(f)
                    _write_all(f, data)
                    cache_bypassed = _flush_to_disk(f) and cache_bypassed
                write_time = max(time.perf_counter() - t, 1e-9)

                t = time.perf_counter()
                with open(filename, 'rb', buffering=0) as f:
                    _bypass_cache(f)
                    read = _read_all(f, buf)
                read_time = max(time.perf_counter() - t, 1e-9)

                if read != size or buf != data:
                    errors += 1

                write_dict[i] = round(size / _MB / write_time, 2)
                read_dict[i] = round(size / _MB / read_time, 2)
                write_time_dict[i] = round(write_time, 4)
                read_time_dict[i] = round(read_time, 4)
                i += 1
        finally:
            try:
                os.remove(filename)
            except OSError:
                pass

        if errors:
            warnings.warn(f"disk_test: data read back did not match in {errors} of {i - 1} runs",
                          RuntimeWarning, stacklevel=2)

        if not debug:
            return _mean(write_dict.values()), _mean(read_dict.values()), _mean(write_time_dict.values())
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
            'read_cache_bypassed': cache_bypassed,
        }

    def memory_test(self, debug: Optional[bool] = None, size: int = 128 * _MB) -> Any:
        """Deprecated name of disk_test(): despite the name, it has always tested the disk."""
        warnings.warn("memory_test() tests the disk and is deprecated, use disk_test()",
                      DeprecationWarning, stacklevel=2)
        debug = self._resolve_debug(debug)
        # 0.1.x returned the first run without debug and the average of 10 runs with it.
        return self.disk_test(debug=debug, size=size, iterations=10 if debug else 1)
