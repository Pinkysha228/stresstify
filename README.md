# Stresstify

Stresstify is a lightweight Python package for stress testing the **CPU**, **RAM** and **disk**, with telemetry (load, frequency, temperature, fans, power, throttling) and plots.

Unlike a plain load generator, every test **checks its results**. Unstable hardware (a bad overclock or undervolt, overheating, a failing RAM stick) doesn't just get hot, it starts getting answers wrong, and Stresstify catches that:

| Test | Load | How errors are detected |
|---|---|---|
| `cpu_hash_test()` | Chained hashing on every logical CPU | Each batch must give a digest computed in advance |
| `ram_test()` | Fills RAM with patterns | Every block is read back and compared, then rewritten inverted |
| `disk_test()` | Writes and reads a temporary file | Data read back must match what was written |

Works on **Windows, Linux and macOS**.

## Installation

```bash
pip install stresstify            # core: psutil, py-cpuinfo, plotext
pip install stresstify[gui]       # + matplotlib, for plot windows
pip install stresstify[legacy]    # + numpy, for the deprecated cpu_test()
pip install stresstify[all]       # everything
```

Without matplotlib, plots are drawn in the terminal.

## Quick start

```python
import stresstify

if __name__ == '__main__':      # required on Windows and macOS (see below)
    tester = stresstify.StressTest(debug=True)

    cpu = tester.cpu_hash_test(duration_sec=60)
    print(cpu['stable'], cpu['errors'], cpu['hashes_per_second'])

    ram = tester.ram_test(duration_sec=60)
    print(ram['stable'], ram['allocated_mb'])

    disk = tester.disk_test()
    print(disk['average_write_speed_mb'], disk['average_read_speed_mb'])
```

> **Windows and macOS:** the CPU tests start worker processes with `spawn`, which re-imports your script.
> Put the calls under `if __name__ == '__main__':`, or the script will start itself over and over.
> Linux doesn't need this.

`status` is `'passed'`, `'failed'` or `'inconclusive'` (the test couldn't check what it promises, e.g. no free RAM). `stable` is `True` only for `'passed'`.

`debug=True` (per call or in `StressTest(debug=True)`) returns full results with telemetry; without it you get a short summary.

---

## CPU: `cpu_hash_test()`

```python
tester.cpu_hash_test(duration_sec=60, cores=None, hash_algo='sha256', debug=None,
                     visualize=False, plot_type='window')
```

Starts one worker per logical CPU (`cores` to change that). On Windows and Linux each worker is pinned to its own core, so errors are reported **per core**. Each worker hashes a 64 KiB block 64 times in a chain, starting from a fixed seed, so the final digest is always the same. It's compared with a reference computed before the CPU heats up.

Summary keys: `duration_sec`, `hashes_per_second`, `average_cpu_load`, `average_temperature`, `max_temperature`, `errors`, `stable`, `status`.

With `debug=True` you also get:
* `errors_per_core`, `failed_cores`, `crashed_workers`: where it failed. A worker that crashes or hangs counts as a failure.
* `hash_rate_dict`: hashes per second over time. A falling rate under constant load means thermal throttling.
* `cores_used`, `hash_algorithm`, `total_hashes`
* telemetry: `average_cpu_freq`, `cpu_load_dict`, `cpu_load_per_core_dict`, `cpu_freq_dict`, `temperature_dict`, `ram_percent_dict`

## RAM: `ram_test()`

```python
tester.ram_test(size_mb=8, duration_sec=30, debug=None, visualize=False,
                plot_type='window', max_ram_percent=90.0)
```

Allocates `size_mb` blocks filled with a pseudo-random pattern until `max_ram_percent` of system memory is in use. The cap stops the OS from killing this or other programs for lack of memory. Until the time runs out, it then reads every block back, compares it with its pattern and rewrites it with the bitwise inverse, so each bit is tested as both 0 and 1. Every block is checked with both patterns, even if that takes longer than `duration_sec`. Blocks are locked in RAM as far as `ulimit -l` allows; if tested memory still ends up in swap (detected on Linux), the status is `inconclusive`.

Summary keys: `elapsed_time`, `ram_used` (`None` without debug), `errors`, `stable`, `status`.
With `debug=True`: `ram_used` (`{seconds: 'percent%'}`), `allocated_mb`, `passes` (including the final read-only check), `locked_mb`, `swapped_mb`, `inconclusive_reason`, `error_details`, plus telemetry.

## RAM speed: `ram_benchmark()`

```python
tester.ram_benchmark(size=128 * 1024 * 1024, iterations=5, duration_sec=None, debug=None)
```

Sequential write and read speed of RAM in MB/s. Returns `(write, read)`, or with `debug=True` a dict with `average_write_speed_mb`, `average_read_speed_mb`, `write_speed_dict`, `read_speed_dict` and telemetry.

## Disk: `disk_test()`

```python
tester.disk_test(debug=None, size=128 * 1024 * 1024, iterations=10, duration_sec=None, path=None,
                 visualize=False, plot_type='window')
```

Writes random data to a temporary file in `path` (default: the current directory), reads it back and checks it. The file is always deleted, even if the test fails. Writes are flushed to the drive. On Linux and macOS, reads bypass the OS cache, so the speeds are the drive's own. On Windows, reads may come from the cache, and `read_cache_bypassed` is `False`.

Returns `(average_write_speed_mb, average_read_speed_mb, average_write_time_s)`, or with `debug=True` a dict with those averages, per-run `write_dict`, `read_dict`, `write_time_dict`, `read_time_dict`, plus `errors`, `error_details`, `status`, `stable`, `inconclusive_reason` and `read_cache_bypassed`. The short tuple also has `.errors`, `.status` and `.stable`. A data mismatch or a drive I/O error counts as an error and also raises a `RuntimeWarning`; after three I/O errors in a row the test stops.

## System information

* `stresstify.cpu_info()`: name, physical and logical cores, frequencies, per-core load, temperature
* `stresstify.memory_info()`: total, used and free RAM in GB, percentage in use
* `stresstify.disk_info()`: size and usage of each partition
* `stresstify.get_fan_speeds()`: fan speeds in RPM, empty where unavailable
* `stresstify.get_cpu_temperature()`: average CPU temperature in °C, or `None` where unavailable (psutil reads sensors on Linux only)

## Plotting

```python
stresstify.plot(x, y, x_label='', y_label='', title='', plot_type='window', save_path=None)
```

```python
stresstify.plot_metrics(result, title='', plot_type='window', save_path=None, x_label='Time (s)', show=True)
```

`plot_metrics()` draws every metric of a `debug=True` result: hash rate or speed, load, temperature, fan RPM, frequency, throttling, power, RAM, and per-core load and frequency. Metrics the machine doesn't report are skipped: temperatures, fans, throttling and power are Linux only, and power (Intel RAPL) usually needs root. `visualize=True` draws the same plots.

`plot_type='window'` uses matplotlib, `'console'` draws in the terminal. Every test also takes `visualize=True` and `plot_type`.

---

## Upgrading from 0.1.x

Existing code keeps working:

* `memory_test()` still tests the **disk** (it always did, despite the name) and returns the same values. It is deprecated in favour of `disk_test()`.
* `cpu_test()` still works but is deprecated in favour of `cpu_hash_test()`, and now needs `pip install stresstify[legacy]`. It no longer runs more matrices at once than fit in free memory.
* `ram_test()` keeps its parameters and result keys and adds `errors` and `stable`. It now stops at `max_ram_percent` instead of running until the system is out of memory.
* `StressTest(debug=True)` now works, as the old README showed.
* numpy and matplotlib are no longer installed by default. Environments that already have them are unaffected.

## License

MIT
