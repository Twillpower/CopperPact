"""One authorized feedback resistor replacement in a clone of a verified sheet."""

from copy import deepcopy
from decimal import Decimal
import re

from .contract import digest
from .drawing import invoke, reopen, store
from .native_locks import check_writable
from .pageguard import page_state
from .placement import attributes
from .preservation import outside
from .revision import normalized, snapshot
from .sheet import design_check, ensure, sheet_content
from .terminals import saved_guard
from .workspace import clone, fingerprint


def check_values(folder, study):
    job, obs, receipt, _ = snapshot(folder)
    guard = saved_guard(folder,obs)
    values = {}
    arms = [("upper","upper"),("lower","lower")]
    if study.get("spec",{}).get("mixed"):
        arms.extend([("high","upper"),("low","lower")])
    for key,leg in arms:
        # Parallel output capacitors leave both feedback dividers unchanged.
        calc = study["baseline_calculation"] if "filter_revision" in study else study["calculation"]
        if key!=leg:
            calc = calc["buck"]["runs"][0]
        part = job["parts"][key]
        ident = receipt["ids"][part["ref"]]
        value = guard["display_names"].get(ident,"")
        found = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([kK]?)(Ω|[Oo]hm)", value.strip())
        ensure(found and Decimal(found[1])*(1000 if found[2] else 1)==calc[leg] and
               study["selected"][key]["code"]==part["code"], "重开后反馈物料或标称阻值不符 " + part["ref"])
        values[part["ref"]] = value
    return values


def replacement(saved, updated, approval=None, *, foreground=False):
    root = saved["folder"]
    old, obs, receipt, sha = snapshot(root)
    ensure(sha==saved["sha256"] and digest(old)==saved["job_sha256"] and
           not design_check(updated), "原图或新方案已变更")
    arm = "upper" if "inductor" in old["parts"] else "lower"
    original, target = old["parts"][arm],updated["parts"][arm]
    ref = original["ref"]
    ensure(ref not in saved.get("power_view",{}).get("protected_refs",[]),"目标反馈电阻已有手工标注，停止替换")
    identity = receipt["ids"][ref]
    old_code, new_code = original["code"], target["code"]
    ensure(old_code!=new_code, "新旧电阻相同，没有可执行的功能变化")
    # Require the complete physical job to match except for one interchangeable BOM entry.
    test = deepcopy(updated)
    for key in ("design","expected","library"):
        test[key] = old[key]
    test["oracle"][ref]["code"] = old_code
    test["parts"][arm]["code"] = old_code
    for field in ("name","device"):
        test["parts"][arm]["binding"][field] = original["binding"][field]
    test["page"]["shapes"][old_code] = updated["page"]["shapes"][new_code]
    if new_code not in old["page"]["shapes"]:
        del test["page"]["shapes"][new_code]
    ensure(test==old,"需要改变其他物料、引脚、封装或布局，当前仅允许替换反馈电阻 "+ref)
    guard = saved_guard(root,obs)
    check_writable(guard,{identity})
    kept = outside(page_state(root,obs["page"]),{identity})
    change = dict(base=sha, input_sha256=digest(old), target_sha256=digest(updated),
                  observed=digest(obs), native=digest(guard), retained_sha256=digest(kept),
                  ref=ref, identity=identity, before=old_code, after=new_code)
    token = digest(change)
    if approval is None:
        return change,token
    ensure(approval==token, "改图预览过期")
    project = clone(root,sha)
    version = project.check_host()
    ensure(fingerprint(root)==sha, "复制后源工程发生变化")
    store(project.folder,"drawing.json",updated)
    store(project.folder,"proposal.json",change)
    part = dict(target,anchors=attributes(target,updated["page"]["shapes"][new_code]))
    if foreground:
        from .visual import perform
        action = ("替换 "+ref,"replace",dict(part=part,before=old_code))
        project,result = perform(project,updated,[action],receipt)
    else:
        with project.opened():
            result = invoke(project,"replace",part=part,before=old_code,ids=receipt["ids"])
    new_id = result["ids"][ref]
    ensure(result==dict(receipt,ids={**receipt["ids"],ref:new_id}), "非目标对象身份变化")
    store(project.folder,"receipt.json",result)
    report = reopen(project,updated,result,version,retained=kept,authorized={new_id},sources=[(root,sha)])
    _, read, _, _ = snapshot(project.folder)
    expected = deepcopy(sheet_content(obs))
    prior = next(p for p in expected["parts"] if p["ref"]==ref)
    actual = next(p for p in read["parts"] if p["ref"]==ref)
    # The host may allocate fresh local IDs only for the explicitly replaced device.
    prior.update(code=new_code,primitive=new_id,uid=actual["uid"],local_footprint=actual["local_footprint"])
    ensure(normalized(expected)==normalized(sheet_content(read)), "原生回读超出换料范围")
    return report
