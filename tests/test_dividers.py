"""Independent quantity, identity and tolerance controls for arbitrary dividers."""
from copy import deepcopy
import unittest

from copperpact.dividers import validate, verify_labels
from copperpact.sheet import prepare
from copperpact.contract import digest


class DividerTests(unittest.TestCase):
    def setUp(self):
        self.parts = {"top":dict(ref="RX7",code="C101",pins=["T","SIGN"]),
                      "low":dict(ref="RX2",code="C102",pins=["RET","T"])}
        self.spec = {"input":"SIGN","tap":"T","return":"RET","input_max_mv":9000,"tap_limit_mv":3100,
                     "upper":dict(ref="RX7",code="C101",ohms=20000,tolerance_ppm=10000),
                     "lower":dict(ref="RX2",code="C102",ohms=10000,tolerance_ppm=10000)}

    def test_tolerance_corner_with_integer_ceiling(self):
        self.assertEqual(validate([self.spec],self.parts)[0],
                         dict(tap="T",nominal_uv=3000000,max_mv=3041,limit_mv=3100))
        for limit in (3000,3040):
            with self.assertRaisesRegex(ValueError,"3041"):
                validate([dict(self.spec,tap_limit_mv=limit)],self.parts)
        with self.assertRaises(ValueError):
            validate([dict(self.spec,tap_limit_mv=True)],self.parts)

    def test_wrong_parts_or_split_nodes(self):
        for key, value in (("code","C234"),("pins",["SIGN","X"]),("pins",["RET","T"])):
            with self.subTest(key=key),self.assertRaises(ValueError):
                validate([self.spec],dict(self.parts,top={**self.parts["top"],key:value}))
        with self.assertRaises(ValueError):
            validate([self.spec,self.spec],self.parts)

    def test_display_must_agree_with_bom(self):
        obs=dict(parts=[dict(ref="RX7",primitive="a"),dict(ref="RX2",primitive="b")])
        names=dict(a="20kΩ",b="10000 Ω")
        self.assertEqual(verify_labels([self.spec],obs,names)["RX7"],"20kΩ")
        for label in ("2kΩ","20000mΩ","20MΩ","20","=expression",None):
            with self.subTest(label=label),self.assertRaisesRegex(ValueError,"RX7"):
                verify_labels([self.spec],obs,dict(names,a=label))

    def test_integrated_guard_rejects_before_layout_and_binds_approval(self):
        design=dict(schema="copperpact.sheet.v2",project_id="x",name="x",source="mock",
                    parts={"hi":["RX7","C101"],"lo":["RX2","C102"],"port":["J3","C103"]},
                    nets={"SIGN":["hi.1","port.1"],"T":["hi.2","lo.1"],"RET":["lo.2","port.2"]},nc=[])
        oracle=dict(schema="copperpact.expected.v1",project_id="x",source="independent",
                    pins={"RX7":["C101","SIGN","T"],"RX2":["C102","T","RET"],"J3":["C103","SIGN","RET"]})
        lib=dict(schema="copperpact.bindings.v1",source="mock",parts={
            "C10"+i:dict(name="unit",roles=["1","2"],footprint=i*32,device=i*32) for i in "123"})
        plain=prepare(design,oracle,lib)
        job=prepare(design,dict(oracle,dividers=[self.spec]),lib)
        self.assertNotEqual(digest(plain),digest(job))
        self.assertEqual(plain["page"],job["page"])
        invalid=deepcopy(self.spec)
        invalid["lower"]["ohms"]=47000
        with self.assertRaisesRegex(ValueError,"分压输出"):
            prepare(design,dict(oracle,dividers=[invalid]),lib)
