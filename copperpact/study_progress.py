"""Task-local notifications. The endpoint worker pool never reads chat state."""
from contextvars import ContextVar

listener = ContextVar("study_listener",default=None)


def update(label,done=0,total=0):
    send = listener.get()
    if send is not None:
        send(label,done,total)
