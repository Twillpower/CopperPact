"""Windows per-user setup. Importing this module has no installation side effects."""

from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from copperpact.agent_server import server
from copperpact.assistant import Conversation

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "CopperPact"


def atomic_copy(source, target):
    if target.exists() and sha256(target.read_bytes()).digest() == sha256(source.read_bytes()).digest():
        return
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temp:
        path = Path(temp.name)
    try:
        shutil.copyfile(source, path)
        if sha256(path.read_bytes()).digest() != sha256(source.read_bytes()).digest():
            raise OSError("文件复制校验失败")
        path.replace(target)
    finally:
        path.unlink(missing_ok=True)


def login_command(target):
    return f'"{target}" --serve'


def login_setting(target, enabled=None):
    import winreg
    if enabled is None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
                return winreg.QueryValueEx(key, NAME)[0]
        except FileNotFoundError:
            return ""
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        if enabled:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, login_command(target))
        else:
            try:
                winreg.DeleteValue(key, NAME)
            except FileNotFoundError:
                pass


@contextmanager
def session(http, home, version):
    # Publish only after bind succeeds. Keep bearer data out of Documents,
    # extension preferences, URLs, process arguments and public status replies.
    path = home / "session.json"
    data = json.dumps(dict(version=version, key=http.key))
    with tempfile.NamedTemporaryFile(dir=home, delete=False, mode="w") as temp:
        temp.write(data)
    Path(temp.name).replace(path)
    http.desktop = dict(version=version, file=path.as_posix())
    try:
        yield
    finally:
        http.desktop = None
        if path.exists() and path.read_text("ascii") == data:
            path.unlink()


def serve(home, version):
    workspace = home / "workspace"
    workspace.mkdir(exist_ok=True)
    os.chdir(workspace)
    chat = Conversation(allow_eda=True, foreground=True, integrated=True,
                        online=True, model_calls=3)
    with server(chat) as http, session(http, home, version):
        http.serve_forever()


def setup(home, version, source):
    import tkinter as tk
    from tkinter import messagebox, ttk
    target = home / f"CopperPact-{version}.exe"
    old = login_setting(target)
    installed = target.exists()
    window = tk.Tk()
    window.title(f"铜契 · 本机引擎 {version}")
    window.resizable(False, False)
    panel = ttk.Frame(window, padding=24)
    panel.pack()
    title = "管理本机引擎" if installed else "安装本机引擎"
    ttk.Label(panel, text=title, font=("Microsoft YaHei UI", 15, "bold")).pack(anchor="w")
    ttk.Label(panel, text=f"仅当前账户使用，监听 127.0.0.1:47631\n{home}\n"
              "默认使用本地规则。选择 Codex 后每次启动最多调用三次。\n"
              "启动后请返回嘉立创 EDA，打开「铜契 → 打开设计助手」。",
              wraplength=420).pack(anchor="w", pady=12)
    auto = tk.BooleanVar(value=bool(old) or not installed)
    ttk.Checkbutton(panel, text="随当前用户登录 Windows 自动启动", variable=auto).pack(anchor="w")

    def apply(start):
        try:
            home.mkdir(parents=True, exist_ok=True)
            atomic_copy(source, target)
            if auto.get() or old:
                login_setting(target, auto.get())
            if start:
                # A frozen child must unpack independently of the exiting installer.
                subprocess.Popen([str(target), "--serve"], cwd=home,
                                 env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))
            window.destroy()
        except OSError as exc:
            messagebox.showerror("无法完成设置", str(exc), parent=window)

    row = ttk.Frame(panel)
    row.pack(fill="x", pady=(18, 0))
    ttk.Button(row, text="取消", command=window.destroy).pack(side="right")
    ttk.Button(row, text="启动" if installed else "安装并启动",
               command=lambda: apply(True)).pack(side="right", padx=6)
    if installed:
        ttk.Button(row, text="仅保存设置", command=lambda: apply(False)).pack(side="right")
    path = home / "session.json"
    if path.exists():
        def reveal():
            try:
                value = json.loads(path.read_text("ascii"))["key"]
                entry = ttk.Entry(panel, width=40)
                entry.insert(0, value)
                entry.configure(state="readonly")
                entry.pack(pady=(8, 0))
                manual.configure(state="disabled")
            except (OSError, KeyError, ValueError):
                messagebox.showerror("连接", "没有可读取的会话，请检查引擎状态。", parent=window)
        manual = ttk.Button(row, text="查看配对码", command=reveal)
        manual.pack(side="left")
    window.mainloop()


def main():
    import ctypes
    if not getattr(sys, "frozen", False):
        raise SystemExit("请先构建 Windows 安装包")
    home = Path(os.environ["LOCALAPPDATA"]) / NAME
    version = json.loads((Path(__file__).parent / "extension.json").read_text("utf8"))["version"]
    try:
        if sys.argv[1:] == ["--serve"]:
            serve(home, version)
        elif len(sys.argv) == 1:
            setup(home, version, Path(sys.executable))
        else:
            raise SystemExit(2)
    except (OSError, ValueError) as exc:
        reason = ("端口 47631 已占用。已有引擎时请直接打开助手。升级时请先结束旧版任务并退出旧引擎，"
                  "再启动新版。" if getattr(exc, "winerror", None) in (10013, 10048) else str(exc))
        ctypes.windll.user32.MessageBoxW(None, reason, "铜契 · 引擎未启动", 0x10)


if __name__ == "__main__":
    main()
