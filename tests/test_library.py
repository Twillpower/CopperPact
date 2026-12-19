from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from copperpact import library


class LibraryTests(unittest.TestCase):
    def test_input(self):
        with patch.object(library, "Project") as project:
            for codes in ([], ["C1", "C1"], ["C2;"], ["--help"], ["C１"]):
                with self.assertRaises(ValueError):
                    library.lookup(codes)
            project.assert_not_called()

    def test_missing_geometry(self):
        self.assertFalse(library.complete({"code": "C1"}))

    def test_pin_pad_match(self):
        record = dict(code="C1", name="part", device="d", footprint="f", symbol="s",
                      pins=[["1", "A"], ["2", "B"]], pads=["2", "1"])
        self.assertTrue(library.complete(record))
        for pads in ([], ["1", "3"], ["1", "1"], ["1", None]):
            self.assertFalse(library.complete(dict(record, pads=pads)))

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.project = object.__new__(library.Project)
        self.project.path = root.resolve() / "probe.eprj3"
        sheet = root / "sch" / "new"
        sheet.mkdir(parents=True)
        (sheet / "blank.esch2").touch()
        self.owner = dict(origin="cli", headless=True, path=str(self.project.path))
        self.session = {"1": self.owner}

    def test_exception_still_closes(self):
        p = self.project
        with patch.object(p, "sessions", side_effect=[{}, self.session, self.session, self.session]), \
                patch.object(p, "call", side_effect=[dict(sessionId=1), True, dict(status="closed")]) as call:
            with self.assertRaisesRegex(ValueError, "probe"):
                with p.opened():
                    raise ValueError("probe")
            call.assert_called_with("session", "close", "--session", "1", "--destroy", "true")

    def test_wrong_owner_or_reuse(self):
        p = self.project
        for previous in (self.session, {}):
            with patch.object(p, "sessions", side_effect=[previous, {}, {}]), \
                    patch.object(p, "call", return_value=dict(sessionId=1)) as call:
                with self.assertRaises(library.EdaError):
                    with p.opened():
                        self.fail()
                self.assertEqual(call.call_count, 1)

    def test_existing_page_requires_positive_readiness(self):
        p = self.project
        replies = [dict(sessionId=1), {"ready":False}, True, dict(status="closed")]
        with patch.object(p, "sessions", side_effect=[{}, *[self.session]*4]), \
                patch.object(p, "call", side_effect=replies) as call, patch("time.sleep"):
            with p.opened():
                self.assertEqual(p.sid,"1")
        for request in call.call_args_list[1:3]:
            self.assertEqual(request.args[:5], ("invoke","--session","1","--timeout","120000"))
            self.assertIn("getReadyState",request.args[6])
            self.assertIn("waitForReady",request.args[6])
            self.assertIn("getAllBoardsInfo",request.args[6])
        self.assertIsNone(p.sid)
