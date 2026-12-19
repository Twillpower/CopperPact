"""Native text identities, independent edits and local display values."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from copperpact.notes import note_edits, read_notes
from copperpact.pageguard import device_attributes
from copperpact.preservation import edit_details, protected_edits
from copperpact.revision import merge, revise
from copperpact.terminals import displayed_name
from tests.test_reroute import pair
from tests.test_revision import request


def records(rows):
    return "\n".join(json.dumps(h)+"||"+json.dumps(d)+"|" for h,d in rows).encode()


def text(x, value):
    return dict(x=x,y=785,value=value,rotation=0,align="LEFT_BOTTOM",fontSize=14,yAxisDirection="up")


class TextTests(unittest.TestCase):
    def setUp(self):
        self.page = dict(frames=[dict(box=[10,700,450,150])])
        self.original = dict(a=text(50,"标题"),b=text(380,"说明"))
        self.shifted = dict(self.original,a=text(100,"标题"))

    def test_titles_require_native_identity_value_and_style(self):
        self.assertEqual(note_edits(self.page,self.original,self.shifted),
                         [dict(owner="a",id="a",field="TEXT",old=[50,785],at=[100,785])])
        for change in (dict(y=695),dict(y=815),dict(x=1130),dict(x=360),
                       dict(rotation=90),dict(value="新标题"),dict(fontSize=10)):
            with self.subTest(change=change),self.assertRaises(ValueError):
                note_edits(self.page,self.original,dict(self.shifted,a=dict(self.shifted["a"],**change)))
        with self.assertRaises(ValueError):
            note_edits(self.page,self.original,dict(b=self.original["b"],other=self.shifted["a"]))

    def test_editor_text_must_match_exact_native_multiplicity(self):
        data = records([(dict(type="DOCHEAD"),dict(docType="SCH_PAGE",uuid="p")),
                        (dict(type="TEXT",id="t"),self.shifted["a"])])
        with patch("copperpact.notes.files_of",return_value={"p.esch2":data}):
            obs = dict(page="p",notes=[[100,785,"标题"]])
            self.assertEqual(read_notes("folder",obs),dict(t=self.shifted["a"]))
            for notes in ([],obs["notes"]*2,[[101,785,"标题"]]):
                with self.assertRaises(ValueError):
                    read_notes("folder",dict(obs,notes=notes))

    def test_revise_preserves_title_without_weakening_frame_validation(self):
        job,obs,guard = pair()
        obs["notes"].append([50,785,"标题"])
        current = deepcopy(obs)
        current["notes"][-1][0] = 100
        update = request(moves={"first":[105,690]})
        fixed = dict.fromkeys([*guard["attributes"],*guard["labels"]],"unchanged")
        with patch("copperpact.revision.snapshot",side_effect=[
                (job,obs,{},"old"),(job,current,{},"saved")]), \
             patch("copperpact.revision.saved_guard",return_value=guard), \
             patch("copperpact.revision.page_state",side_effect=[dict(fixed,a="2"),dict(fixed,a="1")]), \
             patch("copperpact.revision.read_notes",side_effect=[self.original,self.shifted]):
            preview = revise("base","user",update)
        self.assertEqual(preview["protected"],["a"])
        self.assertEqual(preview["manual_edits"]["text"][0]["at"],[100,785])
        with self.assertRaises(ValueError):
            merge(job,obs,current,update,guard=guard)

    def test_independent_attribute_and_net_displacements_protect_owners(self):
        job,obs,guard = pair()
        owner = obs["parts"][0]["primitive"]
        current = deepcopy(guard)
        current["attributes"][owner]["Designator"]["offset"][0] += 10
        current["labels"]["B"]["at"][0] -= 5
        protected = protected_edits({}, {}, guard,current)
        self.assertEqual(protected,{owner,"B"})
        details = edit_details(obs,obs,guard,current)
        self.assertEqual([d["field"] for d in details["text"]],["Designator","NET"])
        with self.assertRaisesRegex(ValueError,"人工变动"):
            merge(job,obs,obs,request(moves={"first":[105,690]}),guard=current,protected=protected)

    def test_saved_literal_beats_defaults_but_never_evaluates_formulas(self):
        rows = [(dict(type="DOCHEAD"),dict(docType="DEVICE",uuid="unit")),
                (dict(type="META"),dict(attributes={"Name":"={标称值}","标称值":"12kΩ"}))]
        defaults = device_attributes(records(rows))
        group = {k:(dict(type="ATTR"),dict(parentId="part",key=k,value=v))
                 for k,v in (("Device","unit"),("Name",None),("标称值",None))}
        name = group["Name"][1]
        def read():
            return displayed_name(group,"part",name,defaults)
        self.assertEqual(read(),"12kΩ")
        group["标称值"][1]["value"] = "47Ω"
        self.assertEqual(read(),"47Ω")
        name["value"] = "Small"
        self.assertEqual(read(),"Small")
        for value in ("={missing}","={标称值}+1","={Name}","=calc()","a\nb"):
            name["value"] = value
            self.assertIsNone(read())
        name["value"] = None
        defaults = device_attributes(records(rows*2))
        self.assertIsNone(read())
        defaults = device_attributes(records(rows))
        group["duplicate"] = group["标称值"]
        self.assertIsNone(read())

    def test_inherited_display_change_protects_an_unchanged_page_record(self):
        job,obs,guard = pair()
        owner = obs["parts"][0]["primitive"]
        before = dict(guard,display_names={owner:"A"})
        current = dict(guard,display_names={owner:"B"})
        self.assertEqual(protected_edits({}, {}, before,current),{owner})
        with self.assertRaisesRegex(ValueError,"锁定"):
            protected_edits({}, {}, dict(before,locked=[owner]),dict(current,locked=[owner]))
