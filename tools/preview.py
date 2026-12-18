"""Publish the reviewed P4 snapshot or replay its public, offline checks."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from copperpact.eda import EdaError
from copperpact.schematic import verify

PNG = Path("docs/assets/power.png")
SOURCE = Path("hardware/loadlab30/connections.json")
BENCH = Path("examples/p2/bench.json")
IMAGE_HASH = "1375449c456f0a1a58e0840c11923806004a980e53999375e23c3c07daae1f62"
PAGE_HASH = "0e000752713ffea60f763d0cd2b8a070c344ec2af07bd89029a160b21755d0c8"
INPUT_HASH = "39b57678f7aff5d448215ed328e2f4dee1a49ac09b2ec28e76305e7a6c4a6d19"
COUNTS = {"parts": 21, "pins": 55, "nets": 16}
HEADER = {
    "license": "CERN-OHL-W-2.0",
    "copyright": "Copyright 2026 Twillpower",
    "source_location": "https://github.com/Twillpower/CopperPact",
    "stage": "power", "status": "review_required", "release_allowed": False,
    "input_sha256": INPUT_HASH, "page_sha256": PAGE_HASH, "preview_sha256": IMAGE_HASH,
}
FIELDS = ("ref", "part", "value", "mpn", "package", "pins")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def export(folder):
    # Only the previously reviewed image and page may leave the private run.
    source = folder / "verification.json"
    require(digest(source) == "87644a58b72e91d5a95110dd7bd7932e10dfe4efcd732b13939afd1d027b5412",
            "unreviewed report")
    report = json.loads(source.read_text(encoding="utf8"))
    page, = (folder / "LoadLab").glob("sch/*/*.esch2")
    image = folder / "preview.png"
    require(digest(image) == IMAGE_HASH and digest(page) == PAGE_HASH, "unreviewed image or page")
    for key in ("stage", "status", "release_allowed", "input_sha256", "page_sha256"):
        require(report[key] == HEADER[key], key)
    raw = report["observed"]
    require(verify(raw, "power") == report["counts"] == COUNTS, "unexpected report")
    # Build a new record, never serialize the full session or local project path.
    parts = [{key: part[key] for key in FIELDS if key in part}
             for part in sorted(raw["parts"], key=lambda p: p["ref"])]
    record = json.dumps(dict(HEADER, parts=parts), ensure_ascii=False, indent=2) + "\n"
    for path, data in ((SOURCE, record.encode()), (PNG, image.read_bytes())):
        if path.exists():
            require(path.read_bytes() == data, f"refusing to replace {path}")
        else:
            path.parent.mkdir(exist_ok=True, parents=True)
            with path.open("xb") as target:
                target.write(data)


def cli(expected, *args):
    result = subprocess.run([sys.executable, "-B", "-X", "utf8", "-S", "-m", "copperpact", *args],
                            capture_output=True, encoding="utf8", timeout=30)
    require(result.returncode == expected, f"unexpected exit {result.returncode} for {args}")
    return json.loads(result.stdout)


def replay():
    report = json.loads(SOURCE.read_text(encoding="utf8"))
    parts = report.pop("parts")
    require(report == HEADER and digest(PNG) == IMAGE_HASH, "artifact mismatch")
    # Offline stand-ins only satisfy the shape check. No live library or DRC here.
    for p in parts:
        require(set(p) <= set(FIELDS), "unknown field")
        p.update(uid=p["ref"], footprint="offline")
    observed = dict(parts=parts, rules=[])
    require(verify(observed, "power") == COUNTS, "snapshot mismatch")
    pins = next(p["pins"] for p in parts if p["ref"] == "U1")
    require((pins["5"], pins["6"]) == ("I_SET", "FB_NEG"), "feedback changed")
    pins["5"], pins["6"] = pins["6"], pins["5"]
    try:
        verify(observed, "power")
    except EdaError as exc:
        require("U1" in str(exc), "unrelated rejection")
    else:
        raise ValueError("feedback swap accepted")
    print("P4 offline: 21 parts / 55 pins / 16 nets; U1.5 <> U1.6 rejected")
    draft = cli(5, "design", str(BENCH), "--json")
    require(draft["status"] == "review_required" and draft["release_allowed"] is False
            and draft["input_sha256"] == INPUT_HASH, "unexpected draft")
    wish = cli(1, "wish", "--replay", "examples/p1/conflict.json", "--json")
    require(wish["status"] == "rejected", "T15 failed")
    check, = wish["checks"]
    point, = check["points"]
    require(check["limits"]["max_uw"] == 30_000_000 and point["power_uw"] == 48_000_000
            and point["margin_uw"] == -18_000_000 and point["voltage_mv"] == 24_000
            and point["current_ma"] == 2_000, "demo conflict changed")
    print("T15 rejected (1), bench review_required (5)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="maintainer only, original reviewed run")
    args = parser.parse_args()
    require(digest(BENCH) == INPUT_HASH, "unexpected design input")
    if args.export:
        export(args.export)
    replay()
