"""Read-only view of another Windows process's memory (telemetry only; never an output path).

The handle is opened with PROCESS_QUERY_INFORMATION | PROCESS_VM_READ and nothing else, so this module cannot
write to the game, inject, or send input. Controller output stays with the Governor.

`Reader` is the small interface the rest of the telemetry code uses (`read(addr, n)`), so decoding can be
tested against `BytesReader` (SYNTHETIC) with no process at all.
"""

import ctypes as c
import struct
from ctypes import wintypes as w
from dataclasses import dataclass

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
PAGE_NOACCESS = 0x01
PAGE_GUARD = 0x100
WRITABLE = 0x04 | 0x08 | 0x40 | 0x80  # READWRITE, WRITECOPY, EXECUTE_READWRITE, EXECUTE_WRITECOPY
MEM_IMAGE, MEM_PRIVATE = 0x1000000, 0x20000
LIST_MODULES_ALL = 0x03


class Reader:
    """Anything that can return bytes at an address. Returns None when the range is unreadable."""

    def read(self, addr, n):
        raise NotImplementedError

    def u8(self, addr):
        b = self.read(addr, 1)
        return None if b is None else b[0]

    def unpack(self, fmt, addr):
        size = struct.calcsize("<" + fmt)
        b = self.read(addr, size)
        return None if b is None or len(b) != size else struct.unpack("<" + fmt, b)


class BytesReader(Reader):
    """SYNTHETIC reader over {address: bytes} blocks, for tests."""

    def __init__(self, blocks):
        self.blocks = dict(blocks)

    def read(self, addr, n):
        for base, data in self.blocks.items():
            if base <= addr and addr + n <= base + len(data):
                return bytes(data[addr - base : addr - base + n])
        return None


class _MBI(c.Structure):
    _fields_ = [
        ("BaseAddress", c.c_void_p),
        ("AllocationBase", c.c_void_p),
        ("AllocationProtect", w.DWORD),
        ("PartitionId", w.WORD),
        ("RegionSize", c.c_size_t),
        ("State", w.DWORD),
        ("Protect", w.DWORD),
        ("Type", w.DWORD),
    ]


@dataclass(frozen=True)
class Region:
    base: int
    size: int
    protect: int
    kind: int

    @property
    def writable(self):
        return bool(self.protect & WRITABLE)


class ProcessReader(Reader):
    def __init__(self, pid):
        k = c.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = w.HANDLE
        k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        k.ReadProcessMemory.argtypes = [w.HANDLE, c.c_void_p, c.c_void_p, c.c_size_t, c.POINTER(c.c_size_t)]
        k.VirtualQueryEx.argtypes = [w.HANDLE, c.c_void_p, c.POINTER(_MBI), c.c_size_t]
        k.VirtualQueryEx.restype = c.c_size_t
        k.CloseHandle.argtypes = [w.HANDLE]
        self._k = k
        self.pid = pid
        self.handle = k.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
        if not self.handle:
            raise OSError(c.get_last_error(), f"cannot open process {pid} for reading")

    def close(self):
        if self.handle:
            self._k.CloseHandle(self.handle)
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def read(self, addr, n):
        if not self.handle or addr <= 0 or n <= 0:
            return None
        buf = c.create_string_buffer(n)
        got = c.c_size_t(0)
        ok = self._k.ReadProcessMemory(self.handle, c.c_void_p(addr), buf, n, c.byref(got))
        if not ok or got.value != n:
            return None
        return buf.raw

    def regions(self, top=0x7FFF0000, writable_only=False):
        addr = 0
        mbi = _MBI()
        while addr < top:
            if not self._k.VirtualQueryEx(self.handle, c.c_void_p(addr), c.byref(mbi), c.sizeof(mbi)):
                break
            base, size = mbi.BaseAddress or 0, mbi.RegionSize
            if mbi.State == MEM_COMMIT and not (mbi.Protect & (PAGE_NOACCESS | PAGE_GUARD)):
                r = Region(base, size, mbi.Protect, mbi.Type)
                if r.writable or not writable_only:
                    yield r
            addr = base + size
            if size == 0:
                break

    def module_base(self, name="mgsi.exe"):
        """Image base of the named module (32-bit target seen from a 64-bit reader)."""
        psapi = c.WinDLL("psapi", use_last_error=True)
        psapi.EnumProcessModulesEx.argtypes = [w.HANDLE, c.POINTER(c.c_void_p), w.DWORD, c.POINTER(w.DWORD), w.DWORD]
        psapi.GetModuleBaseNameW.argtypes = [w.HANDLE, c.c_void_p, w.LPWSTR, w.DWORD]
        arr = (c.c_void_p * 1024)()
        need = w.DWORD(0)
        if not psapi.EnumProcessModulesEx(self.handle, arr, c.sizeof(arr), c.byref(need), LIST_MODULES_ALL):
            return None
        for i in range(need.value // c.sizeof(c.c_void_p)):
            buf = c.create_unicode_buffer(260)
            psapi.GetModuleBaseNameW(self.handle, arr[i], buf, 260)
            if buf.value.lower() == name.lower():
                return int(arr[i])
        return None
