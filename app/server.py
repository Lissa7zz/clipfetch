from __future__ import annotations

import os
import socket
import subprocess
import threading
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

import requests
from flask import Flask, Response, jsonify, render_template, request

from .downloads import (
    active_job_count,
    create_job,
    default_save_dir,
    get_job,
    list_jobs,
    store_result,
)
from .extractors import ExtractError, parse_media, proxied_image_url


APP_DIR = Path(__file__).resolve().parent
app = Flask(
    __name__,
    template_folder=str(APP_DIR / "templates"),
    static_folder=str(APP_DIR / "static"),
)
app.json.ensure_ascii = False


def _json_object(force: bool = False) -> dict:
    payload = request.get_json(silent=True, force=force)
    return payload if isinstance(payload, dict) else {}


def _same_origin_request() -> bool:
    fetch_site = request.headers.get("Sec-Fetch-Site", "")
    if fetch_site and fetch_site not in {"same-origin", "none"}:
        return False
    origin = request.headers.get("Origin")
    if not origin:
        return True
    parsed = urlparse(origin)
    return parsed.scheme == request.scheme and parsed.netloc == request.host


@app.before_request
def _protect_local_api():
    if (
        request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and request.path.startswith("/api/")
        and not _same_origin_request()
    ):
        return jsonify({"ok": False, "error": "请求来源校验失败，请从净取页面操作。"}), 403
    return None


@app.after_request
def _add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'; object-src 'none'",
    )
    return response


def _public_result(result: dict) -> dict:
    public = dict(result)
    public["result_id"] = store_result(result)
    public["thumbnail_proxy"] = proxied_image_url(result.get("thumbnail"))
    return public


@app.get("/")
def index():
    return render_template(
        "index.html",
        default_save_dir=default_save_dir(),
    )


@app.post("/api/parse")
def parse():
    payload = _json_object()
    text = str(payload.get("text") or "").strip()
    if not text:
        return jsonify({"ok": False, "error": "请先粘贴视频或图文链接。"}), 400
    try:
        result = parse_media(text)
    except ExtractError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 422
    except Exception:
        return jsonify({"ok": False, "error": "解析时遇到意外问题，请稍后重试。"}), 500
    return jsonify({"ok": True, "data": _public_result(result)})


@app.post("/api/download")
def download():
    payload = _json_object()
    try:
        job_id = create_job(
            str(payload.get("result_id") or ""),
            str(payload.get("mode") or ""),
            str(payload.get("quality") or "best"),
            str(payload.get("save_dir") or default_save_dir()).strip() or default_save_dir(),
        )
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "data": get_job(job_id)})


@app.get("/api/jobs")
def jobs():
    return jsonify({"ok": True, "data": list_jobs()})


@app.get("/api/jobs/<job_id>")
def job(job_id: str):
    value = get_job(job_id)
    if not value:
        return jsonify({"ok": False, "error": "下载任务不存在。"}), 404
    return jsonify({"ok": True, "data": value})


@app.post("/api/quit")
def quit_app():
    payload = _json_object()
    active = active_job_count()
    if active and payload.get("force") is not True:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "active_jobs",
                    "active": active,
                    "error": f"还有 {active} 个下载任务未完成。退出会中断正在写入的文件，请确认后再退出。",
                }
            ),
            409,
        )

    def exit_process():
        os._exit(0)

    threading.Timer(0.35, exit_process).start()
    return jsonify({"ok": True, "data": {"message": "程序已退出"}})


@app.post("/api/choose-folder")
def choose_folder():
    payload = request.get_json(silent=True, force=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "请求格式不正确。"}), 400
    initial = str(payload.get("initial") or default_save_dir())
    try:
        dialog_script = r"""
Add-Type -AssemblyName System.Windows.Forms
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true
$owner.StartPosition = 'Manual'
$owner.Location = New-Object System.Drawing.Point(-2000, -2000)
$owner.ShowInTaskbar = $false
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = '选择保存位置'
$dialog.ShowNewFolderButton = $true
if ($env:JINGQU_INITIAL -and (Test-Path -LiteralPath $env:JINGQU_INITIAL)) {
    $dialog.SelectedPath = $env:JINGQU_INITIAL
}
if ($dialog.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
    [Console]::Out.Write($dialog.SelectedPath)
}
$owner.Dispose()
"""
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-STA", "-Command", dialog_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, "JINGQU_INITIAL": initial},
            timeout=600,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        selected = completed.stdout.strip()
        if not selected:
            return jsonify({"ok": True, "data": {"cancelled": True}})
        return jsonify({"ok": True, "data": {"path": selected, "cancelled": False}})
    except Exception:
        return jsonify({"ok": False, "error": "系统文件夹选择窗口无法打开，可以直接输入保存路径。"}), 500


ALLOWED_IMAGE_SUFFIXES = (
    ".hdslb.com",
    ".biliimg.com",
    ".douyinpic.com",
    ".douyinvod.com",
    ".douyin.com",
    ".byteimg.com",
    ".bilibili.com",
    ".biliapi.net",
)
BILIBILI_IMAGE_SUFFIXES = (".hdslb.com", ".biliimg.com", ".bilibili.com", ".biliapi.net")


def _image_url_allowed(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and any(host.endswith(suffix) for suffix in ALLOWED_IMAGE_SUFFIXES)


@app.get("/api/image")
def image_proxy():
    # Flask already decodes the query string once. Decoding again corrupts
    # percent-encoded signature parameters used by signed image CDN URLs.
    url = request.args.get("url") or ""
    if not url or not _image_url_allowed(url):
        return Response(status=400)
    try:
        host = (urlparse(url).hostname or "").lower()
        upstream = requests.get(
            url,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": (
                    "https://www.bilibili.com/"
                    if host.endswith(BILIBILI_IMAGE_SUFFIXES)
                    else "https://www.douyin.com/"
                ),
            },
            timeout=18,
            stream=True,
        )
        upstream.raise_for_status()
        content_type = upstream.headers.get("content-type", "image/jpeg")
        if not content_type.startswith("image/"):
            upstream.close()
            return Response(status=415)
        response = Response(
            upstream.iter_content(chunk_size=64 * 1024),
            content_type=content_type,
        )
        length = upstream.headers.get("content-length")
        if length:
            response.headers["Content-Length"] = length
        response.headers["Cache-Control"] = "public, max-age=3600"
        return response
    except requests.RequestException:
        return Response(status=502)


def _find_port(preferred: int = 7865) -> int:
    for port in range(preferred, preferred + 40):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def run(open_browser: bool = True) -> str:
    port = _find_port()
    url = f"http://127.0.0.1:{port}"
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True, use_reloader=False)
    return url
