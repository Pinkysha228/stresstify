import ctypes
import mmap

from .base import Platform

_CHUNK = 4 * 1024 * 1024   # a multiple of every sector size
_GENERIC_READ = 0x80000000
_SHARE_ALL = 7
_OPEN_EXISTING = 3
_FLAG_NO_BUFFERING = 0x20000000
_FLAG_SEQUENTIAL_SCAN = 0x08000000
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_SPARE_WORKING_SET = 64 * 1024 * 1024


class WindowsPlatform(Platform):
    """Windows gives no temperatures or fans without a third-party driver."""

    # not ready, CRC, write fault, read fault, device failure, device hardware error, I/O error
    DRIVE_WINERRORS = frozenset((21, 23, 29, 30, 31, 483, 1117))

    def __init__(self):
        self._kernel32 = None
        self._quota = 0
        self._locked = 0

    def _api(self):
        if self._kernel32 is None:
            k = ctypes.WinDLL('kernel32', use_last_error=True)
            ptr, size, dword = ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32
            k.GetCurrentProcess.restype = ptr
            k.GetProcessWorkingSetSize.argtypes = [ptr, ctypes.POINTER(size), ctypes.POINTER(size)]
            k.SetProcessWorkingSetSize.argtypes = [ptr, size, size]
            k.VirtualLock.argtypes = [ptr, size]
            k.VirtualUnlock.argtypes = [ptr, size]
            k.CreateFileW.argtypes = [ctypes.c_wchar_p, dword, dword, ptr, dword, dword, ptr]
            k.CreateFileW.restype = ptr
            k.ReadFile.argtypes = [ptr, ptr, dword, ctypes.POINTER(dword), ptr]
            k.CloseHandle.argtypes = [ptr]
            self._kernel32 = k
        return self._kernel32

    # ---- memory ----

    def lock_memory(self, block: bytearray) -> bool:
        # A process may lock only as much as its minimum working set, so raise that first.
        k = self._api()
        if self._locked + len(block) > self._quota:
            process = k.GetCurrentProcess()
            low, high = ctypes.c_size_t(), ctypes.c_size_t()
            if not k.GetProcessWorkingSetSize(process, ctypes.byref(low), ctypes.byref(high)):
                return False
            step = len(block) + _SPARE_WORKING_SET
            if not k.SetProcessWorkingSetSize(process, low.value + step, high.value + step):
                return False
            self._quota += step
        view = (ctypes.c_char * len(block)).from_buffer(block)
        if not k.VirtualLock(ctypes.addressof(view), len(block)):
            return False
        self._locked += len(block)
        return True

    def unlock_memory(self, block: bytearray):
        view = (ctypes.c_char * len(block)).from_buffer(block)
        if self._api().VirtualUnlock(ctypes.addressof(view), len(block)):
            self._locked -= len(block)

    # ---- disk ----

    def read_file(self, path: str, buf: bytearray):
        k = self._api()
        handle = k.CreateFileW(path, _GENERIC_READ, _SHARE_ALL, None, _OPEN_EXISTING,
                               _FLAG_NO_BUFFERING | _FLAG_SEQUENTIAL_SCAN, None)
        if handle is None or handle == _INVALID_HANDLE:
            return super().read_file(path, buf)   # e.g. a filesystem without unbuffered access
        total = 0
        target = memoryview(buf)
        # Unbuffered reads need an aligned buffer and whole sectors, hence the extra copy.
        with mmap.mmap(-1, _CHUNK) as chunk:
            anchor = ctypes.c_char.from_buffer(chunk)
            source = memoryview(chunk)
            try:
                got = ctypes.c_uint32()
                while total < len(buf):
                    if not k.ReadFile(handle, ctypes.addressof(anchor), _CHUNK, ctypes.byref(got), None):
                        raise ctypes.WinError(ctypes.get_last_error())
                    n = min(got.value, len(buf) - total)
                    if not n:
                        break
                    target[total:total + n] = source[:n]
                    total += n
            finally:
                k.CloseHandle(handle)
                source.release()
                del anchor   # the mmap can't be closed while something points into it
        return total, True

    def is_drive_error(self, exc: OSError) -> bool:
        winerror = getattr(exc, 'winerror', None)
        return winerror in self.DRIVE_WINERRORS or super().is_drive_error(exc)
