"""Offline faults at export, reopen and the next capture. No editor is called."""
import base64
from contextlib import chdir, nullcontext
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import zlib

from copperpact.drawing import reopen, store
from copperpact.library import EdaError
from copperpact.revision import capture, snapshot
from copperpact.sheet import prepare
from copperpact.workspace import fingerprint
from tests.test_sheet import fixture, readback


# Independent 1x1 grayscale images with distinct pixels.
PNG_BASE64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg=="
PNG = base64.b64decode(PNG_BASE64)
OTHER = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGP4DwABAQEAsTj2FAAAAABJRU5ErkJggg==")


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.job = prepare(*fixture())
        self.obs = dict(readback(), page="page", preview=PNG_BASE64)
        self.receipt = dict(page="page", ids={p["ref"]:p["primitive"] for p in self.obs["parts"]})
        self.root = self.project("source").folder
        store(self.root, "drawing.json", self.job)
        store(self.root, "receipt.json", self.receipt)

    def project(self, suffix):
        folder = Path.cwd()/"runs"/("drawing-"+suffix)
        circuit = folder/"Circuit"
        circuit.mkdir(parents=True, exist_ok=True)
        if not (circuit/"Circuit.eprj3").exists():
            (circuit/"Circuit.eprj3").write_text("{}")
            (circuit/"page.esch2").write_text("saved")
        mock = Mock(folder=folder)
        mock.opened.return_value = nullcontext()
        mock.check_host.return_value = "offline"
        return mock

    def read(self, **changes):
        with patch("copperpact.drawing.invoke", return_value=dict(self.obs, **changes)):
            return reopen(self.project("source"), self.job, self.receipt, "offline")

    def rejected(self):
        with patch("copperpact.revision.clone") as clone, self.assertRaises(ValueError):
            capture(self.root)
        clone.assert_not_called()

    def test_truncated_export_and_corrupt_scans_cannot_publish(self):
        # Valid chunk CRC and IEND but invalid compressed data, row length or filter.
        def replace_data(payload):
            body = b"IDAT"+payload
            return PNG[:33]+len(payload).to_bytes(4,"big")+body+zlib.crc32(body).to_bytes(4,"big")+PNG[-12:]
        bad = (PNG[:8], PNG[:-1], PNG[:-12], PNG+b"old", PNG[:43]+b"\0"+PNG[44:],
               replace_data(b"broken"), replace_data(zlib.compress(b"\0")),
               replace_data(zlib.compress(b"\5\0")), replace_data(zlib.compress(b"\0"*1000)))
        for value in (None, "!", *(base64.b64encode(b).decode() for b in bad)):
            with self.subTest(value=value), self.assertRaisesRegex(EdaError, "预览导出失败"):
                self.read(preview=value)
        self.assertFalse((self.root/"report.json").exists())
        self.assertFalse((self.root/"sheet.png").exists())
        self.rejected()

    def test_failed_export_or_interrupted_capture_never_becomes_a_baseline(self):
        def interrupted(folder, encoded):
            (folder/"sheet.png").write_bytes(PNG[:30])
            raise OSError("disk full")
        with patch("copperpact.drawing.save_preview", side_effect=interrupted), \
                self.assertRaisesRegex(EdaError, "重开核验失败.*disk full"):
            self.read()
        self.rejected()
        with self.assertRaisesRegex(EdaError, "拒绝复用"):
            self.read()
        (self.root/"sheet.png").unlink()
        self.read()
        target = self.project("partial")
        with patch("copperpact.revision.clone",return_value=target), \
                patch("copperpact.drawing.invoke", return_value=self.obs), \
                patch("copperpact.drawing.fingerprint",side_effect=OSError("read interrupted")), \
                self.assertRaisesRegex(EdaError,"read interrupted"):
            capture(self.root)
        self.root = target.folder
        self.assertTrue((self.root/"observed.json").exists())
        self.assertFalse((self.root/"report.json").exists())
        self.rejected()

    def test_missing_page_and_unexecuted_rules_reject_before_report(self):
        for fault in (dict(page="other"), dict(pages=0), dict(pages=True), dict(pages=1.0),
                      dict(drc=None), dict(parts=None)):
            with self.subTest(fault=fault), self.assertRaisesRegex(EdaError, "重开核验失败"):
                self.read(**fault)
            self.assertFalse((self.root/"report.json").exists())
            self.rejected()
            (self.root/"sheet.png").unlink()

    def test_success_report_binds_image_and_cannot_be_reused(self):
        report = self.read()
        self.assertEqual(report["preview_sha256"], sha256(PNG).hexdigest())
        self.assertFalse(report["release_allowed"])
        self.assertEqual(snapshot(self.root)[-1], report["project_sha256"])
        with self.assertRaisesRegex(EdaError, "拒绝复用"):
            self.read()
        (self.root/"sheet.png").write_bytes(OTHER)
        with self.assertRaisesRegex(ValueError, "预览"):
            snapshot(self.root)
        self.rejected()

    def test_historical_report_requires_complete_image_without_rewriting(self):
        report = self.read()
        del report["preview_sha256"], report["receipt_sha256"]
        path = self.root/"report.json"
        path.write_text(json.dumps(report))
        original = path.read_bytes()
        with self.assertWarnsRegex(RuntimeWarning, "历史报告"):
            snapshot(self.root)
        self.assertEqual(path.read_bytes(), original)
        (self.root/"sheet.png").write_bytes(PNG[:8])
        self.rejected()

    def test_failed_or_mismatched_draw_requires_fresh_evidence(self):
        report = self.read()
        for changes in (dict(consistent=False), dict(input_sha256="old"), dict(observed_sha256="old"),
                        dict(receipt_sha256="old"), dict(project_sha256=None),
                        dict(release_allowed=True), dict(checks={})):
            (self.root/"report.json").write_text(json.dumps(dict(report, **changes)))
            self.rejected()

    def test_user_saved_changes_are_captured_from_the_new_bytes(self):
        self.read()
        source = self.root/"Circuit"/"page.esch2"
        source.write_text("manual edit")
        with self.assertRaisesRegex(ValueError, "工程已修改"):
            snapshot(self.root)
        dest = self.project("capture")
        (dest.folder/"Circuit"/"page.esch2").write_bytes(source.read_bytes())
        current = fingerprint(self.root)
        with patch("copperpact.revision.clone", return_value=dest) as clone, \
                patch("copperpact.drawing.invoke", return_value=self.obs):
            result = capture(self.root)
        clone.assert_called_once_with(self.root.resolve(strict=True), current)
        self.assertEqual(result["folder"], dest.folder.resolve(strict=True).as_posix())
        self.assertEqual(result["project_sha256"], current)
        self.assertEqual(snapshot(dest.folder)[-1], current)
        self.assertEqual(source.read_text(), "manual edit")
