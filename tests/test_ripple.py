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

    def test_parallel_branches_keep_separate_esr_and_identity(self):
        files,meta=source()
        with self.assertRaisesRegex(ValueError,"串联电阻"):
            ripple.variant(files,meta,2200,4700,parallel=True)
        deck=files["example.cir"].replace(b"C2 c",b"Resr out c 0.035\r\nC2 c")
        files["example.cir"]=deck
        meta["cases"][0]["circuit"]=sha256(deck).hexdigest()
        _,single=ripple.variant(files,meta,2200,4700)
        updated,pair=ripple.variant(files,meta,2200,4700,parallel=True)
        self.assertEqual(updated["example.cir"].splitlines()[2:6],
                         [b"Resr out c 0.035",b"C2 c 0 4700n",b"Resr2 out cpar 0.035",b"C2par cpar 0 4700n"])
        self.assertEqual(pair["trial"]["total_nf"],9400)
        self.assertNotEqual(pair["cases"][0]["stamp"],single["cases"][0]["stamp"])
        self.assertEqual(files["example.cir"],deck)

    def test_one_extra_trial_requires_both_solvers_to_improve(self):
        def native(row,worst,ok=True):
            return dict(row,native=dict(endpoints=[
                dict(vin=v,voltage_ok=ok,windows=[dict(rail="a",window="full",pp_mv=worst)])
                for v in (3.1,3.2)]))
        rows=[native(r,p) for r,p in zip(self.rows,(24,35,38))]
        def evaluate(pair=None):
            return ripple.rank(self.spec,2200,rows,native=True,paired=pair)
        self.assertEqual(ripple.retry_size(evaluate()),4700)
        self.assertIsNone(ripple.retry_size(ripple.rank(self.spec,2200,self.rows)))
        pair=trial(9400,22,25)
        result=evaluate(native(pair,20))
        self.assertEqual((result["proposed_nf"],result["unit_nf"],result["proposed_count"]),(9400,4700,2))
        self.assertIn("2 × 4.7 µF 并联",ripple.summary(dict(result,folder="test")))
        self.assertFalse(result["release_allowed"])
        self.assertIsNone(ripple.retry_size(result))
        for bad in (native(pair,24),native(pair,14,False),native(trial(9400,50,48),22)):
            plan=evaluate(bad)
            self.assertIsNone(plan["proposed_nf"])
            self.assertIn("保留原设计",ripple.summary(dict(plan,folder="test")))
        with self.assertRaisesRegex(ValueError,"分歧档位"):
            evaluate(native(trial(10000,23,24),12))
        rows[1]=native(rows[1],19)
        self.assertIsNone(ripple.retry_size(evaluate()))
        with self.assertRaisesRegex(ValueError,"分歧档位"):
            evaluate(native(pair,17))

    def test_native_optimization_runs_a_bounded_follow_up(self):
        study=dict(calculation=dict(cout_nf=2200),spec=self.spec)
        meta=dict(project="ok")
        def fake_variant(files,m,old,nf,parallel=False):
            return {"manifest.json":b"test"},dict(nf=nf,paired=parallel)
        def inspect(folder,files,m,study,reference):
            expected=str(m["nf"])+("x2" if m["paired"] else "")
            self.assertEqual(folder.name,expected)
            mv={"2200":25,"4700":34,"10000":38,"4700x2":20}[expected]
            return dict(endpoints=[dict(vin=r["vin"],voltage_ok=True,
                windows=[dict(rail="a",window="full",pp_mv=mv)]) for r in reference])
        with TemporaryDirectory() as tmp,patch.object(ripple,"fingerprint",return_value="ok"), \
                patch.object(ripple,"variant",side_effect=fake_variant), \
                patch.object(ripple.pspice,"prepare",return_value=({},meta,study)), \
                patch.object(ripple.pspice,"inspect",side_effect=inspect), \
                patch.object(ripple,"native_batch") as batch:
            root=Path(tmp).resolve()
            exe=root/"pspice.exe"
            exe.touch()
            for name in ("2200","4700","10000","4700x2"):
                (root/name).mkdir()
                (root/name/"manifest.json").write_bytes(b"test")
            with patch.object(ripple,"sweep",return_value=(root,study,self.rows)), \
                    patch.object(ripple,"evaluate",return_value=trial(9400,18,24)) as extra:
                plan=ripple.optimize(root,None,None,command=exe,notify=lambda *args:None)
            self.assertEqual(plan["proposed_nf"],9400)
            self.assertEqual(batch.call_count,4)
            extra.assert_called_once()
            self.assertTrue((root/"4700x2"/"comparison.json").is_file())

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
        message = ripple.summary(dict(result,folder="local"))
        self.assertIn("PSpice 53.000",message)
        self.assertIn("ngspice 49.000",message)
        self.assertFalse(result["release_allowed"])
        self.rows[2]["native"]["endpoints"][1]["voltage_ok"]=False
        self.assertIsNone(ripple.rank(self.spec,2200,self.rows,native=True)["proposed_nf"])
        self.rows[1]["native"]["endpoints"].pop()
        with self.assertRaises(ValueError):
            ripple.rank(self.spec,2200,self.rows,native=True)

    def test_native_flags_and_zero_exit_with_solver_error(self):
        files,meta=source()
        for name,flags in (("psp_cmd.exe",["-r"]),("PSpice.exe",["-r","-e"])):
            with self.subTest(name=name),TemporaryDirectory() as tmp:
                folder=Path(tmp).resolve()
                exe=folder/name
                exe.touch()
                for key,data in files.items():
                    (folder/key).write_bytes(data)
                def send_failure(args,**kwargs):
                    self.assertEqual(args,[str(exe),*flags,str(folder/"example.cir")])
                    self.assertEqual(kwargs["cwd"],folder)
                    (folder/"example.out").write_text("ERROR(ORPSIM-15141): disconnected",encoding="ascii")
                    return ripple.subprocess.CompletedProcess(args,0)
                with patch.object(ripple.subprocess,"run",side_effect=send_failure):
                    with self.assertRaisesRegex(ValueError,"ORPSIM-15141"):
                        ripple.native_batch(exe,folder,files,meta)
                with self.assertRaises(ValueError):
                    ripple.executable(folder/"other.exe")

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
