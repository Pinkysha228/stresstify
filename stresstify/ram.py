import ctypes
import gc
import hashlib
import time
from typing import Any, Dict, List, Optional

import psutil

from . import platforms
from ._common import MB, SEED, check_duration, make_result, mean
from .telemetry import Telemetry

_INVERT = bytes(range(255, -1, -1))   # bytes.translate table that flips every bit


def ram_test(size_mb: float = 8, duration_sec: float = 30,
             max_ram_percent: float = 90.0) -> Dict[str, Any]:
    """
    Fills RAM with known patterns in `size_mb` blocks until `max_ram_percent` of system
    memory is in use, then keeps reading every block back and rewriting it with the
    inverted pattern until `duration_sec` runs out. A block that doesn't match its
    pattern is a memory error.

    Every block is checked with both patterns, even if that takes longer than
    `duration_sec`. If nothing could be tested, or the tested memory ended up in swap,
    the status is 'inconclusive'. The cap keeps the OS from killing programs for lack
    of memory.
    """
    check_duration(duration_sec)
    block_size = int(size_mb * MB)
    if block_size < 4096:
        raise ValueError("size_mb is too small: a block must be at least 4096 bytes")
    platform = platforms.current
    # Pseudo-random data, so memory compression (macOS, Windows, zram) can't shrink it.
    # Block N uses the pattern shifted by N bytes, so blocks differ from each other and
    # an addressing fault that mixes two of them up is noticed.
    # The second pattern is the bitwise inverse: every bit gets checked as 0 and as 1.
    spare = psutil.virtual_memory().total // block_size + 1
    base = hashlib.shake_256(SEED).digest(block_size + spare)
    patterns = (memoryview(base), memoryview(base.translate(_INVERT)))

    blocks: List[bytearray] = []
    phases: List[int] = []
    errors: List[Dict[str, Any]] = []
    error_count = 0
    passes = 0
    locked = 0
    processed = 0        # bytes read or written since the last sample
    swap_before = platform.swapped_bytes()
    swapped = 0
    telemetry = Telemetry('throughput_mb_s')
    start = time.perf_counter()

    def check_swap():
        nonlocal swapped
        now = platform.swapped_bytes()
        if now is not None and swap_before is not None:
            swapped = max(swapped, now - swap_before)

    def time_left() -> bool:
        nonlocal processed
        age = telemetry.age()
        if age >= 1.0:
            telemetry.sample(throughput_mb_s=round(processed / MB / age, 2))
            processed = 0
            check_swap()
        return time.perf_counter() - start < duration_sec

    def pattern(index: int):
        offset = index % spare
        return patterns[phases[index]][offset:offset + block_size]

    def check(index: int):
        nonlocal error_count, processed
        processed += block_size
        block = blocks[index]
        expected = pattern(index)
        if block != expected:
            error_count += 1
            if len(errors) < 10:
                bad = sum(1 for got, want in zip(block, expected) if got != want)
                errors.append({'block': index, 'bad_bytes': bad,
                               'time_s': round(time.perf_counter() - start, 2)})

    def check_and_flip(index: int):
        nonlocal processed
        check(index)
        phases[index] ^= 1
        memoryview(blocks[index])[:] = pattern(index)
        processed += block_size

    interrupted = False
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
                can_lock = can_lock and platform.lock_memory(block)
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
    except KeyboardInterrupt:
        interrupted = True
    finally:
        for block in blocks[:locked]:
            platform.unlock_memory(block)

    duration = time.perf_counter() - start
    block_count = len(blocks)
    blocks.clear()
    gc.collect()

    # A little swap is the interpreter's own idle pages, more means tested blocks.
    reason = None
    warnings = []
    if not block_count:
        reason = 'no memory could be tested (max_ram_percent reached, no free memory or no time)'
    elif swapped > MB:
        reason = 'part of the tested memory was swapped out'
    elif swap_before is None and locked < block_count:
        warnings.append("not all tested memory is locked in RAM and this system doesn't report "
                        "swapping, so part of the test may have run in swap")
    return make_result(
        'ram_test', duration, error_count, errors, reason, warnings, telemetry, interrupted,
        allocated_mb=round(block_count * block_size / MB, 2),
        locked_mb=round(locked * block_size / MB, 2),
        swapped_mb=None if swap_before is None else round(swapped / MB, 2),
        passes=passes,
    )


def ram_benchmark(size: int = 128 * MB, iterations: int = 5,
                  duration_sec: Optional[float] = None) -> Dict[str, Any]:
    """
    Measures single-threaded sequential RAM write (memset) and read (full scan) speed.
    Runs `iterations` times, or for `duration_sec` seconds if given. It checks no data,
    so `status` only says whether anything was measured.
    """
    if size <= 0:
        raise ValueError("size must be positive")
    if duration_sec is not None:
        check_duration(duration_sec)
    buf = bytearray(size)
    view = (ctypes.c_char * size).from_buffer(buf)
    address = ctypes.addressof(view)
    ctypes.memset(address, 1, size)   # touch every page once so the timings skip page faults

    runs: List[Dict[str, Any]] = []
    telemetry = Telemetry()
    start = time.perf_counter()
    interrupted = False
    try:
        while (len(runs) < iterations) if duration_sec is None else (time.perf_counter() - start < duration_sec):
            t = time.perf_counter()
            ctypes.memset(address, len(runs) % 255 + 1, size)
            write_time = max(time.perf_counter() - t, 1e-9)

            t = time.perf_counter()
            buf.find(b'\x00')   # never matches, so it scans the whole buffer
            read_time = max(time.perf_counter() - t, 1e-9)

            runs.append({'run': len(runs) + 1, 'write_mb_s': round(size / MB / write_time, 2),
                         'read_mb_s': round(size / MB / read_time, 2)})
            if telemetry.age() >= 0.5:   # sensors read dozens of times a second give only noise
                telemetry.sample()
    except KeyboardInterrupt:
        interrupted = True

    duration = time.perf_counter() - start
    del view, buf
    return make_result(
        'ram_benchmark', duration, 0, [], None if runs else 'no runs were made', [], telemetry,
        interrupted,
        write_mb_s=mean(r['write_mb_s'] for r in runs),
        read_mb_s=mean(r['read_mb_s'] for r in runs),
        runs=runs,
    )
