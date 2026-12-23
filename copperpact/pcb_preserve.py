"""Compare three explicit board inventories under an add-only scope."""

from .contract import digest, fields, string


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _integer(value, low=1, high=100_000_000):
    _require(type(value) is int and low <= value <= high, "整数超出范围")


def _point(at, board):
    _require(type(at) is list and len(at) == 2, "缺少点坐标")
    for i, coordinate in enumerate(at):
        _integer(coordinate, board[i], board[i+2])


def _objects(rows, board):
    _require(type(rows) is dict and rows, "缺少对象清单")
    refs = set()
    for uid, item in rows.items():
        string(uid, 128)
        _require(type(item) is dict and type(item.get("locked")) is bool, "缺少锁定证据 " + uid)
        kind = item.get("kind")
        if kind == "part":
            fields(item, ("kind", "locked", "ref", "code", "at", "side", "rotation"))
            string(item["ref"])
            string(item["code"])
            ref = item["ref"].strip().casefold()
            _require(ref not in refs, "重复位号 " + ref)
            refs.add(ref)
            _require(item["side"] in ("top", "bottom"), "未知板面")
            _integer(item["rotation"], 0, 359)
            _point(item["at"], board)
        elif kind == "hole":
            fields(item, ("kind", "locked", "at", "diameter"))
            _point(item["at"], board)
            _integer(item["diameter"])
        elif kind == "track":
            fields(item, ("kind", "locked", "net", "layer", "width", "path"))
            string(item["net"])
            _integer(item["layer"], 1, 64)
            _integer(item["width"])
            path = item["path"]
            _require(type(path) is list and len(path) >= 2, "导线缺少端点")
            for i, point in enumerate(path):
                _point(point, board)
                _require(i == 0 or point != path[i-1], "零长线段")
        else:
            raise ValueError("未知对象类型 " + uid)


def _inventory(data):
    fields(data, ("schema", "project_id", "unit", "board", "objects"))
    string(data["project_id"], 128)
    _require(data["schema"] == "copperpact.inventory.v1" and data["unit"] == "um", "盘点版本或单位错误")
    board = data["board"]
    _require(type(board) is list and len(board) == 4, "板框无效")
    for value in board:
        _integer(value, -100_000_000)
    _require(board[0] < board[2] and board[1] < board[3], "板框无效")
    _objects(data["objects"], board)
    return data["objects"]


def compare(base, saved, candidate, scope):
    """The proposal cannot authorize its own differences or refresh a stale baseline."""
    original, current, result = map(_inventory, (base, saved, candidate))
    for key in ("project_id", "board"):
        _require(base[key] == saved[key] == candidate[key], "项目或板框不一致")
    fields(scope, ("schema", "base_sha256", "saved_sha256", "protected", "add"))
    _require(scope["schema"] == "copperpact.additions.v1", "范围版本错误")
    _require(scope["base_sha256"] == digest(base) and scope["saved_sha256"] == digest(saved),
             "基线或人工版已变，预览失效")
    locked, additions = scope["protected"], scope["add"]
    _require(type(locked) is list and all(type(k) is str and k in current for k in locked)
             and len(locked) == len(set(locked)), "保护对象缺失或重复")
    _objects(additions, base["board"])
    _require(not (additions.keys() & (original.keys() | current.keys())), "新增 ID 已被占用")
    _objects({**current, **additions}, base["board"])
    changes, issues = [], []
    for key in sorted(original.keys() | current.keys()):
        old, new = original.get(key), current.get(key)
        if old == new:
            continue
        changes.append(key)
        if not old or not new or old["locked"]:
            issues.append([key, "identity_or_lock"])
            continue
        mutable = {"part": {"at", "rotation"}, "hole": {"at"}, "track": {"path"}}[old["kind"]]
        if any(old[k] != new.get(k) for k in old.keys() - mutable - {"locked"}):
            issues.append([key, "manual_scope"])
    for key in locked:
        if not current[key]["locked"]:
            issues.append([key, "not_locked"])
    wanted = {**current, **additions}
    for key in sorted(wanted.keys() | result.keys()):
        if key not in wanted:
            issues.append([key, "unexpected"])
        elif key not in result:
            issues.append([key, "missing"])
        elif result[key] != wanted[key]:
            issues.append([key, "changed", sorted(k for k in result[key].keys() | wanted[key].keys()
                                                   if result[key].get(k) != wanted[key].get(k))])
    return dict(mode="offline", status="rejected" if issues else "review_required",
                release_allowed=False, project_id=base["project_id"], scope_sha256=digest(scope),
                candidate_sha256=digest(candidate), manual=changes, issues=issues,
                retained=sum(v == result.get(k) for k, v in current.items()), existing=len(current),
                protected=sorted(locked), added=sorted(result.keys() - current.keys()))
