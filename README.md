# Stresstify

Stress testing of the **CPU**, **RAM** and **disk** for Python that **checks its results**. Unstable hardware (a bad overclock or undervolt, overheating, a failing RAM stick) doesn't just get hot, it starts getting answers wrong, and Stresstify catches that.

| Test | Load | How errors are detected |
|---|---|---|
| `cpu_hash_test()` | Chained hashing on every logical CPU | Each batch must give a digest computed in advance |
| `ram_test()` | Fills RAM with patterns | Every block is read back and compared as both 0 and 1 |
| `disk_test()` | Writes and reads a temporary file | Data read back must match what was written |
| `ram_benchmark()` | Sequential write and read | Speed only |

The module **only returns data**. It never prints, warns or draws, and every result can go straight to `json.dumps()`. For plots see `examples/plots.py`.

## Installation

From a copy of the repository:

```bash
pip install .              # psutil and py-cpuinfo
pip install ".[plots]"     # + matplotlib and plotext, for main.py and examples/plots.py
```

## Quick start

```python
import stresstify

if __name__ == '__main__':      # required on Windows and macOS for cpu_hash_test()
    cpu = stresstify.cpu_hash_test(duration_sec=60)
    print(cpu['status'], cpu['hashes_per_second'], cpu['summary']['cpu_temp_max_c'])
```

The tests are also available as methods of `stresstify.StressTest()`. `python main.py` runs everything, draws plots and saves the results.

## Results

Every test returns a dict with:

| Key | Meaning |
|---|---|
| `status` | `'passed'`, `'failed'` or `'inconclusive'` (the test couldn't check what it promises) |
| `stable` | `True` only for `'passed'` |
| `inconclusive_reason` | why, or `None`; set even if errors were found too |
| `error_count`, `errors` | how many errors, and their details (RAM keeps the first 10) |
| `warnings` | what limits the test on this system, as text |
| `interrupted` | `True` if the test was ended by Ctrl+C |
| `duration_sec` | real duration |
| `summary` | averages: load, frequency, temperature (and its maximum), throttling, power, fans |
| `series` | all samples as columns of equal length, by `time_s` |
| `unavailable` | metrics this system doesn't provide; they are `None` in `series` |

**Ctrl+C** during a test doesn't raise `KeyboardInterrupt`: the test stops and returns what it has. Its status is `'failed'` if errors were already found, otherwise `'inconclusive'`. If you run several tests in a row, check `interrupted` to stop. During preparation and cleanup (starting workers, or a second Ctrl+C) `KeyboardInterrupt` is raised as usual.

`series` has `time_s`, `cpu_load_percent`, `cpu_load_per_core`, `cpu_freq_mhz`, `cpu_freq_per_core`, `cpu_temp_c`, `cpu_temp_max_c`, `drive_temp_c`, `throttled_percent`, `cpu_power_w`, `ram_percent` and `fans_rpm` (a dict of columns by fan name).

### `cpu_hash_test(duration_sec=60, cores=None, hash_algo='sha256')`

Adds `hashes_per_second`, `total_hashes`, `hash_algorithm`, `workers` (core, batches, errors and crash of each), `failed_cores`, `crashed_workers`, and the series `hashes_per_second`. The test ends early if a worker crashes.

### `ram_test(size_mb=8, duration_sec=30, max_ram_percent=90.0)`

Adds `allocated_mb`, `locked_mb`, `swapped_mb`, `passes` (with the final read), and the series `throughput_mb_s`. May run longer than `duration_sec`, because every block is always checked with both patterns. It may push other programs into swap.

### `ram_benchmark(size=128 MiB, iterations=5, duration_sec=None)`

Adds `write_mb_s`, `read_mb_s` and `runs`.

### `disk_test(size=128 MiB, iterations=10, duration_sec=None, path=None)`

Adds `write_mb_s`, `read_mb_s`, `read_cache_bypassed` and `runs`. The file goes in `path` (default: the current directory) and is always deleted. Drive I/O errors are counted; a full disk or missing permissions raise `OSError`.

### System information

`cpu_info()`, `memory_info()`, `disk_info()` (by mountpoint), `get_cpu_temperature()`, `get_fan_speeds()`.

## Systems

| | Linux | Windows | macOS |
|---|---|---|---|
| All tests, load, RAM usage | yes | yes | yes |
| CPU frequency | yes | often nominal | not on every Mac |
| Workers pinned to cores | yes | yes | no |
| Disk reads past the OS cache | yes | yes | yes |
| Memory locked out of swap | up to `ulimit -l` | yes | up to `ulimit -l` |
| Swapping detected | yes | no | no |
| Temperatures, fans | yes | no | no |
| Throttling | Intel | no | no |
| CPU power | Intel, usually needs root | no | no |

## License

MIT
