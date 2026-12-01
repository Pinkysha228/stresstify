"""Injects hardware faults and checks that stresstify notices them. No real load is created."""
import errno
import os
import sys
import time
import warnings
from types import SimpleNamespace

import pytest

import stresstify as st

T = st.StressTest(debug=True)
linux_only = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='needs fork')


# ---- CPU ----

@linux_only
def test_cpu_ok():
    r = T.cpu_hash_test(duration_sec=1, cores=1)
    assert r['status'] == 'passed' and r['stable']
    assert all(v > 0 for v in r['hash_rate_dict'].values())


@linux_only
def test_cpu_wrong_digest():
    real, parent = st._hash_chain, os.getpid()

    def faulty(*args):
        digest = real(*args)
        return digest if os.getpid() == parent else b'\0' + digest[1:]
    with pytest.MonkeyPatch.context() as m:
        m.setattr(st, '_hash_chain', faulty)
        r = T.cpu_hash_test(duration_sec=1, cores=1)
    assert r['status'] == 'failed' and r['errors'] > 0 and r['failed_cores']


@linux_only
def test_cpu_crashed_worker(monkeypatch):
    monkeypatch.setattr(st, '_hash_worker', lambda *a: os._exit(1))
    r = T.cpu_hash_test(duration_sec=1, cores=1)
    assert r['status'] == 'failed' and r['crashed_workers'] == 1


@linux_only
def test_cpu_idle_worker(monkeypatch):
    monkeypatch.setattr(st, '_hash_worker', lambda *a: a[5].wait())
    r = T.cpu_hash_test(duration_sec=1, cores=1)
    assert r['status'] == 'inconclusive' and not r['stable']


# ---- RAM ----

@pytest.fixture
def ram(monkeypatch):
    """ram_test() that gets exactly `count` blocks of 64 KiB; `on_block` sees each of them."""
    def run(count=6, on_block=lambda blocks: None, duration_sec=0.2):
        blocks = []
        real_vm = st.psutil.virtual_memory()

        def vm():
            return SimpleNamespace(total=real_vm.total, percent=99 if len(blocks) >= count else 1)

        def lock(block, unlock=False):
            if not unlock:
                blocks.append(block)
                on_block(blocks)
            return not unlock
        monkeypatch.setattr(st.psutil, 'virtual_memory', vm)
        monkeypatch.setattr(st, '_lock_memory', lock)
        return T.ram_test(size_mb=1 / 16, duration_sec=duration_sec)
    return run


def test_ram_ok(ram):
    r = ram()
    assert r['status'] == 'passed' and r['passes'] >= 2


def test_ram_nothing_tested(ram):
    r = ram(count=0)
    assert r['status'] == 'inconclusive' and not r['stable']


def test_ram_bit_flip(ram):
    def flip(blocks):
        if len(blocks) == 3:
            blocks[1][100] ^= 4
    r = ram(on_block=flip)
    assert r['status'] == 'failed'
    assert r['error_details'][0]['block'] == 1 and r['error_details'][0]['bad_bytes'] == 1


def test_ram_address_fault(ram):
    def alias(blocks):           # block 2 ends up with the data of block 0, same phase
        if len(blocks) == 3:
            blocks[2][:] = bytes(blocks[0])
    assert ram(on_block=alias)['status'] == 'failed'


def test_ram_pages_are_unique(ram):
    pages = []
    ram(count=40, on_block=lambda b: pages.extend(
        bytes(b[-1][i:i + 4096]) for i in range(0, len(b[-1]), 4096)))
    assert len(pages) == len(set(pages))


def test_ram_stuck_bit_shows_only_in_last_read(ram, monkeypatch):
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
    monkeypatch.setattr(st.time, 'perf_counter', perf_counter)
    r = ram(on_block=remember, duration_sec=1)
    assert r['status'] == 'failed' and r['errors'] == 1


def test_ram_swapped(ram, monkeypatch):
    values = iter([0])
    monkeypatch.setattr(st, '_swapped_bytes', lambda: next(values, 50 * st._MB))
    r = ram()
    assert r['status'] == 'inconclusive' and r['swapped_mb'] == 50


def test_ram_real_lock():
    block = bytearray(65536)
    if st._lock_memory(block):
        assert st._lock_memory(block, unlock=True)


def test_ram_block_too_small():
    with pytest.raises(ValueError):
        T.ram_test(size_mb=0)


# ---- Disk ----

def disk(path, **kw):
    return T.disk_test(size=256 * 1024, path=str(path), **{'iterations': 3, **kw})


def fails_with(code):
    def fail(*args):
        raise OSError(code, os.strerror(code))
    return fail


def test_disk_ok(tmp_path):
    r = disk(tmp_path)
    assert r['status'] == 'passed' and len(r['write_dict']) == 3
    assert not list(tmp_path.iterdir())


def test_disk_nothing_tested(tmp_path):
    assert disk(tmp_path, iterations=0)['status'] == 'inconclusive'


def test_disk_lost_write(tmp_path, monkeypatch):
    first, real = [], st._write_all

    def stale(f, data):
        first.append(data)
        real(f, first[0])
    monkeypatch.setattr(st, '_write_all', stale)
    with pytest.warns(RuntimeWarning):
        r = disk(tmp_path)
    assert r['status'] == 'failed' and r['errors'] == 2


@pytest.mark.parametrize('func, stage', [('_write_all', 'write'), ('_read_all', 'read')])
def test_disk_io_error(tmp_path, monkeypatch, func, stage):
    monkeypatch.setattr(st, func, fails_with(errno.EIO))
    with pytest.warns(RuntimeWarning):
        r = disk(tmp_path, iterations=10)
    assert r['status'] == 'failed' and r['errors'] == 3      # stops after three in a row
    assert r['error_details'][0]['stage'] == stage
    assert not list(tmp_path.iterdir())


def test_disk_full_is_not_a_drive_error(tmp_path, monkeypatch):
    monkeypatch.setattr(st, '_write_all', fails_with(errno.ENOSPC))
    with pytest.raises(OSError):
        disk(tmp_path)
    assert not list(tmp_path.iterdir())


def test_disk_short_result_and_repeated_warning(tmp_path, monkeypatch):
    monkeypatch.setattr(st, '_read_all', lambda f, buf: 0)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('default')
        for _ in range(2):
            r = disk(tmp_path, debug=False)
    write, read, write_time = r
    assert r.status == 'failed' and not r.stable and r.errors == 3
    assert len([w for w in caught if w.category is RuntimeWarning]) == 2


# ---- Sensors and plots ----

def temp(value):
    return SimpleNamespace(current=value, label='')


def test_drive_temperature_is_not_cpu_temperature(monkeypatch):
    monkeypatch.setattr(st, '_sensors', lambda: {'nvme': [temp(40)], 'iwlwifi_1': [temp(50)]})
    assert st.get_cpu_temperature() is None
    t = st._Telemetry()
    t.sample(1)
    assert not t.temp and t.drive_temp == {1: 40}


def test_hottest_core_and_fans(monkeypatch):
    monkeypatch.setattr(st, '_sensors', lambda: {'coretemp': [temp(60), temp(90)]})
    monkeypatch.setattr(st, 'get_fan_speeds', lambda: {'fan 1': 3000})
    t = st._Telemetry()
    t.sample(1)
    s = t.summary()
    assert s['average_temperature'] == 75 and s['max_temperature'] == 90
    assert s['average_fan_rpm'] == {'fan 1': 3000}


def test_power_and_throttling_counters(monkeypatch):
    t = st._Telemetry()
    t._rapl, t._rapl_range, t._throttle_files = ['e'], [1000_000_000], ['t']
    t._counters = (time.perf_counter() - 2, [990_000_000], [1000])      # the energy counter wraps
    monkeypatch.setattr(st, '_read_int', lambda p: {'e': 30_000_000, 't': 2000}[p])
    t.sample(1)
    assert t.power[1] == pytest.approx(20, rel=0.2)
    assert t.throttle[1] == pytest.approx(50, rel=0.2)


def test_no_sensors_at_all(monkeypatch):
    monkeypatch.setattr(st, '_sensors', dict)
    monkeypatch.setattr(st, 'get_fan_speeds', dict)
    t = st._Telemetry()
    t.sample(1)
    s = t.summary()
    assert s['max_temperature'] is None and s['average_fan_rpm'] == {}
    assert 'Fans' not in [p[0] for p in st._panels(s)]


RESULT = {'hash_rate_dict': {1: 10.0, 2: 12.0}, 'fan_rpm_dict': {'a': {1: 2000}, 'b': {1: 0}},
          'max_temperature_dict': {1: 70.0}, 'cpu_load_per_core_dict': {1: [1.0] * 12}}


def test_plot_metrics_saves_png(tmp_path):
    pytest.importorskip('matplotlib')
    st.plot_metrics(RESULT, save_path=str(tmp_path / 'm.png'), show=False)
    assert (tmp_path / 'm.png').stat().st_size > 1000


def test_plot_metrics_console(capsys):
    st.plot_metrics(RESULT, title='T', plot_type='console')
    out = capsys.readouterr().out
    assert 'Hash rate' in out and 'Fans' in out


def test_bad_plot_type_fails_before_the_test():
    start = time.perf_counter()
    with pytest.raises(ValueError):
        T.cpu_hash_test(duration_sec=5, plot_type='windwo')
    assert time.perf_counter() - start < 1


def test_ram_benchmark_short_run_still_has_telemetry():
    r = T.ram_benchmark(size=st._MB, iterations=2)
    assert len(r['write_speed_dict']) == 2 and r['cpu_load_dict']
