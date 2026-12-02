"""Drive stress: one test file in the app's data folder (the drive DiskSpd and fio measure too), written and then
read back and checked again and again for the stress minutes, like H2testw / f3 check a drive: every 64 MB block
holds a pattern made from its own position and the pass, so a block read back wrong, or from the wrong place, is
caught. The OS cache is bypassed (Windows FILE_FLAG_NO_BUFFERING + WRITE_THROUGH, Linux O_DIRECT), so the drive
itself is read and written, not the RAM.

A drive wears with what is written (its TBW), so each pass writes the file once and reads and checks it three
times (reading heats it as well, without wear); the note says how much was written. The app deletes only the test
file, which it created, when the test ends.
"""

import mmap
import os
import sys
import threading
from pathlib import Path
from typing import Optional

BLOCK = 64 * 1024 * 1024
READS_PER_WRITE = 3
MAX_BYTES = 16 * 1024 ** 3
SHARE_OF_FREE = 0.2                     # of the drive's free space, never more than MAX_BYTES
MIN_FREE_LEFT = 4 * 1024 ** 3           # the test does not start with less free space than this left over
FILE_NAME = "pcbm_drive_stress.bin"
ALL_BITS = 2 ** 64 - 1


def test_size(free_bytes: int) -> int:
    """The test file's size: a whole number of blocks; 0 when the drive has too little free space."""
    size = min(MAX_BYTES, int(free_bytes * SHARE_OF_FREE)) // BLOCK * BLOCK
    return size if size >= BLOCK and free_bytes - size >= MIN_FREE_LEFT else 0


def fill(buf, block: int, pass_no: int) -> None:
    """Block `block` of pass `pass_no`: each 64-bit word is its own position in the file, XOR a mask of the pass
    (every bit flips from one pass to the next)."""
    import numpy as np
    words = np.frombuffer(buf, dtype=np.uint64)
    start = block * (BLOCK // 8)
    words[:] = np.arange(start, start + len(words), dtype=np.uint64)
    if pass_no % 2:
        np.bitwise_xor(words, np.uint64(ALL_BITS), out=words)


class _File:
    """Unbuffered, write-through reads and writes of whole blocks from a page-aligned buffer."""

    def __init__(self, path: str):
        self.path = path
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateFileW.restype = wintypes.HANDLE
            k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
            for f in (k32.ReadFile, k32.WriteFile):
                f.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                              ctypes.c_void_p]
            k32.SetFilePointerEx.argtypes = [wintypes.HANDLE, ctypes.c_longlong, ctypes.c_void_p, wintypes.DWORD]
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            self.k32, self.ct, self.wt = k32, ctypes, wintypes
            # GENERIC_READ | GENERIC_WRITE, OPEN_ALWAYS, FILE_FLAG_NO_BUFFERING | FILE_FLAG_WRITE_THROUGH
            self.handle = k32.CreateFileW(path, 0xC0000000, 0, None, 4, 0x20000000 | 0x80000000, None)
            if self.handle in (None, wintypes.HANDLE(-1).value):
                raise OSError(ctypes.get_last_error(), f"cannot open {path} unbuffered")
        else:
            flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_DIRECT", 0) | getattr(os, "O_SYNC", 0)
            self.fd = os.open(path, flags, 0o600)

    def io(self, buf, block: int, write: bool) -> None:
        offset = block * BLOCK
        if sys.platform == "win32":
            ct = self.ct
            if not self.k32.SetFilePointerEx(self.handle, offset, None, 0):
                raise OSError(ct.get_last_error(), "seek failed")
            done = self.wt.DWORD(0)
            address = ct.addressof(ct.c_char.from_buffer(buf))
            ok = (self.k32.WriteFile if write else self.k32.ReadFile)(self.handle, address, BLOCK, ct.byref(done),
                                                                      None)
            if not ok or done.value != BLOCK:
                raise OSError(ct.get_last_error(), f"{'write' if write else 'read'} of block {block} failed")
        else:
            n = os.pwritev(self.fd, [buf], offset) if write else os.preadv(self.fd, [buf], offset)
            if n != BLOCK:
                raise OSError(0, f"{'write' if write else 'read'} of block {block}: {n} bytes")

    def close(self) -> None:
        if sys.platform == "win32":
            self.k32.CloseHandle(self.handle)
        else:
            os.close(self.fd)


class DriveStress:
    """start() the writer / checker thread, read() (MiB moved, wrong blocks) any time, stop() it and delete the
    test file. MiB is the unit of work (gb_per_unit), so the report shows MB/s."""
    gb_per_unit = 1 / 1024

    def __init__(self, folder: Optional[str] = None, size_bytes: Optional[int] = None):
        if folder is None:
            from app.paths import get_data_dir
            folder = str(get_data_dir())
        self.folder = folder
        self.path = str(Path(folder) / FILE_NAME)
        import shutil
        self.size = size_bytes if size_bytes is not None else test_size(shutil.disk_usage(folder).free)
        self.written = 0                        # bytes, for the note (wear)
        self.failure: Optional[str] = None
        self._moved = 0
        self._errors = 0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.workers = 1

    @property
    def gigabytes(self) -> float:
        return self.size / 1024 ** 3

    def start(self):
        if not self.size:
            raise RuntimeError("too little free space on the app's data drive for the test file "
                               f"(it needs {MIN_FREE_LEFT // 1024 ** 3} GB left over)")
        self._thread = threading.Thread(target=self._run, name="pcbm-drive-stress", daemon=True)
        self._thread.start()
        return self

    def _run(self) -> None:
        blocks = self.size // BLOCK
        buf, want = mmap.mmap(-1, BLOCK), mmap.mmap(-1, BLOCK)          # page-aligned, as unbuffered I/O needs
        f = None
        try:
            f = _File(self.path)
            pass_no = 0
            while not self._stop.is_set():
                for block in range(blocks):
                    fill(buf, block, pass_no)
                    f.io(buf, block, write=True)
                    self.written += BLOCK
                    self._moved += BLOCK // 2 ** 20
                    if self._stop.is_set():
                        return
                for _ in range(READS_PER_WRITE):
                    for block in range(blocks):
                        f.io(buf, block, write=False)
                        fill(want, block, pass_no)
                        if buf[:] != want[:]:
                            self._errors += 1
                        self._moved += BLOCK // 2 ** 20
                        if self._stop.is_set():
                            return
                pass_no += 1
        except Exception as e:                  # the drive or the OS refused: the run fails and says so
            self.failure = f"{type(e).__name__}: {e}"
        finally:
            if f is not None:
                f.close()
            buf.close()
            want.close()

    def read(self) -> tuple:
        return self._moved, self._errors

    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self, grace: float = 30.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(grace)
        try:
            os.remove(self.path)                # only the file this test created
        except OSError:
            pass


def available(folder: Optional[str] = None) -> tuple:
    try:
        import numpy  # noqa: F401
    except ImportError:
        return False, "numpy is not installed"
    import shutil
    if folder is None:
        from app.paths import get_data_dir
        folder = str(get_data_dir())
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return False, "the app's data folder is not there"
    size = test_size(free)
    if not size:
        return False, f"too little free space on the app's data drive ({free / 1024 ** 3:.0f} GB free)"
    return True, f"a {size / 1024 ** 3:.0f} GB test file on the app's data drive ({free / 1024 ** 3:.0f} GB free)"
