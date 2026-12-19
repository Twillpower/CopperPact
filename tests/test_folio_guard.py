"""Independent closed-page fixtures for preservation, stale approvals and ownership."""
from contextlib import chdir
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from copperpact.contract import digest
from copperpact.folio_guard import review
from copperpact.workspace import fingerprint


def _line(kind, ident, **payload):
    head = dict(type=kind, ticket=9)
    if ident is not None:
        head["id"] = ident
    return json.dumps(head) + "||" + json.dumps(payload) + "|"


def _fixture():
    # Identical primitive IDs on different sheets must not share ownership.
    notes = ["Check input range", "Check output bias"]
    project = "dual-stage"
    parts = {"X7": dict(code="C23", pins={"A":"LINK", "B":"LINK"})}
    job = dict(project_id=project, pages=[], layout=[], parts=deepcopy(parts))
    job["parts"]["X7"]["units"] = {"A":["A"], "B":["B"]}
    receipt = dict(schematic="S", ids=["one","two"], physical={"X7":"same"}, units=[])
    obs = dict(project_id=project, pages=[], parts=parts, drc=[], native=[])
    profile = dict(schematics={"S":{"uuid":"S"}}, sheets={})
    files = {}
    for i, (name, uid, suffix) in enumerate(zip(("Input","Output"), receipt["ids"], ("A", "B")), 1):
        unit = "X7." + suffix
        job["pages"].append(dict(name=name, notes=[notes[i-1]], groups=[dict(title="Bias", units=[unit])]))
        receipt["units"].append({unit:"sym"})
        obs["pages"].append(dict(id=uid, name=name, units={unit:dict(id="sym", pins={suffix:False})}))
        profile["sheets"][uid] = dict(title=name, uuid=uid, schematic_uuid="S", zIndex=i, version="1")
        texts = [("title",name), ("review","Review only"), ("note",notes[i-1]),
                 ("label","01   Bias"), ("index","LINK")]
        job["layout"].append(dict(units=[dict(unit=unit,at=[40,120],pins=[dict(number=suffix,at=[90,120])])],
                                  texts=[[30, 500+j*20, text, 10, "#222"] for j, (_, text) in enumerate(texts)]))
        lines = [_line("DOCHEAD", None, docType="SYMBOL", uuid="lib"),
                 _line("PART", "lib", title="Half"),
                 _line("DOCHEAD", None, docType="SCH_PAGE", uuid=uid, updateTime=10,
                       client="0123456789abcdef", editVersion="v1"),
                 _line("META", "META", title=name, schematic="S", zIndex=i),
                 _line("COMPONENT", "sym", partId=suffix, x=40, y=120),
                 _line("ATTR", "ref", parentId="sym", key="Designator", value="X7"),
                 _line("ATTR", "uid", parentId="sym", key="Unique ID", value="same"),
                 _line("WIRE", "wire", locked=False),
                 _line("LINE", "segment", lineGroup="wire", startX=50, endX=90, startY=120, endY=120),
                 _line("ATTR", "tag", parentId="wire", key="NET", x=65, y=120,
                       value="LINK", valueVisible=True, locked=False)]
        for j, (key, text) in enumerate(texts):
            lock = {} if key == "label" else dict(locked=False)
            lines.append(_line("TEXT", key, x=30, y=500+j*20, rotation=0,
                               align="LEFT_BOTTOM", value=text, **lock))
        files[uid+".esch2"] = "\n".join(lines)
    files["Circuit.eprj3"] = json.dumps(dict(format="folder", name=project, profile=profile, config={"drc":True}))
    obs["input_sha256"] = digest(job)
    report = dict(mode="eda", status="review_required", consistent=True, release_allowed=False,
                  project_id=project, input_sha256=digest(job), observed_sha256=digest(obs),
                  receipt_sha256=digest(receipt), checks={k:[] for k in
                  ("identity","pages","units","parts","pins","links","drc","native")})
    return files, dict(job=job, receipt=receipt, observed=obs, report=report)


def _write(folder, files):
    directory = folder / "Circuit"
    directory.mkdir(parents=True, exist_ok=True)
    for name, raw in files.items():
        (directory / name).write_text(raw, encoding="utf8")


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.base, self.user, self.result = [Path("runs") / ("drawing-"+s) for s in ("source","manual","result")]
        self.files, records = _fixture()
        for folder in (self.base, self.user):
            _write(folder, self.files)
        self.sha = fingerprint(self.base, pages=2)
        records["report"].update(project_sha256=self.sha)
        for key, data in records.items():
            (self.base / (key+".json")).write_text(json.dumps(data), encoding="utf8")
        self.changes = [dict(page=2, id="note", before="Check output bias", after="Verify load")]

    def test_three_versions_keep_manual_text_and_unrelated_objects(self):
        self.files["one.esch2"] = self.files["one.esch2"].replace("Check input range","My manual note")
        self.files["two.esch2"] = self.files["two.esch2"].replace('"startX": 50','"startX": 55')
        _write(self.user,self.files)
        preview = review(self.base,self.user,self.changes)
        self.assertFalse(preview["can_apply"])
        self.assertEqual([(p["page"],p["id"]) for p in preview["protected"]],[(1,"note"),(2,"wire")])
        wire = preview["protected"][1]
        self.assertEqual((wire["nets"],wire["affected_pages"],wire["records"]),(["LINK"],[1,2],["segment"]))
        approved = preview["input_sha256"]
        self.assertTrue(review(self.base,self.user,self.changes,approval=approved)["can_apply"])
        self.files["two.esch2"] = self.files["two.esch2"].replace("Check output bias","Verify load")
        after = {k:v.replace('"ticket": 9','"ticket": 30').replace('"version": "1"','"version": "2"')
                 for k,v in self.files.items()}
        _write(self.result,after)
        checked = review(self.base,self.user,self.changes,approval=approved,result=self.result)
        self.assertTrue(checked["consistent"])
        self.assertFalse(checked["can_apply"] or checked["release_allowed"])
        self.assertEqual(self.sha, fingerprint(self.base,pages=2))
        self.assertEqual(preview["current_sha256"],fingerprint(self.user,pages=2))
        for name, before, tampered in (("one.esch2","My manual note","Check input range"),
                                        ("two.esch2","Verify load","Missing"),
                                        ("two.esch2",'"startX": 55','"startX": 50'),
                                        ("one.esch2",'"locked": false','"locked": true'),
                                        ("one.esch2",'"title": "Half"','"title": "Changed"'),
                                        ("Circuit.eprj3",'"drc": true','"drc": false')):
            with self.subTest(before=before):
                _write(self.result,{**after,name:after[name].replace(before,tampered)})
                bad = review(self.base,self.user,self.changes,approval=approved,result=self.result)
                self.assertEqual(bad["status"],"rejected")

    def test_client_change_is_limited_to_a_page_header_and_invalidates_old_approval(self):
        old = review(self.base,self.user,self.changes)["input_sha256"]
        saved = self.files["one.esch2"].replace("0123456789abcdef", "1111222233334444")
        _write(self.user,{"one.esch2":saved})
        with self.assertRaisesRegex(ValueError,"摘要"):
            review(self.base,self.user,self.changes,approval=old)
        self.assertTrue(review(self.base,self.user,self.changes)["consistent"])
        for src,dst in [(',"editVersion"', ',"ignored"'),
                        ('"editVersion": "v1"', '"editVersion": "v2"'),
                        ('"uuid": "lib"', '"uuid": "lib", "client": "1111222233334444"'),
                        ('"client": "1111222233334444", ', '')]:
            if src not in saved:
                continue
            with self.subTest(field=src):
                _write(self.user,{"one.esch2":saved.replace(src,dst)})
                self.assertFalse(review(self.base,self.user,self.changes)["consistent"])
        _write(self.user,{"one.esch2":saved.replace("1111222233334444","malformed")})
        with self.assertRaisesRegex(ValueError,"客户端"):
            review(self.base,self.user,self.changes)

    def test_manual_caption_has_physical_and_net_dependencies(self):
        self.files["one.esch2"] = self.files["one.esch2"].replace('"key": "Designator"',
                '"x": 55, "locked": true, "key": "Designator"')
        _write(self.user,self.files)
        inventory = review(self.base,self.user)
        [component] = inventory["protected"]
        self.assertEqual(component["unit"], "X7.A")
        self.assertEqual(component["affected_pages"], [1,2])
        self.assertEqual(inventory["pages"][0]["locks"]["sym"], "locked")
        self.assertFalse(inventory["can_apply"])

    def value_page(self, value, **overrides):
        defaults = {"Name":"={Value}", "Tolerance":"±2%", "Supplier Part":"C23"}
        if value is not None:
            defaults["Value"] = value
        device = [_line("DOCHEAD", None, docType="DEVICE", uuid="dev"),
                  _line("META", "META", attributes=defaults)]
        attrs = {"Device":"dev", "Name":None, "Value":None, "Tolerance":None, "Supplier Part":None}
        attrs.update(overrides)
        props = [_line("ATTR","prop"+str(i),parentId="sym",key=k,value=v,valueVisible=k=="Name")
                 for i,(k,v) in enumerate(attrs.items())]
        return "\n".join([*device,self.files["one.esch2"],*props])

    def use_value(self, value, **overrides):
        _write(self.base,{"one.esch2":self.value_page(value, **overrides)})
        path = self.base/"report.json"
        report = json.loads(path.read_text(encoding="utf8"))
        report.update(project_sha256=fingerprint(self.base,pages=2))
        path.write_text(json.dumps(report), encoding="utf8")

    def preview_value(self, page):
        _write(self.user,{"one.esch2":page})
        return review(self.base,self.user,self.changes)

    def test_device_defaults_resolve_before_comparing_named_units(self):
        for rated, same, wrong in (("4.7 kΩ","4700 Ω","4.700000000000000001 kΩ"),
                                   ("330nF","0.33µF","330nH"),
                                   ("2.2μH","2200nH","2.2mH")):
            with self.subTest(default=rated):
                self.use_value(rated)
                page = self.value_page(rated,Value=same,Tolerance="±2.0%")
                plan = self.preview_value(page.replace('"key": "Name"','"x": 100, "key": "Name"'))
                self.assertTrue(plan["consistent"],plan["conflicts"])
                [delta] = plan["protected"]
                self.assertEqual((delta["unit"],delta["affected_pages"]),("X7.A",[1,2]))
                # A literal caption can mask a changed hidden property.
                for change in ({"Value":wrong,"Name":rated}, {"Name":wrong}, {"Value":"4.7"},
                               {"Name":"={Missing}"}, {"Tolerance":"±5%"}, {"Supplier Part":"C1"}):
                    result = self.preview_value(self.value_page(rated,**change))
                    self.assertEqual(result["status"],"rejected",change)
                    self.assertIn("X7.A"," ".join(result["conflicts"]))

    def test_result_must_preserve_user_spelling_even_if_electrically_equal(self):
        self.use_value("10nF")
        manual = self.value_page("10nF",Value="0.01uF")
        plan = self.preview_value(manual)
        self.assertTrue(plan["consistent"],plan["conflicts"])
        options = dict(approval=plan["input_sha256"],result=self.result)
        other = self.files["two.esch2"].replace("Check output bias","Verify load")
        _write(self.result,{**self.files,"one.esch2":manual,"two.esch2":other})
        self.assertTrue(review(self.base,self.user,self.changes,**options)["consistent"])
        _write(self.result,{"one.esch2":self.value_page("10nF")})
        bad = review(self.base,self.user,self.changes,**options)
        self.assertIn("保存后图元不符"," ".join(bad["conflicts"]))

    def test_local_override_unknown_default_and_reference_cycle(self):
        self.use_value("1kΩ", Value="800Ω")
        reverted = self.preview_value(self.value_page("1kΩ"))
        self.assertFalse(reverted["consistent"])
        self.use_value(None)
        moved = self.value_page(None).replace('"key": "Name"', '"x": 50, "key": "Name"')
        self.assertTrue(self.preview_value(moved)["consistent"])
        for value in ("800Ω","={Name}"):
            self.assertFalse(self.preview_value(self.value_page(None,Value=value))["consistent"])

    def test_new_electrical_attribute_needs_an_unambiguous_owner_and_key(self):
        self.use_value("6.8nF")
        page = self.value_page("6.8nF")
        for owner,key in ((None,"Value"),("note","Supplier Part"),("ref","Tolerance"),
                          ("wire","Name"),("sym","Value"),("sym","Device")):
            with self.subTest(owner=owner,field=key):
                extra = _line("ATTR","extra",parentId=owner,key=key,value="6.8nF")
                self.assertFalse(self.preview_value(page+"\n"+extra)["consistent"])
        comment = _line("ATTR","extra",parentId="sym",key="Comment",value="Manual note")
        self.assertTrue(self.preview_value(page+"\n"+comment)["consistent"])

    def test_only_independent_text_may_change(self):
        for key, before, after in (("note","Wrong","New"), ("note","Check output bias","X"*45),
                                   ("label","01   Bias","02   Up"), ("ref","X7","X8"),
                                   ("index","LINK","New"), ("title","Output","New"),
                                   ("review","Review only","Go")):
            with self.subTest(key=key):
                result = review(self.base,self.user,[dict(page=2,id=key,before=before,after=after)])
                self.assertEqual(result["status"],"rejected")
        title = [dict(page=1,id="label",before="01   Bias",after="01   Low")]
        self.assertTrue(review(self.base,self.user,title)["consistent"])
        self.assertFalse(review(self.base,self.user,title,strict=True)["consistent"])
        self.assertTrue(review(self.base,self.user,self.changes,strict=True)["consistent"])

    def test_changes_since_preview_or_in_same_object_block_approval(self):
        stamp = review(self.base,self.user,self.changes)["input_sha256"]
        for source, target in (("Check output bias","Other"), ('"y": 540','"y": 541'),
                               ('"locked": false','"locked": true'), ('"locked": false','"isLocked": true')):
            with self.subTest(target=target):
                _write(self.user,{"two.esch2":self.files["two.esch2"].replace(source,target)})
                with self.assertRaisesRegex(ValueError,"摘要"):
                    review(self.base,self.user,self.changes,approval=stamp)
                revised = review(self.base,self.user,self.changes)
                self.assertFalse(revised["consistent"])
                self.assertFalse(review(self.base,self.user,self.changes,approval=revised["input_sha256"])["can_apply"])
        _write(self.user,self.files)
        with self.assertRaisesRegex(ValueError,"摘要"):
            review(self.base,self.user,self.changes,approval=stamp,strict=True)
        with self.assertRaisesRegex(ValueError,"摘要"):
            review(self.base,self.user,[dict(self.changes[0],after="Other")],approval=stamp)
        with self.assertRaises(ValueError):
            review(self.base,self.user,self.changes,approval=stamp,result=self.user)

    def test_identity_change_in_other_unit_is_not_a_caption_edit(self):
        for old,new in [('"partId": "A"','"partId": "B"'),('"value": "same"','"value": "split"'),
                        ('"value": "X7"','"value": "X8"')]:
            with self.subTest(key=old):
                _write(self.user,{"one.esch2":self.files["one.esch2"].replace(old,new)})
                self.assertFalse(review(self.base,self.user,self.changes)["consistent"])

    def test_incomplete_or_stale_evidence_stops(self):
        for name, before, after in (("one.esch2",'"uuid": "one"','"uuid": "unknown"'),
                                     ("Circuit.eprj3",'"zIndex": 1','"zIndex": 3'),
                                     ("two.esch2",'"locked": false','"locked": false,"isLocked": true')):
            with self.subTest(key=before), self.assertRaises(ValueError):
                _write(self.user,{**self.files,name:self.files[name].replace(before,after)})
                review(self.base,self.user,self.changes)
        _write(self.user,self.files)
        _write(self.base,{"two.esch2":self.files["two.esch2"].replace("Bias","Other")})
        with self.assertRaisesRegex(ValueError,"基线工程"):
            review(self.base,self.user,self.changes)
        _write(self.base,self.files)
        (self.base/"receipt.json").write_text("{}",encoding="utf8")
        with self.assertRaises(ValueError):
            review(self.base,self.user,self.changes)
