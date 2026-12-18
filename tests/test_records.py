"""Parent aliases must work without permitting a redirected runs directory."""

import contextlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from copperpact.records import save


class ArchivePathTests(unittest.TestCase):
    def test_equivalent_working_directory(self):
        with tempfile.TemporaryDirectory() as work, contextlib.chdir(work):
            # Simulate two spellings of the same directory, even on non-Windows CI.
            child = Path(work) / "child"
            child.mkdir()
            with patch.object(Path, "cwd", return_value=child / ".."):
                result = save({"schema": "copperpact.requirements.v1"})
            self.assertEqual(result.parent.parent, Path("runs"))
            self.assertTrue(result.is_file())

    def test_redirected_output_is_rejected(self):
        with tempfile.TemporaryDirectory() as work, contextlib.chdir(work):
            real = Path.resolve
            other = Path(work) / "other"
            other.mkdir()

            def redirect(path, *args, **kwargs):
                # Simulate a redirected output without requiring link privileges.
                target = other if path.name == "runs" else path
                return real(target, *args, **kwargs)

            with patch.object(Path, "resolve", redirect):
                with self.assertRaisesRegex(OSError, "unexpected output root"):
                    save({"schema": "copperpact.design.v1"})
            self.assertFalse(list(Path("runs").iterdir()))
            self.assertFalse(list(other.iterdir()))
