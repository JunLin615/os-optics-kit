"""Windows: a child process that ends when this process ends, however this one ends (kit#148).

POSIX hands a child the run-directory lock instead (``live.capture._run_engine``: ``pass_fds``), so that the
directory stays busy while an Engine a killed wrapper left behind is still writing it. Windows has no such
inheritance for the byte locks the Kit takes, so there the child is put in a job object of its own whose only handle
is this process's, with ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``: when this process ends, by a clean exit, an exception,
Task Manager or ``TerminateProcess``, the system closes that handle and ends the child and every process it started
after it joined the job. The handle is not inheritable, so the child cannot keep its own job alive.

The child joins the job right after it was created. A process it starts before then (within the microseconds between
``CreateProcess`` and ``AssignProcessToJobObject``) is not in the job; a Python child has not run any of its own code
by then. Where Windows refuses the job (a process that already ended, or a job of this process's that may not hold
another job), ``kill_with_this_process`` returns None and the child lives on its own, as it did before.
"""

from __future__ import annotations

import subprocess
import sys
from typing import Any

#: JOBOBJECT_EXTENDED_LIMIT_INFORMATION (winnt.h) for SetInformationJobObject / QueryInformationJobObject
EXTENDED_LIMIT_INFORMATION = 9
KILL_ON_JOB_CLOSE = 0x2000


class Job:
    """A job object's handle; ``close()`` ends every process still in the job."""

    def __init__(self, handle: int) -> None:
        self.handle: int | None = handle

    def close(self) -> None:
        if self.handle is not None:
            _kernel32().CloseHandle(self.handle)
            self.handle = None


def _kernel32() -> Any:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    return kernel32


def _limits() -> Any:
    """A JOBOBJECT_EXTENDED_LIMIT_INFORMATION with only KILL_ON_JOB_CLOSE set."""
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount", "ReadTransferCount",
            "WriteTransferCount", "OtherTransferCount")]

    class Extended(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", IoCounters),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    info = Extended()
    info.BasicLimitInformation.LimitFlags = KILL_ON_JOB_CLOSE
    return info


def kill_with_this_process(proc: subprocess.Popen[Any]) -> Job | None:
    """Put ``proc`` in a new kill-on-close job held by this process alone (module docstring) and return it; None on
    other systems, and where Windows refuses (the child then lives on its own). ``Job.close()`` ends what is left
    in the job: call it once the child has ended."""
    if sys.platform != "win32":
        return None
    job: Job | None = None
    try:
        import ctypes

        kernel32 = _kernel32()
        handle = kernel32.CreateJobObjectW(None, None)  # no security attributes: not inheritable
        if not handle:
            return None
        job = Job(handle)
        info = _limits()
        if not (kernel32.SetInformationJobObject(handle, EXTENDED_LIMIT_INFORMATION, ctypes.byref(info),
                                                 ctypes.sizeof(info))
                and kernel32.AssignProcessToJobObject(handle, int(proc._handle))):  # type: ignore[attr-defined]
            job.close()  # the child is not in it: closing ends nothing
            return None
        return job
    except Exception:  # noqa: BLE001 - e.g. ctypes.ArgumentError, which is no OSError: the child then lives on its own
        # Assigning the child is the last call that can fail, so a job made here holds no process: closing it ends
        # nothing and only frees the handle.
        if job is not None:
            try:
                job.close()
            except Exception:  # noqa: BLE001 - a handle that cannot be closed is freed when this process ends
                pass
        return None
