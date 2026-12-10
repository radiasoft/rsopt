import contextlib
import logging
import time

import libensemble.manager

logger = logging.getLogger("libensemble")


class _MinimumSleepTime:
    """Stands in for the time module inside libensemble.manager. Only sleep is changed."""

    def __init__(self, minimum: float):
        self._minimum = minimum

    def sleep(self, seconds: float) -> None:
        time.sleep(max(seconds, self._minimum))

    def __getattr__(self, name):
        return getattr(time, name)


@contextlib.contextmanager
def manager_poll_interval(seconds: float):
    """Make the libEnsemble manager sleep at least `seconds` between checks for worker messages.

    libEnsemble (checked on 1.6.1) sleeps a hard-coded 0.0001 s on each pass of its manager loop
    (Manager._receive_from_workers, renamed _receive_from_workers_or_cache on the develop branch). That keeps about a third of a core busy for the whole run, even while every
    worker is waiting on a long simulation. With this set, a message from a worker can wait up to `seconds` before
    the manager handles it.

    Args:
        seconds: (float) Shortest sleep between passes. 0 leaves libEnsemble unchanged.
    """
    if not seconds:
        yield
        return
    original = getattr(libensemble.manager, "time", None)
    if original is not time:
        logger.warning(
            "libensemble.manager does not use the time module as expected; manager_poll_interval has no effect"
        )
        yield
        return
    libensemble.manager.time = _MinimumSleepTime(seconds)
    try:
        yield
    finally:
        libensemble.manager.time = original
