import ctypes
import errno
import multiprocessing
import os
from typing import Dict, List, Optional

import psutil


class Platform:
    """Portable defaults. None or an empty value means 'this system doesn't say'."""

    # ---- processes ----

    def mp_context(self):
        return multiprocessing.get_context('spawn')

    def usable_cores(self) -> List[int]:
        try:
            return sorted(psutil.Process().cpu_affinity())
        except (AttributeError, psutil.Error, OSError):
            return list(range(psutil.cpu_count(logical=True) or os.cpu_count() or 1))

    def pin_to_core(self, core: int) -> bool:
        try:
            psutil.Process().cpu_affinity([core])
            return True
        except (AttributeError, psutil.Error, OSError, ValueError):
            return False

    # ---- sensors ----

    def cpu_temps(self) -> List[float]:
        return []

    def drive_temp(self) -> Optional[float]:
        return None

    def fan_speeds(self) -> Dict[str, float]:
        return {}

    def throttle_ms(self) -> List[Optional[int]]:
        """Total time spent thermally throttled, one counter per CPU."""
        return []

    def energy_uj(self) -> List[Optional[int]]:
        """Energy used so far, one counter per CPU package."""
        return []

    def energy_range_uj(self) -> List[int]:
        """Where each energy counter wraps back to zero."""
        return []

    # ---- memory ----

    def lock_memory(self, block: bytearray) -> bool:
        """Keeps a block out of swap. False if the system refuses."""
        return False

    def unlock_memory(self, block: bytearray):
        pass

    def swapped_bytes(self) -> Optional[int]:
        """How much of this process is in swap."""
        return None

    # ---- disk ----

    def is_memory_fs(self, path: str) -> bool:
        return False

    def write_file(self, path: str, data: bytes):
        """Writes a file and forces it onto the drive."""
        with open(path, 'wb', buffering=0) as f:
            self._prepare(f)
            view = memoryview(data)
            while view:
                view = view[f.write(view):]
            self._flush(f)

    def read_file(self, path: str, buf: bytearray):
        """Returns (bytes read, whether the OS cache was bypassed)."""
        with open(path, 'rb', buffering=0) as f:
            self._prepare(f)
            view = memoryview(buf)
            total = 0
            while total < len(buf):
                n = f.readinto(view[total:])
                if not n:
                    break
                total += n
        return total, self.bypasses_cache

    bypasses_cache = False

    def _prepare(self, f):
        pass

    def _flush(self, f):
        os.fsync(f.fileno())

    # EROFS too: Linux remounts a filesystem read-only after the drive fails.
    DRIVE_ERRNOS = frozenset(
        getattr(errno, name) for name in
        ('EIO', 'ENXIO', 'ENODEV', 'ENODATA', 'EREMOTEIO', 'EUCLEAN', 'EBADMSG', 'EROFS')
        if hasattr(errno, name))

    def is_drive_error(self, exc: OSError) -> bool:
        return exc.errno in self.DRIVE_ERRNOS


class PosixPlatform(Platform):
    """mlock(), shared by Linux and macOS."""

    _libc = None

    def _call(self, name: str, block: bytearray) -> bool:
        try:
            if self._libc is None:
                self._libc = ctypes.CDLL(None)
            view = (ctypes.c_char * len(block)).from_buffer(block)
            func = getattr(self._libc, name)
            return func(ctypes.c_void_p(ctypes.addressof(view)), ctypes.c_size_t(len(block))) == 0
        except (OSError, AttributeError):
            return False

    def lock_memory(self, block: bytearray) -> bool:
        return self._call('mlock', block)

    def unlock_memory(self, block: bytearray):
        self._call('munlock', block)
