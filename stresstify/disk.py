import os
import tempfile
import time
from typing import Any, Dict, List, Optional

from . import platforms
from ._common import MB, check_duration, make_result, mean
from .telemetry import Telemetry


def disk_test(size: int = 128 * MB, iterations: int = 10, duration_sec: Optional[float] = None,
              path: Optional[str] = None) -> Dict[str, Any]:
    """
    Writes `size` bytes of new random data to a temporary file, flushes it to the drive,
    reads it back past the OS cache and compares. Runs `iterations` times, or for
    `duration_sec` seconds if given. The file goes in `path` (default: the current
    directory) and is always deleted.

    Wrong data and drive I/O errors are counted; other errors (disk full, no permission)
    are raised as usual. After three I/O errors in a row the test stops.
    """
    if size <= 0:
        raise ValueError("size must be positive")
    if duration_sec is not None:
        check_duration(duration_sec)
    platform = platforms.current
    buf = bytearray(size)
    fd, filename = tempfile.mkstemp(prefix='stresstify-', suffix='.bin', dir=path or os.getcwd())
    os.close(fd)

    runs: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    io_failures_in_a_row = 0
    run = 0
    cache_bypassed = None
    in_memory = False
    try:
        in_memory = platform.is_memory_fs(filename)
        telemetry = Telemetry()
        start = time.perf_counter()
        interrupted = False
        try:
            while (run < iterations) if duration_sec is None else (time.perf_counter() - start < duration_sec):
                run += 1
                # New data every run: if a write is lost, the stale data won't match.
                data = os.urandom(size)
                stage = 'write'
                try:
                    t = time.perf_counter()
                    platform.write_file(filename, data)
                    write_time = max(time.perf_counter() - t, 1e-9)

                    stage = 'read'
                    t = time.perf_counter()
                    read, bypassed = platform.read_file(filename, buf)
                    read_time = max(time.perf_counter() - t, 1e-9)
                except OSError as exc:
                    if not platform.is_drive_error(exc):
                        raise
                    errors.append({'run': run, 'stage': stage, 'error': str(exc)})
                    io_failures_in_a_row += 1
                    if io_failures_in_a_row >= 3:
                        break
                    continue
                io_failures_in_a_row = 0
                cache_bypassed = bypassed and cache_bypassed is not False

                if read != size or buf != data:
                    errors.append({'run': run, 'stage': 'compare', 'error': 'data mismatch'})
                runs.append({'run': run,
                             'write_mb_s': round(size / MB / write_time, 2),
                             'read_mb_s': round(size / MB / read_time, 2),
                             'write_time_s': round(write_time, 4),
                             'read_time_s': round(read_time, 4)})
                if telemetry.age() >= 0.5:
                    telemetry.sample()
        except KeyboardInterrupt:
            interrupted = True
        duration = time.perf_counter() - start
    finally:
        try:
            os.remove(filename)
        except OSError:
            pass

    reason = None
    warnings = []
    if not run:
        reason = 'no runs were made'
    elif in_memory:
        reason = 'the path is on a RAM filesystem (tmpfs), not on a drive'
    if in_memory:
        cache_bypassed = False
    elif cache_bypassed is False:
        warnings.append("reads may have come from the OS cache instead of the drive")
    return make_result(
        'disk_test', duration, len(errors), errors, reason, warnings, telemetry, interrupted,
        write_mb_s=mean(r['write_mb_s'] for r in runs),
        read_mb_s=mean(r['read_mb_s'] for r in runs),
        read_cache_bypassed=cache_bypassed,
        runs=runs,
    )
