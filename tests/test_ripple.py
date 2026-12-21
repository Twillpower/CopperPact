"""Synthetic filter sweeps, no real tools or design files required."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from copperpact import ripple
from copperpact.assistant import Conversation


def source():
    stamp = "CPCASE_"+"F"*24
    raw = (stamp+"\r\nRtop out fb 22k\r\nC2 c 0 2200n\r\nC1 vin 0 2200n\r\n.END\r\n").encode("ascii")
    case = dict(stamp=stamp,stem="example",vin=3.2,circuit=sha256(raw).hexdigest())
    return {"example.cir":raw,"boost.lib":b"untouched"},dict(cases=[case])


def trial(nf,low,high):
    def endpoint(v,r):
        return dict(vin=v,app=r/1000,imax=-v/10)
    return dict(nf=nf,endpoints=[endpoint(3.1,low),endpoint(3.2,high)])


class FilterStudy(TestCase):
    def setUp(self):
        self.spec = dict(ripple_mv=60,in_mv=3100,max_mv=3200,available_ma=850)
        self.rows = [trial(2200,31,59),trial(4700,49,45),trial(10000,33,32)]

    def test_only_filter_and_case_id_change(self):
        files,manifest = source()
        original = deepcopy(files)
        changed,meta = ripple.variant(files,manifest,2200,4700)
        self.assertEqual(original,files)
        self.assertEqual(changed["boost.lib"],files["boost.lib"])
        self.assertEqual(changed["example.cir"].splitlines()[1:],
                         [b"Rtop out fb 22k",b"C2 c 0 4700n",b"C1 vin 0 2200n",b".END"])
        self.assertNotEqual(meta["cases"][0]["stamp"],manifest["cases"][0]["stamp"])
        self.assertEqual(meta["cases"][0]["circuit"],sha256(changed["example.cir"]).hexdigest())
        for invalid in (100,3200,-1):
            with self.assertRaises(ValueError):
                ripple.variant(files,manifest,2200,invalid)
        files["example.cir"] += b"\n"
        with self.assertRaises(ValueError):
            ripple.variant(files,manifest,2200,4700)

    def test_limit_rerank_failures_and_missing_endpoint(self):
        self.assertEqual(ripple.rank(self.spec,2200,self.rows)["proposed_nf"],4700)
        self.assertEqual(ripple.rank(dict(self.spec,ripple_mv=75),2200,self.rows)["proposed_nf"],2200)
        self.rows[1]["error"]="overcurrent"
        self.assertEqual(ripple.rank(self.spec,2200,self.rows)["proposed_nf"],10000)
        self.assertIsNone(ripple.rank(dict(self.spec,ripple_mv=30),2200,self.rows)["proposed_nf"])
        for key in ("app","vin","imax"):
            bad=deepcopy(self.rows)
            bad[0]["endpoints"][0][key]=float("nan")
            with self.assertRaises(ValueError):
                ripple.rank(self.spec,2200,bad)
        self.rows[2]["endpoints"].pop()
        with self.assertRaises(ValueError):
            ripple.rank(self.spec,2200,self.rows)

    def test_input_peak_reported_independently_of_worst_ripple(self):
        self.rows[0]["endpoints"][0]["imax"]=-0.835
        plan = ripple.rank(self.spec,2200,self.rows)
        self.assertEqual(plan["candidates"][0]["adapted_peak_a"],0.835)
        self.assertIn("0.835 A",ripple.summary(dict(plan,folder="test")))
        self.rows[0]["endpoints"][0]["imax"]=-0.88
        with self.assertRaisesRegex(ValueError,"输入峰值"):
            ripple.rank(self.spec,2200,self.rows)

    def test_native_result_can_change_selection_but_never_authorize(self):
        with self.assertRaises(ValueError):
            ripple.rank(self.spec,2200,self.rows,native=True)
        for trial_row,worst in zip(self.rows,(35,53,40)):
            trial_row["native"] = dict(endpoints=[
                dict(vin=v,voltage_ok=True,windows=[dict(rail="a",window="full",pp_mv=worst)])
                for v in (3.1,3.2)])
        result=ripple.rank(self.spec,2200,self.rows,native=True)
        self.assertEqual(result["proposed_nf"],10000)
        self.assertFalse(result["release_allowed"])
        self.rows[2]["native"]["endpoints"][1]["voltage_ok"]=False
        self.assertIsNone(ripple.rank(self.spec,2200,self.rows,native=True)["proposed_nf"])
        self.rows[1]["native"]["endpoints"].pop()
        with self.assertRaises(ValueError):
            ripple.rank(self.spec,2200,self.rows,native=True)

    def test_no_launch_if_input_changed_or_out_exists(self):
        files,meta=source()
        with TemporaryDirectory() as tmp,patch.object(ripple.subprocess,"run") as execute:
            folder=Path(tmp).resolve()
            exe=folder/"psp_cmd.exe"
            exe.touch()
            for key,data in files.items():
                (folder/key).write_bytes(data)
            (folder/"example.out").touch()
            with self.assertRaises(ValueError):
                ripple.native_batch(exe,folder,files,meta)
            (folder/"example.cir").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError,"输入已变化"):
                ripple.native_batch(exe,folder,files,meta)
            execute.assert_not_called()

    def test_missing_native_results_stop_before_solving(self):
        files,meta=source()
        study=dict(calculation=dict(cout_nf=2200,joint=[dict(vin=3.2)]))
        with TemporaryDirectory() as tmp,patch.object(ripple,"sweep") as solve, \
                patch.object(ripple.pspice,"prepare",return_value=(files,meta,study)):
            folder=Path(tmp)/"2200"
            folder.mkdir()
            for name,data in files.items():
                (folder/name).write_bytes(data)
            with self.assertRaisesRegex(ValueError,"缺少完整"):
                ripple.optimize("unused",None,None,compare=tmp)
            with self.assertRaisesRegex(ValueError,"绝对路径"):
                ripple.optimize("unused",None,None,command="psp_cmd.exe")
            solve.assert_not_called()

    def test_chat_route_preserves_schematic_and_budget(self):
        chat=Conversation(allow_eda=True,online=True,model_calls=1)
        chat.power=chat.dual=True
        spec=dict(mixed=True,step_pct=55,rectifier="vf_mv")
        chat.saved=dict(folder="fake",sha256="checked",power_view=dict(study=dict(spec=spec)),
                        profile=None,job={"locked":True})
        chat.stage="verified"
        baseline=deepcopy(chat.saved)
        with patch.object(ripple,"optimize") as run:
            with self.assertRaisesRegex(ValueError,"pspice-cmd"):
                chat.advance(dict(action="send",model="local",text="用 PSpice 优化升压输出纹波",revision=chat.revision))
            run.assert_not_called()
            run.return_value=dict(ripple.rank(self.spec,2200,self.rows),folder="local")
            chat.advance(dict(action="send",model="local",text="优化升压纹波",revision=chat.revision))
            self.assertTrue(run.call_args.kwargs["st_model"])
            self.assertEqual(run.call_args.kwargs["expected"],"checked")
        self.assertEqual(chat.saved,baseline)
        self.assertEqual((chat.stage,chat.remaining,chat.pending),("verified",1,None))
        self.assertNotIn("approval",chat.view)
        self.assertIn("4.7",chat.history[-1]["text"])
