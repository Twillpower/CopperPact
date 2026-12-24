"""State machine for the EDA extension. Only saved changes advance the counter."""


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
