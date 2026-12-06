"""QuietCut — live progress state polled by the Premiere panel (`GET /progress`)."""

import threading
import time

_lock = threading.Lock()
_state = {"text": "", "fraction": None, "since": 0.0}


def set_status(text, fraction=None):
    """Update current stage. Resets elapsed timer only when the message changes."""
    with _lock:
        if _state["text"] != text:
            _state["since"] = time.time()
        _state["text"] = text
        _state["fraction"] = None if fraction is None else max(0.0, min(1.0, float(fraction)))


def clear():
    set_status("")


def read():
    with _lock:
        text = _state["text"]
        return {
            "ok": True,
            "text": text,
            "fraction": _state["fraction"] if text else None,
            "seconds": round(time.time() - _state["since"], 1) if text else 0,
        }
