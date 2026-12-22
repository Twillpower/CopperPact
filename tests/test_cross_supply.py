"""Synthetic manual fragments, geometry and output tables, with no host writes."""
from copy import deepcopy
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from copperpact import pspice, rail_change, rectifier, st_review
from copperpact.assistant import Conversation
from copperpact.contract import digest


class SharedFeed(TestCase):
    def setUp(self):
        self.parts = [dict(ref="U9",primitive="reg",pins=["VHI","VHI"],points=[[15,50],[55,50]]),
                      dict(ref="C7",primitive="cap",pins=["VHI"],points=[[35,80]])]
        self.wire = dict(id="supply",net="VHI",line=[35,50,15,50,35,50,35,80,55,50,35,50])
        self.obs = dict(parts=self.parts,wires=[self.wire])
        self.groups = dict(supply=dict(supply=(dict(type="WIRE"),dict(locked=False)),
            tag=(dict(type="ATTR"),dict(key="NET",parentId="supply",value="VHI",zIndex=21))))
        self.pins = [("U9",0),("U9",1),("C7",0)]

    def apply(self):
        state = deepcopy(self.obs)
        fields,protected = rail_change.edits(self.groups,self.obs,state,"VHI","VIN",self.pins)
        return state,fields,protected

    def test_one_tag_for_all_terminals(self):
        state,fields,protected = self.apply()
        self.assertEqual(fields,[dict(owner="supply",id="tag",key="NET")])
        self.assertEqual(protected,{"reg","cap","supply"})
        self.assertEqual(state["wires"],[dict(self.wire,net="VIN")])
        self.assertEqual(state["parts"][0]["pins"],["VIN","VIN"])
        self.assertEqual(state["parts"][1]["pins"],["VIN"])
        self.assertEqual(self.wire["net"],"VHI")

    def test_hidden_relevance_does_not_shift_branch_label(self):
        group = self.groups["supply"]
        for i in range(3):
            group[str(i)] = (dict(type="LINE"),dict(parentId="supply"))
        hidden = dict(parentId="supply",key="Relevance",value="[]",zIndex=4)
        group["hidden"] = (dict(type="ATTR"),deepcopy(hidden))
        self.apply()
        self.assertEqual(group["tag"][1]["zIndex"],5)
        self.assertEqual(group["hidden"][1],hidden)

    def test_reject_dangling_loop_unrelated_and_cross_net(self):
        for change in ([35,50,35,10],[15,50,15,80,15,80,35,80],[15,50,55,50]):
            with self.subTest(change=change),self.assertRaises(ValueError):
                original = self.wire["line"][:]
                self.wire["line"].extend(change)
                try:
                    self.apply()
                finally:
                    self.wire["line"] = original
        self.parts[1]["pins"][0] = "OTHER"
        with self.assertRaises(ValueError):
            self.apply()
        self.parts[1]["pins"][0] = "VHI"
        self.parts.append(dict(ref="J6",primitive="jack",pins=["VHI"],points=[[35,10]]))
        self.wire["line"].extend([35,50,35,10])
        with self.assertRaises(ValueError):
            self.apply()

    def test_conflict_contains_every_pin_and_binds_geometry(self):
        job = dict(retained_wires={"supply":dict(geometry=digest(rail_change.edges(self.wire["line"])))})
        saved = dict(folder="fake",sha256="s",job_sha256=digest(job))
        guard = dict(states=dict.fromkeys(("reg","cap","supply"),"unlocked"))
        self.obs["page"]="page"
        with patch.object(rail_change,"snapshot",return_value=(job,self.obs,{},"s")), \
             patch.object(rail_change,"page",side_effect=lambda *a:deepcopy(self.groups)), \
             patch.object(rail_change,"saved_guard",return_value=guard), \
             patch.object(rail_change,"design_check",return_value=[]), \
             patch.object(rail_change,"targets",return_value=("VHI","VIN",self.pins)):
            with self.assertRaises(ValueError):
                rail_change.refeed(saved,job)
            change,token = rail_change.refeed(saved,job,negotiate=True)
            self.assertEqual(change["conflicts"],{"supply":"C7.1、U9.1、U9.2"})
            self.assertEqual(token,digest(change))
            guard["states"]["supply"] = "locked"
            with self.assertRaisesRegex(ValueError,"锁定"):
                rail_change.refeed(saved,job,token,negotiate=True)
            self.wire["line"][0]+=5
            with self.assertRaisesRegex(ValueError,"几何"):
                rail_change.refeed(saved,job,token,negotiate=True)


class OtherVendor(TestCase):
    def test_unspecified_family_is_review_only(self):
        p = ["STMicroelectronics www.st.com Schottky rectifier Product status STPS9XY Product summary "
             "Symbol Value IF(AV) 2 A VRRM 60 V STPS9XY Datasheet DS8000 - Rev 4 - ",
             "Absolute ratings VRRM Repetitive peak reverse voltage 60 V IF(AV) Average forward current 2 A IFSM 30 A",
             "Min. Typ. Max. Unit Forward voltage drop Tj = 25 °C IF = 2 A - 0.65 V Pulse test",
             "Order code Marking Package Weight Base qty. Delivery mode STPS9XYA ZZ SMA 65 mg 1000"]
        raw = st_review.parse("STPS9XY",p)
        self.assertEqual(raw["pages"],dict(forward=3,rating=2,orders=4))
        self.assertEqual(raw["vf_mv"],650)
        self.assertFalse(raw["release_allowed"])
        for old,new in (("60 V IF","50 V IF"),("25 °C","85 °C"),("STPS9XYA","STPS9BYA"),
                        ("2 A IFSM","4 A IFSM"),("Pulse test","")):
            with self.assertRaises(ValueError):
                st_review.parse("STPS9XY",[v.replace(old,new) for v in p])
        with patch.object(st_review,"fetch") as fetch,self.assertRaises(ValueError):
            st_review.review("../bad")
        fetch.assert_not_called()
        chat = Conversation(online=True,model_calls=1)
        with patch.object(st_review,"review",return_value=dict(raw,url="url",sha256="hash")):
            chat.advance(dict(action="send",text="查阅 ST STPS9XY 手册",model="codex",revision=chat.revision))
        self.assertEqual(chat.remaining,1)
        self.assertNotIn("approval",chat.view)

    def test_change_priority_and_block_contradiction(self):
        parts = ["DIODEA","DIODEB"]
        docs = {p:dict(part=p,package="DO216-AA",pins={"1":"C","2":"A"},sha256="hash",url="url",
                       vf_mv=vf,leak_ua=ir,avg_ma=1000,rated_v=30)
                for p,vf,ir in zip(parts,[370,410],[120,60])}
        rows = [dict(mpn=k,name=k,brand="ST(test)",code=f"C{i+11}",package="DO-216AA_test",
                     description=f"正向压降(Vf):{d['vf_mv']}mV@1A;直流反向耐压(Vr):30V;整流电流:1A;")
                for i,(k,d) in enumerate(docs.items())]
        def select(key):
            spec = dict(rectifier=key,ambient_c=25,out_mv=4800)
            return rectifier.choose(None,spec,dict(ilim_ma=[400]),None)[0]["mpn"]
        with patch.object(rectifier,"DOCS",dict.fromkeys(parts,"hash")), \
             patch.object(rectifier,"search",return_value=rows), \
             patch.object(rectifier,"consult",side_effect=lambda k,_:docs[k]):
            self.assertEqual(select("vf_mv"),parts[0])
            self.assertEqual(select("leak_ua"),parts[1])
            rows[0]["description"] += "整流电流:2A;"
            with self.assertRaises(ValueError):
                select("vf_mv")


class NativeReplay(TestCase):
    def test_unknown_or_modified_rectifier_library_is_never_loaded(self):
        with patch.object(rectifier,"fetch",return_value=b"foreign") as fetch:
            with self.assertRaises(ValueError):
                rectifier.model("../fake",None)
            fetch.assert_not_called()
            with self.assertRaises(ValueError):
                rectifier.model(next(iter(rectifier.CARDS)),None)
            fetch.assert_called_once()

    def test_flatten_preserves_pins_and_omits_solver_instrumentation(self):
        stamp = "CPCASE_"+"7"*24
        rows = ["test"]
        for i,name in enumerate(("boost","ldo","buck")):
            rows.extend([f".subckt w{i} x y",f".include {name}.lib",f"XIC x y chip{i}",
                         f".ends w{i}",f"X{i} in{i} gnd w{i}"])
        rows.extend(["Rfeed a b 1","Brest rest 0 v=i(Vin)",".meas tran r min v(rest)",".end"])
        deck = "\n".join(rows)
        result = pspice.native(deck,stamp).decode("ascii").splitlines()
        self.assertEqual(result[:4],[stamp,'.INC "boost.lib"','.INC "ldo.lib"','.INC "buck.lib"'])
        self.assertEqual(result[4:8],["X0 in0 gnd chip0","X1 in1 gnd chip1","X2 in2 gnd chip2","Rfeed a b 1"])
        self.assertEqual(result[-2],".PRINT TRAN V([out]) V([ana]) V([vc])")
        self.assertFalse(any("rest" in line for line in result))
        ref = ".tran 10n 2m\nVsource x y 12\n.save v(x)\n.meas tran v avg v(x)\n"
        check = pspice.adapted_deck(pspice.native(deck,stamp),ref).decode().splitlines()
        self.assertEqual(check[:8],result[:8])
        self.assertEqual(check[8:],[".tran 10n 2m",".save v(x)",".meas tran v avg v(x)",".end"])
        with self.assertRaises(ValueError):
            pspice.adapted_deck(pspice.native(deck,stamp),ref+ref)
        for source in (deck.replace("XIC x y","XIC y x"),deck+"\n.INC extra",deck.replace("ldo.lib","../ldo.lib")):
            with self.assertRaises(ValueError):
                pspice.native(source,stamp)

    def test_distinct_support_models_and_intact_buck(self):
        lib = b".SUBCKT shared a b\n.ENDS shared\n"
        other = lib+b"X1 0 1 SHARED\n"
        with patch.object(pspice.load_step,"LIB",sha256(lib).hexdigest()):
            files,changes = pspice.qualify([other,other,lib])
            self.assertEqual(files["buck.lib"],lib)
            self.assertIn(b"CPA_SHARED",files["boost.lib"])
            self.assertIn(b"CPL_SHARED",files["ldo.lib"])
            self.assertEqual(changes["buck.lib"],[])
            with self.assertRaises(ValueError):
                pspice.qualify([other,other,other])

    def test_nc_is_still_open_and_other_pins_are_unchanged(self):
        stamp = "CPCASE_"+"3"*24
        lines = ["test"]
        for key,lib,pins in (("hi","boost","a b"),("linear","ldo","x y z w nc"),("low","buck","n m")):
            lines.extend([f".subckt {key} {pins}",f".include {lib}.lib",f"XIC {pins} chip_{key}",
                          f".ends {key}",f"X{key} {pins} {key}"])
        deck = "\n".join(lines)
        raw = pspice.native(deck,stamp).decode("ascii").splitlines()
        self.assertEqual(raw[4:8],["Xhi a b chip_hi","Xlinear x y z w nc chip_linear",
                                   "Icp_nc nc 0 DC 0","Xlow n m chip_low"])
        with self.assertRaisesRegex(ValueError,"NC"):
            pspice.native(deck.replace("w nc linear","w supply linear"),stamp)

    def test_output_identity_time_grid_and_voltage_windows(self):
        stamp = "CPCASE_"+"A"*24
        header = "PSpice - fixture\n"+stamp+"\n TIME V(OUT) V(ANA) V(VC)\n"
        text = header+"\n".join(f"{i*1e-7:.8E} 4.8 2.7 1.6" for i in range(21601))+"\n  JOB CONCLUDED\n"
        data = pspice.wave(text,stamp)
        rounded = text.replace("2.16000000E-03","2.1599999E-03")
        self.assertNotEqual(rounded,text)
        self.assertEqual(pspice.wave("** Error in old release\r\n"+rounded,stamp),data)
        for bad in (text.replace(stamp,"wrong"),text+"\nERROR",text.rsplit("\n",3)[0],
                    text.replace("JOB CONCLUDED",""),text+"JOB CONCLUDED\n",
                    text+"  ERROR(ORPSIM-16306): invalid output\n",
                    rounded.replace("2.1599999E-03","2.1599998E-03"),
                    text.replace("0.00000000E+00","1.00000000E-07"),text.replace("V(VC)","V(VIN)")):
            with self.assertRaises(ValueError):
                pspice.wave(bad,stamp)
        study = dict(spec=dict(out_mv=4800,aux_mv=2700,third_mv=1600,tolerance_pct=4,
                               ripple_mv=60,third_ripple=18))
        row = {k+suffix:v for k,v in zip("abc",[4.8,2.7,1.6])
               for suffix in ("preavg","upavg","mean","downavg","postavg")}
        row.update(vin=3.1,app=.01,bpp=.001,cpp=.01)
        self.assertTrue(pspice.compare(study,row,data)["voltage_ok"])
        data[18000][2] += .02
        report = pspice.compare(study,row,data)
        self.assertFalse(report["voltage_ok"])
        self.assertEqual(len(report["windows"]),15)
