"""Compare independent physical terminal ledgers across the schematic/PCB boundary."""
import re

from .contract import digest, fields, string


def _unique(rows, name):
    if not isinstance(rows, list) or not rows:
        raise ValueError(name + "需提供非空列表")
    return rows


def _index(data, key):
    fields(data, ("source_sha256", key))
    string(data["source_sha256"])
    if not re.fullmatch("[0-9a-f]{64}", data["source_sha256"]):
        raise ValueError("原理图指纹格式无效")
    out, ids = {}, set()
    tables = ["pins"] if key == "parts" else ["pins", "pads"]
    for row in _unique(data[key], key):
        names = ["ref", "code", "uid", "footprint"]
        fields(row, names + tables)
        for field in names:
            string(row[field])
        ref = row["ref"]
        if ref in out or row["uid"] in ids:
            raise ValueError("重复位号或物理标识 " + ref)
        ids.add(row["uid"])
        part = out[ref] = {k: row[k] for k in names}
        for table in tables:
            pins = part[table] = {}
            for entry in _unique(row[table], table):
                if type(entry) is not list or len(entry) != 2:
                    raise ValueError("端点须为脚号和网络名")
                number, net = entry
                string(number)
                if number in pins:
                    raise ValueError("重复端点 " + ref + "." + number)
                if net is not None:
                    string(net)
                pins[number] = net
    return out


def compare_pads(source, board):
    expected = _index(source, "parts")
    observed = _index(board, "components")
    checks = dict(source=source["source_sha256"] == board["source_sha256"],
                  missing=sorted(expected.keys() - observed.keys()),
                  extra=sorted(observed.keys() - expected.keys()),
                  identity=[], pins=[], pads=[])
    missing = object()
    for ref in sorted(expected.keys() & observed.keys()):
        want = expected[ref]
        got = observed[ref]
        for key in ("uid", "code", "footprint"):
            if want[key] != got[key]:
                checks["identity"].append([ref,key])
        for key in ("pins", "pads"):
            for number in sorted(want["pins"].keys() | got[key].keys()):
                if want["pins"].get(number,missing) != got[key].get(number,missing):
                    checks[key].append([ref,number])
    ok = checks["source"] and not any(checks[k] for k in checks if k != "source")
    return dict(mode="offline", status="review_required" if ok else "rejected",
                consistent=ok, checks=checks, source_sha256=source["source_sha256"],
                expected_sha256=digest(source), observed_sha256=digest(board),
                components=len(observed), pads=sum(len(p["pads"]) for p in observed.values()),
                release_allowed=False)
