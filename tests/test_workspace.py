from contextlib import chdir
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from copperpact.library import EdaError
from copperpact.workspace import clone, fingerprint


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))
        self.root = Path("runs/drawing-abc")
        self.page = self.root / "Circuit/sch/pages/P1.esch2"
        self.page.parent.mkdir(parents=True)
        (self.root/"Circuit/Circuit.eprj3").write_text("{}")
        self.page.write_text("first")

    def test_clone(self):
        expected = fingerprint(self.root)
        with patch("copperpact.library.shutil.which", return_value="mock"):
            project = clone(self.root, expected)
        self.assertEqual(fingerprint(project.folder), expected)
        (project.path.parent/"sch/pages/P1.esch2").write_text("different")
        self.assertNotEqual(fingerprint(project.folder), expected)
        self.assertEqual(fingerprint(self.root), expected)

    def test_changed_or_unknown(self):
        expected = fingerprint(self.root)
        self.page.write_text("hand edit")
        with self.assertRaises(EdaError):
            clone(self.root, expected)
        (self.page.parent/"extra.esch2").touch()
        with self.assertRaises(ValueError):
            fingerprint(self.root)
        with self.assertRaises(ValueError):
            fingerprint(Path.cwd())

    def test_unknown_files(self):
        (self.page.parent/"unexpected.txt").touch()
        with self.assertRaises(ValueError):
            fingerprint(self.root)
