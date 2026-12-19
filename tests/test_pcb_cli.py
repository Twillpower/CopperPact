"""Only supplied ledgers may influence an offline PCB check."""
from contextlib import redirect_stdout, redirect_stderr
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from copperpact.cli import main
from copperpact.pcb_check import compare_pads


def ledgers():
    part = dict(ref="P8", code="part-3", uid="padset", footprint="pkg",
                pins=[["A1", "VB"], ["01", None], ["1", "RET"]])
    base = dict(source_sha256="7"*64, parts=[part])
    obs = dict(source_sha256="7"*64, components=[dict(deepcopy(part),
               pads=[["1","RET"], ["A1","VB"], ["01",None]])])
    return base, obs


class OfflinePCB(TestCase):
    def invoke(self, command, *args):
        with TemporaryDirectory() as tmp, patch("subprocess.run") as host:
            flags = [command, "--json"]
            for i, item in enumerate(args):
                if type(item) is str:
                    flags.append(item)
                else:
                    path = Path(tmp)/str(i)
                    path.write_text(json.dumps(item), encoding="utf8")
                    flags.append(str(path))
            out = StringIO()
            with redirect_stdout(out), redirect_stderr(StringIO()):
                code = main(flags)
            host.assert_not_called()
            return code, json.loads(out.getvalue()) if out.getvalue() else None

    def test_compare_three_ledgers(self):
        base, board = ledgers()
        code, result = self.invoke("pcb-check", base, board)
        self.assertEqual(code,5)
        self.assertTrue(result["consistent"])
        self.assertFalse(result["release_allowed"])
        self.assertEqual(result["pads"],3)
        board["components"][0]["pads"].pop()
        result = compare_pads(base, board)
        self.assertEqual(result["checks"]["pads"], [["P8","01"]])
        self.assertEqual(result["checks"]["pins"], [])
        self.assertEqual(result["status"], "rejected")

    def test_identity_nets_and_duplicates(self):
        for key in ("code","uid","footprint","ref","pads","pins","source_sha256"):
            base, board = ledgers()
            part = board["components"][0]
            if key == "source_sha256":
                board[key] = "8"*64
            elif key in ("pads","pins"):
                part[key][0][1] = None
            else:
                part[key] = "other"
            with self.subTest(key=key):
                self.assertEqual(self.invoke("pcb-check",base,board)[0],1)
        for key in ("parts","pins","pads"):
            base, board = ledgers()
            values = base[key] if key=="parts" else board["components"][0][key]
            values.append(deepcopy(values[0]))
            with self.subTest(key=key), self.assertRaises(ValueError):
                compare_pads(base,board)

    def test_layout_and_readback(self):
        spec = dict(unit="um", board=[-5000,0,5000,4000], gap=100, edge=500,
                    grid=100, keepouts=[], parts=[
                        dict(ref="K07",box=[-150,-175,180,200],group="M",nets=["BUS"]),
                        dict(ref="Q1",box=[-20,-30,20,30],group="L",nets=["BUS"],fixed=[1,709])])
        code, result = self.invoke("pcb-place",spec)
        self.assertEqual(code,5)
        self.assertEqual(result["mode"],"preview")
        data = {k:deepcopy(result[k]) for k in ("input_sha256", "unit", "points")}
        self.assertTrue(self.invoke("pcb-place",spec,"--observed",data)[1]["consistent"])
        data["points"]["K07"]=[3000,3000]
        code, report = self.invoke("pcb-place",spec,"--observed",data)
        self.assertEqual(code,1)
        self.assertEqual(report["changed"],["K07"])
        data["points"]["K07"]=[0,700]
        self.assertEqual(self.invoke("pcb-place",spec,"--observed",data)[0],2)
        data["points"] = result["points"]
        spec["edge"] += 1
        self.assertEqual(self.invoke("pcb-place",spec,"--observed",data)[0],2)
