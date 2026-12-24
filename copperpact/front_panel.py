"""Local controls. Only one decision is sent for each completed native step."""
import json
from queue import SimpleQueue
import sys
from threading import Thread


class Controls:
    def __init__(self):
        self.pending = "pause"
        self.busy = True
        self.index = self.total = 0
        self.closing = False
        self.undoing = False
        self.issued = None
        self.label = self.completed = ""

    @property
    def mode(self):
        return "continuous" if self.pending == "run" else "stage"

    def ready(self, index, total, label=""):
        """Acknowledge an operation only on arrival at its saved checkpoint."""
        event = None
        if self.issued in ("step", "run", "undo"):
            undo = self.issued == "undo"
            if total != self.total or index != self.index + (-1 if undo else 1):
                raise ValueError("原理图保存点与本步操作不符，已停止绘制")
            # On undo the restored window points to the operation just removed.
            done = label if undo else self.label
            self.completed = "已撤销 · " + done if undo else done
            event = dict(event="undo" if undo else "step", index=index, total=total,
                         label=done, mode="continuous" if self.issued == "run" else "stage")
        self.issued = None
        self.label = label
        self.index, self.total, self.busy = index, total, False
        self.undoing = False
        if index == total and self.pending == "run":
            self.pending = "pause"
        return event

    def allowed(self):
        if self.closing or self.pending == "take":
            return set()
        actions = {"take"}
        if self.busy:
            if self.pending == "run":
                actions.add("pause")
            if self.total and not self.undoing and self.pending != "undo":
                actions.add("undo")
        else:
            if self.index:
                actions.add("undo")
            if self.index < self.total:
                actions.update(("run", "step"))
            else:
                actions.add("finish")
        return actions

    def decide(self, action=None):
        if action:
            if action not in self.allowed():
                return
            self.pending = action
        if self.busy or self.pending == "pause":
            return
        action = self.pending
        self.issued = action
        self.busy = True
        self.undoing = action == "undo"
        self.closing = action in ("take", "finish")
        if action != "run":
            self.pending = "pause"
        return action


def main():
    import tkinter as tk
    from tkinter import ttk
    root = tk.Tk()
    root.title("铜契 · 前台绘制")
    root.attributes("-topmost", True)
    root.resizable(False, False)
    root.configure(bg="#f7faf9")
    state = Controls()
    events = SimpleQueue()
    buttons = {}
    status = tk.Label(root, anchor="w", font=("Microsoft YaHei UI", 11, "bold"),
                      fg="#13483f", bg="#f7faf9")
    status.pack(fill="x", padx=16, pady=(10, 4))
    bar = ttk.Progressbar(root)
    bar.pack(fill="x", padx=16)
    summary = tk.Label(root, anchor="w", justify="left", fg="#234b45", bg="#f7faf9",
                       wraplength=510, font=("Microsoft YaHei UI", 10))
    summary.pack(fill="x", padx=16, pady=(5, 0))
    row = tk.Frame(root, bg="#f7faf9")
    row.pack(padx=12, pady=10)
    detail = "正在打开立创图页，请稍候"

    def refresh(action=None):
        command = state.decide(action)
        if command:
            print(command, flush=True)
        allowed = state.allowed()
        for key, button in buttons.items():
            button.config(state="normal" if key in allowed else "disabled")
        if not state.total and state.pending != "take":
            mode = "准备中"
        elif state.closing:
            mode = "正在交接" if command == "take" else "正在结束绘制"
        elif state.undoing and state.pending != "take":
            mode = "正在恢复上一版"
        elif not state.busy:
            mode = "等待分步审核" if state.index < state.total else "等待确认"
        else:
            mode = {"take":"本步后接管", "undo":"本步后撤销", "run":"连续绘制",
                    "pause":"本步后暂停"}[state.pending]
        count = f"{state.index} / {state.total}" if state.total else ""
        status.config(text=f"{mode}    {count}")
        last = state.completed
        if last and not last.startswith("已撤销 · "):
            last = "已完成 · " + last
        marker = "下一步 · " if state.total and state.index < state.total and not state.busy else ""
        summary.config(text=(last + "\n" if last else "") + marker + detail)

    for key, name in [("step","绘制下一步"), ("run","连续绘制"), ("pause","暂停"), ("undo","撤销一步"),
                      ("take","人工接管"), ("finish","保存核验")]:
        color = "#126453" if key in ("step","finish") else "#e6eeec"
        button = tk.Button(row, text=name, width=8, bd=0, padx=3, pady=6, bg=color,
                           disabledforeground="#a9c9bf" if color=="#126453" else "#777f7c",
                           fg="white" if color=="#126453" else "#122d28",
                           font=("Microsoft YaHei UI", 10), command=lambda k=key: refresh(k))
        button.pack(side="left", padx=4)
        buttons[key] = button
    root.protocol("WM_DELETE_WINDOW", lambda: refresh("take"))
    root.update_idletasks()
    x = max(0, (root.winfo_screenwidth()-root.winfo_reqwidth())//2)
    y = max(0, root.winfo_screenheight()-root.winfo_reqheight()-115)
    root.geometry(f"+{x}+{y}")

    def read():
        try:
            for line in sys.stdin:
                events.put(json.loads(line))
        finally:
            events.put(None)

    def poll():
        nonlocal detail
        while not events.empty():
            event = events.get()
            if event is None:
                root.destroy()
                return
            index, total, detail = event
            state.ready(index, total, detail)
            bar.configure(maximum=total, value=index)
            refresh()
        root.after(70, poll)

    refresh()
    Thread(target=read, daemon=True).start()
    poll()
    root.mainloop()


if __name__ == "__main__":
    main()
