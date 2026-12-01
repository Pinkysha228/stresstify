from .base import PosixPlatform


class MacPlatform(PosixPlatform):
    """macOS has no core affinity API, and its sensors need root or private APIs."""

    bypasses_cache = True

    def pin_to_core(self, core: int) -> bool:
        return False

    def _prepare(self, f):
        import fcntl
        fcntl.fcntl(f.fileno(), getattr(fcntl, 'F_NOCACHE', 48), 1)

    def _flush(self, f):
        import fcntl
        import os
        try:
            fcntl.fcntl(f.fileno(), getattr(fcntl, 'F_FULLFSYNC', 51))
        except OSError:   # not supported by some network and external filesystems
            os.fsync(f.fileno())
