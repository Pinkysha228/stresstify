# Stresstify

Stresstify is a Python package designed for comprehensive benchmarking, stress testing, and real-time hardware telemetry of **CPU**, **RAM**, and **Disk**. It provides tools to saturate all processor threads at 100%, monitor per-second system metrics (frequencies, loads, temperatures), and visualize test results via console or interactive GUI windows (Matplotlib / Qt).

## Installation

```bash
pip install stresstify
```

To install directly from local repository:
```bash
pip install .
```

---

## Quick Start

```python
import stresstify

# Gather system hardware info
print(stresstify.cpu_info())
print(stresstify.memory_info())
print(stresstify.disk_info())

# Initialize stress tester
tester = stresstify.StressTest(debug=True)

# 1. 100% CPU Hash Stress Test (Sha-256 on all logical cores)
cpu_results = tester.cpu_hash_test(duration_sec=60)
print(f"Hashes per second: {cpu_results['hashes_per_second']:,}")
print(f"Average CPU Load: {cpu_results['average_cpu_load']}%")

# 2. RAM Stress Test (fills RAM to 90% and continuously mutates memory across all cores)
ram_results = tester.ram_test(duration_sec=60, max_ram_percent=90.0)

# 3. Memory Speed Benchmark (Sequential Read / Write speed in MB/s)
mem_results = tester.memory_test(duration_sec=60)
print(f"Read Speed: {mem_results['average_read_speed_mb']} MB/s")
print(f"Write Speed: {mem_results['average_write_speed_mb']} MB/s")

# 4. Disk Speed Test (Sequential Read / Write speed in MB/s)
disk_results = tester.disk_test(duration_sec=60)
```

---

## Features & Methods

### 1. CPU Hash Stress Test (`cpu_hash_test`)
The `cpu_hash_test()` method pins worker processes directly to **every logical core/thread** via CPU affinity, eliminating scheduling latency and locking all cores at **100.0% utilization**. It computes millions of cryptographic hashes per second (default `sha256`) and collects per-second telemetry:
* `total_hashes`: Total count of calculated hashes.
* `hashes_per_second`: Throughput in hashes per second.
* `average_cpu_load`: Average total CPU load across all cores.
* `average_cpu_freq`: Average CPU frequency in MHz.
* `average_temperature`: Average CPU core temperature in °C (if hardware sensors available).
* `cpu_load_per_core_dict`: Dictionary containing per-second load for every individual core/thread.
* `cpu_load_dict`: Per-second average CPU load.
* `cpu_freq_dict`: Per-second CPU clock speed.
* `temperature_dict`: Per-second thermal readings.

```python
import stresstify

if __name__ == '__main__':
    tester = stresstify.StressTest(debug=True)
    res = tester.cpu_hash_test(duration_sec=30, hash_algo='sha256')
    print(res)
```

---

### 2. RAM Stress Test (`ram_test`)
The `ram_test()` method allocates memory up to `max_ram_percent` (default `90.0%`) and holds it for `duration_sec`. It uses aggressive multiprocessing SIMD churning across all cores to keep cache lines and memory bus continuously saturated (95-100% CPU load alongside RAM fill).

Parameters:
* `duration_sec`: Duration of stress test in seconds (default `60`).
* `max_ram_percent`: Maximum percentage threshold of total system RAM to allocate safely (default `90.0`).
* `size_mb`: Size of memory chunks allocated per step (default `32`).
* `visualize`: Whether to automatically plot RAM usage graph (default `False`).

```python
import stresstify

tester = stresstify.StressTest(debug=True)
res = tester.ram_test(duration_sec=30, max_ram_percent=85.0)
print(res)
```

---

### 3. RAM Benchmark (`memory_test`)
The `memory_test()` method measures true memory bandwidth (read and write throughput in MB/s):
* `average_write_speed_mb`: Average sequential RAM write speed in MB/s.
* `average_read_speed_mb`: Average sequential RAM read speed in MB/s.
* `cpu_load_dict`: CPU load during each benchmark iteration.
* `ram_used_dict`: System RAM usage percentage during each iteration.

*(Note: for backward compatibility, `memory_test(test_disk=True)` redirects to the legacy disk test).*

```python
import stresstify

tester = stresstify.StressTest(debug=True)
res = tester.memory_test(size=128 * 1024 * 1024, duration_sec=30)
print(f"Read: {res['average_read_speed_mb']} MB/s, Write: {res['average_write_speed_mb']} MB/s")
```

---

### 4. Disk Speed Test (`disk_test`)
Tests continuous disk I/O performance by writing and reading temporary files.
* `average_write_speed_mb`: Average write speed to disk (MB/s).
* `average_read_speed_mb`: Average read speed from disk (MB/s).
* `write_dict` & `read_dict`: Speeds recorded per iteration.

```python
import stresstify

tester = stresstify.StressTest(debug=True)
res = tester.disk_test(size=128 * 1024 * 1024, duration_sec=30)
print(f"Disk Write: {res['average_write_speed_mb']} MB/s, Disk Read: {res['average_read_speed_mb']} MB/s")
```

---

### 5. Hardware Info Functions

* `stresstify.cpu_info()`: Detailed CPU information (brand, physical cores, logical cores, frequencies, per-core load, temperature).
* `stresstify.memory_info()`: Total, used, and free RAM in GB and percentage.
* `stresstify.disk_info()`: Mountpoints, total size, used size, free size, and percentage for each partition.
* `stresstify.get_cpu_temperature()`: Reads average CPU temperature in °C across common Linux/Unix thermal zones.

---

### 6. Plotting (`stresstify.plot`)
Generates 2D line graphs in console or interactive GUI window:
* `plot_type`: `'window'` (Matplotlib GUI window) or `'console'` (terminal ASCII plot via plotext).
* `save_path`: Optional path to save high-resolution PNG image directly to disk.

```python
import stresstify

x = [1, 2, 3, 4, 5]
y = [100.0, 100.0, 100.0, 100.0, 100.0]
stresstify.plot(x, y, x_label='Time (s)', y_label='CPU Load (%)', title='CPU Stress', plot_type='window')
```

---

### 7. Backward Compatibility
All legacy function signatures, dictionary keys, and methods from `v0.1.2` (`cpu_test()`, `cpu_calculation()`, `type='window'`, etc.) remain 100% functional to ensure that existing scripts and dependent code continue to work seamlessly.

---

### License
MIT License
