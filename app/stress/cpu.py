"""CPU stress: one process per logical CPU, each multiplying the same matrices (numpy, one BLAS thread per
process) again and again and comparing every answer with the reference computed before the load started.

Same code on Windows and Linux, x64 and ARM64 (numpy wheels for all four). A wrong answer is an error (the CPU
is not stable at this load / temperature); the number of answers per second is the work rate.
"""

import multiprocessing as mp
import os
import time
from typing import List, Optional

from app.windows_block import import_problem

SIZE = 256                  # 256 x 256 float64: fits in the caches, keeps the FPU busy
SEED = 20261018


def _matrices():
    import numpy as np
    rng = np.random.default_rng(SEED)
    return rng.random((SIZE, SIZE)), rng.random((SIZE, SIZE))


def reference_checksum() -> bytes:
    """The answer every worker must give, computed with one thread before the load."""
    import numpy as np
    a, b = _matrices()
    return np.ascontiguousarray(a @ b).tobytes()


def full_speed(pid: Optional[int] = None) -> bool:
    """Windows: this process (or pid, a program we started) is never slowed by Windows' power throttling (EcoQoS). Our workers have no window, so
    Windows may slow them (owner's laptop 2026-12-03, same worker: without it 18,000-20,000 answers a second in the
    first 3 minutes, then 24,400; with it 25,800 from the first minute). Our own processes only; elsewhere no-op.
    An OS setting, the same on Intel, AMD and ARM; not inherited by child processes (checked 2026-12-03)."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        class State(ctypes.Structure):          # PROCESS_POWER_THROTTLING_STATE
            _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.SetProcessInformation.restype = wintypes.BOOL
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        state = State(1, 0x1, 0)                # EXECUTION_SPEED is ours to set, and it is off
        handle = k.GetCurrentProcess() if pid is None else k.OpenProcess(0x0200, False, pid)  # PROCESS_SET_INFORMATION
        if not handle:
            return False
        try:
            return bool(k.SetProcessInformation(handle, 4, ctypes.byref(state), ctypes.sizeof(state)))
        finally:
            if pid is not None:
                k.CloseHandle(handle)
    except Exception:
        return False                            # the stress still runs, maybe slowed


def _worker(index: int, expected: bytes, stop, counts, errors):
    """Runs in its own process until stop is set; counts[index] answers, errors[index] wrong answers."""
    import numpy as np
    full_speed()
    a, b = _matrices()
    # the answer goes into the same memory each time: a new 512 KB array per answer made Windows give and zero pages
    # all along, so the rate swung with its memory manager (owner's laptop 2026-12-03: some workers 25% slower, a
    # change at ~5 min); now the same speed from the first minute to the last
    want = np.frombuffer(expected, dtype=np.float64).reshape(a.shape)
    c = np.empty_like(a)
    while not stop.is_set():
        for _ in range(8):
            np.matmul(a, b, out=c)
            if not np.array_equal(c, want):
                with errors.get_lock():
                    errors[index] += 1
            with counts.get_lock():
                counts[index] += 1


def available() -> tuple:
    try:
        import numpy  # noqa: F401
    except ImportError as e:
        return False, import_problem("numpy", e)
    return True, f"{os.cpu_count() or 1} logical CPUs"


class CpuStress:
    """start() the workers, read() (answers so far, errors so far) any time, stop() them. Our own processes only."""

    def __init__(self, workers: Optional[int] = None, low_priority: bool = False):
        self.workers = max(1, workers or os.cpu_count() or 1)
        self.low_priority = low_priority        # with the GPU stress: the process feeding the GPU goes first
        self._ctx = mp.get_context("spawn")
        self._stop = self._ctx.Event()
        self._counts = self._ctx.Array("q", self.workers)
        self._errors = self._ctx.Array("q", self.workers)
        self._procs: List = []

    def start(self, expected: Optional[bytes] = None):
        env = {k: os.environ.get(k) for k in _THREAD_VARS}
        try:
            for k in _THREAD_VARS:                      # children inherit it: one BLAS thread per process
                os.environ[k] = "1"
            if expected is None:                        # same conditions as the workers, before the load
                with self._ctx.Pool(1) as pool:
                    expected = pool.apply(reference_checksum)
            for i in range(self.workers):
                p = self._ctx.Process(target=_worker, args=(i, expected, self._stop, self._counts, self._errors),
                                      daemon=True, name=f"pcbm-cpu-stress-{i}")
                p.start()
                self._procs.append(p)
                if self.low_priority:
                    _lower_priority(p.pid)
        finally:
            for k, v in env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        return self

    def read(self) -> tuple:
        return sum(self._counts[:]), sum(self._errors[:])

    def alive(self) -> int:
        return sum(1 for p in self._procs if p.is_alive())

    def stop(self, grace: float = 10.0):
        self._stop.set()
        end = time.monotonic() + grace
        for p in self._procs:
            p.join(max(0.0, end - time.monotonic()))
        for p in self._procs:
            if p.is_alive():
                p.terminate()                           # our own child process
                p.join(2)


def _lower_priority(pid: int) -> None:
    """Below normal priority for one of our own worker processes (Windows class / Linux nice 10)."""
    try:
        import psutil
        proc = psutil.Process(pid)
        proc.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 10)
    except Exception:
        pass                                    # the stress still runs, only at normal priority


_THREAD_VARS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")
