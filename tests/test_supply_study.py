"""Independent edge cases for qualified models, task feedback and manual decisions."""
from hashlib import sha256
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from copperpact import buck_check, joint, ldo_check, ldo_index, load_step, power_flow, rail_change, study_progress
from copperpact.agent_server import Engine
from copperpact.assistant import Conversation
from copperpact.contract import digest


class SupplyStudy(TestCase):
    def test_original_replay_keeps_failed_measurements_only_with_matching_deck(self):
        design = dict(vin=3.3,sha256="same",deck="netlist",models=dict(buck=load_step.RUNTIME,ldo="x"))
        row = dict(design,models=dict(buck=load_step.LIB,ldo="x"),cpp=.12)
        with patch.object(joint,"simulate",return_value=row) as run, patch.object(joint,"check") as validate:
            def test():
                return buck_check.replay(None,{}, {},{}, {},design)
            self.assertTrue(test()["passed"])
            self.assertTrue(run.call_args.kwargs["original"])
            self.assertTrue(validate.call_args.kwargs["original"])
            validate.side_effect = ValueError("ripple")
            result = test()
            self.assertFalse(result["passed"])
            self.assertEqual(result["measurements"]["cpp"],.12)
            self.assertNotIn("deck",result["measurements"])
            for change in (dict(deck="changed"),dict(sha256="diff"),dict(models=design["models"])):
                run.return_value = dict(row,**change)
                self.assertNotIn("measurements",test())
            self.assertEqual(validate.call_count,2)

    def test_model_precision_is_not_the_design_tolerance(self):
        model = dict(original="original",runtime="original")
        manual = dict(model=model,order="TLV75526PDBVR",edition="SBVS320D",cin_nf=1000,cout_nf=1000,url="pdf")
        r = dict(vmin=2.59,vmax=2.626,vmean=2.6,vearly=2.6,version="47")
        with patch.object(ldo_check.ti_power,"consult",return_value=(manual,b"lib")), \
             patch.object(ldo_check.dual_spice,"simulate",return_value=r) as run:
            self.assertTrue(ldo_check.check(2600,None)["within_one_percent"])
            self.assertEqual(run.call_args.args[-1],3.1)
            r["vmax"] += .001
            self.assertFalse(ldo_check.check(2600,None)["within_one_percent"])
            model["runtime"] = "modified"
            with self.assertRaises(ValueError):
                ldo_check.check(2600,None)
            self.assertEqual(run.call_count,2)

    def test_catalog_only_accepts_a_unique_public_asset(self):
        link = (b'<a href="https://www.ti.com/lit/zip/SBVM000" '
                b'data-navtitle="TLV75527P Unencrypted PSpice Transient Model">Test</a>')
        def parse(raw):
            return ldo_index.Catalog("TLV75527P").resolve(raw)
        self.assertEqual(parse(link+link),"sbvm000")
        for bad in (link+link.replace(b"000",b"999"),link.replace(b"27P",b"27"),
                    link.replace(b"www.ti.com",b"www.ti.com.invalid"),link.replace(b"000",b"../"),
                    link.replace(b"Unencrypted ",b""),link.replace(b"href",b'href="x" href')):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_voltage_and_every_other_byte_checked_separately(self):
        raw = b"* TLV75527P\nR_R4 FB VOUT 1.26MEG \n"
        with patch.object(ldo_index,"STRUCTURE",sha256(b"* PART\nR4 \n").hexdigest()):
            self.assertEqual(ldo_index.qualify(raw,"TLV75527P"),2700)
            other = raw.replace(b"27P",b"26P").replace(b"1.26",b"1.20")
            self.assertEqual(ldo_index.qualify(other,"TLV75526P"),2600)
            for bad in (raw.replace(b"1.26",b"1.20"),raw+b".control",other,raw+raw):
                with self.assertRaises(ValueError):
                    ldo_index.qualify(bad,"TLV75527P")

    def test_original_does_not_substitute_for_design(self):
        row = dict(vin=4.2,models=dict(buck=load_step.LIB))
        with patch.object(joint,"simulate",return_value=row) as run, \
             patch.object(joint,"check",side_effect=ValueError("missing rise")):
            result = joint.compare(None,{}, {},{}, {},4.2)
        self.assertTrue(run.call_args.kwargs["original"])
        self.assertEqual(result,dict(library=load_step.LIB,vin=4.2,passed=False,error="missing rise"))
        self.assertNotEqual(load_step.RUNTIME,load_step.LIB)
        self.assertIsNone(study_progress.listener.get())

    def test_progress_counts_finished_not_passed_and_sorts_results(self):
        def trial(path,s,c,data,libs,v):
            return dict(vin=v,ibus=-.1,imax=-.2)
        def failed(path,s,c,data,libs,v):
            return dict(vin=v,passed=False,error="outside window")
        calc = dict(input_ua=0)
        messages = []
        token = study_progress.listener.set(lambda *args:messages.append(args))
        try:
            with patch.object(joint,"simulate",trial), patch.object(joint,"compare",failed), \
                 patch.object(joint,"check") as verify:
                joint.validate(None,dict(in_mv=2700,max_mv=3400,step_pct=30),calc,{}, {})
            self.assertEqual([(d,t) for _,d,t in messages],[(i,4) for i in range(5)])
            self.assertEqual([r["vin"] for r in calc["comparison"]],[2.7,3.4])
            self.assertFalse(any(r["passed"] for r in calc["comparison"]))
            self.assertEqual(verify.call_args.args[-1],calc["joint"])
            self.assertEqual(calc["peak_ua"],200000)
        finally:
            study_progress.listener.reset(token)

    def test_updates_do_not_publish_incomplete_chat_or_leak_after_failure(self):
        ready,finish = Event(),Event()
        chat = Conversation()
        engine = Engine(chat)
        def advance(body):
            chat.stage = "plan"
            study_progress.update("first",1,3)
            ready.set()
            finish.wait(3)
            raise ValueError("interrupted")
        with patch.object(chat,"advance",advance):
            engine.submit(dict(action="lookup",revision=chat.revision))
            try:
                self.assertTrue(ready.wait(2))
                s = engine.state()
                self.assertEqual(s["stage"],"start")
                self.assertEqual(s["progress"]["done"],1)
                s["progress"]["done"] = 3
                self.assertEqual(engine.state()["progress"]["done"],1)
                with self.assertRaises(ValueError):
                    engine.submit(dict(action="create",revision=chat.revision))
            finally:
                finish.set()
            s = engine.state(wait=2)
            self.assertNotIn("progress",s)
            self.assertEqual(s["error"],"interrupted")

    def conflict(self):
        c = Conversation(model_calls=1,allow_eda=True)
        c.power = c.dual = True
        c.saved = dict(power_view=dict(output="old"),job="manual",profile="source")
        c.stage = "conflict"
        c.view = dict(conflict=["C8.1"])
        c.pending = dict(kind="refeed",policy="labels-only",conflicts={"line":"C8.1"})
        return c

    def test_cancel_and_stale_decision(self):
        c = self.conflict()
        with self.assertRaises(ValueError):
            c.advance(dict(action="create",revision=c.revision,approval=digest(c.pending)))
        with patch.object(rail_change,"refeed",return_value=({}, "changed")),self.assertRaises(ValueError):
            power_flow.send(c,"保留走线，仅改网名","local")
        self.assertNotIn("approval",c.view)
        power_flow.send(c,"保留手改，取消改版","codex")
        self.assertEqual((c.job,c.profile,c.stage,c.remaining),("manual","source","verified",1))
        self.assertIsNone(c.pending)

    def test_resolution_is_only_a_preview(self):
        c = self.conflict()
        rev = c.revision
        with patch.object(rail_change,"refeed",return_value=(c.pending,digest(c.pending))):
            power_flow.send(c,"保留走线，仅改网名","local")
        self.assertEqual(c.stage,"preview")
        self.assertNotEqual(rev,c.revision)
        self.assertEqual(c.view["approval"],digest(c.pending))
        self.assertEqual(c.remaining,1)
