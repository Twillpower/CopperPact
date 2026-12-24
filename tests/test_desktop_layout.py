"""All window, session and geometry observations here are synthetic."""

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from copperpact import desktop_layout as layout


class Desktop:
    exe = Path("lceda-pro.exe").resolve()
    host = layout._Window(10, 11, "Editor")
    old = layout._Window(20, 11, "Design | Editor")
    drawing = layout._Window(30, 42, "Design | Editor")
    area = (0, 0, 1366, 728, 96)
    focus = host.hwnd

    def __init__(self):
        self.windows = {10: self.host, 20: self.old, 25: None}
        self.rects = {}
        self.moves = []
        self.restored = []
        self.enforced = {}

    def foreground(self):
        return self.focus

    def handles(self):
        return set(self.windows)

    def editor(self, hwnd):
        return self.windows.get(hwnd)

    def pixels(self):
        return nullcontext()

    def work(self, win):
        return self.area

    def placement(self, win):
        return self.rects.get(win)

    def move(self, win, rect):
        self.moves.append(win)
        self.rects[win] = self.enforced.get(win, rect)

    def bounds(self, win):
        return self.rects[win]

    def restore(self, win, rect):
        self.restored.append(win)
        self.rects[win] = rect


class DesktopLayoutTest(unittest.TestCase):
    def setUp(self):
        self.d = d = Desktop()
        self.layout = layout._Layout(d, d.host)
        self.windows = self.layout.before()
        d.windows[30] = d.drawing
        d.focus = 30
        self.path = Path("Temporary Design.eprj3").resolve()
        self.previous = {"old": {}}
        self.row = dict(sessionId="new", origin="cli", title=d.drawing.title,
                        path=str(self.path), headless=False, status="alive")
        self.sessions = {**self.previous, "new": self.row}
        self.project = SimpleNamespace(sessions=lambda: self.sessions, path=self.path,
                                       sid="new", visible=True, handoff=False, exe=d.exe)

    def arrange(self):
        return self.layout(self.project, self.previous, self.windows)

    def test_capture_requires_matching_foreground(self):
        with patch.object(layout, "os", SimpleNamespace(name="nt")), \
                patch.object(layout, "shutil", SimpleNamespace(which=lambda _: __file__)), \
                patch.object(layout, "_Windows", return_value=self.d):
            self.d.focus = 10
            self.assertEqual(layout.capture_host(), self.layout)
            self.d.focus = 99
            self.assertIsNone(layout.capture_host())
            self.d.foreground = Mock(side_effect=OSError)
            self.assertIsNone(layout.capture_host())

    def test_distinct_process_same_exe_only_new_window_undo_rechecks(self):
        d = self.d
        self.assertIn("右侧", self.arrange())
        self.assertEqual(d.rects, {d.host: (0, 0, 448, 728), d.drawing: (448, 0, 1366, 728)})
        self.windows = self.layout.before()
        d.focus = 10
        self.row["title"] = "另一个工程"
        d.windows[40] = new = layout._Window(40, 11, "另一个工程")
        self.assertIn("右侧", self.arrange())
        self.assertEqual(d.moves, [d.host, d.drawing, d.host, new])

    def test_scaled_secondary_display_and_host_minimum(self):
        d = self.d
        d.area = (-1920, 45, 0, 1080, 144)
        self.assertIn("右侧", self.arrange())
        self.assertEqual(d.rects[d.host], (-1920, 45, -1248, 1080))
        d.enforced[d.host] = (-1920, 45, -1100, 1080)
        self.assertIn("右侧", self.arrange())
        self.assertEqual(d.rects[d.drawing], (-1100, 45, 0, 1080))

    def test_version_suffix_must_also_match_cli_session_title(self):
        d = self.d
        d.windows[30] = layout._Window(30, 42, d.drawing.title + " - V4.1.128")
        self.assertIn("手动", self.arrange())
        self.assertFalse(d.moves)
        self.row["title"] = d.windows[30].title
        self.assertIn("右侧", self.arrange())

    def test_failed_or_ambiguous_ownership_never_moves_either_window(self):
        for change in (dict(origin="user"), dict(status="closed"), dict(headless=True),
                       dict(headless=0), dict(title="other"), dict(title=None),
                       dict(path="relative"), dict(path=str(self.path.parent)), dict(sessionId="old")):
            with self.subTest(change=change), patch.dict(self.row, change):
                self.assertIn("手动", self.arrange())
        with patch.dict(self.sessions, other={}):
            self.assertIn("手动", self.arrange())
        with patch.dict(self.previous, new={}):
            self.assertIn("手动", self.arrange())
        self.project.handoff = True
        self.assertIn("手动", self.arrange())
        self.project.handoff = False
        self.project.exe = Path("elsewhere") / self.d.exe.name
        self.assertIn("手动", self.arrange())
        self.assertFalse(self.d.moves)
        self.project.sessions = Mock(side_effect=OSError("transport"))
        with self.assertRaisesRegex(OSError, "transport"):
            self.arrange()

    def test_ignore_preexisting_hidden_windows_focus_switches_and_handle_reuse(self):
        d = self.d
        with patch.dict(d.windows, {40: layout._Window(40, 11, "Other")}):
            self.assertIn("手动", self.arrange())
        with patch.dict(d.windows, {10: layout._Window(10, 66, d.host.title)}):
            self.assertIn("手动", self.arrange())
        d.focus = 20
        self.assertIn("手动", self.arrange())
        d.focus = 10
        del d.windows[30]
        d.windows[25] = layout._Window(25, 11, d.drawing.title)
        self.assertIn("手动", self.arrange())
        self.assertFalse(d.moves)

    def test_short_display_and_rollback_if_drawing_would_overlap(self):
        d = self.d
        d.area = (0, 0, 1280, 720, 144)
        self.assertIn("手动", self.arrange())
        self.assertFalse(d.moves)
        d.area = (0, 0, 1200, 680, 96)
        d.enforced[d.drawing] = (200, 0, 1200, 680)
        self.assertIn("手动", self.arrange())
        self.assertEqual(d.restored, [d.drawing, d.host])

    def test_missing_windows_snapshot_is_never_an_empty_desktop(self):
        self.d.handles = Mock(side_effect=OSError)
        self.windows = self.layout.before()
        self.assertIn("手动", self.arrange())
        self.assertFalse(self.d.moves)


class MockWin32Test(unittest.TestCase):
    def setUp(self):
        # Patch before constructing the adapter, also on non-Windows hosts.
        self.api = Mock()
        self.enterContext(patch.object(layout.c, "WinDLL", create=True, return_value=self.api))
        self.enterContext(patch.object(layout.c, "WINFUNCTYPE", create=True, return_value=lambda fn: fn))
        self.desktop = layout._Windows(Desktop.exe)

    def test_process_path_is_checked_before_title_is_read(self):
        api = self.api
        api.GetWindow.return_value = 0
        api.IsIconic.return_value = False
        api.OpenProcess.return_value = 731

        def write_string(buffer, value):
            buffer.value = value
            return len(value)

        def pid(_, pointer):
            layout.c.cast(pointer, layout.w.LPDWORD)[0] = 372
            return 461

        api.GetWindowThreadProcessId.side_effect = pid
        api.GetClassNameW.side_effect = lambda _, buf, n: write_string(buf, "Chrome_WidgetWin_1")
        api.GetWindowTextW.side_effect = lambda _, buf, n: write_string(buf, "Application")
        other = Desktop.exe.parent / "Other" / Desktop.exe.name
        api.QueryFullProcessImageNameW.side_effect = lambda p, _, buf, n: write_string(buf, str(other))
        self.assertIsNone(self.desktop.editor(101))
        api.GetWindowTextW.assert_not_called()
        api.CloseHandle.assert_called_once_with(731)
        api.QueryFullProcessImageNameW.side_effect = lambda p, _, buf, n: write_string(buf, str(Desktop.exe))
        self.assertEqual(self.desktop.editor(101), layout._Window(101, 372, "Application"))
        api.GetWindow.return_value = 101  # owned dialog
        self.assertIsNone(self.desktop.editor(202))
        self.assertEqual(api.CloseHandle.call_count, 2)

    def test_dpi_context_restored_and_maximized_window_not_activated(self):
        api = self.api
        api.SetThreadDpiAwarenessContext.return_value = 175
        api.IsZoomed.return_value = True
        win = layout._Window(2**32 + 90, 88, "Application")
        with self.assertRaises(OSError), self.desktop.pixels():
            self.desktop.move(win, (-800, 100, -150, 900))
            raise OSError("synthetic")
        self.assertEqual([args.args[0] for args in api.SetThreadDpiAwarenessContext.call_args_list], [-4, 175])
        api.ShowWindow.assert_called_once_with(win.hwnd, 4)
        api.SetWindowPos.assert_called_once_with(win.hwnd, None, -800, 100, 650, 800, 0x214)
