"""Background work helpers: run a function in a thread pool and get Qt signals back."""
from __future__ import annotations

import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from .proc import CancelToken, Cancelled


class _Signals(QObject):
    progress = Signal(float, str)
    done = Signal(object)
    error = Signal(str)
    cancelled = Signal()


class _Task(QRunnable):
    def __init__(self, fn: Callable[..., Any], signals: _Signals, token: CancelToken,
                 wants_progress: bool) -> None:
        super().__init__()
        self.fn = fn
        self.s = signals
        self.token = token
        self.wants_progress = wants_progress
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            if self.token.cancelled:
                raise Cancelled()
            if self.wants_progress:
                res = self.fn(lambda f, t="": self.s.progress.emit(float(f), str(t)), self.token)
            else:
                res = self.fn(self.token)
            if self.token.cancelled:
                raise Cancelled()
            self.s.done.emit(res)
        except Cancelled:
            self.s.cancelled.emit()
        except Exception as e:  # noqa
            traceback.print_exc()
            self.s.error.emit(str(e) or e.__class__.__name__)


class Job:
    """Handle to a running background task."""
    _keep: set["Job"] = set()

    def __init__(self) -> None:
        self.token = CancelToken()
        self.signals = _Signals()

    def cancel(self) -> None:
        self.token.cancel()


def submit(pool: QThreadPool, fn: Callable[..., Any], *, on_done=None, on_error=None,
           on_progress=None, on_cancel=None, parent: QObject | None = None) -> Job:
    """fn(token) or fn(progress, token) if on_progress given."""
    job = Job()
    s = job.signals
    if parent is not None:
        s.setParent(parent)
    Job._keep.add(job)

    def _cleanup(*_):
        Job._keep.discard(job)

    if on_progress:
        s.progress.connect(on_progress)
    if on_done:
        s.done.connect(on_done)
    if on_error:
        s.error.connect(on_error)
    if on_cancel:
        s.cancelled.connect(on_cancel)
    s.done.connect(_cleanup)
    s.error.connect(_cleanup)
    s.cancelled.connect(_cleanup)
    pool.start(_Task(fn, s, job.token, on_progress is not None))
    return job


def make_pool(n: int) -> QThreadPool:
    p = QThreadPool()
    p.setMaxThreadCount(max(1, n))
    return p
