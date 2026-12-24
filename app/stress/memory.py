"""Memory (RAM) stress: one process per logical CPU, together holding 85 % of the RAM free at the start, far
beyond the caches. The checks follow MemTest86's tests (memtest86.com/tech_individual-test-descr.html):
- own address: every word starts as its own position, so a word written to the wrong place is caught;
- moving inversions: each pass reads and checks every word first, then writes the next pattern into it, sweeping
  up on one pass and down on the next. A word is read one whole pass after it was written, so from the RAM, not the
  caches, and it shows whether the RAM kept it that long;
- patterns: every other pass flips every bit (0 -> 1 -> 0), the passes between use a new random pattern.
Every word is compared exactly (in 128 KB pieces against a small reference that stays in the cache).

Same code on Windows and Linux, x64 and ARM64 (numpy only). A wrong word is an error; 64 MB blocks per second is
the work.
"""

from typing import Optional

from app.stress.cpu import CpuStress, full_speed
from app.windows_block import import_problem

BLOCK_WORDS = 8 * 1024 * 1024           # 64 MB of 64-bit words: one unit of work
CHUNK_WORDS = 16 * 1024                 # 128 KB: stays in the cache with every core working (1 MB halved the speed)
SHARE_OF_FREE = 0.85                    # what in-OS testers take; the rest stays for Windows / Linux
KEEP_IN_RAM = 0.9                       # a worker with less of its buffer in the RAM: moved to the disk, run void
MIN_BYTES = 256 * 1024 * 1024
ALL_BITS = 2 ** 64 - 1


def masks(seed: int):
    """0 (own address), its inverse, a random pattern, its inverse, another random pattern... forever."""
    import numpy as np
    rng = np.random.default_rng(seed)
    mask = 0
    while True:
        yield mask
        yield mask ^ ALL_BITS
        mask = int(rng.integers(0, 2 ** 63, dtype=np.uint64)) * 2 + int(rng.integers(0, 2))


def _sweep(buf, mask, new_mask, ref, tmp, down, counts, errors, index, stop) -> bool:
    """Check every word against (position XOR mask), then write position XOR new_mask. False when stopped."""
    import numpy as np
    words = len(buf)
    starts = range(0, words, CHUNK_WORDS)
    done = 0
    for start in (reversed(starts) if down else starts):
        chunk = buf[start:start + CHUNK_WORDS]
        n = len(chunk)
        np.bitwise_xor(chunk, np.uint64(mask), out=tmp[:n])
        np.subtract(tmp[:n], np.uint64(start), out=tmp[:n])
        if not np.array_equal(tmp[:n], ref[:n]):
            wrong = int(np.count_nonzero(tmp[:n] != ref[:n]))
            with errors.get_lock():
                errors[index] += wrong
        np.add(ref[:n], np.uint64(start), out=chunk)        # the next pattern, also repairing a wrong word
        np.bitwise_xor(chunk, np.uint64(new_mask), out=chunk)
        done += n
        if done >= BLOCK_WORDS:
            done -= BLOCK_WORDS
            with counts.get_lock():
                counts[index] += 1
            if stop.is_set():
                return False
    return True


def _worker(index: int, words: int, stop, counts, errors, short):
    """Runs in its own process until stop is set; counts[index] 64 MB blocks checked, errors[index] wrong words."""
    import numpy as np
    full_speed()
    try:
        buf = np.arange(words, dtype=np.uint64)             # own address, mask 0
    except MemoryError:
        short.value = 1
        return
    ref = np.arange(CHUNK_WORDS, dtype=np.uint64)
    tmp = np.empty(CHUNK_WORDS, dtype=np.uint64)
    pattern = masks(20261202 + index)
    mask = next(pattern)
    down = False
    while not stop.is_set():
        new_mask = next(pattern)
        if not _sweep(buf, mask, new_mask, ref, tmp, down, counts, errors, index, stop):
            return
        mask, down = new_mask, not down


def buffer_bytes() -> int:
    import psutil
    return max(MIN_BYTES, int(psutil.virtual_memory().available * SHARE_OF_FREE))


def available() -> tuple:
    try:
        import numpy  # noqa: F401
    except ImportError as e:
        return False, import_problem("numpy", e)
    import psutil
    mem = psutil.virtual_memory()
    return True, f"{buffer_bytes() / 2 ** 30:.1f} GB of {mem.total / 2 ** 30:.0f} GB RAM"


class MemoryStress(CpuStress):
    """CpuStress's read() / alive() / stop(), with the memory workers."""

    def __init__(self, workers: Optional[int] = None, total_bytes: Optional[int] = None):
        super().__init__(workers)
        self.total_bytes = total_bytes or buffer_bytes()
        self._short = self._ctx.Value("b", 0)
        self.paged: Optional[str] = None
        import psutil
        self.total_gb = psutil.virtual_memory().total / 2 ** 30

    @property
    def words(self) -> int:
        return max(BLOCK_WORDS, self.total_bytes // 8 // self.workers)

    @property
    def failure(self) -> Optional[str]:
        return "not enough free memory for its buffer" if self._short.value else self.paged

    def alive(self) -> int:
        """Workers running; 0 once part of a buffer left the RAM, since the run would then test the disk."""
        if self.paged is None:
            self.paged = self._moved_out()
        return 0 if self.paged else super().alive()

    def _moved_out(self) -> Optional[str]:
        import psutil
        want = self.words * 8
        for i, p in enumerate(self._procs):
            if self._counts[i] < 1:                         # still filling its buffer
                continue
            try:
                held = psutil.Process(p.pid).memory_info().rss  # Windows: working set; Linux: resident
            except psutil.Error:
                continue
            if held < KEEP_IN_RAM * want:
                return (f"{(want - held) / 2 ** 30:.1f} GB of a worker's {want / 2 ** 30:.1f} GB left the RAM "
                        "(moved to the disk, as another program needed memory), so the result would not be "
                        "of the RAM alone; run it again with fewer programs open")
        return None

    def start(self, expected=None):
        for i in range(self.workers):
            p = self._ctx.Process(target=_worker, args=(i, self.words, self._stop, self._counts, self._errors,
                                                        self._short), daemon=True, name=f"pcbm-mem-stress-{i}")
            p.start()
            self._procs.append(p)
        return self

    gb_per_unit = BLOCK_WORDS * 8 * 2 / 2 ** 30          # a 64 MB block is read once and written once

    @property
    def passes(self) -> int:
        """Whole sweeps every worker finished (the slowest worker's count)."""
        per_pass = max(1, self.words // BLOCK_WORDS)
        return min(self._counts[:]) // per_pass if self._counts[:] else 0

    @property
    def gigabytes(self) -> float:
        return self.words * 8 * self.workers / 2 ** 30

