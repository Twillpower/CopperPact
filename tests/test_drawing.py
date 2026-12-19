from contextlib import nullcontext, redirect_stdout, redirect_stderr
from importlib.resources import files
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from copperpact.cli import main
from copperpact.drawing import draw, reopen
from copperpact.library import EdaError
from copperpact.sheet import prepare
from tests.test_sheet import fixture, readback


class DrawingTests(unittest.TestCase):
    def test_resource_and_explicit_preview(self):
        code = files("copperpact").joinpath("sheet.js").read_text("utf8")
        self.assertIn("sch_Drc.check(true,false,true)", code)
        self.assertNotRegex(code, r"(?i)loadlab|examples[/\\]|C[0-9]{4,}|eval\(")
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        paths = []
        for i, data in enumerate(fixture()):
            path = root / f"{i}.json"
            path.write_text(json.dumps(data), encoding="utf8")
            paths.append(str(path))
        out = io.StringIO()
        args = ["draw", paths[0], "--expected", paths[1], "--library", paths[2], "--json"]
        with patch("subprocess.run") as host, redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.assertEqual(main(args), 5)
            self.assertEqual(json.loads(out.getvalue())["mode"], "preview")
            self.assertEqual(main(args+["--approve", "old"]), 2)
            host.assert_not_called()

    def test_host_unavailable(self):
        job = prepare(*fixture())
        from copperpact.contract import digest
        with patch("copperpact.library.shutil.which", return_value=None), self.assertRaises(EdaError):
            draw(job, digest(job))

    def test_export_failure(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        project = Mock(folder=root)
        project.opened.return_value = nullcontext()
        with patch("copperpact.drawing.invoke", return_value=readback()), self.assertRaises(EdaError):
            reopen(project, prepare(*fixture()), {}, "mock")
        self.assertFalse(list(root.iterdir()))

    def test_wire_coverage(self):
        from copperpact.sheet import verify
        for change in ("extra", "omit", "offset"):
            observed = readback()
            if change == "extra":
                observed["wires"].append(dict(id="more", line=[1,2,3,2], net="B"))
            elif change == "omit":
                observed["wires"].pop()
            else:
                observed["wires"][0]["line"][0] += 5
            with self.assertRaises(ValueError):
                verify(prepare(*fixture()), observed)
