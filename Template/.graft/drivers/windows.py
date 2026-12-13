"""Windows primitives for finding an owned listener and moving its windows."""

import ctypes
import socket
import struct
from contextlib import contextmanager
from ctypes import wintypes


_LISTENERS_WITH_PID = 3
_INSUFFICIENT_BUFFER = 122
_TCP_ROW = struct.Struct("<6I")
_WINDOW_SIZE = (1280, 800)
_VISIBLE_POSITION = (100, 100)
_PARKED_POSITION = (-2400, 100)


@contextmanager
def process_identity(pid):
    """Hold a Windows process handle while checking its creation time."""
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    handle = kernel.OpenProcess(0x101000, False, pid)  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        raise ctypes.WinError()
    try:
        status = kernel.WaitForSingleObject(handle, 0)
        if status == 0xFFFFFFFF:
            raise ctypes.WinError()
        if status != 258:  # WAIT_TIMEOUT means the process is still running.
            raise ProcessLookupError(f"Edge PID {pid} has already exited")
        created, exited, system, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in (created, exited, system, user))):
            raise ctypes.WinError()
        yield (created.dwHighDateTime << 32) | created.dwLowDateTime
    finally:
        kernel.CloseHandle(handle)


def loopback_listener_pids(port):
    api = ctypes.windll.iphlpapi.GetExtendedTcpTable
    api.argtypes = (wintypes.LPVOID, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL,
                    wintypes.ULONG, ctypes.c_int, wintypes.ULONG)
    api.restype = wintypes.DWORD
    size = wintypes.DWORD()
    buffer = None
    for _ in range(4):
        result = api(buffer, ctypes.byref(size), False, socket.AF_INET, _LISTENERS_WITH_PID, 0)
        if result == 0 and buffer is not None:
            break
        if result != _INSUFFICIENT_BUFFER:
            raise ctypes.WinError(result)
        buffer = ctypes.create_string_buffer(size.value)
    else:
        raise ctypes.WinError(_INSUFFICIENT_BUFFER)

    count = struct.unpack_from("<I", buffer)[0]
    loopback = int.from_bytes(socket.inet_aton("127.0.0.1"), "little")
    return {
        pid for _, address, raw_port, _, _, pid in
        _TCP_ROW.iter_unpack(buffer.raw[4:4 + count * _TCP_ROW.size])
        if address in (0, loopback) and socket.ntohs(raw_port & 0xFFFF) == port
    }


def _edge_windows(pid):
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = (callback_type, wintypes.LPARAM)
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    windows = []

    @callback_type
    def collect(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            name = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, name, len(name))
            if name.value == "Chrome_WidgetWin_1":
                windows.append(hwnd)
        return True

    user32.EnumWindows(collect, 0)
    return windows


def _window_api():
    user32 = ctypes.windll.user32
    user32.ShowWindowAsync.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wintypes.UINT)
    user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
    return user32


def place_edge_windows(pid, *, visible):
    user32 = _window_api()
    windows = _edge_windows(pid)
    moved = []
    for hwnd in windows:
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid:
            continue
        if visible:
            user32.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
            if user32.SetWindowPos(hwnd, None, *_VISIBLE_POSITION, *_WINDOW_SIZE, 0x4000):
                moved.append(hwnd)
        else:
            # Move the real window offscreen without activating or minimizing it.
            if user32.SetWindowPos(hwnd, None, *_PARKED_POSITION, *_WINDOW_SIZE, 0x4014):
                user32.ShowWindowAsync(hwnd, 4)  # SW_SHOWNOACTIVATE
                moved.append(hwnd)
    if visible and moved:
        user32.SetForegroundWindow(moved[0])
    return bool(moved)


def split_work_area(left, top, right, bottom):
    width, height = right - left, bottom - top
    half = width // 2
    return (left, top, half, height), (left + half, top, width - half, height)


def layout_edge_windows(pid, layout):
    windows = _edge_windows(pid)
    if not windows:
        return False
    edge = windows[0]
    user32 = _window_api()
    if layout == "maximized":
        result = user32.ShowWindowAsync(edge, 3)  # SW_MAXIMIZE
        user32.SetForegroundWindow(edge)
        return bool(result)

    kernel = ctypes.windll.kernel32
    kernel.GetConsoleWindow.restype = wintypes.HWND
    terminal = kernel.GetConsoleWindow()
    if not terminal or not user32.IsWindowVisible(terminal):
        user32.GetForegroundWindow.restype = wintypes.HWND
        terminal = user32.GetForegroundWindow()
        window_class = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(terminal, window_class, len(window_class))
        if window_class.value not in {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"}:
            raise OSError("Focus the GRAFT console before tiling its windows")

    class MonitorInfo(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT),
                    ("work", wintypes.RECT), ("flags", wintypes.DWORD)]

    user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
    user32.MonitorFromWindow.restype = wintypes.HANDLE
    user32.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.POINTER(MonitorInfo))
    info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
    if not user32.GetMonitorInfoW(user32.MonitorFromWindow(terminal, 2), ctypes.byref(info)):
        raise ctypes.WinError()
    left, right = split_work_area(info.work.left, info.work.top, info.work.right, info.work.bottom)
    terminal_bounds, edge_bounds = (right, left) if layout == "swapped" else (left, right)
    for hwnd, bounds in ((terminal, terminal_bounds), (edge, edge_bounds)):
        user32.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
        if not user32.SetWindowPos(hwnd, None, *bounds, 0x4014):
            raise ctypes.WinError()
    return True
