"""From a checked drawing to one review archive. No case lookup, host or model on preview."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from datetime import datetime, timezone
import re
import secrets
from zipfile import ZipFile, ZIP_DEFLATED, BadZipFile

from . import __version__
from .board_cam import export_cam, verify_cam
from .board_layers import verify_layers
from .board_plan import plan, verify
from .board_source import source
from .board_view import svg
from .contract import canonical, decode, digest
from .sheet import ensure
from .workspace import files_of, fingerprint, run_folder


def _json(data):
    return (canonical(data) + "\n").encode("utf8")


def _index(files):
    return {key: {"bytes": len(raw), "sha256": sha256(raw).hexdigest()} for key, raw in files.items()}


def _mechanical(profile):
    if type(profile) is dict and "silk" in profile:
        return {k: v for k, v in profile.items() if k != "silk"}
    return profile


def _check_silk(native, profile, board, project, gerber):
    plan = native.get("footprint_silk")
    ensure(("pth" in profile) == ("pth" in (plan or {})) and
           ("pth" not in profile or "silk" in profile), "通孔修订与板级约束不符")
    if "silk" not in profile:
        ensure("footprint_silk" not in native and "measured_silk" not in native, "缺少封装丝印约束")
        return
    from .board_native import _document, _records, check_ink
    from .board_marks import plan_marks, verify_objects
    from .footprint_patch import check_embedded
    sheet = _document(project, ".esch2")
    ensure(plan and plan["settings"] == profile["silk"], "原生丝印约束不符")
    ensure(("designator_mil" in profile["silk"]) == ("designators" in plan) and
           ("designators" not in plan or plan["keepouts"] == profile["keepouts"]),
           "位号字号修订与归档不符")
    if "indexes" in profile["silk"]:
        from .board_index import projected
        ensure(plan["indexes"] == projected(board, plan["changes"], profile["silk"]["indexes"]),
               "首脚标识修订记录不符")
    else:
        ensure("indexes" not in plan, "存在未批准的首脚标识修订")
    if "pth" in profile:
        from .board_pth import check_archive
        ensure(digest(profile["rules"]) == digest(board["rules"]), "通孔修订工艺规则不符")
        check_archive(profile["pth"], native["source_sha256"], board, plan, sheet)
    ensure(sha256(sheet).hexdigest() == plan["after_sha256"] and
           digest(native["measured_silk"]) == digest(check_ink(board, gerber, plan)), "原生丝印记录不符")
    pcb = _document(project, ".epcb2")
    check_embedded(sheet, pcb, {"parts": plan["bindings"]})
    if "marks" in profile["silk"]:
        ensure(plan["keepouts"] == profile["keepouts"] and
               plan["marks"] == plan_marks(board, plan, profile["keepouts"]), "引脚标识规划不符")
        rows = [(uid, row) for (doc, _), kind, uid, row in _records(pcb)
                if doc == "PCB" and kind == "POLY" and row["layerId"] != 11]
        ensure(len(dict(rows)) == len(rows), "引脚标识重复")
        verify_objects(plan, dict(rows), ids=native.get("mark_ids"))
    else:
        ensure("marks" not in plan and "mark_ids" not in native and "clarity" not in profile["silk"],
               "含未批准引脚标识或缺少标识清单")


def _bundle(folder, board, profile, identity, cam, audit, native):
    payload = {"cam/"+name: raw for name, raw in cam.items()}
    ink = (native or {}).get("footprint_silk", {})
    image = svg(board, marks=ink.get("marks", []), pth=ink.get("pth"), indexes=ink.get("indexes", []),
                designators=ink.get("designators"))
    payload.update({"board.json": _json(board), "board.svg": image.encode("utf8"),
                    "constraints.json": _json(profile), "cam-check.json": _json(audit)})
    if native:
        root = run_folder(native["folder"])
        project = files_of(root)
        ensure(native["source_sha256"] == identity["project_sha256"] and
               native["board_sha256"] == digest(board) and
               native["project_sha256"] == digest({k: sha256(v).hexdigest() for k, v in project.items()})
               and native["ratlines"] == native["drc_errors"] == 0 and native["release_allowed"] is False,
               "原生工程核验身份或规则结果不符")
        gerber = root / "Gerber.zip"
        ensure(gerber.resolve() == gerber and gerber.stat().st_nlink == 1, "原生光绘路径不符")
        payload["native/Gerber.zip"] = gerber.read_bytes()
        ensure(sha256(payload["native/Gerber.zip"]).hexdigest() == native["gerber_sha256"], "原生光绘有变化")
        _check_silk(native, profile, board, project, payload["native/Gerber.zip"])
        layers = verify_layers(board, payload["native/Gerber.zip"])
        payload["native/layers.json"] = _json(layers)
        payload["native/check.json"] = _json({k: v for k, v in native.items() if k != "folder"})
    else:
        project = files_of(folder)
        ensure(digest({k: sha256(v).hexdigest() for k, v in project.items()}) == identity["project_sha256"],
               "原理图归档与核验版不符")
    for key, data in project.items():
        ensure("\\" not in key and ":" not in key and ".." not in key.split("/"), "工程路径无效")
        payload["Circuit/"+key] = data
    payload["README.txt"] = (
        "仅供工程评审，禁止直接投产或上电。\n" +
        ("Circuit 为原生 PCB 副本，native/Gerber.zip 由 EDA 导出。\n"
         "请查看 native/layers.json 中的阻焊差异，未核工厂能力。\n" if native else
         "离线候选。Circuit 仅为原理图，未在编辑器写入 PCB、运行 PCB DRC 或导出原生 Gerber。\n") +
        "board.json 和 board.svg 为整微米规划。cam/ 为独立生成和回读的几何参考，"
        "不含丝印与工厂补偿。CPL 只列贴片，顶视坐标，原点左下、向右向上，须复核吸取中心、方向和工艺。\n"
        "请核对实物、回流、热、电流、去耦、工厂制造能力和原生光绘差异。不要混用两套文件。\n"
    ).encode("utf8")
    return payload


def _package(directory, payload, identity, board, native):
    manifest = dict(schema="copperpact.review.v1", version=__version__, source=identity,
                    board_sha256=digest(board), native=bool(native), release_allowed=False,
                    created=datetime.now(timezone.utc).isoformat(), files=_index(payload))
    contents = {**payload, "manifest.json": _json(manifest)}
    partial = directory / "review.partial"
    with ZipFile(partial, "x", ZIP_DEFLATED) as archive:
        for key in sorted(contents):
            archive.writestr(key, contents[key])
    try:
        with ZipFile(partial) as archive:
            ensure(sorted(archive.namelist()) == sorted(contents), "归档清单不一致")
            saved = {name: archive.read(name) for name in contents}
    except BadZipFile as exc:
        raise ValueError("制造评审包损坏") from exc
    ensure(saved == contents, "归档与已核对的文件不同")
    verify_cam(decode(saved["board.json"].decode("utf8")),
               {k[4:]: v for k, v in saved.items() if k.startswith("cam/")})
    return partial


def audit_package(filename, expected, *, process=None, assembly=None, legend_out=None):
    """Check a package without extraction. A new legend is a separate, opt-in output."""
    ensure(type(expected) is str and re.fullmatch("[a-f0-9]{64}", expected), "需要独立记录的评审包摘要")
    with Path(filename).open("rb") as stream:
        raw = stream.read(48_000_001)
    ensure(len(raw) <= 48_000_000 and sha256(raw).hexdigest() == expected, "评审包超限或摘要不符")
    try:
        with ZipFile(BytesIO(raw)) as archive:
            names = archive.namelist()
            ensure(len(set(names)) == len(names) <= 512 and
                   sum(i.file_size for i in archive.infolist()) <= 72_000_000, "评审包清单不符")
            payload = {name: archive.read(name) for name in names}
        manifest = decode(payload.pop("manifest.json").decode("utf8"))
        ensure(manifest["schema"] == "copperpact.review.v1" and manifest["release_allowed"] is False
               and manifest["files"] == _index(payload), "评审包文件内容或状态不符")
        board = decode(payload["board.json"].decode("utf8"))
        ensure(digest(board) == manifest["board_sha256"], "板级几何摘要不符")
        project = digest({k[8:]:sha256(v).hexdigest() for k,v in payload.items() if k.startswith("Circuit/")})
        cam = verify_cam(board, {k[4:]:v for k,v in payload.items() if k.startswith("cam/")})
        ensure(cam == decode(payload["cam-check.json"].decode("utf8")), "制造文件记录不符")
        result = dict(mode="offline", status="review_required", release_allowed=False, cam_check=cam,
                      sha256=expected, project_sha256=project, native=manifest["native"])
        profile = decode(payload["constraints.json"].decode("utf8"))
        from .board_signal import enabled
        if "routing_review" in board or enabled(profile.get("rules", {})):
            ensure(digest(profile["rules"]) == digest(board["rules"]) and
                   digest(profile["keepouts"]) == digest(board["keepouts"]) and
                   digest(profile["board"]) == digest(board["board"]), "归档板框、禁区或布线规则不符")
            result["routing_review"] = board["routing_review"]
        ensure(process is not None or (assembly is None and legend_out is None), "装配或丝印复核需指定工艺")
        if manifest["native"]:
            from .board_native import check_gerber
            native = decode(payload["native/check.json"].decode("utf8"))
            gerber = payload["native/Gerber.zip"]
            ensure(native["source_sha256"] == manifest["source"]["project_sha256"]
                   and native["project_sha256"] == project and native["board_sha256"] == digest(board)
                   and native["gerber_sha256"] == sha256(gerber).hexdigest()
                   and native["release_allowed"] is False and native["drc_errors"] == native["ratlines"] == 0,
                   "原生工程、规则记录或光绘与清单不符")
            check_gerber(gerber, board)
            _check_silk(native, profile, board,
                        {k[8:]:v for k,v in payload.items() if k.startswith("Circuit/")}, gerber)
            layers = result["layers"] = verify_layers(board, gerber)
            if "native/layers.json" in payload:
                ensure(decode(payload["native/layers.json"].decode("utf8")) == layers, "原生分层记录不符")
            if process is not None:
                from .board_native import _document
                from .board_process import review
                pcb = _document({k:v for k,v in payload.items() if k.startswith("Circuit/")}, ".epcb2")
                result["fabrication"] = review(board, gerber, pcb, {
                    k[4:]:v for k,v in payload.items() if k.startswith("cam/")}, process, assembly)
                result["status"] = result["fabrication"]["status"]
                if legend_out is not None:
                    from .board_artwork import alternative
                    result["alternative"] = alternative(legend_out, board, gerber, {
                        k[4:]:v for k,v in payload.items() if k.startswith("cam/")},
                        process, assembly, expected, result["fabrication"])
        else:
            ensure("pth" not in profile, "离线包不支持原生通孔修订")
            ensure(process is None, "工艺复核需要原生光绘及重开记录")
            ensure(project == manifest["source"]["project_sha256"] and
                   not any(name.startswith("native/") for name in payload), "离线包与原理图不符")
        return result
    except (BadZipFile, KeyError, IndexError, TypeError, AttributeError, RuntimeError) as exc:
        raise ValueError("评审包缺项或格式无效") from exc


def _prepare(folder, profile, native, recover=None):
    ensure(type(native) is bool, "未指定导出模式")
    if isinstance(profile, dict) and "pth" in profile:
        ensure(native and "silk" in profile, "通孔修订需要原生副本模式并联检丝印")
    root = run_folder(folder)
    identity, spec = source(root, _mechanical(profile))
    if native:
        ensure(not any(p.get("shape") == "polygon" for part in spec["parts"] for p in part["pads"]),
               "多边形焊盘仅支持离线评审，原生光绘宏与开窗尚未核验")
    board = plan(spec)
    cam = export_cam(board)
    audit = verify_cam(board, cam)
    resume = ink = None
    if "silk" in profile:
        from .board_native import preflight
        s = profile["silk"]
        ensure(native and type(s) is dict and type(s.get("mask")) is int and
               all(type(s.get(k)) is int and s[k] >= 150 for k in ("width", "gap"))
               and s["mask"] >= profile["rules"].get("mask", 0),
               "封装丝印要求原生模式、笔宽与间距至少 150 µm，并覆盖开窗预算")
        ink = preflight(root, identity["project_sha256"], board, s, keepouts=profile["keepouts"],
                        pth=profile.get("pth"))
    if recover is not None:
        ensure(native, "恢复 PCB 导出需要原生模式")
        from .board_native import recovery
        resume = recovery(root, identity["project_sha256"], board, recover, ink=ink)
    scope = dict(schema="copperpact.board-action.v1", folder=root.name, source=identity,
                 native=native, constraints=digest(profile), board=digest(board), files=_index(cam))
    result = dict(status="review_required", release_allowed=False, source=identity,
                  board_sha256=scope["board"], native=native, cam_check=audit)
    if "routing_review" in board:
        result["routing_review"] = board["routing_review"]
    if ink:
        scope["footprint_silk"] = result["footprint_silk"] = ink
    if resume:
        scope["recover"] = resume
        result["recover"] = resume["project_sha256"]
    elif native:
        from .board_native import _placement
        points = _placement(board, {p["ref"]:{} for p in board["parts"]}, ink)
        scope["silk"] = result["silk"] = [row[1:] for row in points]
    return root, spec, board, cam, scope, resume, result


def execute(folder, profile, approval=None, *, native=False, recover=None):
    """Each preview gets an independent, single-use confirmation bound to its operation."""
    root, spec, board, cam, scope, resume, result = _prepare(folder, profile, native, recover)
    identity = result["source"]
    if approval is None:
        if native and not resume and "footprint_silk" not in scope:
            from .board_native import preflight
            preflight(root, identity["project_sha256"], board)
        nonce = secrets.token_hex(16)
        return dict(result, mode="preview", board=board, approval=nonce+digest([nonce, scope]))
    ensure(type(approval) is str and re.fullmatch("[0-9a-f]{96}", approval)
           and approval[32:] == digest([approval[:32], scope]), "板级确认已过期或操作范围已变化")
    # Re-derive from the source on confirmation. A failed or interrupted
    # execution retains this directory and can never replay the same token.
    directory = root.parent / ("board-" + approval[:32])
    try:
        directory.mkdir()
    except FileExistsError as exc:
        raise ValueError("这次板级确认已经使用，请核对现场") from exc
    (directory/"approved.json").write_bytes(_json(scope))
    verify(spec, board)
    ensure(fingerprint(root) == identity["project_sha256"], "写入前原工程已变化")
    receipt = None
    if native:
        from .board_native import apply
        receipt = apply(root, identity["project_sha256"], board, resume=resume, ink=scope.get("footprint_silk"))
    return _publish(directory, root, profile, spec, board, cam, result, receipt)


def _publish(directory, root, profile, spec, board, cam, result, receipt):
    native, identity, audit = result["native"], result["source"], result["cam_check"]
    try:
        if receipt:
            (directory/"native-receipt.json").write_bytes(_json(receipt))
        payload = _bundle(root, board, profile, identity, cam, audit, receipt)
        if native:
            result["layers"] = decode(payload["native/layers.json"].decode("utf8"))
        partial = _package(directory, payload, identity, board, native)
        ensure(source(root, _mechanical(profile)) == (identity, spec), "归档时原工程或回读证据发生变化")
        if native:
            ensure(fingerprint(receipt["folder"]) == receipt["project_sha256"], "归档时 PCB 发生变化")
        result.update(mode="eda" if native else "offline", pcb=receipt,
                      package=(directory/"review.zip").as_posix(), sha256=sha256(partial.read_bytes()).hexdigest())
        partial.rename(directory/"review.zip")
    except (OSError, ValueError, KeyError, BadZipFile) as exc:
        if receipt:
            raise OSError(f"PCB 已存在于 {receipt['folder']}，请勿重写。归档失败 · {exc}") from exc
        raise
    return result


def repack(folder, profile, operation, *, recover=None, exported=None, gerber_sha256=None):
    """Recover an existing export. Never execute a preview or consume a token."""
    from .board_native import check_export, recheck_recovery
    ensure((recover is None and exported is None and gerber_sha256 is None) or
           (recover is not None and exported is not None and type(gerber_sha256) is str
            and re.fullmatch("[0-9a-f]{64}", gerber_sha256)), "恢复需同时指定两份板和光绘摘要")
    root, spec, board, cam, scope, resume, result = _prepare(folder, profile, True, recover)
    path = Path.cwd() / operation
    ensure(path.parent in (Path.cwd() / "runs", root.parent) and
           re.fullmatch(r"board-[0-9a-f]{32}", path.name), "需要 runs 下的原板级操作目录")
    directory = root.parent / path.name
    ensure(directory.is_dir() and directory.resolve(strict=True) == directory and
           not (directory / "review.zip").exists(), "原操作目录无效或已有完整评审包")

    def record(name):
        file = directory / name
        ensure(file.is_file() and file.resolve() == file and file.stat().st_nlink == 1
               and file.stat().st_size <= 8000000, "缺少原板级操作记录 " + name)
        return decode(file.read_text("utf8"))

    ensure(digest(record("approved.json")) == digest(scope), "原图、约束或板级范围与原操作不符")
    verify(spec, board)
    sha, ink = result["source"]["project_sha256"], scope.get("footprint_silk")
    if resume:
        ensure(not (directory/"native-receipt.json").exists(), "已有导出回执")
        receipt = recheck_recovery(root, sha, board, resume, exported, gerber_sha256, ink)
    else:
        receipt = record("native-receipt.json")
        check_export(root, sha, board, receipt, ink=ink)
    # Leave the failed directory and the original approval untouched, even on a second failure.
    target = root.parent / ("repacked-" + secrets.token_hex(16))
    target.mkdir()
    result["repacked"] = True
    result = _publish(target, root, profile, spec, board, cam, result, receipt)
    audit_package(result["package"], result["sha256"])
    return result
