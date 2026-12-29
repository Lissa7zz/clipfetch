from __future__ import annotations

import multiprocessing
import sys

from app.server import run


if __name__ == "__main__":
    multiprocessing.freeze_support()
    # PyInstaller's windowed mode has no console to show startup errors.
    try:
        run(open_browser="--no-browser" not in sys.argv)
    except Exception as exc:
        if getattr(sys, "frozen", False):
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, str(exc), "净取启动失败", 0x10)
        else:
            raise
