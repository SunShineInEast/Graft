"""Keep a newly started Windows command and its descendants in one job."""

import ctypes
from ctypes import wintypes


class _ThreadEntry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("thread", wintypes.DWORD),
                ("owner", wintypes.DWORD), ("base", wintypes.LONG), ("delta", wintypes.LONG),
                ("flags", wintypes.DWORD)]


class WindowsJob:
    def __enter__(self):
        self.api = api = ctypes.windll.kernel32
        api.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
        api.CreateJobObjectW.restype = wintypes.HANDLE
        api.CloseHandle.argtypes = (wintypes.HANDLE,)
        api.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        api.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        self.handle = api.CreateJobObjectW(None, None)
        self.creation_flags = 4 if self.handle else 0  # CREATE_SUSPENDED
        self.assigned = False
        return self

    def __exit__(self, *exc):
        if self.handle:
            self.api.CloseHandle(self.handle)

    def start(self, process):
        if self.handle:
            # Popen holds the Windows process handle for this exact child.
            self.assigned = bool(self.api.AssignProcessToJobObject(self.handle, int(process._handle)))
            self._resume(process.pid)

    def terminate(self):
        return self.assigned and bool(self.api.TerminateJobObject(self.handle, 1))

    def _resume(self, pid):
        api = self.api
        api.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
        api.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        api.Thread32First.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ThreadEntry))
        api.Thread32Next.argtypes = api.Thread32First.argtypes
        api.OpenThread.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        api.OpenThread.restype = wintypes.HANDLE
        api.ResumeThread.argtypes = (wintypes.HANDLE,)
        api.ResumeThread.restype = wintypes.DWORD
        snapshot = api.CreateToolhelp32Snapshot(4, 0)  # TH32CS_SNAPTHREAD
        if not snapshot or snapshot == ctypes.c_void_p(-1).value:
            raise ctypes.WinError()
        try:
            entry = _ThreadEntry(size=ctypes.sizeof(_ThreadEntry))
            found = api.Thread32First(snapshot, ctypes.byref(entry))
            while found:
                if entry.owner == pid:
                    thread = api.OpenThread(2, False, entry.thread)  # THREAD_SUSPEND_RESUME
                    if not thread:
                        raise ctypes.WinError()
                    try:
                        if api.ResumeThread(thread) == 0xFFFFFFFF:
                            raise ctypes.WinError()
                        return
                    finally:
                        api.CloseHandle(thread)
                entry.size = ctypes.sizeof(_ThreadEntry)
                found = api.Thread32Next(snapshot, ctypes.byref(entry))
            raise OSError(f"Could not find the initial thread of command PID {pid}")
        finally:
            api.CloseHandle(snapshot)
