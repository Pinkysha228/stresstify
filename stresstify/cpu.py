import hashlib
import multiprocessing
import signal
import time
from typing import Any, Dict, Optional

from . import platforms
from ._common import SEED, check_duration, make_result
from .telemetry import Telemetry

# A 64 KiB block fits in the L2 cache, so the test loads the cores rather than RAM.
_BLOCK_SIZE = 64 * 1024
_ROUNDS = 64                 # chained hashes per batch, 4 MiB of data
_START_TIMEOUT = 60
_START_ERROR = ("the worker processes could not start. On Windows and macOS cpu_hash_test() "
                "must be called from an `if __name__ == '__main__':` block")

_READY, _PINNED = 1, 2       # worker states, 0 = still starting


def _hash_chain(algo: str, block: bytes, rounds: int) -> bytes:
    """Hashes `block` `rounds` times, feeding each digest into the next round.
    The same input always gives the same digest, so a different one is a hardware error."""
    digest = b''
    for _ in range(rounds):
        h = hashlib.new(algo, block)
        h.update(digest)
        digest = h.digest()
    return digest


def _make_block() -> bytes:
    return hashlib.shake_256(SEED).digest(_BLOCK_SIZE)


def _hash_worker(index: int, core: Optional[int], algo: str, expected: bytes,
                 go, stop, states, batches, errors):
    signal.signal(signal.SIGINT, signal.SIG_IGN)   # Ctrl+C is the parent's business
    # Built here, not passed as an argument: if a worker dies while starting, a parent
    # writing 64 KiB into its pipe hangs forever on Windows.
    block = _make_block()
    parent = multiprocessing.parent_process()
    pinned = core is not None and platforms.current.pin_to_core(core)
    states[index] = _PINNED if pinned else _READY
    while not go.wait(1):
        if not parent.is_alive():
            return
    while not stop.is_set() and parent.is_alive():   # don't outlive a killed parent
        if _hash_chain(algo, block, _ROUNDS) != expected:
            errors[index] += 1
        batches[index] += 1


def _wait_until_ready(procs, states):
    deadline = time.monotonic() + _START_TIMEOUT
    while not all(states):
        dead = any(not p.is_alive() and not state for p, state in zip(procs, states))
        if dead or time.monotonic() > deadline:
            raise RuntimeError(_START_ERROR)
        time.sleep(0.01)


def cpu_hash_test(duration_sec: float = 60, cores: Optional[int] = None,
                  hash_algo: str = 'sha256') -> Dict[str, Any]:
    """
    Loads every logical CPU (or `cores` of them) with chained hashing and checks each result.

    Every worker repeats the same hash chain from a fixed seed, so each batch must give the
    digest computed before the test, while the CPU was cool. A different one means the CPU
    made an error under load (unstable overclock or undervolt, overheating, weak power).
    Workers are pinned one per core where the OS allows it, so errors are reported per core.
    """
    check_duration(duration_sec)
    if cores is not None and cores < 1:
        raise ValueError("cores must be at least 1")
    try:
        hashlib.new(hash_algo).digest()
    except (ValueError, TypeError):
        raise ValueError(f"Unsupported hash algorithm '{hash_algo}'") from None

    platform = platforms.current
    usable = platform.usable_cores()
    workers = cores or len(usable)
    pin = workers <= len(usable)
    expected = _hash_chain(hash_algo, _make_block(), _ROUNDS)

    ctx = platform.mp_context()
    go, stop = ctx.Event(), ctx.Event()
    states = ctx.Array('b', workers, lock=False)
    batches = ctx.Array('Q', workers, lock=False)
    errors = ctx.Array('Q', workers, lock=False)
    procs = [
        ctx.Process(target=_hash_worker, daemon=True,
                    args=(i, usable[i] if pin else None, hash_algo, expected,
                          go, stop, states, batches, errors))
        for i in range(workers)
    ]
    started = []
    try:
        for p in procs:
            try:
                p.start()
            except BrokenPipeError:   # the worker died before reading its arguments
                raise RuntimeError(_START_ERROR) from None
            started.append(p)
        _wait_until_ready(procs, states)

        telemetry = Telemetry('hashes_per_second')
        go.set()
        done = 0
        start = time.perf_counter()
        interrupted = False
        try:
            while True:
                left = duration_sec - (time.perf_counter() - start)
                if left <= 0 or not all(p.is_alive() for p in procs):
                    break
                time.sleep(min(1.0, left))
                # A leftover fraction of a second is too short to measure anything.
                if telemetry.age() >= 0.2:
                    now = sum(batches)
                    rate = (now - done) * _ROUNDS / telemetry.age()
                    done = now
                    telemetry.sample(hashes_per_second=round(rate, 2))
        except KeyboardInterrupt:
            interrupted = True
        measured = time.perf_counter() - start
        total_hashes = sum(batches) * _ROUNDS
    finally:
        stop.set()
        go.set()
        for p in started:
            p.join(timeout=5)
            if p.is_alive():
                p.terminate()
                p.join()

    # A worker that died or hung instead of stopping cleanly is a failure too.
    details = [
        {'worker': i, 'core': usable[i] if states[i] == _PINNED else None,
         'batches': batches[i], 'errors': errors[i], 'crashed': procs[i].exitcode != 0}
        for i in range(workers)
    ]
    crashed = sum(d['crashed'] for d in details)
    idle = sum(d['batches'] == 0 for d in details)
    warnings = []
    if any(d['core'] is None for d in details):
        warnings.append("workers are not pinned to cores, so errors can't be tied to a core")
    return make_result(
        'cpu_hash_test', measured, sum(errors) + crashed,
        [d for d in details if d['errors'] or d['crashed']],
        f'{idle} of {workers} workers checked nothing' if idle else None,
        warnings, telemetry, interrupted,
        hash_algorithm=hash_algo,
        workers=details,
        failed_cores=[d['core'] for d in details
                      if d['core'] is not None and (d['errors'] or d['crashed'])],
        crashed_workers=crashed,
        total_hashes=total_hashes,
        hashes_per_second=round(total_hashes / max(measured, 1e-6), 2),
    )
