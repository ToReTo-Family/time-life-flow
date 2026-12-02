"""Keep writable application data in the current user's local state."""

import os
from pathlib import Path
import sys


def data_directory():
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        return (Path(local) if local else Path.home() / "AppData" / "Local") / "Time Life Flow"
    state = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not state.is_absolute():
        state = Path.home() / ".local" / "share"
    return state / "time-life-flow"
