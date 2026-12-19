"""Equal geometry must not hide a foreign project or a stale input digest.

Legacy observations remain comparable but unbound. A newly captured or moved
sheet must name its current inputs, retain pin diagnostics and protect edits.
"""
from contextlib import chdir, nullcontext
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from copperpact.contract import digest
from copperpact.drawing import reopen, store
from copperpact.revision import merge, revise, snapshot, translate
from copperpact.sheet import prepare, verify
from copperpact.workspace import fingerprint
from tests.test_recovery import PNG, PNG_BASE64
from tests.test_revision import request
from tests.test_sheet import fixture, readback


class ObservationIdentityTests(unittest.TestCase):
    def setUp(self):
        self.job = prepare(*fixture())
        self.obs = dict(readback(), page="page")
        self.receipt = dict(page="page", ids={p["ref"]:p["primitive"] for p in self.obs["parts"]})
        self.identity = dict(project_id=self.job["project_id"], input_sha256=digest(self.job))

    def test_same_geometry_different_identity(self):
        bound = dict(self.obs, **self.identity)
        self.assertEqual(verify(self.job, bound)["observation_identity"], "matched")
        self.assertEqual(verify(self.job, self.obs)["observation_identity"], "unbound")
        for bad in (dict(bound, project_id="unrelated"), dict(bound, input_sha256="0"*64),
                    dict(self.obs, project_id=self.job["project_id"]),
                    dict(self.obs, input_sha256=None)):
            result = verify(self.job, bad)
            self.assertFalse(result["consistent"])
            self.assertEqual(result["observation_identity"], "mismatch")
        for count in (True, 1.0, "1"):
            with self.assertRaises(ValueError):
                verify(self.job, dict(bound, pages=count))

    def test_identity_error_does_not_mask_pin_errors(self):
        self.obs["parts"][-1]["pins"].reverse()
        self.obs["wires"][2]["net"], self.obs["wires"][3]["net"] = "A", "B"
        result = verify(self.job, dict(self.obs, project_id="foreign"))
        self.assertEqual(result["observation_identity"], "mismatch")
        self.assertEqual(len(result["checks"]["readback_reference"]), 2)

    def project(self, label):
        folder = Path.cwd()/"runs"/("drawing-"+label)
        circuit = folder/"Circuit"
        circuit.mkdir(parents=True)
        (circuit/"Circuit.eprj3").write_text("{}")
        (circuit/"page.esch2").write_text("closed")
        store(folder, "receipt.json", self.receipt)
        return Mock(folder=folder, opened=Mock(return_value=nullcontext()))

    def test_capture_and_move_are_bound_after_coordinates_change(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        base = self.project("before").folder
        store(base, "drawing.json", self.job)
        store(base, "observed.json", self.obs)
        legacy = verify(self.job, self.obs)
        legacy.pop("observation_identity", None)
        store(base, "report.json", dict(legacy, project_sha256=fingerprint(base)))
        (base/"sheet.png").write_bytes(PNG)
        with self.assertWarns(RuntimeWarning):
            snapshot(base)
        edited, _ = translate(self.obs, {"J9":[235,660]})
        user = self.project("manual")
        with patch("copperpact.drawing.invoke", return_value=dict(edited, preview=PNG_BASE64)):
            reopen(user, deepcopy(self.job), self.receipt, "offline", capture=True)
        current, saved, _, _ = snapshot(user.folder)
        self.assertEqual(saved["input_sha256"], digest(current))
        self.assertNotEqual(saved["input_sha256"], digest(self.job))
        with self.assertWarns(RuntimeWarning):
            proposal = revise(base, user.folder, request())
        self.assertEqual(proposal["preserved"], {"J9":[235,660]})
        self.assertEqual(proposal["observed"], digest(saved))
        target, expected, _, _ = merge(self.job, self.obs, saved, request())
        moved = self.project("moved")
        store(moved.folder, "drawing.json", target)
        actual, _ = translate(edited, {"J7":[110,660]})
        with patch("copperpact.drawing.invoke", return_value=dict(actual, preview=PNG_BASE64)):
            reopen(moved, target, self.receipt, "offline", expected=expected)
        _, result, _, _ = snapshot(moved.folder)
        self.assertEqual(result["project_id"], self.job["project_id"])
        self.assertEqual(result["input_sha256"], digest(target))
        self.assertNotEqual(result["input_sha256"], saved["input_sha256"])

    def test_reopen_keeps_conflicting_host_evidence(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        project = self.project("conflict")
        wrong = dict(self.obs, project_id="foreign", preview=PNG_BASE64)
        with patch("copperpact.drawing.invoke", return_value=wrong):
            report = reopen(project, self.job, self.receipt, "offline")
        self.assertFalse(report["consistent"])
        self.assertEqual(json.loads((project.folder/"observed.json").read_text("utf8"))["project_id"], "foreign")
        with self.assertRaises(ValueError):
            snapshot(project.folder)
