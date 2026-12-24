"""Arrange only the plugin host and the visible editor opened by this request."""

from contextlib import contextmanager, suppress
import ctypes as c
from ctypes import wintypes as w
from dataclasses import dataclass
import os
from pathlib import Path
import shutil


_MANUAL = "请手动并排插件和本次绘图窗口后审核。"


@dataclass(frozen=True)
class _Window:
    hwnd: int
    pid: int
    title: str


def capture_host():
    """Called synchronously on plugin submission, before opening any project."""
    if os.name != "nt":
        return None
    try:
        exe = shutil.which("lceda-pro.exe")
        if exe:
            desktop = _Windows(Path(exe).resolve(strict=True))
            host = desktop.editor(desktop.foreground())
            if host:
                return _Layout(desktop, host)
    except (OSError, AttributeError):
        # Older Windows releases may lack per-thread DPI awareness.
        return None


@dataclass(frozen=True)
class _Layout:
    desktop: object
    host: _Window

    def before(self):
        # Include hidden handles. An old editor being shown again can't be
        # mistaken for a new project, even on undo or a verification reopen.
        try:
            return self.desktop.handles()
        except OSError:
            return None

    def __call__(self, project, previous, windows):
        if not windows or self.host.hwnd not in windows:
            return _MANUAL
        # Never turn a transport/guard failure into a cosmetic layout warning.
        sessions = project.sessions()
        sid = project.sid
        row = sessions.get(sid, {})
        path = row.get("path")
        if (project.visible is not True or project.handoff or sid in previous
                or sessions.keys() - previous.keys() != {sid}
                or row.get("origin") != "cli" or row.get("headless") is not False
                or row.get("status") != "alive" or str(row.get("sessionId")) != sid
                or not isinstance(path, str) or not Path(path).is_absolute()
                or Path(path).resolve() != project.path):
            return "无法确认副本会话。" + _MANUAL
        desk = self.desktop
        try:
            added = [win for hwnd in desk.handles() - windows if (win := desk.editor(hwnd))]
            # A title may contain a version or a project name. Match the
            # entire current CLI title; never strip prefixes or suffixes.
            if (len(added) != 1 or row.get("title") != added[0].title
                    or Path(project.exe).resolve() != desk.exe
                    or desk.editor(self.host.hwnd) != self.host
                    or desk.foreground() not in (self.host.hwnd, added[0].hwnd)):
                return "窗口身份或焦点已变化。" + _MANUAL
            with desk.pixels():
                return _arrange(desk, self.host, added[0])
        except OSError:
            return "系统未完成窗口排列。" + _MANUAL


def _arrange(desk, host, drawing):
    # Use the host's monitor work area, including negative monitor origins.
    # The plugin body is 400 CSS pixels plus its margins and window chrome.
    left, top, right, bottom, dpi = desk.work(host)
    width = (448 * dpi + 95) // 96
    minimum = (600 * dpi + 95) // 96
    if right - left < width + minimum or bottom - top < (480 * dpi + 95) // 96:
        return "当前屏幕缩放下可用空间不足。" + _MANUAL
    moved, edge = [], left + width
    try:
        for win in (host, drawing):
            if desk.editor(win.hwnd) != win:
                raise OSError("Window changed")
            moved.append((win, desk.placement(win)))
            rect = (left, top, edge, bottom) if win == host else (edge, top, right, bottom)
            desk.move(win, rect)
            x, y, end, base = desk.bounds(win)
            # Some editors enforce a minimum window width. Give the canvas
            # the *actual* remaining space; don't let it cover either edge.
            if y != top or base != bottom:
                raise OSError("Window height constrained")
            if win == host:
                edge = end
                if x != left or edge < x + width or right - edge < minimum:
                    raise OSError("Host width constrained")
            elif x != edge or end != right:
                raise OSError("Drawing width constrained")
    except OSError:
        for win, old in reversed(moved):
            with suppress(OSError):
                if desk.editor(win.hwnd) == win:
                    desk.restore(win, old)
        raise
    return "左侧对话和审核，右侧查看原生画布。"


class _Monitor(c.Structure):
    _fields_ = [("size", w.DWORD), ("monitor", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]


class _Placement(c.Structure):
    _fields_ = [("length", w.UINT), ("flags", w.UINT), ("show", w.UINT),
                ("minimum", w.POINT), ("maximum", w.POINT), ("normal", w.RECT)]


def _ok(result):
    if not result:
        raise c.WinError()
    return result


class _Windows:
    """Win32 adapter. No GUI imports, DLL loads or desktop access at startup."""

    def __init__(self, exe):
        self.exe = exe
        self.user = u = c.WinDLL("user32", use_last_error=True)
        self.kernel = k = c.WinDLL("kernel32", use_last_error=True)
        self.callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        # Explicit pointer-sized results and arguments are required on Win64.
        def declare(api, result, *args):
            api.restype, api.argtypes = result, args

        declare(u.GetForegroundWindow, w.HWND)
        declare(u.EnumWindows, w.BOOL, self.callback, w.LPARAM)
        for fn in (u.IsWindowVisible, u.IsWindowEnabled, u.IsIconic, u.IsZoomed):
            declare(fn, w.BOOL, w.HWND)
        declare(u.GetWindow, w.HWND, w.HWND, w.UINT)
        declare(u.GetClassNameW, c.c_int, w.HWND, w.LPWSTR, c.c_int)
        declare(u.GetWindowTextW, c.c_int, w.HWND, w.LPWSTR, c.c_int)
        declare(u.GetWindowThreadProcessId, w.DWORD, w.HWND, w.LPDWORD)
        declare(k.OpenProcess, w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
        declare(k.QueryFullProcessImageNameW, w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, w.LPDWORD)
        declare(k.CloseHandle, w.BOOL, w.HANDLE)
        declare(u.SetThreadDpiAwarenessContext, w.HANDLE, w.HANDLE)
        declare(u.MonitorFromWindow, w.HMONITOR, w.HWND, w.DWORD)
        declare(u.GetMonitorInfoW, w.BOOL, w.HMONITOR, c.POINTER(_Monitor))
        declare(u.GetDpiForWindow, w.UINT, w.HWND)
        declare(u.GetWindowRect, w.BOOL, w.HWND, c.POINTER(w.RECT))
        declare(u.GetWindowPlacement, w.BOOL, w.HWND, c.POINTER(_Placement))
        declare(u.SetWindowPlacement, w.BOOL, w.HWND, c.POINTER(_Placement))
        declare(u.ShowWindow, w.BOOL, w.HWND, c.c_int)
        declare(u.SetWindowPos, w.BOOL, w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT)

    def foreground(self):
        return self.user.GetForegroundWindow()

    def handles(self):
        found = set()
        def collect(hwnd, _):
            found.add(hwnd)
            return True
        _ok(self.user.EnumWindows(self.callback(collect), 0))
        return found

    def editor(self, hwnd):
        u, k = self.user, self.kernel
        if (not hwnd or not u.IsWindowVisible(hwnd) or not u.IsWindowEnabled(hwnd)
                or u.IsIconic(hwnd) or u.GetWindow(hwnd, 4)):  # GW_OWNER excludes dialogs
            return None
        name = c.create_unicode_buffer(256)
        if not u.GetClassNameW(hwnd, name, len(name)) or name.value != "Chrome_WidgetWin_1":
            return None
        pid = w.DWORD()
        if not u.GetWindowThreadProcessId(hwnd, c.byref(pid)):
            return None
        proc = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not proc:
            return None
        try:
            path = c.create_unicode_buffer(32768)
            size = w.DWORD(len(path))
            if (not k.QueryFullProcessImageNameW(proc, 0, path, c.byref(size))
                    or Path(path.value).resolve() != self.exe):
                return None
        finally:
            k.CloseHandle(proc)
        title = c.create_unicode_buffer(2048)
        if 0 < u.GetWindowTextW(hwnd, title, len(title)) < len(title) - 1:
            return _Window(hwnd, pid.value, title.value)

    @contextmanager
    def pixels(self):
        # PER_MONITOR_AWARE_V2 applies only to this worker during the moves.
        previous = _ok(self.user.SetThreadDpiAwarenessContext(-4))
        try:
            yield
        finally:
            _ok(self.user.SetThreadDpiAwarenessContext(previous))

    def work(self, win):
        info = _Monitor(c.sizeof(_Monitor))
        monitor = _ok(self.user.MonitorFromWindow(win.hwnd, 2))
        _ok(self.user.GetMonitorInfoW(monitor, c.byref(info)))
        rect = info.work
        return rect.left, rect.top, rect.right, rect.bottom, _ok(self.user.GetDpiForWindow(win.hwnd))

    def placement(self, win):
        saved = _Placement(c.sizeof(_Placement))
        _ok(self.user.GetWindowPlacement(win.hwnd, c.byref(saved)))
        return saved

    def restore(self, win, saved):
        _ok(self.user.SetWindowPlacement(win.hwnd, c.byref(saved)))

    def move(self, win, rect):
        if self.user.IsZoomed(win.hwnd):
            self.user.ShowWindow(win.hwnd, 4)  # SW_SHOWNOACTIVATE
        x, y, end, base = rect
        # SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOOWNERZORDER
        _ok(self.user.SetWindowPos(win.hwnd, None, x, y, end - x, base - y, 0x214))

    def bounds(self, win):
        rect = w.RECT()
        _ok(self.user.GetWindowRect(win.hwnd, c.byref(rect)))
        return rect.left, rect.top, rect.right, rect.bottom
