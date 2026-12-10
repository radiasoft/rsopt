"""Idle CPU use of the libEnsemble manager loop.

libEnsemble's manager polls its workers with a 0.0001 s sleep per pass, which keeps about a third of a core busy for
the whole run. rsopt raises that sleep with `options.manager_poll_interval`. The integration tests run a small
mesh_scan and count passes of the manager loop, so they fail if libEnsemble changes how the manager sleeps and the
patch stops working, or if libEnsemble stops busy polling and the patch is no longer needed.
"""
import atexit
import os
import time
import libensemble.manager
import pytest
from rsopt import parse
from rsopt import run
from rsopt.libe_tools.manager_poll import manager_poll_interval, _MinimumSleepTime

FUNCTION_SOURCE = '''
import time


def sleepy_square(x, t=0.):
    time.sleep(t)
    return x ** 2
'''

X_VALUES = [-1., 1.]
SIM_TIME = 2.
# Without the patch libEnsemble 1.6.1 makes about 4000 passes per second
UNPATCHED_MIN_RATE = 500.


def _config(**options):
    return {
        'codes': [{'python': {
            'parameters': {'x': {'min': X_VALUES[0], 'max': X_VALUES[-1], 'start': 0., 'samples': len(X_VALUES)}},
            'settings': {'t': SIM_TIME},
            'setup': {'input_file': 'function.py', 'function': 'sleepy_square', 'execution_type': 'serial'},
        }}],
        'options': {'software': 'mesh_scan', 'nworkers': len(X_VALUES), **options},
    }


class _PassCounter:
    """Wraps Manager._alloc_work, which libEnsemble calls once per pass of the manager loop.

    _alloc_work is used rather than the method that sleeps because it kept its name when libEnsemble's develop
    branch (after 1.6.1) renamed _receive_from_workers to _receive_from_workers_or_cache.
    """

    def __init__(self, monkeypatch):
        self.times = []
        self.manager_time = set()
        original = getattr(libensemble.manager.Manager, '_alloc_work', None)
        if original is None:
            pytest.fail('libEnsemble Manager no longer has _alloc_work; find another method called once per pass of '
                        'the manager loop to count passes')

        def alloc_work(manager, *args, **kwargs):
            self.times.append(time.monotonic())
            self.manager_time.add(libensemble.manager.time)
            return original(manager, *args, **kwargs)

        monkeypatch.setattr(libensemble.manager.Manager, '_alloc_work', alloc_work)

    @property
    def rate(self):
        return (len(self.times) - 1) / (self.times[-1] - self.times[0])


def _run(work_dir, monkeypatch, **options):
    (work_dir / 'function.py').write_text(FUNCTION_SOURCE)
    config = parse.parse_sample_configuration(_config(**options))
    counter = _PassCounter(monkeypatch)
    # rsopt registers an atexit hook that saves the history using paths relative to the working directory.
    # atexit runs last in, first out, so registering here puts the process back in the run directory before
    # that hook fires.
    atexit.register(os.chdir, work_dir)
    H, _, _ = run.sample_modes[config.options.software](config).run()

    assert sorted(H['f']) == sorted(x ** 2 for x in X_VALUES)
    # The run must be long enough that the pass rate is measured over the sims, not startup
    assert counter.times[-1] - counter.times[0] >= SIM_TIME

    return counter


def test_default_interval_slows_manager_loop(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    counter = _run(tmp_path, monkeypatch)

    # Default 0.01 s allows at most 100 passes per second. Load on the machine can only lower the rate.
    assert counter.rate < 200., (
        f'libEnsemble manager made {counter.rate:.0f} passes/s with manager_poll_interval set. '
        'libEnsemble may have changed how the manager sleeps, so the patch in rsopt.libe_tools.manager_poll '
        'no longer applies.'
    )
    assert time not in counter.manager_time


def test_zero_interval_leaves_libensemble_busy_polling(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    counter = _run(tmp_path, monkeypatch, manager_poll_interval=0.)

    assert counter.manager_time == {time}
    # A heavily loaded machine could also cause a low rate here
    assert counter.rate > UNPATCHED_MIN_RATE, (
        f'libEnsemble manager made only {counter.rate:.0f} passes/s without the patch. If libEnsemble no longer '
        'busy polls, manager_poll_interval may no longer be needed.'
    )


def test_time_restored_after_run():
    with manager_poll_interval(0.01):
        assert isinstance(libensemble.manager.time, _MinimumSleepTime)

    assert libensemble.manager.time is time


def test_time_restored_after_exception():
    with pytest.raises(RuntimeError):
        with manager_poll_interval(0.01):
            raise RuntimeError

    assert libensemble.manager.time is time


def test_zero_interval_leaves_time_unchanged():
    with manager_poll_interval(0.):
        assert libensemble.manager.time is time


def test_warns_if_manager_does_not_use_time_module(monkeypatch, caplog):
    replacement = object()
    monkeypatch.setattr(libensemble.manager, 'time', replacement)

    with manager_poll_interval(0.01):
        assert libensemble.manager.time is replacement

    assert 'manager_poll_interval has no effect' in caplog.text
    assert libensemble.manager.time is replacement


@pytest.mark.parametrize('requested, minimum', [(0.0001, 0.05), (0.05, 0.0001)])
def test_minimum_sleep(requested, minimum):
    start = time.monotonic()
    _MinimumSleepTime(minimum).sleep(requested)

    assert time.monotonic() - start >= max(requested, minimum)


def test_other_time_functions_unchanged():
    assert _MinimumSleepTime(0.01).monotonic is time.monotonic
