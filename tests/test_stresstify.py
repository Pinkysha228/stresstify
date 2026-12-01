"""Injects hardware faults and checks that stresstify notices them. No heavy load is created."""
import _thread
import ast
import errno
import json
import multiprocessing
import os
import pathlib
import subprocess
import signal
import sys
import textwrap
import threading
import time
from types import SimpleNamespace

import pytest

import stresstify as st
from stresstify import cpu, platforms, ram, telemetry
from stresstify.platforms.linux import LinuxPlatform
from stresstify.platforms.macos import MacPlatform
from stresstify.platforms.windows import WindowsPlatform

P = platforms.current
MB = 1024 * 1024
ROOT = pathlib.Path(st.__file__).parent
linux_only = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='needs fork')
COMMON = {'test', 'status', 'stable', 'duration_sec', 'error_count', 'errors',
          'inconclusive_reason', 'interrupted', 'warnings', 'summary', 'series', 'unavailable'}


def check_shape(r):
    json.dumps(r, allow_nan=False)
    assert COMMON <= set(r)
    count = len(r['series']['time_s'])
    assert count
    for name, column in r['series'].items():
        for c in (column.values() if name == 'fans_rpm' else [column]):
            assert len(c) == count, name
    assert set(telemetry.FIELDS) <= set(r['series'])


# ---- Only returns data ----

def test_module_never_prints_warns_or_draws():
    for path in ROOT.rglob('*.py'):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id != 'print', path
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module] if isinstance(node, ast.ImportFrom) else []
            assert not {'warnings', 'logging', 'matplotlib', 'plotext', 'numpy'} & set(names), path


def test_nothing_reaches_the_terminal(capfd, tmp_path):
    results = [st.cpu_hash_test(1, cores=1), st.ram_benchmark(MB, 2), st.disk_test(MB, 2, path=str(tmp_path))]
    out = capfd.readouterr()
    assert out.out == '' and out.err == ''
    for r in results:
        check_shape(r)


def test_info_is_json():
    json.dumps([st.cpu_info(), st.memory_info(), st.disk_info(),
                st.get_cpu_temperature(), st.get_fan_speeds()], allow_nan=False)


def test_disk_info_survives_a_failed_listing(monkeypatch):
    from stresstify import info

    def fail():
        raise OSError(122, 'buffer too small')
    monkeypatch.setattr(info.psutil, 'disk_partitions', fail)
    assert st.disk_info() == {}


# ---- CPU ----

@pytest.mark.parametrize('method', ['native', 'spawn'])
def test_cpu_ok(monkeypatch, method):
    if method == 'spawn':     # what Windows and macOS use
        monkeypatch.setattr(P, 'mp_context', lambda: multiprocessing.get_context('spawn'))
    r = st.cpu_hash_test(1.5, cores=2)
    assert r['status'] == 'passed' and r['total_hashes'] > 0
    assert len(r['series']['time_s']) == 2 and all(v > 0 for v in r['series']['hashes_per_second'])
    check_shape(r)


@linux_only
def test_cpu_wrong_digest(monkeypatch):
    real, parent = cpu._hash_chain, os.getpid()

    def faulty(*args):
        digest = real(*args)
        return digest if os.getpid() == parent else b'\0' + digest[1:]
    monkeypatch.setattr(cpu, '_hash_chain', faulty)
    r = st.cpu_hash_test(0.5, cores=1)
    assert r['status'] == 'failed' and r['error_count'] > 0 and r['failed_cores']


@linux_only
def test_cpu_crash_ends_the_test(monkeypatch):
    real, parent = cpu._hash_chain, os.getpid()
    monkeypatch.setattr(cpu, '_hash_chain',
                        lambda *a: real(*a) if os.getpid() == parent else os._exit(1))
    start = time.monotonic()
    r = st.cpu_hash_test(30, cores=2)
    assert r['status'] == 'failed' and r['crashed_workers'] >= 1
    assert time.monotonic() - start < 10


@linux_only
def test_cpu_idle_worker(monkeypatch):
    def idle(*args):
        args[6][args[0]] = cpu._READY
        args[5].wait()
    monkeypatch.setattr(cpu, '_hash_worker', idle)
    assert st.cpu_hash_test(0.3, cores=1)['status'] == 'inconclusive'


@linux_only
def test_cpu_unpinned_worker_blames_no_core(monkeypatch):
    monkeypatch.setattr(P, 'pin_to_core', lambda core: False)
    r = st.cpu_hash_test(0.3, cores=1)
    assert r['workers'][0]['core'] is None and r['warnings']


def test_cpu_missing_main_guard_is_not_a_hardware_failure(tmp_path):
    script = tmp_path / 'noguard.py'
    script.write_text(textwrap.dedent('''
        import multiprocessing, stresstify
        from stresstify import platforms
        platforms.current.mp_context = lambda: multiprocessing.get_context('spawn')
        stresstify.cpu_hash_test(1, cores=1)
    '''))
    r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=60,
                       env={**os.environ, 'PYTHONPATH': os.pathsep.join(
                           filter(None, [str(ROOT.parent), os.environ.get('PYTHONPATH')]))})
    assert r.returncode and 'could not start' in r.stderr


@pytest.mark.parametrize('kw', [{'cores': 0}, {'cores': -1}, {'hash_algo': 'nope'},
                                {'hash_algo': 'shake_256'}, {'duration_sec': -1}])
def test_cpu_bad_arguments(kw):
    with pytest.raises(ValueError):
        st.cpu_hash_test(**{'duration_sec': 1, **kw})


# ---- RAM ----

@pytest.fixture
def ram_run(monkeypatch):
    """ram_test() that gets exactly `count` blocks of 64 KiB; `on_block` sees each of them."""
    def run(count=6, on_block=lambda blocks: None, duration_sec=0.2):
        blocks = []
        total = ram.psutil.virtual_memory().total

        def lock(block):
            blocks.append(block)
            on_block(blocks)
            return True

        monkeypatch.setattr(ram.psutil, 'virtual_memory', lambda: SimpleNamespace(
            total=total, percent=99 if len(blocks) >= count else 1))
        monkeypatch.setattr(P, 'lock_memory', lock)
        monkeypatch.setattr(P, 'unlock_memory', lambda block: None)
        r = st.ram_test(size_mb=1 / 16, duration_sec=duration_sec)
        check_shape(r)
        return r
    return run


def test_ram_ok(ram_run):
    r = ram_run()
    assert r['status'] == 'passed' and r['passes'] >= 2


def test_ram_nothing_tested(ram_run):
    assert ram_run(count=0)['status'] == 'inconclusive'


def test_ram_bit_flip(ram_run):
    def flip(blocks):
        if len(blocks) == 3:
            blocks[1][100] ^= 4
    r = ram_run(on_block=flip)
    assert r['status'] == 'failed'
    assert r['errors'][0]['block'] == 1 and r['errors'][0]['bad_bytes'] == 1


def test_ram_address_fault(ram_run):
    def alias(blocks):           # block 2 ends up with the data of block 0, same phase
        if len(blocks) == 3:
            blocks[2][:] = bytes(blocks[0])
    assert ram_run(on_block=alias)['status'] == 'failed'


def test_ram_pages_are_unique(ram_run):
    pages = []
    ram_run(count=40, on_block=lambda b: pages.extend(
        bytes(b[-1][i:i + 4096]) for i in range(0, len(b[-1]), 4096)))
    assert len(pages) == len(set(pages))


def test_ram_stuck_bit_shows_only_in_last_read(ram_run, monkeypatch):
    """The bit can't change from its first value, and there is time for one pass only."""
    seen, stuck, clock = [], [], [0.0]

    def perf_counter():
        if len(seen) == 6:
            clock[0] = 100.0
            seen[0][0] = seen[0][0] & ~1 | stuck[0]
        return clock[0]

    def remember(blocks):
        seen.append(blocks[-1])
        if len(seen) == 1:
            stuck.append(blocks[0][0] & 1)
    monkeypatch.setattr(time, 'perf_counter', perf_counter)
    r = ram_run(on_block=remember, duration_sec=1)
    assert r['status'] == 'failed' and r['error_count'] == 1


def test_ram_swapped(ram_run, monkeypatch):
    values = iter([0])
    monkeypatch.setattr(P, 'swapped_bytes', lambda: next(values, 50 * MB))
    r = ram_run()
    assert r['status'] == 'inconclusive' and r['swapped_mb'] == 50


def test_ram_warns_if_swap_is_unknown(monkeypatch):
    calls = []
    monkeypatch.setattr(P, 'swapped_bytes', lambda: None)
    monkeypatch.setattr(P, 'lock_memory', lambda block: False)
    real = ram.psutil.virtual_memory()

    def vm():
        calls.append(1)
        return SimpleNamespace(total=real.total, percent=1 if len(calls) < 5 else 99)
    monkeypatch.setattr(ram.psutil, 'virtual_memory', vm)
    r = st.ram_test(size_mb=1 / 16, duration_sec=0.1)
    assert r['status'] == 'passed' and r['warnings'] and r['swapped_mb'] is None


def test_ram_real_lock():
    block = bytearray(MB)
    locked = P.lock_memory(block)
    if locked:
        P.unlock_memory(block)
    elif sys.platform == 'win32':
        pytest.fail('VirtualLock refused 1 MiB')


def test_ram_block_too_small():
    with pytest.raises(ValueError):
        st.ram_test(size_mb=0)


def test_ram_benchmark_nothing_measured():
    r = st.ram_benchmark(MB, 0)
    assert r['status'] == 'inconclusive' and r['read_mb_s'] is None
    check_shape(r)


# ---- Disk ----

@pytest.fixture
def disk(tmp_path, monkeypatch):
    monkeypatch.setattr(P, 'is_memory_fs', lambda path: False)

    def run(**kw):
        try:
            r = st.disk_test(**{'size': 256 * 1024, 'iterations': 3, 'path': str(tmp_path), **kw})
        finally:
            assert not list(tmp_path.iterdir())
        check_shape(r)
        return r
    return run


def fails_with(code):
    def fail(*args):
        raise OSError(code, os.strerror(code))
    return fail


@pytest.mark.parametrize('size', [1, 4095, 4096, 256 * 1024, 5 * MB + 7])
def test_disk_ok(disk, size):
    r = disk(size=size)
    assert r['status'] == 'passed' and len(r['runs']) == 3
    assert r['read_cache_bypassed'] is True or r['warnings']


@pytest.mark.skipif(sys.platform not in ('win32', 'darwin', 'linux'), reason='unknown system')
def test_disk_bypasses_cache(disk):
    assert disk()['read_cache_bypassed'] is True


def test_disk_nothing_tested(disk):
    assert disk(iterations=0)['status'] == 'inconclusive'


def test_disk_in_ram_is_not_a_disk(disk, monkeypatch):
    monkeypatch.setattr(P, 'is_memory_fs', lambda path: True)
    r = disk()
    assert r['status'] == 'inconclusive' and r['read_cache_bypassed'] is False


def test_disk_lost_write(disk, monkeypatch):
    first, real = [], P.write_file

    def stale(path, data):
        first.append(data)
        real(path, first[0])
    monkeypatch.setattr(P, 'write_file', stale)
    r = disk()
    assert r['status'] == 'failed' and r['error_count'] == 2


@pytest.mark.parametrize('func, stage', [('write_file', 'write'), ('read_file', 'read')])
def test_disk_io_error(disk, monkeypatch, func, stage):
    monkeypatch.setattr(P, func, fails_with(errno.EIO))
    r = disk(iterations=10)
    assert r['status'] == 'failed' and r['error_count'] == 3      # stops after three in a row
    assert r['errors'][0]['stage'] == stage and r['write_mb_s'] is None


def test_disk_short_read(disk, monkeypatch):
    monkeypatch.setattr(P, 'read_file', lambda path, buf: (0, True))
    assert disk()['error_count'] == 3


def test_disk_wrong_byte_count_with_right_data(disk, monkeypatch):
    real = P.read_file
    monkeypatch.setattr(P, 'read_file', lambda path, buf: (real(path, buf)[0] - 1, True))
    assert disk()['error_count'] == 3


def test_disk_full_is_not_a_drive_error(disk, monkeypatch):
    monkeypatch.setattr(P, 'write_file', fails_with(errno.ENOSPC))
    with pytest.raises(OSError):
        disk()


# ---- Ctrl+C ----

@pytest.fixture
def ctrl_c(monkeypatch):
    def press_after(seconds):
        timer = threading.Timer(seconds, _thread.interrupt_main)
        timer.daemon = True
        timer.start()
    return press_after


def check_interrupted(r, status='inconclusive'):
    check_shape(r)
    assert r['interrupted'] is True and r['status'] == status and not r['stable']
    assert r['inconclusive_reason'] == 'interrupted by Ctrl+C'
    assert r['duration_sec'] < 15


def test_ctrl_c_cpu(monkeypatch):
    real = telemetry.Telemetry.sample

    def sample(self, **extra):
        real(self, **extra)
        raise KeyboardInterrupt
    monkeypatch.setattr(telemetry.Telemetry, 'sample', sample)
    r = st.cpu_hash_test(30, cores=2)
    check_interrupted(r)
    assert r['total_hashes'] > 0 and r['crashed_workers'] == 0
    assert not multiprocessing.active_children()


def test_ctrl_c_ram(ctrl_c, ram_run):
    ctrl_c(0.5)
    check_interrupted(ram_run(duration_sec=30))


def test_ctrl_c_keeps_errors_already_found(ctrl_c, ram_run):
    def flip(blocks):
        if len(blocks) == 3:
            blocks[1][100] ^= 4
    ctrl_c(0.5)
    r = ram_run(on_block=flip, duration_sec=30)
    check_interrupted(r, 'failed')
    assert r['error_count'] == 1


def test_ctrl_c_unlocks_memory(ram_run, monkeypatch):
    unlocked = []

    def press(blocks):
        monkeypatch.setattr(P, 'unlock_memory', unlocked.append)
        if len(blocks) == 4:
            raise KeyboardInterrupt
    check_interrupted(ram_run(on_block=press))
    assert len(unlocked) == 3     # the fourth was interrupted before it counted as locked


def test_ctrl_c_while_rewriting_is_not_a_memory_error(ram_run, monkeypatch):
    """A block left half rewritten must not be compared afterwards."""
    real = ram.psutil.virtual_memory
    r = None
    for calls_before in range(1, 40, 3):
        count = [0]

        def perf_counter(real=time.perf_counter):
            count[0] += 1
            if count[0] == calls_before + 12:
                raise KeyboardInterrupt
            return real()
        with pytest.MonkeyPatch.context() as m:
            m.setattr(ram.time, 'perf_counter', perf_counter)
            r = ram_run(duration_sec=30)
        monkeypatch.setattr(ram.psutil, 'virtual_memory', real)
        assert r['error_count'] == 0 and r['interrupted']


def test_ctrl_c_benchmark(ctrl_c):
    ctrl_c(0.5)
    r = st.ram_benchmark(MB, duration_sec=30)
    check_interrupted(r)
    assert r['runs'] and r['write_mb_s']


def test_ctrl_c_disk_deletes_the_file(ctrl_c, disk):
    ctrl_c(0.5)
    r = disk(duration_sec=30)      # the fixture checks that the file is gone
    check_interrupted(r)
    assert r['error_count'] == 0


def test_ctrl_c_in_the_middle_of_a_sample(system):
    system.fans = {'a': 1}
    t = telemetry.Telemetry()
    t.sample()
    t.sample()
    t.series['time_s'].append(9)
    t.series['cpu_load_percent'].append(9)
    s = t.finish()['series']
    assert {len(c) for c in [*(v for k, v in s.items() if k != 'fans_rpm'), s['fans_rpm']['a']]} == {2}


def test_not_interrupted(disk):
    assert disk()['interrupted'] is False


@linux_only
def test_ctrl_c_from_a_terminal(tmp_path):
    """A terminal sends SIGINT to the workers too, and they must not die or print anything."""
    code = 'import json, stresstify; print("go", flush=True); ' \
           'print(json.dumps(stresstify.cpu_hash_test(60, cores=2)))'
    p = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, start_new_session=True,
                         env={**os.environ, 'PYTHONPATH': str(ROOT.parent)})
    assert p.stdout.readline() == 'go\n'
    time.sleep(1.5)
    os.killpg(p.pid, signal.SIGINT)
    out, err = p.communicate(timeout=20)
    r = json.loads(out)
    assert err == '' and p.returncode == 0
    assert r['interrupted'] and r['status'] == 'inconclusive' and r['crashed_workers'] == 0
    with pytest.raises(ProcessLookupError):     # nothing is left running
        os.killpg(p.pid, 0)


# ---- Platforms and sensors ----

@pytest.mark.parametrize('name, cls', [('linux', LinuxPlatform), ('win32', WindowsPlatform),
                                       ('darwin', MacPlatform), ('freebsd14', platforms.Platform)])
def test_detect(name, cls):
    assert type(platforms.detect(name)) is cls


@linux_only
def test_tmpfs_detection():
    fs = {line.split(' - ')[1].split()[0] for line in open('/proc/self/mountinfo')}
    if 'tmpfs' in fs and os.path.isdir('/dev/shm'):
        assert LinuxPlatform().is_memory_fs('/dev/shm')
    assert not LinuxPlatform().is_memory_fs('/proc')


def test_windows_drive_errors():
    p = WindowsPlatform()
    exc = OSError(errno.EACCES, 'CRC')
    assert not p.is_drive_error(exc)
    exc.winerror = 23
    assert p.is_drive_error(exc)


@pytest.mark.skipif(sys.platform != 'win32', reason='needs Windows')
def test_windows_read_really_is_unbuffered(tmp_path, monkeypatch):
    """Fails if read_file() quietly falls back to a normal read, or leaks its handle."""
    path = tmp_path / 'f.bin'
    data = os.urandom(5 * MB + 7)
    P.write_file(str(path), data)
    k, flags = P._api(), []

    class Spy:
        def __getattr__(self, name):
            return getattr(k, name)

        def CreateFileW(self, *args):
            flags.append(args[5])
            return k.CreateFileW(*args)
    monkeypatch.setattr(P, '_kernel32', Spy())
    buf = bytearray(len(data))
    assert P.read_file(str(path), buf) == (len(data), True)
    assert buf == data and flags[0] & 0x20000000
    path.unlink()


@pytest.mark.skipif(sys.platform != 'win32', reason='needs Windows')
def test_windows_locks_more_than_the_default_quota():
    blocks = [bytearray(8 * MB) for _ in range(16)]
    assert all([P.lock_memory(b) for b in blocks])
    for b in blocks:
        P.unlock_memory(b)
    assert P._locked == 0


@pytest.mark.skipif(sys.platform != 'win32', reason='needs Windows')
def test_windows_read_error_is_a_drive_error(tmp_path, monkeypatch):
    import ctypes
    path = tmp_path / 'f.bin'
    P.write_file(str(path), bytes(4096))
    k = P._api()

    class Broken:
        def __getattr__(self, name):
            return getattr(k, name)

        def ReadFile(self, *args):
            ctypes.set_last_error(23)     # CRC error
            return 0
    monkeypatch.setattr(P, '_kernel32', Broken())
    with pytest.raises(OSError) as e:
        P.read_file(str(path), bytearray(4096))
    assert P.is_drive_error(e.value)
    path.unlink()


class FakeSystem(platforms.Platform):
    temps, fans, throttle, energy = [], {}, [], []

    def cpu_temps(self): return self.temps
    def fan_speeds(self): return self.fans
    def throttle_ms(self): return list(self.throttle)
    def energy_uj(self): return list(self.energy)
    def energy_range_uj(self): return [1_000_000_000]


@pytest.fixture
def system(monkeypatch):
    fake = FakeSystem()
    monkeypatch.setattr(platforms, 'current', fake)
    return fake


def test_no_sensors_at_all(system, monkeypatch):
    monkeypatch.setattr(telemetry, 'cpu_freqs', list)
    r = telemetry.Telemetry('x').finish()
    assert r['series']['x'] == [None] and r['series']['fans_rpm'] == {}
    assert r['summary']['cpu_temp_max_c'] is None
    assert set(r['unavailable']) == {'cpu_freq_mhz', 'cpu_freq_per_core', 'cpu_temp_c', 'cpu_temp_max_c',
                                     'drive_temp_c', 'throttled_percent', 'cpu_power_w', 'fans_rpm'}


def test_hottest_core_and_late_fan(system):
    system.temps = [60, 90]
    t = telemetry.Telemetry()
    t.sample()
    system.fans = {'fan 1': 3000}
    t.sample()
    r = t.finish()
    assert r['summary']['cpu_temp_c'] == 75 and r['summary']['cpu_temp_max_c'] == 90
    assert r['series']['fans_rpm'] == {'fan 1': [None, 3000]}


def test_power_and_throttling_counters(system):
    system.energy, system.throttle = [990_000_000], [1000]
    t = telemetry.Telemetry()
    t.last -= 2
    system.energy, system.throttle = [30_000_000], [2000]      # the energy counter wraps
    t.sample()
    assert t.series['cpu_power_w'][0] == pytest.approx(20, rel=0.2)
    assert t.series['throttled_percent'][0] == pytest.approx(50, rel=0.2)


def test_drive_temperature_is_not_cpu_temperature(monkeypatch):
    from stresstify.platforms import linux
    temp = SimpleNamespace(current=40, label='')
    monkeypatch.setattr(linux.psutil, 'sensors_temperatures',
                        lambda: {'nvme': [temp], 'iwlwifi_1': [temp]}, raising=False)
    p = LinuxPlatform()
    assert p.cpu_temps() == [] and p.drive_temp() == 40


# ---- Example plots ----

def test_example_plots(tmp_path, capsys):
    pytest.importorskip('matplotlib')
    pytest.importorskip('plotext')
    sys.path.insert(0, str(ROOT.parent))
    from examples import plots
    for r in (st.ram_benchmark(MB, 2), st.disk_test(MB, 0, path=str(tmp_path))):
        plots.draw_window(r, 'T', save_path=str(tmp_path / 'm.png'), show=False)
        assert (tmp_path / 'm.png').stat().st_size > 1000
        plots.draw_console(r, 'T')
    assert 'Скорость' in capsys.readouterr().out
