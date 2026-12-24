"""Read closed projects with an explicit page count. Default to one sheet."""
from hashlib import sha256
from pathlib import Path
import re
import stat

from .contract import digest
from .library import Project, require
from .sheet import ensure


def run_folder(value):
    # Windows may spell the working directory using an 8.3 alias. Normalize
    # only that prefix, never a redirected runs directory or a project link.
    cwd = Path.cwd()
    root = cwd.resolve(strict=True) / "runs"
    requested = cwd / value
    message = "需要本地 runs 下的独立绘图目录"
    ensure(requested.parent in (cwd / "runs", root)
           and re.fullmatch(r"drawing-[a-z0-9_-]+", requested.name), message)
    folder = root / requested.name
    ensure(root.resolve(strict=True) == root and folder.resolve(strict=True) == folder
           and folder.is_dir(), message)
    return folder


def files_of(folder, *, pages=1):
    root = run_folder(folder) / "Circuit"
    result = {}
    size = 0

    def visit(path):
        nonlocal size
        info = path.lstat()
        ensure(not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
               and path.resolve(strict=True) == path, "拒绝重定向目录或文件")
        if path.is_dir():
            for item in path.iterdir():
                visit(item)
            return
        size += info.st_size
        ensure(path.is_file() and info.st_nlink == 1 and size <= 32000000 and
               path.suffix.lower() in {".eprj3", ".esch2", ".ecfg", ".epcb2", ".epan2"},
               "非独立工程、未关闭或存在未支持的文件")
        result[path.relative_to(root).as_posix()] = path.read_bytes()

    visit(root)
    ensure(type(pages) is int and pages > 0 and "Circuit.eprj3" in result
           and sum(k.endswith(".esch2") for k in result) == pages,
           "缺少工程或图页")
    return result


def fingerprint(folder, *, pages=1):
    return digest({name: sha256(data).hexdigest() for name, data in files_of(folder, pages=pages).items()})


def clone(folder, expected):
    data = files_of(folder)
    return restore(data, expected)


def restore(data, expected, *, pages=1):
    """Reopen a snapshot taken by files_of in a fresh directory only."""
    require(digest({k:sha256(v).hexdigest() for k,v in data.items()}) == expected, "工程已变化")
    project = Project(drawing=True)
    for name, raw in data.items():
        require(not Path(name).anchor and ".." not in Path(name).parts and ":" not in name, "副本路径无效")
        target = project.path.parent / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as f:
            f.write(raw)
    require(fingerprint(project.folder, pages=pages) == expected, "副本校验失败")
    return project
