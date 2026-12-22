"""Synthetic filter branches and evidence checks without a host or model."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from copperpact import filter_edit as edit, filter_flow as flow
from copperpact.assistant import Conversation


def decision():
    return dict(before_nf=2200,unit_nf=4700,proposed_nf=9400,proposed_count=2,goal_mv=48,
                candidates=[dict(nf=2200,native_mv=36,adapted_mv=60,worst_mv=60,adapted_peak_a=.29),
                            dict(nf=4700,native_mv=42,adapted_mv=39,worst_mv=42,adapted_peak_a=.34),
                            dict(nf=9400,unit_nf=4700,count=2,native_mv=28,adapted_mv=32,worst_mv=32,
                                 eligible=True,adapted_peak_a=.39)])


class FilterReview(TestCase):
    def test_resume_rejects_redirected_result_before_loading_evidence(self):
        with TemporaryDirectory() as tmp:
            job = dict(project_id="test")
            result = dict(job=flow.digest(job),project="saved",branches=[],release_allowed=False)
            report = dict(folder="drawing-example",project_sha256="saved")
            with patch.object(flow,"run_folder",return_value=Path(tmp).resolve()), \
                    patch.object(edit,"read_filter",return_value=([],"saved")), \
                    patch.object(flow,"read_request",return_value=(result,"")) as read:
                for path in ("../post-filter-test","post-filter-test/sub",None):
                    result["path"] = path
                    with self.assertRaisesRegex(ValueError,"位置异常"):
                        flow.resume(None,job,None,report,{},None)
                self.assertEqual(read.call_count,3)
                result["path"] = "post-filter-test"
                read.side_effect = [(result,""),({},"")]
                with self.assertRaisesRegex(ValueError,"缺少匹配"):
                    flow.resume(None,job,None,report,{},None)

    def test_resume_binds_both_decks_and_raw_output(self):
        case = dict(vin=3.4,stem="vin3400",stamp="test")
        point = dict(vin=3.4,sha256="wave")
        baseline = dict(vin=3.4,deck=".tran 2n 4u\n")
        raw = b"test\r\nC3 o 0 3u\r\n.OPTIONS RELTOL=.001\r\n.END\r\n"
        expected = b"test\nC3 o 0 3u\n.tran 2n 4u\n.end\n"
        case["circuit"] = sha256(raw).hexdigest()
        run = dict(vin=3.4,deck_sha256=sha256(expected).hexdigest())
        with TemporaryDirectory() as tmp, patch.object(flow.pspice,"read_wave",return_value=([],"wave")):
            folder = Path(tmp).resolve()
            deck = folder/"vin3400.cir"
            deck.write_bytes(raw)
            flow.verify_inputs(folder,case,point,run,baseline)
            for data,changed,obs,ref in (
                    (raw,dict(case,vin=3.3),point,run),
                    (raw,dict(case,stamp="wrong"),point,run),
                    (raw,case,point,dict(run,deck_sha256="old")),
                    (raw,case,dict(point,sha256="old"),run),
                    (raw.replace(b"3u",b"6u"),case,point,run)):
                deck.write_bytes(data)
                with self.assertRaises(ValueError):
                    flow.verify_inputs(folder,changed,obs,ref,baseline)

    def test_asymmetric_body_uses_local_axes_without_moving_pins(self):
        shape = dict(body=[-10,-30,10,0],pins=[[-5,-30,"bottom"],[5,-30,"bottom"]])
        p = dict(at=[100,80],rotation=270)
        before = deepcopy(shape)
        cells = edit.body_cells(p,shape)
        self.assertIn((75,80),cells)
        self.assertIn((125,80),cells)
        self.assertNotIn((100,105),cells)
        self.assertEqual(shape,before)
        other = edit.body_cells(dict(p,rotation=90,mirror=True),dict(body=[0,5,15,20]))
        self.assertIn((85,95),other)
        self.assertIn((115,95),other)
        self.assertNotIn((115,65),other)

    def test_slot_avoids_back_of_single_bank_symbol(self):
        shape = dict(body=[-8,-5,8,5],pins=[[-15,0,"left"],[15,0,"right"]])
        asym = dict(body=[-10,-30,10,0],pins=[[-5,-30,"bottom"],[5,-30,"bottom"]])
        fixed = dict(ref="X9",code="src",at=[100,100],rotation=270,group=0,
                     binding=dict(name="X"),pins=["P","Q"])
        part = dict(ref="C31",at=[155,100],group=0,rotation=0,pins=["A","B"],
                    binding=dict(name="C"))
        page = dict(frames=[dict(box=[0,230,310,220])],rails={},shapes=dict(src=asym))
        job = dict(page=page,parts=dict(source=fixed))
        obs = dict(wires=[],parts=[dict(ref="X9",primitive="k",points=[[70,105],[70,95]],pins=["P","Q"])])
        attrs = dict(Designator=dict(offset=[0,15],rotation=0,align=None),
                     Name=dict(offset=[0,-30],rotation=0,align=None))
        guard = dict(labels={},attributes=dict(k=attrs))
        at,routes = edit.slot(job,obs,guard,part,shape,"1uF")
        self.assertNotEqual(at,part["at"])
        self.assertEqual(len(routes),2)
        for route in routes:
            x,y,u,v = route["line"]
            for a,b in edit.segment((x,y),(u,v)):
                self.assertFalse(95<=a<=135 and 85<=b<=115)

    def test_feedback_dividers_are_still_verified_after_replacement(self):
        from copperpact import power_change
        names = ("upper","lower","high","low")
        parts = {k:dict(ref=f"R{i}",code=f"C{i}") for i,k in enumerate(names,1)}
        study = dict(selected=parts,spec=dict(mixed=True),filter_revision=dict(count=2),
                     calculation=dict(cout_nf=9400),
                     baseline_calculation=dict(upper=17000,lower=11000,
                                               buck=dict(runs=[dict(upper=35000,lower=9000)])))
        labels = {str(i):f"{v}kΩ" for i,v in enumerate([17,11,35,9],1)}
        receipt = dict(ids={"R"+i:i for i in labels})
        with patch.object(power_change,"snapshot",return_value=(dict(parts=parts),{},receipt,"abc")), \
                patch.object(power_change,"saved_guard",return_value=dict(display_names=labels)):
            self.assertEqual(power_change.check_values("test",study)["R3"],"35kΩ")
            labels["3"]="34kΩ"
            with self.assertRaisesRegex(ValueError,"反馈"):
                power_change.check_values("test",study)

    def test_model_has_no_command_or_override(self):
        sample = decision()
        sample["project"]="private"
        with patch.object(flow,"propose") as model:
            model.return_value = dict(index=2,reason="两边均改善"),dict(kind="codex")
            result = flow.decide("优化升压滤波",sample,dict(available_ma=800))
            self.assertNotIn("private",str(model.call_args))
            self.assertEqual(result["proposal"]["index"],2)
            for invalid in (-1,0,1,3,True,"2"):
                model.return_value[0]["index"]=invalid
                with self.assertRaises(ValueError):
                    flow.decide("修改滤波",sample,dict(available_ma=800))
            model.return_value[0]["index"]=2
            with self.assertRaises(ValueError):
                flow.decide("修改滤波",sample,dict(available_ma=350))
            model.return_value[0]["command"]="run"
            with self.assertRaises(ValueError):
                flow.decide("修改滤波",sample,dict(available_ma=800))

    def test_copy_requires_real_improvement_and_both_endpoints(self):
        spec = dict(in_mv=3150,max_mv=3350)
        evidence = dict(voltage_ok=True,endpoints=[
            dict(vin=v,windows=[dict(rail="a",window="full",pp_mv=p)])
            for v,p in ((3.15,26),(3.35,27))])
        runs = [dict(vin=v,app=.031,imax=-.37,arise=.00025) for v in (3.15,3.35)]
        self.assertEqual(flow.assess(decision(),evidence,runs,spec)["native_mv"],27)
        for bad in (dict(evidence,voltage_ok=False),dict(evidence,endpoints=evidence["endpoints"][:1])):
            with self.assertRaises(ValueError):
                flow.assess(decision(),bad,runs,spec)
        for app in (.042,.062):
            with self.assertRaises(ValueError):
                flow.assess(decision(),evidence,[dict(r,app=app) for r in runs],spec)
        evidence["endpoints"][1]["windows"][0]["pp_mv"]=36
        with self.assertRaises(ValueError):
            flow.assess(decision(),evidence,runs,spec)

    def test_exact_two_new_conductors(self):
        prior = [dict(id="old",line=[35,80,85,80],net="P")]
        add = [dict(id="one",line=[30,70,55,70],net="X"),dict(id="two",line=[95,70,125,70],net="Y")]
        wires=deepcopy(prior+add)
        wires[1]["line"]=[55,70,30,70]
        self.assertEqual(edit.additions(dict(wires=wires),prior,add),{"one","two"})
        for idx in range(3):
            wrong=deepcopy(wires)
            wrong[idx]["net"]="bad"
            with self.assertRaises(ValueError):
                edit.additions(dict(wires=wrong),prior,add)
        with self.assertRaises(ValueError):
            edit.additions(dict(wires=wires+wires[:1]),prior,add)

    def test_readback_changes_stamp_and_actual_capacitance(self):
        title = "CPCASE_"+"A"*24
        raw = (title+"\r\nResr out c 0.03\r\nC2 c 0 2200n\r\n.END\r\n").encode()
        case = dict(stem="low",stamp=title,circuit=sha256(raw).hexdigest())
        inputs = ({"low.cir":raw},dict(cases=[case]),dict(calculation=dict(cout_nf=2200)))
        branches=[dict(nf=4700,code="C234",ref=ref,pins=["VHI","GND"]) for ref in ("C9","C31")]
        a,m=flow.rebuild(inputs,branches,{},"first")
        b,_=flow.rebuild(inputs,branches,{},"second")
        self.assertEqual(a["low.cir"].count(b"4700n"),2)
        self.assertNotEqual(a["low.cir"],b["low.cir"])
        self.assertEqual(m["project"],"first")
        for key,value in (("nf",2200),("ref","C9"),("pins",["VIN","GND"])):
            with self.assertRaises(ValueError):
                flow.rebuild(inputs,[branches[0],dict(branches[1],**{key:value})],{},"third")

    def test_no_writes_on_stale_approval(self):
        c=Conversation(allow_eda=True,foreground=True)
        c.stage="preview"
        c.power=c.dual=True
        c.pending=dict(kind="filter")
        c.saved={"job":{}}
        c.view=dict(approval="current")
        with patch.object(edit,"apply") as write,self.assertRaises(ValueError):
            c.advance(dict(action="create",approval="stale",revision=c.revision))
        write.assert_not_called()

    def test_values_and_library_constraints(self):
        item = dict(footprint="same",mpn="CL21A475KPFNNNE",code="C200",name="CL21A475KPFNNNE",
                    brand="SAMSUNG(test)",package="C0805",
                    description="容值:4.7uF;精度:±10%;额定电压:16V;温度系数:X5R;")
        self.assertTrue(edit.suitable(item,4700,"same"))
        self.assertFalse(edit.suitable(item,10000,"same"))
        self.assertFalse(edit.suitable(item,4700,"other"))
        self.assertFalse(edit.suitable(dict(item,description=item["description"].replace("16V","6.3V")),4700,"same"))
        for label in ("4.7uF","4.7µF","4700nF"):
            self.assertEqual(edit.capacity(label),4700)
        with self.assertRaises(ValueError):
            edit.capacity("4700pF")
