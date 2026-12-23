"""Offline multi-sheet contract. One physical pin gets one net or explicit NC.

Check a large split symbol, out-of-order alphanumeric pads and a missing pin
label. Independent pin and page assertions must catch swaps even with clean
DRC. A page or unit cannot borrow another's identity or omit a connection.
"""
from copy import deepcopy
import unittest

from copperpact.contract import digest
from copperpact.folio import compose, preflight, prepare, unit_geometry, verify


def row(code, numbers):
    pins = [[n, None if n == "EP" else "pin_"+n] for n in numbers]
    geometry = dict(uuid="b"*32, pins=[dict(pinNumber=n, pinName=name) for n,name in reversed(pins)])
    return dict(code=code, name="mock", device="a"*32, footprint="c"*32, symbol=geometry["uuid"],
                geometry=geometry, pins=pins, pads=list(reversed(numbers)))


def report(*rows):
    payload = dict(schema="copperpact.library.v1", bridge="mock", retrieved="offline", rows=list(rows))
    return dict(payload, sha256=digest(payload))


def inputs():
    numbers = [f"A{i}" for i in range(1,130)] + ["EP"]
    large = dict.fromkeys(numbers)
    large.update(A1="RETURN", A2="DRIVE", A129="SENSE", EP="RETURN")
    design = dict(schema="copperpact.folio.v1", project_id="unit-test", name="Mixed domains",
                  pages=[dict(name="Front", groups=[dict(title="Launch", units=["X14.1","P7"])]),
                         dict(name="Rear", groups=[dict(title="Read", units=["X14.2","P9"])],
                              notes=["See page 1"])],
                  parts={"X14":dict(code="C42", pins=large, units={"1":numbers[:64],"2":numbers[64:]}),
                         "P7":dict(code="C47", pins={"1":"DRIVE","2":"RETURN"}),
                         "P9":dict(code="C47", pins={"2":"RETURN","1":"SENSE"})}, links=["RETURN"])
    expected = dict(schema="copperpact.folio.expected.v1", project_id="unit-test", source="pin table",
                    parts={"P7":dict(code="C47", pins={"1":"DRIVE","2":"RETURN"}),
                           "P9":dict(code="C47", pins={"1":"SENSE","2":"RETURN"}),
                           "X14":dict(code="C42", pins={
                               "A1":"RETURN", "A2":"DRIVE", "A129":"SENSE", "EP":"RETURN",
                               **{"A"+str(i):None for i in range(3,129)}})}, links={"RETURN":[1,2]})
    return design, expected, [report(row("C42",numbers), row("C47",["1","2"]))]


def observation(job, expected):
    pages = []
    for n, (name, ref, bank) in enumerate((("Front","P7",range(1,65)), ("Rear","P9",range(65,130))), 1):
        flags = {"A"+str(i):i not in (1,2,129) for i in bank}
        if n == 2:
            flags["EP"] = False
        pages.append(dict(name=name, id="page"+str(n), units={
            "X14."+str(n):dict(id="a", pins=flags), ref:dict(id="b", pins={"1":False, "2":False})}))
    return dict(project_id="unit-test", input_sha256=digest(job), pages=pages,
                parts=deepcopy(expected["parts"]), drc=[])


class FolioTests(unittest.TestCase):
    def test_explicit_composition_and_logical_review(self):
        design, expected, _ = inputs()
        parts = design["parts"]
        left = dict(parts={k: parts[k] for k in ("X14", "P7")}, pages=design["pages"][:1])
        right = dict(parts={"P9": parts["P9"]}, pages=design["pages"][1:])
        merged = compose(design["project_id"], "Renamed", [left, right])
        self.assertEqual(merged, dict(design, name="Renamed"))
        result = preflight(merged, expected)
        self.assertEqual((result["parts"], result["pins"], result["nets"]), (3, 134, 3))
        self.assertFalse(result["release_allowed"])
        self.assertNotIn("approval", result)
        with self.assertRaisesRegex(ValueError, "缺库证据"):
            prepare(merged, expected, [])
        with self.assertRaisesRegex(ValueError, "重复位号"):
            compose("m", "n", [left, right, right])
        merged["parts"]["P7"]["pins"] = {"1": "RETURN", "2": "DRIVE"}
        self.assertEqual(parts["P7"]["pins"]["1"], "DRIVE")
        with self.assertRaisesRegex(ValueError, "P7.1"):
            preflight(merged, expected)
        with self.assertRaisesRegex(ValueError, "跨页"):
            preflight(design, dict(expected, links={"RETURN": [2]}))

    def test_physical_pins_identify_the_native_unit(self):
        design, expected, reports = inputs()
        unsplit = prepare(design, expected, reports)
        with self.assertRaises(ValueError):
            unit_geometry(unsplit, "X14.1")
        self.assertEqual(unit_geometry(unsplit, "P7"), (None, unsplit["library"]["C47"]["geometry"]))
        main, contact = reports[0]["rows"]
        all_pins = main["geometry"]["pins"]
        first = set(design["parts"]["X14"]["units"]["1"])
        main["unitGeometries"] = {
            name:dict(uuid=main["symbol"], pins=[p for p in all_pins if (p["pinNumber"] in first) == pick])
            for name, pick in (("right bank",False),("left bank",True))}
        job = prepare(design,expected,[report(main,contact)])
        self.assertEqual(unit_geometry(job, "X14.1"), ("left bank", main["unitGeometries"]["left bank"]))
        self.assertEqual(unit_geometry(job, "X14.2")[0], "right bank")
        for fault in ("identity", "shared", "label", "omitted"):
            invalid = deepcopy(main)
            right, left = invalid["unitGeometries"].values()
            if fault == "identity": right["uuid"] = "0"*32
            if fault == "shared": right["pins"].append(left["pins"][0])
            if fault == "label": right["pins"][0] = dict(right["pins"][0], pinName="wrong")
            if fault == "omitted": left["pins"].pop()
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                prepare(design, expected, [report(invalid,contact)])
        a,b = main["unitGeometries"].values()
        a["pins"][0], b["pins"][0] = b["pins"][0], a["pins"][0]
        with self.assertRaises(ValueError):
            prepare(design, expected, [report(main,contact)])

    def test_split_package_and_noncontiguous_pad_numbers(self):
        design, expected, reports = args = inputs()
        before = deepcopy(args)
        job = prepare(*args)
        self.assertEqual(args, before)
        self.assertEqual(job["expected"], digest(expected))
        self.assertEqual(job["library"]["C42"], reports[0]["rows"][0])
        self.assertEqual(len(job["parts"]["X14"]["pins"]), 130)
        job["paper"] = "review"
        result = verify(job, observation(job, expected))
        self.assertTrue(result["consistent"], result["checks"])
        self.assertFalse(result["release_allowed"])
        design["parts"]["P9"]["pins"]["1"] = None
        reports[0]["rows"][0]["pads"].clear()
        self.assertEqual(job["parts"]["P9"]["pins"]["1"], "SENSE")
        self.assertEqual(len(job["library"]["C42"]["pads"]), 130)

    def test_no_cross_page_claim_for_a_local_connection(self):
        design, expected, reports = inputs()
        first, second = design["pages"]
        first["groups"].extend(second["groups"])
        design["pages"] = [first]
        with self.assertRaises(ValueError):
            prepare(design,expected,reports)
        design["links"], expected["links"] = [], {}
        job = prepare(design,expected,reports)
        self.assertEqual(job["links"], [])

    def test_cross_page_break_and_missing_nc_remain_visible(self):
        design, expected, reports = inputs()
        job = prepare(design,expected,reports)
        obs = observation(job,expected)
        del obs["parts"]["X14"]["pins"]["A73"]
        obs["parts"]["X14"]["pins"]["EP"] = "FLOAT"
        obs["parts"]["P9"]["pins"]["2"] = "FLOAT"
        checks = verify(job,obs)["checks"]
        self.assertTrue(checks["links"])
        self.assertIn(dict(field="X14.EP", expected="RETURN", actual="FLOAT"), checks["pins"])
        self.assertEqual(checks["drc"], [])

    def test_partial_duplicate_or_unknown_units(self):
        for fault in ("extra","omitted","shared","missing","duplicated","unknown","page","notes"):
            design, expected, reports = inputs()
            pages = design["pages"]
            units = design["parts"]["X14"]["units"]
            if fault == "extra": units["1"].append("Z10")
            if fault == "omitted": units["2"].remove("EP")
            if fault == "shared": units["2"].append("A1")
            if fault == "missing": pages[0]["groups"][0]["units"].remove("P7")
            if fault == "duplicated": pages[1]["groups"][0]["units"].append("P7")
            if fault == "unknown": pages[0]["groups"][0]["units"][0] = "X14"
            if fault == "page": pages[1]["name"] = "Front"
            if fault == "notes": pages[1]["notes"] = ["bad", 5]
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                prepare(design,expected,reports)

    def test_no_missing_unlabelled_or_ambiguous_pads(self):
        for fault in ("unsigned","supplier","symbol","extra","duplicate","lead","role","number","conflict"):
            design, expected, reports = inputs()
            a,b = reports[0]["rows"]
            if fault == "supplier": a["supplier"] = "C99"
            if fault == "symbol": a["geometry"]["uuid"] = "0"*32
            if fault == "extra": a["pads"].append("")
            if fault == "duplicate": a["pads"].append("EP")
            if fault == "lead": a["pins"].pop()
            if fault == "role": a["geometry"]["pins"][1]["pinName"] = "wrong"
            if fault == "number": a["geometry"]["pins"][1]["pinNumber"] = "EP"
            reports = [report(a,b)]
            if fault == "unsigned": reports[0]["sha256"] = "0"*64
            if fault == "conflict": reports.append(report(dict(a, footprint="e"*32)))
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                prepare(design,expected,reports)

    def test_independent_assertions_and_links(self):
        for fault in ("project","code","swap","missing","net","case","pages","link","duplicate","bool"):
            design, expected, reports = inputs()
            if fault == "project": expected["project_id"] = "other"
            if fault == "code": expected["parts"]["P7"]["code"] = "C42"
            if fault == "swap": expected["parts"]["P7"]["pins"] = {"1":"RETURN","2":"DRIVE"}
            if fault == "missing": expected["parts"]["X14"]["pins"].pop("A27")
            if fault in ("net", "case"):
                for doc in (design,expected):
                    doc["parts"]["P7"]["pins"]["1"] = "drive" if fault=="case" else "ORPHAN"
            if fault == "pages": expected["links"]["RETURN"] = [2,3]
            if fault == "link": design["links"] = []
            if fault == "duplicate": design["links"].append("RETURN")
            if fault == "bool": expected["links"]["RETURN"] = [True,2]
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                prepare(design,expected,reports)

    def test_every_readback_mismatch_blocks_acceptance(self):
        design, expected, reports = inputs()
        job = prepare(design,expected,reports)
        for fault in ("project","input","page","order","id","unit","unit-id","nc","nc-type","code","pin","drc"):
            obs = observation(job,expected)
            page = obs["pages"][1]
            unit = page["units"]["X14.2"]
            if fault == "project": obs["project_id"] = "different"
            if fault == "input": obs["input_sha256"] = "0"*64
            if fault == "page": obs["pages"].pop()
            if fault == "order": obs["pages"].reverse()
            if fault == "id": page["id"] = obs["pages"][0]["id"]
            if fault == "unit": page["units"].pop("P9")
            if fault == "unit-id": unit["id"] = "b"
            if fault == "nc": unit["pins"]["EP"] = True
            if fault == "nc-type": unit["pins"]["EP"] = 0
            if fault == "code": obs["parts"]["P9"]["code"] = "C42"
            if fault == "pin": obs["parts"]["P9"]["pins"] = {"2":"SENSE","1":"RETURN"}
            if fault == "drc": obs["drc"].append("warning")
            result = verify(job,obs)
            with self.subTest(fault=fault):
                self.assertFalse(result["consistent"])
                self.assertTrue(any(result["checks"].values()))
                self.assertFalse(result["release_allowed"])
