from __future__ import annotations

import contextlib
import ctypes
import json
import multiprocessing
import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import requests

from app.downloads import shutdown_downloads
from app.runtime import data_dir
from app.server import app, create_local_server

_MUTEX_HANDLE = None


def _instance_file() -> Path:
    return data_dir() / "instance.json"


def _read_instance_url() -> str | None:
    try:
        value = json.loads(_instance_file().read_text(encoding="utf-8"))
        url = str(value.get("url") or "")
        if url:
            response = requests.get(f"{url}/api/ping", timeout=1.2)
            if response.ok:
                return url
    except (OSError, ValueError, requests.RequestException):
        pass
    return None


def _write_instance(port: int) -> str:
    url = f"http://127.0.0.1:{port}"
    path = _instance_file()
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"url": url, "pid": os.getpid()}), encoding="utf-8")
    os.replace(temporary, path)
    return url


def _acquire_single_instance() -> bool:
    global _MUTEX_HANDLE
    if os.environ.get("CLIPFETCH_DISABLE_SINGLE_INSTANCE") == "1":
        return True
    if os.name != "nt":
        return True
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    mutex_name = os.environ.get("CLIPFETCH_MUTEX_NAME", "Local\\ClipFetchSingleInstance")
    _MUTEX_HANDLE = kernel32.CreateMutexW(None, False, mutex_name)
    return kernel32.GetLastError() != 183


def _dialog_address(url: str) -> None:
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(
            0,
            f"默认浏览器未能自动打开，请手动访问：\n\n{url}",
            "净取已启动",
            0x40,
        )


def _copy_to_clipboard(value: str) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["clip.exe"],
                input=value.encode("utf-16le"),
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    except OSError:
        pass


def _start_tray(url: str, on_exit) -> None:
    if os.environ.get("CLIPFETCH_DISABLE_TRAY") or os.name != "nt":
        return
    try:
        import pystray
        from PIL import Image, ImageDraw

        image = Image.new("RGB", (64, 64), "#15211d")
        draw = ImageDraw.Draw(image)
        draw.polygon([(9, 16), (24, 20), (32, 35), (17, 33)], fill="white")
        draw.polygon([(55, 16), (40, 20), (32, 35), (47, 33)], fill="#b9e7da")
        draw.line((17, 51, 47, 51), fill="white", width=6)

        def open_ui(_icon=None, _item=None) -> None:
            try:
                webbrowser.open(url)
            except Exception:
                _dialog_address(url)

        menu = pystray.Menu(
            pystray.MenuItem("打开净取", open_ui, default=True),
            pystray.MenuItem("复制本机地址", lambda _icon, _item: _copy_to_clipboard(url)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", lambda _icon, _item: on_exit()),
        )
        icon = pystray.Icon("ClipFetch", image, f"净取 · {url}", menu)
        threading.Thread(target=icon.run, name="clipfetch-tray", daemon=True).start()
    except Exception:
        # Tray support is optional; the browser interface remains functional.
        return


def run(open_browser: bool = True, show_tray: bool = True) -> tuple[str, bool]:
    if not _acquire_single_instance():
        existing = _read_instance_url()
        if existing and open_browser:
            webbrowser.open(existing)
        return existing or "http://127.0.0.1:7865", False

    existing = _read_instance_url()
    if existing and not open_browser:
        return existing, False

    server, port = create_local_server()
    url = _write_instance(port)

    def stop_application() -> None:
        try:
            shutdown_downloads(force=False, timeout=4.0)
        finally:
            with contextlib.suppress(OSError):
                _instance_file().unlink(missing_ok=True)
            with contextlib.suppress(Exception):
                server.close()

    app.config["SHUTDOWN_CALLBACK"] = stop_application
    serving_thread = threading.Thread(target=server.run, name="clipfetch-waitress", daemon=True)
    serving_thread.start()

    ready = False
    for _ in range(60):
        try:
            if requests.get(f"{url}/api/ping", timeout=0.4).ok:
                ready = True
                break
        except requests.RequestException:
            time.sleep(0.1)
    if not ready:
        stop_application()
        raise RuntimeError(f"本机服务未能在 {url} 启动。")

    if open_browser:
        try:
            opened = webbrowser.open(url)
        except Exception:
            opened = False
        if not opened:
            _dialog_address(url)
    if show_tray:
        _start_tray(url, stop_application)

    try:
        while serving_thread.is_alive():
            serving_thread.join(timeout=0.5)
    except KeyboardInterrupt:
        stop_application()
    return url, True


if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        run(
            open_browser="--no-browser" not in sys.argv,
            show_tray="--no-tray" not in sys.argv,
        )
    except Exception as exc:
        if getattr(sys, "frozen", False):
            ctypes.windll.user32.MessageBoxW(0, str(exc), "净取启动失败", 0x10)
        else:
            raise
