import hashlib
import os
import sys
import time
import warnings
import gc
from threading import Thread
import multiprocessing
from typing import List, Dict, Any, Tuple, Optional, Union

import psutil
import numpy as np
import cpuinfo
import plotext as plt
import matplotlib
import matplotlib.pyplot as mplt


def _get_multiprocessing_context():
    """
    Returns the appropriate multiprocessing context based on the operating system.
    Linux: uses 'fork' to avoid forkserver serialization issues in modern Python.
    Windows & macOS: uses standard multiprocessing context (spawn).
    """
    if sys.platform.startswith('linux') and hasattr(multiprocessing, 'get_context'):
        try:
            return multiprocessing.get_context('fork')
        except Exception:
            pass
    return multiprocessing


def _set_core_affinity(core_id: int):
    """
    Cross-platform CPU core affinity setter.
    Supports Windows and Linux via psutil and os.
    Gracefully falls back on macOS and systems where affinity is unsupported.
    """
    try:
        p = psutil.Process()
        if hasattr(p, 'cpu_affinity'):
            p.cpu_affinity([core_id])
            return
    except Exception:
        pass

    try:
        if hasattr(os, 'sched_setaffinity'):
            os.sched_setaffinity(0, {core_id})
    except Exception:
        pass


def get_cpu_temperature() -> Optional[float]:
    """
    Safely retrieves the current average CPU temperature in Celsius across supported platforms.
    Returns None if temperature sensors are unavailable or unsupported (e.g. standard Windows/macOS).
    """
    try:
        if hasattr(psutil, 'sensors_temperatures'):
            temps = psutil.sensors_temperatures()
            if temps:
                for name in ('coretemp', 'k10temp', 'cpu_thermal', 'cpu-thermal', 'soc_thermal', 'acpitz', 'zenpower'):
                    if name in temps and temps[name]:
                        vals = [entry.current for entry in temps[name] if entry.current is not None and entry.current > 0]
                        if vals:
                            return round(sum(vals) / len(vals), 1)

                for name, entries in temps.items():
                    vals = [e.current for e in entries if e.current is not None and e.current > 0]
                    if vals:
                        return round(sum(vals) / len(vals), 1)
    except Exception:
        pass
    return None


def plot(x: List[Union[int, float]], y: List[Union[int, float]],
         x_label: str = '', y_label: str = '', title: str = '',
         plot_type: str = 'window', save_path: Optional[str] = None, **kwargs):
    """
    Renders a 2D line plot either in an accurate graphical Matplotlib window or directly in the console.
    Cross-platform: auto-selects best GUI backend (Qt on Windows/Linux, Cocoa/macOS on Mac, or Tk).
    Supports 'window', 'matplotlib', and 'console'.
    Also supports both `plot_type` and legacy `type` arguments for 100% backward compatibility.
    """
    if 'type' in kwargs:
        plot_type = kwargs['type']

    valid_types = ['console', 'window', 'matplotlib']
    if plot_type not in valid_types:
        raise ValueError(f"Invalid type '{plot_type}'. Possible types: {', '.join(valid_types)}")

    if plot_type in ('window', 'matplotlib'):
        try:
            fig, ax = mplt.subplots(figsize=(10, 5))
            ax.plot(x, y, color='#1f77b4', marker='o', linewidth=2, markersize=5)
            if x_label:
                ax.set_xlabel(x_label, fontsize=12)
            if y_label:
                ax.set_ylabel(y_label, fontsize=12)
            if title:
                ax.set_title(title, fontsize=14, fontweight='bold')
            ax.grid(True, linestyle='--', alpha=0.6)
            mplt.tight_layout()

            if save_path:
                fig.savefig(save_path, dpi=150)
                print(f"[График]: Сохранён в {save_path}")

            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                mplt.show()
            return
        except Exception as exc:
            warnings.warn(f"Failed to display GUI window plot ({exc}). Falling back to console plot.", UserWarning)
            plot_type = 'console'

    if plot_type == 'console':
        if hasattr(plt, 'clf'):
            plt.clf()
        plt.plot(x, y, marker='*', color='red')
        if x_label:
            plt.xlabel(x_label)
        if y_label:
            plt.ylabel(y_label)
        if title:
            plt.title(title)
        plt.show()


def cpu_info() -> Dict[str, Any]:
    """Returns detailed hardware and status information about the CPU."""
    info = {}
    cpu_name = cpuinfo.get_cpu_info()
    info['cpu_name'] = cpu_name.get('brand_raw', 'Unknown CPU')
    info["physical_cores"] = psutil.cpu_count(logical=False)
    info["logical_cores"] = psutil.cpu_count(logical=True)
    freq = psutil.cpu_freq()
    info["max_frequency"] = freq.max if freq else None
    info["min_frequency"] = freq.min if freq else None
    info["current_frequency"] = freq.current if freq else None
    info["cpu_percent"] = psutil.cpu_percent(interval=1, percpu=True)
    temp = get_cpu_temperature()
    if temp is not None:
        info["temperature_celsius"] = temp

    return info


def memory_info() -> Dict[str, Any]:
    """Returns information about total, used, and free system RAM."""
    vm = psutil.virtual_memory()
    info = {
        'Total_GB': vm.total / (1024 ** 3),
        'Used_GB': vm.used / (1024 ** 3),
        'Free_GB': vm.free / (1024 ** 3),
        'Percent': vm.percent
    }
    return info


def disk_info() -> Dict[str, Dict[str, Any]]:
    """Returns partition and storage capacity information for all mounted disks across Windows, Linux, and macOS."""
    disk_info_dict = {}
    disk_partitions = psutil.disk_partitions()
    for partition in disk_partitions:
        partition_info = {}
        try:
            usage = psutil.disk_usage(partition.mountpoint)
            partition_info['mountpoint'] = partition.mountpoint
            partition_info['total_size_GB'] = round(usage.total / (1024 ** 3), 2)
            partition_info['used_size_GB'] = round(usage.used / (1024 ** 3), 2)
            partition_info['free_size_GB'] = round(usage.free / (1024 ** 3), 2)
            partition_info['usage_percent'] = usage.percent
            disk_info_dict[partition.device] = partition_info
        except (PermissionError, OSError):
            continue
    return disk_info_dict


def cpu_calculation(i, size=5000, max_retries=3):
    """
    Legacy worker function for matrix multiplication CPU stress testing.
    Kept for backward compatibility.
    """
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

            del result_holder["result"]
            gc.collect()

            return i, elapsed_time, cpu_load_samples, cpu_freq_samples
        except MemoryError:
            time.sleep(0.5)
            continue
    return i, None, None, None


def _heavy_hash_worker(duration_sec: float, core_id: int, hash_algo: str, counter, batch_size: int = 25000):
    """
    High-performance, zero-contention CPU burn worker.
    Cross-platform: uses _set_core_affinity to pin to core on Windows and Linux,
    and runs tight cryptographic hashing to lock 100% CPU capacity.
    """
    _set_core_affinity(core_id)

    t_end = time.time() + duration_sec
    hasher_factory = getattr(hashlib, hash_algo, hashlib.sha256)
    data = os.urandom(64)
    local_ops = 0

    while time.time() < t_end:
        for _ in range(batch_size):
            data = hasher_factory(data).digest()
        local_ops += batch_size

    if local_ops > 0:
        with counter.get_lock():
            counter.value += local_ops


def _aggressive_ram_proc(duration_sec: float, core_id: int, size_bytes: int):
    """
    Multiprocessing worker for ram_test.
    Pins to dedicated core (Windows/Linux) and executes vectorized float32 SIMD ops,
    saturating memory bus, CPU cache, and 100% of the core without GIL bottlenecks.
    """
    _set_core_affinity(core_id)

    t_end = time.time() + duration_sec
    elements = max(int(size_bytes // 4), 262144)
    try:
        data = np.ones(elements, dtype=np.float32)
    except MemoryError:
        data = np.ones(262144, dtype=np.float32)

    while time.time() < t_end:
        data *= 1.00001
        data += 0.00001


class StressTest:
    """
    StressTest provides methods to stress test and benchmark CPU, RAM, and Disk
    with real-time hardware telemetry and visualization.
    Fully cross-platform: Windows, Linux, macOS.
    """

    def __init__(self, debug: bool = False):
        """
        Initializes the StressTest instance.
        Allows configuring the default debug mode (compatible with `StressTest(debug=True)`).
        """
        self.default_debug = debug

    def _resolve_debug(self, debug: Optional[bool]) -> bool:
        return self.default_debug if debug is None else debug

    def ram_test(self, size_mb: int = 32, duration_sec: int = 60, debug: Optional[bool] = None,
                 visualize: bool = False, plot_type: str = 'window',
                 max_ram_percent: float = 90.0, **kwargs) -> Dict[str, Any]:
        """
        Extreme RAM & Memory Controller stress test.
        Cross-platform support for Windows, Linux, and macOS:
        1. Allocates RAM across ALL CPU cores up to `max_ram_percent`.
        2. Pins worker processes to EVERY logical thread with CPU affinity (Windows/Linux),
           hammering memory throughput and pinning all CPU cores to 100.0%.
        3. Measures RAM usage, CPU load, CPU frequency, and temperature every second.
        """
        if 'size' in kwargs and kwargs['size'] is not None:
            size_mb = kwargs['size']
        if 'type' in kwargs:
            plot_type = kwargs['type']

        debug = self._resolve_debug(debug)
        ctx = _get_multiprocessing_context()
        cores = psutil.cpu_count(logical=True) or multiprocessing.cpu_count() or 4

        vm = psutil.virtual_memory()
        target_bytes = vm.total * (max_ram_percent / 100.0)
        needed_bytes = max(100 * 1024 * 1024, int(target_bytes - vm.used))
        per_proc_bytes = needed_bytes // (cores * 2)

        processes = []
        for core_id in range(cores):
            for _ in range(2):
                p = ctx.Process(
                    target=_aggressive_ram_proc,
                    args=(duration_sec + 2.0, core_id, per_proc_bytes)
                )
                p.daemon = True
                processes.append(p)
                p.start()

        ram_stats = {}
        cpu_load_stats = {}
        cpu_freq_stats = {}
        temp_stats = {}

        start_time = time.time()
        second = 1
        psutil.cpu_percent(interval=None)

        try:
            while time.time() - start_time < duration_sec:
                cpu_p = psutil.cpu_percent(interval=1.0)
                mem_p = psutil.virtual_memory().percent

                cpu_load_stats[second] = cpu_p
                ram_stats[second] = f'{mem_p:.2f}%'

                freq = psutil.cpu_freq()
                cpu_freq_stats[second] = freq.current if freq else 0.0

                temp = get_cpu_temperature()
                if temp is not None:
                    temp_stats[second] = temp

                second += 1
        finally:
            for p in processes:
                p.join(timeout=1.0)
                if p.is_alive():
                    p.terminate()
            gc.collect()

        elapsed_time = round(time.time() - start_time, 2)

        if visualize and ram_stats:
            x_vals = list(ram_stats.keys())
            y_vals = [float(v.rstrip('%')) for v in ram_stats.values()]
            plot(x_vals, y_vals, x_label='Time (s)', y_label='RAM Usage (%)',
                 title='RAM Stress Test', plot_type=plot_type)

        if debug:
            result = {
                'elapsed_time': elapsed_time,
                'ram_used': ram_stats,
                'cpu_load_dict': cpu_load_stats,
                'cpu_freq_dict': cpu_freq_stats,
                'temperature_dict': temp_stats
            }
            return result

        return {'elapsed_time': elapsed_time, 'ram_used': None}

    def memory_test(self, debug: Optional[bool] = None, size: int = 128 * 1024 ** 2,
                    iterations: int = 5, duration_sec: Optional[int] = None,
                    visualize: bool = False, plot_type: str = 'window',
                    test_disk: bool = False, **kwargs) -> Any:
        """
        Benchmarks real RAM read/write throughput and latency while monitoring CPU and frequency.
        Cross-platform across Windows, Linux, and macOS.
        """
        if 'type' in kwargs:
            plot_type = kwargs['type']

        if test_disk:
            return self.disk_test(debug=debug, size=size, iterations=iterations,
                                  duration_sec=duration_sec, visualize=visualize,
                                  plot_type=plot_type, **kwargs)

        debug = self._resolve_debug(debug)
        write_speeds = {}
        read_speeds = {}
        cpu_loads = {}
        cpu_freqs = {}
        ram_percents = {}
        temps = {}

        chunk_bytes = int(size)
        num_elements = chunk_bytes // 8

        start_benchmark_time = time.time()
        i = 1

        while True:
            if duration_sec is not None:
                if time.time() - start_benchmark_time >= duration_sec:
                    break
            else:
                if i > iterations:
                    break

            # 1. RAM Sequential Write Test
            t0 = time.perf_counter()
            arr = np.ones(num_elements, dtype=np.float64)
            arr *= 2.5
            write_time = max(time.perf_counter() - t0, 1e-6)
            write_speed_mb = round((chunk_bytes / (1024 * 1024)) / write_time, 2)
            write_speeds[i] = write_speed_mb

            # 2. RAM Sequential Read Test
            t1 = time.perf_counter()
            _ = float(np.sum(arr))
            read_time = max(time.perf_counter() - t1, 1e-6)
            read_speed_mb = round((chunk_bytes / (1024 * 1024)) / read_time, 2)
            read_speeds[i] = read_speed_mb

            del arr
            gc.collect()

            cpu_p = psutil.cpu_percent(interval=None)
            cpu_loads[i] = cpu_p

            freq = psutil.cpu_freq()
            cpu_freqs[i] = freq.current if freq else 0.0

            ram_p = psutil.virtual_memory().percent
            ram_percents[i] = ram_p

            temp = get_cpu_temperature()
            if temp is not None:
                temps[i] = temp

            i += 1

        avg_write_speed = round(sum(write_speeds.values()) / len(write_speeds), 2) if write_speeds else 0.0
        avg_read_speed = round(sum(read_speeds.values()) / len(read_speeds), 2) if read_speeds else 0.0
        avg_cpu_load = round(sum(cpu_loads.values()) / len(cpu_loads), 2) if cpu_loads else 0.0
        avg_cpu_freq = round(sum(cpu_freqs.values()) / len(cpu_freqs), 2) if cpu_freqs else 0.0

        if visualize and cpu_loads:
            x_vals = list(cpu_loads.keys())
            y_vals = list(cpu_loads.values())
            plot(x_vals, y_vals, x_label='Iteration', y_label='CPU Load (%)',
                 title='RAM Benchmark - CPU Load', plot_type=plot_type)

        if debug:
            return {
                'average_write_speed_mb': avg_write_speed,
                'average_read_speed_mb': avg_read_speed,
                'write_speed_dict': write_speeds,
                'read_speed_dict': read_speeds,
                'average_cpu_load': avg_cpu_load,
                'average_cpu_freq': avg_cpu_freq,
                'cpu_load_dict': cpu_loads,
                'cpu_freq_dict': cpu_freqs,
                'ram_used_dict': ram_percents,
                'temperature_dict': temps
            }
        else:
            return avg_write_speed, avg_read_speed, round(sum(cpu_loads.values()) / len(cpu_loads), 2)

    def disk_test(self, debug: Optional[bool] = None, size: int = 128 * 1024 ** 2,
                  iterations: int = 10, duration_sec: Optional[int] = None, **kwargs) -> Any:
        """
        Tests disk write and read speeds by repeatedly writing and reading a binary file.
        Fully compatible across Windows, Linux, and macOS with robust file unlock handling.
        """
        debug = self._resolve_debug(debug)
        filename = 'testfile.bin'

        write_time_dict = {}
        read_time_dict = {}
        write_dict = {}
        read_dict = {}

        data = os.urandom(size)
        start_benchmark_time = time.time()
        i = 1

        try:
            while True:
                if duration_sec is not None:
                    if time.time() - start_benchmark_time >= duration_sec:
                        break
                else:
                    if i > iterations:
                        break

                start_time = time.time()
                with open(filename, 'wb') as file:
                    file.write(data)
                elapsed_time = round(time.time() - start_time, 2)

                start_time = time.time()
                with open(filename, 'rb') as file:
                    _ = file.read()
                elapsed_time2 = round(time.time() - start_time, 2)

                for _ in range(5):
                    try:
                        if os.path.exists(filename):
                            os.remove(filename)
                        break
                    except PermissionError:
                        time.sleep(0.1)

                write_speed_mb = round((size / (1024 * 1024)) / max(elapsed_time, 0.001), 2)
                read_speed_mb = round((size / (1024 * 1024)) / max(elapsed_time2, 0.001), 2)

                write_time_dict[i] = elapsed_time
                read_time_dict[i] = elapsed_time2
                write_dict[i] = write_speed_mb
                read_dict[i] = read_speed_mb

                if not debug and duration_sec is None:
                    return write_speed_mb, read_speed_mb, elapsed_time

                i += 1
        finally:
            if os.path.exists(filename):
                try:
                    os.remove(filename)
                except Exception:
                    pass

        if debug:
            average_write_speed = round(sum(write_dict.values()) / len(write_dict), 2) if write_dict else 0.0
            write_average_time = round(sum(write_time_dict.values()) / len(write_time_dict), 2) if write_time_dict else 0.0
            average_read_speed = round(sum(read_dict.values()) / len(read_dict), 2) if read_dict else 0.0
            read_average_time = round(sum(read_time_dict.values()) / len(read_time_dict), 2) if read_time_dict else 0.0

            return {
                'average_write_speed_mb': average_write_speed,
                'average_write_time_s': write_average_time,
                'average_read_speed_mb': average_read_speed,
                'read_average_time_s': read_average_time,
                'write_dict': write_dict,
                'read_dict': read_dict,
                'write_time_dict': write_time_dict,
                'read_time_dict': read_time_dict
            }
        else:
            avg_write = round(sum(write_dict.values()) / len(write_dict), 2) if write_dict else 0.0
            avg_read = round(sum(read_dict.values()) / len(read_dict), 2) if read_dict else 0.0
            avg_time = round(sum(write_time_dict.values()) / len(write_time_dict), 2) if write_time_dict else 0.0
            return avg_write, avg_read, avg_time

    def cpu_test(self, size: int = 11585, iterations: int = 11, debug: Optional[bool] = None,
                 visualize: bool = False, x_label: str = '', y_label: str = '',
                 title: str = '', plot_type: str = 'window', **kwargs) -> Any:
        """
        Deprecated legacy CPU test utilizing matrix multiplication.
        Kept to maintain strict backward compatibility. Use cpu_hash_test() instead.
        """
        warnings.warn(
            "cpu_test() is deprecated and may cause high memory overhead; please use cpu_hash_test() instead.",
            DeprecationWarning,
            stacklevel=2
        )
        if 'type' in kwargs:
            plot_type = kwargs['type']

        debug = self._resolve_debug(debug)
        start_cpu_load = psutil.cpu_percent(interval=1)
        freq = psutil.cpu_freq()
        start_cpu_freq = freq.current if freq else 0.0

        cpu_load_dict = {'start': start_cpu_load}
        cpu_freq_dict = {'start': start_cpu_freq}
        time_dict = {}

        with multiprocessing.Pool(processes=multiprocessing.cpu_count()) as pool:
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

        if debug:
            valid_cpu_loads = [sum(loads) / len(loads) for loads in cpu_load_dict.values() if isinstance(loads, list)]
            valid_cpu_freqs = [sum(freqs) / len(freqs) for freqs in cpu_freq_dict.values() if isinstance(freqs, list)]
            valid_times = [t for t in time_dict.values() if t is not None]

            average_cpu_load = round(sum(valid_cpu_loads) / len(valid_cpu_loads), 2) if valid_cpu_loads else 0
            average_cpu_freq = round(sum(valid_cpu_freqs) / len(valid_cpu_freqs), 2) if valid_cpu_freqs else 0
            average_time = round(sum(valid_times) / len(valid_times), 2) if valid_times else 0

            cpu_full_dict = {
                'average_cpu_load': average_cpu_load,
                'average_cpu_freq': average_cpu_freq,
                'average_time': average_time,
                'cpu_load_dict': cpu_load_dict,
                'cpu_freq_dict': cpu_freq_dict,
                'time_dict': time_dict
            }
            if visualize and 1 in cpu_load_dict and isinstance(cpu_load_dict[1], list):
                x = list(range(1, len(cpu_load_dict[1]) + 1))
                y = cpu_load_dict[1]
                plot(x, y, title=title, x_label=x_label, y_label=y_label, plot_type=plot_type)

            return cpu_full_dict
        else:
            return results[0][1] if results and results[0][1] is not None else 0

    def cpu_hash_test(self, duration_sec: int = 60, cores: Optional[int] = None,
                      hash_algo: str = 'sha256', debug: Optional[bool] = None,
                      visualize: bool = False, plot_type: str = 'window',
                      x_label: str = 'Time (s)', y_label: str = 'CPU Load (%)',
                      title: str = 'CPU Hash Stress Test', **kwargs) -> Dict[str, Any]:
        """
        Extremely intensive multi-process CPU stress test.
        Cross-platform: Windows, Linux, macOS.
        Pins worker processes via CPU affinity across ALL logical threads (Windows/Linux)
        and saturates 100.0% of CPU capacity with cryptographic hashing.
        Monitors per-core loads, frequencies, and temperatures every second.
        """
        if 'type' in kwargs:
            plot_type = kwargs['type']

        debug = self._resolve_debug(debug)
        ctx = _get_multiprocessing_context()

        if cores is None:
            cores = psutil.cpu_count(logical=True) or multiprocessing.cpu_count() or 4

        counter = ctx.Value('Q', 0)
        processes = []

        # Launch 2 pinned workers per core to guarantee solid 100.0% load on every thread
        for core_id in range(cores):
            for _ in range(2):
                p = ctx.Process(
                    target=_heavy_hash_worker,
                    args=(duration_sec + 2.0, core_id, hash_algo, counter)
                )
                p.daemon = True
                processes.append(p)
                p.start()

        cpu_load_dict = {}
        cpu_freq_dict = {}
        temperature_dict = {}
        cpu_load_per_core_dict = {}

        start_time = time.time()
        second = 1

        psutil.cpu_percent(interval=None, percpu=True)

        try:
            while time.time() - start_time < duration_sec:
                per_core = psutil.cpu_percent(interval=1.0, percpu=True)
                avg_load = round(sum(per_core) / len(per_core), 2) if per_core else 0.0

                cpu_load_dict[second] = avg_load
                cpu_load_per_core_dict[second] = per_core

                freq = psutil.cpu_freq()
                cpu_freq_dict[second] = round(freq.current, 2) if freq else 0.0

                temp = get_cpu_temperature()
                if temp is not None:
                    temperature_dict[second] = temp

                second += 1
        finally:
            for p in processes:
                p.join(timeout=2)
                if p.is_alive():
                    p.terminate()

        actual_duration = max(round(time.time() - start_time, 2), 0.001)
        total_hashes = counter.value
        hashes_per_second = round(total_hashes / actual_duration, 2)

        valid_loads = list(cpu_load_dict.values())
        avg_cpu_load = round(sum(valid_loads) / len(valid_loads), 2) if valid_loads else 0.0

        valid_freqs = list(cpu_freq_dict.values())
        avg_cpu_freq = round(sum(valid_freqs) / len(valid_freqs), 2) if valid_freqs else 0.0

        valid_temps = list(temperature_dict.values())
        avg_temp = round(sum(valid_temps) / len(valid_temps), 2) if valid_temps else None

        if visualize and cpu_load_dict:
            x_vals = list(cpu_load_dict.keys())
            y_vals = list(cpu_load_dict.values())
            plot(x_vals, y_vals, x_label=x_label, y_label=y_label,
                 title=title, plot_type=plot_type)

        result = {
            'duration_sec': actual_duration,
            'cores_used': cores,
            'hash_algorithm': hash_algo,
            'total_hashes': total_hashes,
            'hashes_per_second': hashes_per_second,
            'average_cpu_load': avg_cpu_load,
            'average_cpu_freq': avg_cpu_freq,
            'average_temperature': avg_temp,
            'cpu_load_dict': cpu_load_dict,
            'cpu_load_per_core_dict': cpu_load_per_core_dict,
            'cpu_freq_dict': cpu_freq_dict,
            'temperature_dict': temperature_dict
        }

        if debug:
            return result

        return {
            'duration_sec': actual_duration,
            'hashes_per_second': hashes_per_second,
            'average_cpu_load': avg_cpu_load,
            'average_temperature': avg_temp
        }
