"""Parent aliases must work without permitting a redirected runs directory."""

import contextlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from copperpact.records import read_request, save


class ArchivePathTests(unittest.TestCase):
    def test_arrangement_is_separate_and_not_an_arbitrary_filename(self):
        with tempfile.TemporaryDirectory() as work, contextlib.chdir(work):
            data = {"schema": "copperpact.arrangement.v1", "name": "../../other"}
            path = save(data)
            self.assertEqual(path.name, "arrangement.json")
            self.assertTrue(path.parent.name.startswith("layout-"))
            self.assertEqual(path.parent.parent, Path("runs"))
            self.assertEqual(read_request(path)[0], data)
            self.assertNotEqual(save(data), path)
            with self.assertRaises(ValueError):
                save(dict(data, schema="copperpact.arrangement.v2"))

    def test_equivalent_working_directory(self):
        with tempfile.TemporaryDirectory() as work, contextlib.chdir(work):
            # Simulate two spellings of the same directory, even on non-Windows CI.
            child = Path(work) / "child"
            child.mkdir()
            with patch.object(Path, "cwd", return_value=child / ".."):
                result = save({"schema": "copperpact.intent.v2"})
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
                    save({"schema": "copperpact.intent.v2"})
            self.assertFalse(list(Path("runs").iterdir()))
            self.assertFalse(list(other.iterdir()))
