"""Memory (RAM) stress: one process per logical CPU, together holding half of the RAM free at the start, far
beyond the caches. Each worker sweeps its buffer in 64 MB blocks: every bit of the block is flipped (written) and
the block is read back and checked against the sum it must have. Like memtest's moving inversions, every bit goes
0 -> 1 -> 0 on every other pass, and the start pattern is each word's own position, so a word written to the wrong
place changes the sum too.

Same code on Windows and Linux, x64 and ARM64 (numpy only). A wrong sum is an error; blocks per second is the work.
"""

from typing import Optional

from app.stress.cpu import CpuStress

BLOCK_WORDS = 8 * 1024 * 1024           # 64 MB of 64-bit words
SHARE_OF_FREE = 0.5                     # leaves the rest for Windows / Linux, so nothing is paged to disk
MIN_BYTES = 256 * 1024 * 1024
MASK = 2 ** 64


def expected_sum(start: int, words: int, flips: int) -> int:
    """Sum (mod 2^64) of the words start..start+words-1 after `flips` inversions of every bit."""
    plain = words * (2 * start + words - 1) // 2
    return (plain if flips % 2 == 0 else words * (MASK - 1) - plain) % MASK


def _worker(index: int, words: int, stop, counts, errors, short):
    """Runs in its own process until stop is set; counts[index] blocks checked, errors[index] wrong sums."""
    import numpy as np
    try:
        buf = np.arange(words, dtype=np.uint64)
    except MemoryError:
        short.value = 1
        return
    flips = 0
    while not stop.is_set():
        flips += 1
        for start in range(0, words, BLOCK_WORDS):
            block = buf[start:start + BLOCK_WORDS]
            np.invert(block, out=block)
            if int(block.sum(dtype=np.uint64)) != expected_sum(start, len(block), flips):
                with errors.get_lock():
                    errors[index] += 1
                block[:] = np.arange(start, start + len(block), dtype=np.uint64)   # back to a known pattern
                if flips % 2:
                    np.invert(block, out=block)
            with counts.get_lock():
                counts[index] += 1
            if stop.is_set():
                return


def buffer_bytes() -> int:
    import psutil
    return max(MIN_BYTES, int(psutil.virtual_memory().available * SHARE_OF_FREE))


def available() -> tuple:
    try:
        import numpy  # noqa: F401
        import psutil
    except ImportError:
        return False, "numpy or psutil is not installed"
    mem = psutil.virtual_memory()
    return True, f"{buffer_bytes() / 2 ** 30:.1f} GB of {mem.total / 2 ** 30:.0f} GB RAM"


class MemoryStress(CpuStress):
    """CpuStress's read() / alive() / stop(), with the memory workers."""

    def __init__(self, workers: Optional[int] = None, total_bytes: Optional[int] = None):
        super().__init__(workers)
        self.total_bytes = total_bytes or buffer_bytes()
        self._short = self._ctx.Value("b", 0)

    @property
    def words(self) -> int:
        return max(BLOCK_WORDS, self.total_bytes // 8 // self.workers)

    @property
    def failure(self) -> Optional[str]:
        return "not enough free memory for its buffer" if self._short.value else None

    def start(self, expected=None):
        for i in range(self.workers):
            p = self._ctx.Process(target=_worker, args=(i, self.words, self._stop, self._counts, self._errors,
                                                        self._short), daemon=True, name=f"pcbm-mem-stress-{i}")
            p.start()
            self._procs.append(p)
        return self

    @property
    def gigabytes(self) -> float:
        return self.words * 8 * self.workers / 2 ** 30

