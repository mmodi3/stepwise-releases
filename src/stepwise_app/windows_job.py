"""A Windows job object: a group of programs that can be ended together."""

import ctypes
from ctypes import wintypes


class _Limits(ctypes.Structure):
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION, with its inner parts flattened."""

    _fields_ = (
        ("process_time", wintypes.LARGE_INTEGER),
        ("job_time", wintypes.LARGE_INTEGER),
        ("flags", wintypes.DWORD),
        ("min_working_set", ctypes.c_size_t),
        ("max_working_set", ctypes.c_size_t),
        ("active_processes", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", wintypes.DWORD),
        ("scheduling", wintypes.DWORD),
        ("io_counters", ctypes.c_uint64 * 6),
        ("memory", ctypes.c_size_t * 4),
    )


class _Thread(ctypes.Structure):
    """THREADENTRY32"""

    _fields_ = (
        ("size", wintypes.DWORD),
        ("usage", wintypes.DWORD),
        ("thread_id", wintypes.DWORD),
        ("process_id", wintypes.DWORD),
        ("base_priority", wintypes.LONG),
        ("delta_priority", wintypes.LONG),
        ("flags", wintypes.DWORD),
    )


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# Without these, ctypes passes handles as 32-bit numbers and cuts them on 64-bit Windows.
_kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
_kernel32.CreateJobObjectW.restype = wintypes.HANDLE
_kernel32.SetInformationJobObject.argtypes = (
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.POINTER(_Limits),
    wintypes.DWORD,
)
_kernel32.SetInformationJobObject.restype = wintypes.BOOL
_kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
_kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.OpenThread.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_kernel32.OpenThread.restype = wintypes.HANDLE
_kernel32.ResumeThread.argtypes = (wintypes.HANDLE,)
_kernel32.ResumeThread.restype = wintypes.DWORD
_kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.Thread32First.argtypes = (wintypes.HANDLE, ctypes.POINTER(_Thread))
_kernel32.Thread32First.restype = wintypes.BOOL
_kernel32.Thread32Next.argtypes = (wintypes.HANDLE, ctypes.POINTER(_Thread))
_kernel32.Thread32Next.restype = wintypes.BOOL


class Job:
    """Windows ends everything inside once this closes, even if our app crashes."""

    def __init__(self) -> None:
        self._handle: int | None = _check(_kernel32.CreateJobObjectW(None, None))
        limits = _Limits(flags=0x2000)  # end all on close; nothing may leave the group
        size = ctypes.sizeof(limits)
        try:
            _check(_kernel32.SetInformationJobObject(self._handle, 9, ctypes.byref(limits), size))
        except OSError:
            self.close()
            raise

    def add(self, pid: int) -> None:
        process = _check(_kernel32.OpenProcess(0x0101, False, pid))  # set quota, terminate
        try:
            _check(_kernel32.AssignProcessToJobObject(self._handle, process))
        finally:
            _kernel32.CloseHandle(process)

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle is not None:
            _kernel32.CloseHandle(handle)


def wake(pid: int) -> None:
    """Let a program that was started paused begin to run."""
    threads = _kernel32.CreateToolhelp32Snapshot(4, 0)  # every thread on the computer
    if threads == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = _Thread(size=ctypes.sizeof(_Thread))
        more = _check(_kernel32.Thread32First(threads, ctypes.byref(entry)))
        while more:
            if entry.process_id == pid:
                thread = _check(_kernel32.OpenThread(2, False, entry.thread_id))  # resume
                _kernel32.ResumeThread(thread)
                _kernel32.CloseHandle(thread)
            more = _kernel32.Thread32Next(threads, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(threads)


def _check(result: int) -> int:
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    return result
