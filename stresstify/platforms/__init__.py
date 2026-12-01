"""Everything that depends on the operating system. Tests only use `current`."""

import sys

from .base import Platform


def detect(name: str = sys.platform) -> Platform:
    if name.startswith('linux'):
        from .linux import LinuxPlatform
        return LinuxPlatform()
    if name == 'win32':
        from .windows import WindowsPlatform
        return WindowsPlatform()
    if name == 'darwin':
        from .macos import MacPlatform
        return MacPlatform()
    return Platform()


current = detect()
