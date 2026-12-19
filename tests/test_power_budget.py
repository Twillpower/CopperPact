"""Independent ideal rail, two unequal delay intervals and a held supply."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from copperpact.electrical import assess


def fixture(project="viewer", rails=("EARLY","MID","LATE")):
    parts, values, rules = {}, {}, []

    def device(ref, *nets):
        parts[ref] = dict(code="C78",pins={str(i):n for i,n in enumerate(nets,1)})

    def passive(ref, a, b, nominal, unit="nF", tolerance=0, drift=0):
        device(ref,a,b)
        values[ref] = dict(unit=unit,nominal=nominal,initial_ppm=tolerance,drift_ppm=drift)

    def test(kind, name, **attributes):
        rules.append(dict(id=name, kind=kind, source="synthetic extrema with no wiring credit",
                          **attributes))

    load = rails[0]
    device("Q3",load,"RET","RST")
    device("Y5","HOLD","RET","ALARM")
    device("X8","ALARM","RST","STOP")
    device("V3","HOLD","RET","STOP","WAIT","START1","START2",
           "E1","E2","E3","P1","P2","P3")
    passive("T8","WAIT","RET",50)
    passive("T9","START1","RET",100)
    passive("T10","START2","RET",300)
    passive("D8",load,"RET",12500,tolerance=100000,drift=100000)
    passive("D3","RET",load,12500,tolerance=100000,drift=100000)

    connections = {}
    for i, name in enumerate(rails,1):
        sense = "S"+str(i)
        top, bottom = "A"+str(i),"B"+str(i)
        driver = "K"+str(i)
        device(driver,"E"+str(i),"P"+str(i),name)
        passive(top,name,sense,1000,"ohm")
        passive(bottom,sense,"RET",1000,"ohm")
        test("feedback",name,rail=name,top=top,bottom=bottom,sense=sense,bias_na=0,
             reference_uv=[1000000]*2,window_uv=[2000000]*2,**{"return":"RET"})
        connections[name] = [[f"V3.{i+6}",driver+".1"],[driver+".2",f"V3.{i+9}"]]
    test("sequence","order",up=list(rails),down=list(reversed(rails)),required=list(rails),
         blank="T8",delays=["T9","T10"],timer_ppm=100000,us_per_nf=2,paths=connections)
    test("rail_budget","pulse",rail=load,load=["Q3.1"],return_load=["Q3.2"],
         capacitors=["D8","D3"],derating_ppm=200000,min_cap_nf=16000,
         supply_uohm=1500,return_uohm=500,load_ma=[100,500],esr_uohm=5000,esl_ph=250,
         rise_ns=50,fall_ns=100,response_ns=[200,600],static_uv=[1999000,2000000],
         transient_uv=[1990000,2018000])
    test("hold_up","backup",sequence="order",detect_max_us=3,reset_max_us=4,
         stop_us=[10,17],reset_lead_us=6,hold_min_us=940,load_max_mw=1500,limit_mw=1500,
         usable_uj=1410,discharge_us=dict(zip(rails,[40,170,530])),
         paths={"feed":["Y5.1","V3.1"],"return":["Y5.2","V3.2"],"fault":["Y5.3","X8.1"],
                "reset":["X8.2","Q3.3"],"stop":["X8.3","V3.3"]})
    design=dict(schema="copperpact.folio.v1",project_id=project,name="rail",
                pages=[dict(name="DC",groups=[dict(title="Rails",units=list(parts))])],
                links=[],parts=deepcopy(parts))
    spec=dict(schema="copperpact.electrical.v1",project_id=project,parts=parts,
              values=values,rules=rules,pending=["confirm actual load profile"])
    return spec,design


class PowerBudget(TestCase):
    def test_at_limits_and_renamed(self):
        inputs=fixture()
        before=deepcopy(inputs)
        result=assess(*inputs)
        self.assertEqual(inputs,before)
        self.assertEqual(result["status"],"review_required")
        self.assertFalse(result["release_allowed"])
        self.assertEqual(assess(*fixture("other",("A","B","C")))["checks"][-2],result["checks"][-2])
        pulse, hold=result["checks"][-2:]
        self.assertEqual(pulse["computed"],dict(
            effective_nf=16000,drop_uv=1000,step_ma=400,esr_uv=2000,
            rise_esl_uv=2000,fall_esl_uv=1000,deficit_uv=5000,surplus_uv=15000,
            dip_uv=9000,overshoot_uv=18000,ripple_peak_uv=0,
            static_min_uv=1999000,static_max_uv=2000000,
            transient_min_uv=1990000,transient_max_uv=2018000))
        self.assertEqual(set(pulse["margins"].values()),{0})
        self.assertEqual(hold["computed"],dict(
            reset_lead_us=6,shutdown_start_max_us=20,last_disable_max_us=900,
            required_hold_us=940,required_energy_uj=1410))
        self.assertEqual(hold["margins"],{
            "reset_lead_us":0,"hold_us":0,"power_mw":0,"energy_uj":0,
            "discharge_us.LATE":10,"discharge_us.MID":10})

    def test_full_load_above_step_endpoint(self):
        spec,design=fixture()
        rule=spec["rules"][-2]
        rule["dc_max_ma"]=600
        row=assess(spec,design)["checks"][-2]
        self.assertEqual(row["computed"]["drop_uv"],1200)
        self.assertEqual(row["computed"]["step_ma"],400)
        self.assertIn("static_low_uv",row["failed"])
        rule["dc_max_ma"]=400
        with self.assertRaises(ValueError):
            assess(spec,design)

    def test_ripple_costs_both_pulse_margins_only(self):
        spec,design=fixture()
        spec["rules"][-2]["ripple_peak_uv"]=45
        result=assess(spec,design)
        self.assertEqual(result["status"],"rejected")
        pulse=result["checks"][-2]
        self.assertEqual(pulse["computed"]["ripple_peak_uv"],45)
        self.assertEqual(pulse["computed"]["transient_min_uv"],1989955)
        self.assertEqual(pulse["computed"]["transient_max_uv"],2018045)
        self.assertEqual(pulse["margins"],dict(capacitance_nf=0,static_low_uv=0,
                         static_high_uv=0,transient_low_uv=-45,transient_high_uv=-45))
        spec["rules"][-2]["transient_uv"]=[1989955,2018045]
        self.assertEqual(assess(spec,design)["status"],"review_required")

    def test_tighter_or_worse_corners(self):
        cases=[
            (-2,"load_ma",[100,501],"static_low_uv"),
            (-2,"supply_uohm",1501,"static_low_uv"),
            (-2,"return_uohm",501,"static_low_uv"),
            (-2,"static_uv",[1999000,1999999],"static_high_uv"),
            (-2,"rise_ns",49,"transient_low_uv"),
            (-2,"fall_ns",99,"transient_high_uv"),
            (-2,"response_ns",[200,601],"transient_high_uv"),
            (-2,"response_ns",[201,600],"transient_low_uv"),
            (-2,"esl_ph",251,"transient_low_uv"),
            (-2,"esr_uohm",5001,"transient_high_uv"),
            (-2,"derating_ppm",200001,"capacitance_nf"),
            (-3,"down",["EARLY","MID","LATE"],"shutdown_order"),
            (-1,"discharge_us",dict(EARLY=40,MID=181,LATE=530),"discharge_us.MID"),
            (-1,"discharge_us",dict(EARLY=40,MID=170,LATE=541),"discharge_us.LATE"),
            (-1,"discharge_us",dict(EARLY=41,MID=170,LATE=530),"hold_us"),
            (-1,"detect_max_us",4,"hold_us"),
            (-1,"stop_us",[3,17],"reset_lead_us"),
            (-1,"stop_us",[10,18],"hold_us"),
            (-1,"reset_max_us",10,"reset_lead_us"),
            (-1,"hold_min_us",0,"hold_us"),
            (-1,"limit_mw",1499,"power_mw"),
            (-1,"usable_uj",0,"energy_uj"),
        ]
        for i,field,value,flag in cases:
            with self.subTest(field=field,value=value):
                spec,design=fixture()
                spec["rules"][i][field]=value
                r=assess(spec,design)
                self.assertEqual(r["status"],"rejected")
                self.assertIn(flag,r["checks"][i]["failed"])

    def test_shared_sequence_and_evidence(self):
        spec,design=fixture()
        spec["values"]["T9"]["drift_ppm"]=100000
        r=assess(spec,design)
        self.assertEqual(r["checks"][-3]["computed"]["last_disable_max_us"],902)
        self.assertIn("discharge_us.MID",r["checks"][-1]["failed"])
        self.assertIn("hold_us",r["checks"][-1]["failed"])
        spec,design=fixture()
        measured={ref:(v["nominal"],v["initial_ppm"]) for ref,v in spec["values"].items()}
        measured["D3"]=(1250,100000)
        with patch("copperpact.electrical._actual",return_value=(measured,"fingerprint")):
            r=assess(spec,design,"archive")
        self.assertEqual(r["status"],"rejected")
        self.assertIn("D3",r["conflicts"][0])
        design["parts"]["X8"]["pins"].update({"1":"RST","2":"ALARM"})
        r=assess(spec,design)
        self.assertEqual(r["status"],"rejected")
        self.assertIn("X8",r["conflicts"][0])

    def test_unreliable_or_incomplete_assertions(self):
        for change in (
            lambda r:r[-2].update(load=["D8.1"],return_load=["D8.2"]),
            lambda r:r[-2].update(load=["Q3.2"]),
            lambda r:r[-2].update(return_load=["V3.2"]),
            lambda r:r[-2].update(capacitors=["D3","D3"]),
            lambda r:r[-2].update(capacitors=["T10"]),
            lambda r:r[-2].update(capacitors=["B1"]),
            lambda r:r[-2].update(response_ns=[3]),
            lambda r:r[-2].update(derating_ppm=1000000),
            lambda r:r[-2].update(load_ma=[4,4]),
            lambda r:r[-2].update(return_uohm=True),
            lambda r:r[-2].update(ripple_peak_uv=-1),
            lambda r:r[-2].update(fall_ns=0),
            lambda r:r[-2].update(rail="MISSING"),
            lambda r:r[-1].update(sequence="pulse"),
            lambda r:r[-1].update(stop_us=[30,20]),
            lambda r:r[-1]["paths"].update(fault=["X8.1","Q3.3"]),
            lambda r:r[-1]["paths"].update(fault=["Q3.3","X8.2"]),
            lambda r:r[-1]["paths"].pop("stop"),
            lambda r:r[-1]["discharge_us"].pop("EARLY"),
            lambda r:r[-1].pop("usable_uj"),
            lambda r:r[-1].update(reset_lead_us=0),
            lambda r:r[-2].update(power_mw=10),
        ):
            spec,design=fixture()
            change(spec["rules"])
            with self.assertRaises(ValueError):
                assess(spec,design)

    def test_controller_identity_and_timer_ownership(self):
        spec,design=fixture()
        spec["rules"][-1]["paths"]["return"]=["Y5.2","Q3.2"]
        with self.assertRaisesRegex(ValueError,"同一时序控制器"):
            assess(spec,design)
        spec,design=fixture()
        for doc in (spec,design):
            # The capacitor still sees the same net, but only on a different device.
            doc["parts"]["V3"]["pins"]["5"]=None
            doc["parts"]["Q3"]["pins"]["4"]="START1"
        with self.assertRaisesRegex(ValueError,"独立控制脚"):
            assess(spec,design)
        spec,design=fixture()
        for doc in (spec,design):
            # The feedback now reaches an unrelated circuit.
            doc["parts"]["V3"]["pins"]["10"]=None
            doc["parts"]["Q3"]["pins"]["4"]="P1"
        spec["rules"][-3]["paths"]["EARLY"][1][1]="Q3.4"
        with self.assertRaisesRegex(ValueError,"使能或状态路径"):
            assess(spec,design)

    def test_timer_cannot_borrow_another_control(self):
        spec,design=fixture()
        for doc in (spec,design):
            doc["parts"]["T9"]["pins"]["1"]="WAIT"
            doc["parts"]["V3"]["pins"]["5"]="WAIT"
        with self.assertRaisesRegex(ValueError,"定时电容"):
            assess(spec,design)
