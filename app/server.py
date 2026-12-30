from __future__ import annotations

import contextlib
import copy
import hashlib
import ipaddress
import logging
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlparse

import imageio_ffmpeg
import requests
from flask import Flask, Response, jsonify, render_template, request
from yt_dlp.version import __version__ as ytdlp_version

from .downloads import (
    active_job_count,
    cancel_job,
    create_job,
    default_save_dir,
    get_job,
    jobs_snapshot,
    normalize_save_dir,
    remove_job,
    retry_job,
    shutdown_downloads,
    store_result,
)
from .extractors import ExtractError, extract_first_url, parse_media, proxied_image_url
from .runtime import VERSION, configure_logging, log_event, logs_dir
from .state import get_setting, set_setting

APP_DIR = Path(__file__).resolve().parent
API_TOKEN = secrets.token_urlsafe(24)
app = Flask(
    __name__,
    template_folder=str(APP_DIR / "templates"),
    static_folder=str(APP_DIR / "static"),
)
app.config.update(
    API_TOKEN=API_TOKEN,
    TRUSTED_HOSTS=None,
    MAX_CONTENT_LENGTH=256 * 1024,
    SHUTDOWN_CALLBACK=None,
)
app.json.ensure_ascii = False

PARSE_TASKS: dict[str, dict] = {}
PARSE_CACHE: dict[str, tuple[float, dict]] = {}
PARSE_LOCK = threading.RLock()
PARSE_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="parse")
PARSE_CACHE_TTL = 180.0
IMAGE_CACHE: OrderedDict[str, tuple[str, bytes, float]] = OrderedDict()
IMAGE_CACHE_LOCK = threading.RLock()
IMAGE_CACHE_BYTES = 32 * 1024 * 1024
IMAGE_MAX_BYTES = 15 * 1024 * 1024
IMAGE_TIMEOUT = (5, 18)

configure_logging()


def _json_object(force: bool = False) -> dict:
    payload = request.get_json(silent=True, force=force)
    return payload if isinstance(payload, dict) else {}


def _host_without_port() -> str:
    host = request.host or ""
    if host.startswith("["):
        return host.split("]", 1)[0].lstrip("[")
    return host.rsplit(":", 1)[0].lower()


def _same_origin_request() -> bool:
    fetch_site = request.headers.get("Sec-Fetch-Site", "")
    if fetch_site and fetch_site not in {"same-origin", "none"}:
        return False
    origin = request.headers.get("Origin")
    if not origin:
        return True
    parsed = urlparse(origin)
    return parsed.scheme == request.scheme and parsed.netloc == request.host


def _token_valid() -> bool:
    expected = str(app.config.get("API_TOKEN") or "")
    if not expected:
        return True
    supplied = request.headers.get("X-ClipFetch-Token", "")
    return secrets.compare_digest(expected, supplied)


@app.before_request
def _protect_local_api():
    if _host_without_port() not in {"127.0.0.1", "localhost", "::1"}:
        return jsonify({"ok": False, "error": "Host 校验失败，只允许通过本机地址访问。"}), 403
    if request.path.startswith("/api/") and request.path != "/api/ping":
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not _same_origin_request():
            return jsonify({"ok": False, "error": "请求来源校验失败，请从净取页面操作。"}), 403
        if (
            (request.method != "GET" or request.path in {"/api/diagnostics", "/api/diagnostics/log"})
            and not _token_valid()
        ):
            return jsonify({"ok": False, "error": "会话令牌无效，请刷新净取页面后重试。"}), 403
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
    public = copy.deepcopy(result)
    for image in public.get("images") or []:
        image["proxy_url"] = proxied_image_url(image.get("url"))
        image.pop("url", None)
    video = public.get("video")
    if isinstance(video, dict):
        video.pop("candidates", None)
        for quality in video.get("qualities") or []:
            quality.pop("video_url", None)
            quality.pop("audio_url", None)
            quality.pop("pages", None)
    public["thumbnail_proxy"] = proxied_image_url(result.get("thumbnail"))
    public["result_id"] = store_result(result)
    return public


def _task_public(task: dict) -> dict:
    public = {key: copy.deepcopy(value) for key, value in task.items() if key != "_cancel_event"}
    public["elapsed"] = round(max(0.0, time.time() - float(public.pop("started_monotonic", time.time()))), 2)
    public["result"] = public.get("result") if public.get("status") == "completed" else None
    return public


def _fingerprint(text: str) -> str:
    return hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()


def _prune_parse_cache() -> None:
    now = time.time()
    for key, (expires, _) in list(PARSE_CACHE.items()):
        if expires <= now:
            PARSE_CACHE.pop(key, None)


def _finish_parse(task_id: str, **fields) -> None:
    with PARSE_LOCK:
        task = PARSE_TASKS.get(task_id)
        if not task:
            return
        task.update(fields)
        task["updated_at"] = time.time()


def start_parse_task(text: str) -> dict:
    cleaned = text.strip()
    fingerprint = _fingerprint(cleaned)
    with PARSE_LOCK:
        _prune_parse_cache()
        cached = PARSE_CACHE.get(fingerprint)
        if cached and cached[0] > time.time():
            task = {
                "id": secrets.token_hex(10),
                "fingerprint": fingerprint,
                "status": "completed",
                "stage": "已复用近期解析结果",
                "elapsed": 0.0,
                "started_at": time.time(),
                "updated_at": time.time(),
                "started_monotonic": time.monotonic(),
                "result": _public_result(cached[1]),
                "error": None,
                "error_code": None,
                "detail": None,
                "cached": True,
            }
            PARSE_TASKS[task["id"]] = task
            return _task_public(task)
        for task in PARSE_TASKS.values():
            if task.get("fingerprint") == fingerprint and task.get("status") in {"queued", "running"}:
                return _task_public(task)
        task_id = secrets.token_hex(10)
        task = {
            "id": task_id,
            "fingerprint": fingerprint,
            "status": "queued",
            "stage": "等待解析",
            "elapsed": 0.0,
            "started_at": time.time(),
            "updated_at": time.time(),
            "started_monotonic": time.monotonic(),
            "result": None,
            "error": None,
            "error_code": None,
            "detail": None,
            "cached": False,
            "_cancel_event": threading.Event(),
        }
        PARSE_TASKS[task_id] = task
        if len(PARSE_TASKS) > 100:
            terminal = sorted(
                (item for item in PARSE_TASKS.values() if item.get("status") not in {"queued", "running"}),
                key=lambda item: float(item.get("updated_at") or 0),
            )
            for old in terminal[: max(0, len(PARSE_TASKS) - 100)]:
                PARSE_TASKS.pop(old["id"], None)
    PARSE_EXECUTOR.submit(_run_parse_task, task_id, cleaned, fingerprint)
    return _task_public(task)


def _run_parse_task(task_id: str, text: str, fingerprint: str) -> None:
    with PARSE_LOCK:
        task = PARSE_TASKS.get(task_id)
        event = task.get("_cancel_event") if task else None
    if not task:
        return
    try:
        if event and event.is_set():
            raise ExtractError("解析已取消", code="cancelled")
        _finish_parse(task_id, status="running", stage="正在展开链接并读取作品")
        raw_result = parse_extract(text)
        if event and event.is_set():
            raise ExtractError("解析已取消", code="cancelled")
        _finish_parse(task_id, stage="正在整理画质与媒体信息")
        public_result = _public_result(raw_result)
        with PARSE_LOCK:
            PARSE_CACHE[fingerprint] = (time.time() + PARSE_CACHE_TTL, copy.deepcopy(raw_result))
        _finish_parse(task_id, status="completed", stage="解析完成", result=public_result)
    except ExtractError as exc:
        _finish_parse(
            task_id,
            status="cancelled" if exc.code == "cancelled" else "failed",
            stage="已取消" if exc.code == "cancelled" else "解析失败",
            error=str(exc),
            error_code=exc.code,
            detail=exc.detail,
        )
    except Exception as exc:
        log_event(logging.ERROR, "Parse task %s failed: %s", task_id, exc)
        _finish_parse(
            task_id,
            status="failed",
            stage="解析失败",
            error="解析时遇到意外问题，请稍后重试。",
            error_code="extract_failed",
            detail=str(exc)[:1000],
        )


def parse_extract(text: str) -> dict:
    return parse_media(text)


def _saved_dir() -> str:
    value = get_setting("save_dir", default_save_dir())
    return str(value or default_save_dir())


@app.get("/")
def index():
    return render_template(
        "index.html",
        default_save_dir=_saved_dir(),
        api_token=app.config.get("API_TOKEN") or "",
        app_version=VERSION,
    )


@app.get("/api/ping")
def ping():
    return jsonify({"ok": True, "data": {"version": VERSION, "active": active_job_count()}})


@app.post("/api/parse")
def parse():
    payload = _json_object()
    text = str(payload.get("text") or "").strip()
    if not text:
        return jsonify({"ok": False, "error": "请先粘贴视频或图文链接。", "code": "missing_text"}), 400
    try:
        result = parse_extract(text)
    except ExtractError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": str(exc),
                    "code": exc.code,
                    "detail": exc.detail,
                }
            ),
            422,
        )
    except Exception as exc:
        log_event(logging.ERROR, "Synchronous parse failed: %s", exc)
        return jsonify({"ok": False, "error": "解析时遇到意外问题，请稍后重试。", "code": "extract_failed"}), 500
    return jsonify({"ok": True, "data": _public_result(result)})


@app.post("/api/parse/start")
def parse_start():
    payload = _json_object()
    text = str(payload.get("text") or "").strip()
    if not text:
        return jsonify({"ok": False, "error": "请先粘贴视频或图文链接。", "code": "missing_text"}), 400
    if len(text) > 20_000:
        return jsonify({"ok": False, "error": "分享文案过长，请只保留一条作品链接。", "code": "text_too_long"}), 400
    return jsonify({"ok": True, "data": start_parse_task(text)})


@app.get("/api/parse/<task_id>")
def parse_status(task_id: str):
    with PARSE_LOCK:
        task = PARSE_TASKS.get(task_id)
        public = _task_public(task) if task else None
    if not public:
        return jsonify({"ok": False, "error": "解析任务不存在或已经过期。", "code": "not_found"}), 404
    public.pop("fingerprint", None)
    return jsonify({"ok": True, "data": public})


@app.post("/api/parse/<task_id>/cancel")
def parse_cancel(task_id: str):
    with PARSE_LOCK:
        task = PARSE_TASKS.get(task_id)
        if not task:
            return jsonify({"ok": False, "error": "解析任务不存在。", "code": "not_found"}), 404
        event = task.get("_cancel_event")
        if isinstance(event, threading.Event):
            event.set()
        if task.get("status") in {"queued", "running"}:
            task["status"] = "cancelled"
            task["stage"] = "已取消"
            task["error"] = "解析已取消"
            task["error_code"] = "cancelled"
        public = _task_public(task)
    public.pop("fingerprint", None)
    return jsonify({"ok": True, "data": public})


@app.post("/api/parse-batch")
def parse_batch():
    payload = _json_object()
    lines = payload.get("lines")
    if not isinstance(lines, list) or not lines or len(lines) > 20:
        return jsonify({"ok": False, "error": "批量解析需要 1 到 20 条链接。", "code": "invalid_batch"}), 400
    tasks = []
    for line in lines:
        try:
            url = extract_first_url(str(line))
        except ExtractError:
            continue
        tasks.append(start_parse_task(url))
    if not tasks:
        return jsonify({"ok": False, "error": "没有在输入中找到有效链接。", "code": "invalid_batch"}), 400
    return jsonify({"ok": True, "data": {"tasks": tasks, "count": len(tasks)}})


@app.post("/api/download")
def download():
    payload = _json_object()
    save_dir = str(payload.get("save_dir") or _saved_dir()).strip() or _saved_dir()
    image_indices = payload.get("image_indices")
    if image_indices is not None and not isinstance(image_indices, list):
        return jsonify({"ok": False, "error": "图片选择参数格式不正确。", "code": "invalid_images"}), 400
    try:
        normalized_save_dir = str(normalize_save_dir(save_dir))
        job_id = create_job(
            str(payload.get("result_id") or ""),
            str(payload.get("mode") or ""),
            str(payload.get("quality") or "best"),
            normalized_save_dir,
            image_indices=image_indices,
            page=payload.get("page") or 1,
        )
        set_setting("save_dir", normalized_save_dir)
        if payload.get("auto_open") is True:
            set_setting("auto_open", True)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc), "code": "invalid_download"}), 400
    except Exception as exc:
        log_event(logging.ERROR, "Download request failed: %s", exc)
        return jsonify({"ok": False, "error": "创建下载任务失败，请稍后重试。", "code": "download_create_failed"}), 500
    return jsonify({"ok": True, "data": get_job(job_id)})


@app.get("/api/settings")
def settings_get():
    return jsonify(
        {
            "ok": True,
            "data": {
                "save_dir": _saved_dir(),
                "cookie_file": str(get_setting("cookie_file", "") or ""),
                "auto_open": bool(get_setting("auto_open", False)),
                "notifications": bool(get_setting("notifications", True)),
                "max_workers": int(get_setting("max_workers", 2)),
                "version": VERSION,
            },
        }
    )


@app.patch("/api/settings")
def settings_update():
    payload = _json_object()
    updates: dict = {}
    if "save_dir" in payload:
        try:
            updates["save_dir"] = str(normalize_save_dir(str(payload.get("save_dir") or "")))
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc), "code": "invalid_save_dir"}), 400
    if "cookie_file" in payload:
        cookie_file = str(payload.get("cookie_file") or "").strip()
        if cookie_file:
            path = Path(cookie_file).expanduser().resolve(strict=False)
            if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
                return jsonify({"ok": False, "error": "Cookie 文件不存在或超过 2 MB。", "code": "invalid_cookie_file"}), 400
            cookie_file = str(path)
        updates["cookie_file"] = cookie_file
    for key in ("auto_open", "notifications"):
        if key in payload:
            if not isinstance(payload.get(key), bool):
                return jsonify({"ok": False, "error": f"{key} 必须是布尔值。", "code": "invalid_setting"}), 400
            updates[key] = payload[key]
    if "max_workers" in payload:
        try:
            workers = int(payload["max_workers"])
        except (TypeError, ValueError):
            workers = 0
        if workers < 1 or workers > 4:
            return jsonify({"ok": False, "error": "并发任务数必须在 1 到 4 之间。", "code": "invalid_setting"}), 400
        updates["max_workers"] = workers
    for key, value in updates.items():
        set_setting(key, value)
    return settings_get()


@app.get("/api/jobs")
def jobs():
    try:
        since = float(request.args.get("since")) if request.args.get("since") else None
        limit = int(request.args.get("limit") or 100)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "任务查询参数不正确。", "code": "invalid_query"}), 400
    return jsonify({"ok": True, "data": jobs_snapshot(since=since, limit=limit)})


@app.get("/api/jobs/<job_id>")
def job(job_id: str):
    value = get_job(job_id)
    if not value:
        return jsonify({"ok": False, "error": "下载任务不存在。", "code": "not_found"}), 404
    return jsonify({"ok": True, "data": value})


@app.post("/api/jobs/<job_id>/cancel")
def job_cancel(job_id: str):
    value = cancel_job(job_id)
    if not value:
        return jsonify({"ok": False, "error": "下载任务不存在。", "code": "not_found"}), 404
    return jsonify({"ok": True, "data": value})


@app.post("/api/jobs/<job_id>/retry")
def job_retry(job_id: str):
    try:
        new_id = retry_job(job_id)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc), "code": "retry_failed"}), 400
    return jsonify({"ok": True, "data": get_job(new_id)})


@app.post("/api/jobs/<job_id>/remove")
def job_remove(job_id: str):
    try:
        removed = remove_job(job_id)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc), "code": "active_job"}), 409
    if not removed:
        return jsonify({"ok": False, "error": "下载任务不存在。", "code": "not_found"}), 404
    return jsonify({"ok": True, "data": {"removed": job_id}})


@app.post("/api/jobs/<job_id>/open-folder")
def job_open_folder(job_id: str):
    value = get_job(job_id)
    if not value:
        return jsonify({"ok": False, "error": "下载任务不存在。", "code": "not_found"}), 404
    output = Path(str(value.get("output_path") or ""))
    folder = output if output.is_dir() else output.parent
    if not folder.is_dir():
        return jsonify({"ok": False, "error": "输出文件夹不存在，文件可能已被移动。", "code": "missing_folder"}), 404
    try:
        command = ["explorer.exe", str(folder)] if os.name == "nt" else ["xdg-open", str(folder)]
        subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        return jsonify({"ok": False, "error": "系统无法打开文件管理器。", "code": "open_failed"}), 500
    return jsonify({"ok": True, "data": {"path": str(output)}})


@app.post("/api/quit")
def quit_app():
    payload = _json_object()
    active = active_job_count()
    mode = str(payload.get("mode") or "").lower()
    force = payload.get("force") is True or mode == "force"
    if active and not force and mode not in {"wait", "cancel"}:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": "active_jobs",
                    "active": active,
                    "error": f"还有 {active} 个下载任务未完成。退出会中断正在写入的文件。",
                    "choices": ["wait", "cancel", "force"],
                }
            ),
            409,
        )

    def exit_process() -> None:
        shutdown_downloads(force=force, timeout=8.0 if mode == "wait" else 3.0)
        callback = app.config.get("SHUTDOWN_CALLBACK")
        if callable(callback):
            with contextlib.suppress(Exception):
                callback()
        os._exit(0)

    threading.Timer(0.35, exit_process).start()
    return jsonify({"ok": True, "data": {"message": "程序正在退出", "mode": mode or ("force" if force else "normal")}})


@app.post("/api/choose-folder")
def choose_folder():
    payload = request.get_json(silent=True, force=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "请求格式不正确。", "code": "invalid_payload"}), 400
    initial = str(payload.get("initial") or _saved_dir())
    try:
        initial = str(normalize_save_dir(initial))
    except ValueError:
        initial = default_save_dir()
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
            timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        selected = completed.stdout.strip()
        if not selected:
            return jsonify({"ok": True, "data": {"cancelled": True}})
        selected = str(normalize_save_dir(selected))
        set_setting("save_dir", selected)
        return jsonify({"ok": True, "data": {"path": selected, "cancelled": False}})
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "文件夹选择窗口等待超时，可以直接输入保存路径。", "code": "folder_timeout"}), 504
    except Exception:
        return jsonify({"ok": False, "error": "系统文件夹选择窗口无法打开，可以直接输入保存路径。", "code": "folder_failed"}), 500


@app.post("/api/choose-cookie-file")
def choose_cookie_file():
    try:
        script = r"""
Add-Type -AssemblyName System.Windows.Forms
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true
$owner.StartPosition = 'Manual'
$owner.Location = New-Object System.Drawing.Point(-2000, -2000)
$owner.ShowInTaskbar = $false
$dialog = New-Object System.Windows.Forms.OpenFileDialog
$dialog.Title = '选择 Netscape cookies.txt'
$dialog.Filter = 'Cookie 文本文件 (*.txt)|*.txt|所有文件 (*.*)|*.*'
$dialog.CheckFileExists = $true
if ($dialog.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
    [Console]::Out.Write($dialog.FileName)
}
$owner.Dispose()
"""
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-STA", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        selected = completed.stdout.strip()
        if not selected:
            return jsonify({"ok": True, "data": {"cancelled": True}})
        path = Path(selected).expanduser().resolve(strict=False)
        if not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            return jsonify({"ok": False, "error": "Cookie 文件不存在或超过 2 MB。", "code": "invalid_cookie_file"}), 400
        return jsonify({"ok": True, "data": {"path": str(path), "cancelled": False}})
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "文件选择窗口等待超时。", "code": "cookie_timeout"}), 504
    except Exception:
        return jsonify({"ok": False, "error": "无法打开文件选择窗口，可以直接输入文件路径。", "code": "cookie_failed"}), 500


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


def _public_ip_addresses(host: str) -> list[ipaddress._BaseAddress]:
    addresses = []
    for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM):
        raw = info[4][0]
        try:
            address = ipaddress.ip_address(raw)
        except ValueError:
            continue
        if not address.is_global:
            raise ValueError("目标图片 CDN 解析到了非公网地址。")
        addresses.append(address)
    if not addresses:
        raise ValueError("目标图片 CDN 无法解析。")
    return addresses


def _safe_remote_image_url(url: str) -> bool:
    if not _image_url_allowed(url):
        return False
    try:
        _public_ip_addresses(urlparse(url).hostname or "")
        return True
    except (OSError, ValueError):
        return False


def _image_cache_get(url: str) -> tuple[str, bytes] | None:
    with IMAGE_CACHE_LOCK:
        cached = IMAGE_CACHE.get(url)
        if not cached:
            return None
        content_type, payload, expires = cached
        if expires <= time.time():
            IMAGE_CACHE.pop(url, None)
            return None
        IMAGE_CACHE.move_to_end(url)
        return content_type, payload


def _image_cache_put(url: str, content_type: str, payload: bytes) -> None:
    if len(payload) > IMAGE_MAX_BYTES:
        return
    with IMAGE_CACHE_LOCK:
        IMAGE_CACHE[url] = (content_type, payload, time.time() + 3600)
        IMAGE_CACHE.move_to_end(url)
        total = sum(len(item[1]) for item in IMAGE_CACHE.values())
        while total > IMAGE_CACHE_BYTES and IMAGE_CACHE:
            _, removed = IMAGE_CACHE.popitem(last=False)
            total -= len(removed[1])


def _fetch_image_bytes(url: str) -> tuple[str, bytes]:
    current = url
    for _ in range(4):
        if not _safe_remote_image_url(current):
            raise ValueError("图片地址不在允许的白名单或解析到了内网地址。")
        host = (urlparse(current).hostname or "").lower()
        upstream = requests.get(
            current,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": (
                    "https://www.bilibili.com/"
                    if host.endswith(BILIBILI_IMAGE_SUFFIXES)
                    else "https://www.douyin.com/"
                ),
            },
            timeout=IMAGE_TIMEOUT,
            stream=True,
            allow_redirects=False,
        )
        try:
            if upstream.status_code in {301, 302, 303, 307, 308}:
                location = upstream.headers.get("location")
                if not location:
                    raise ValueError("图片重定向缺少目标地址。")
                current = urljoin(current, location)
                continue
            upstream.raise_for_status()
            content_type = upstream.headers.get("content-type", "image/jpeg").split(";", 1)[0].lower()
            if not content_type.startswith("image/"):
                raise ValueError("图片代理只允许图片响应。")
            try:
                length = int(upstream.headers.get("content-length") or 0)
            except ValueError:
                length = 0
            if length > IMAGE_MAX_BYTES:
                raise ValueError("图片文件超过 15 MB 限制。")
            chunks = []
            size = 0
            for chunk in upstream.iter_content(chunk_size=64 * 1024):
                size += len(chunk)
                if size > IMAGE_MAX_BYTES:
                    raise ValueError("图片文件超过 15 MB 限制。")
                chunks.append(chunk)
            return content_type, b"".join(chunks)
        finally:
            upstream.close()
    raise ValueError("图片重定向次数过多。")


@app.get("/api/image")
def image_proxy():
    url = request.args.get("url") or ""
    if not url or not _image_url_allowed(url):
        return Response(status=400)
    cached = _image_cache_get(url)
    if cached:
        response = Response(cached[1], content_type=cached[0])
        response.headers["Cache-Control"] = "public, max-age=3600"
        response.headers["X-ClipFetch-Cache"] = "hit"
        return response
    try:
        content_type, payload = _fetch_image_bytes(url)
        _image_cache_put(url, content_type, payload)
        response = Response(payload, content_type=content_type)
        response.headers["Cache-Control"] = "public, max-age=3600"
        response.headers["X-ClipFetch-Cache"] = "miss"
        return response
    except ValueError:
        return Response(status=415)
    except requests.RequestException:
        return Response(status=502)


def _ffmpeg_version() -> str:
    try:
        completed = subprocess.run(
            [imageio_ffmpeg.get_ffmpeg_exe(), "-version"],
            capture_output=True,
            timeout=5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return completed.stdout.decode("utf-8", "replace").splitlines()[0][:200]
    except (OSError, subprocess.TimeoutExpired, IndexError):
        return "unavailable"


@app.get("/api/diagnostics")
def diagnostics():
    return jsonify(
        {
            "ok": True,
            "data": {
                "app_version": VERSION,
                "python": sys.version.split()[0],
                "platform": os.name,
                "yt_dlp": ytdlp_version,
                "ffmpeg": _ffmpeg_version(),
                "jobs_total": len(jobs_snapshot()["jobs"]),
                "jobs_active": active_job_count(),
                "save_dir": _saved_dir(),
                "cookie_file_configured": bool(get_setting("cookie_file", "")),
                "log_path": str(logs_dir() / "clipfetch.log"),
            },
        }
    )


@app.get("/api/diagnostics/log")
def diagnostics_log():
    path = logs_dir() / "clipfetch.log"
    try:
        payload = path.read_bytes()[-80_000:].decode("utf-8", "replace")
    except OSError:
        payload = "日志文件尚未生成。"
    response = Response(payload, content_type="text/plain; charset=utf-8")
    response.headers["Content-Disposition"] = 'attachment; filename="clipfetch-diagnostics.log"'
    return response


@app.get("/api/update-check")
def update_check():
    try:
        response = requests.get(
            "https://api.github.com/repos/Lissa7zz/clipfetch/releases/latest",
            headers={"User-Agent": f"ClipFetch/{VERSION}", "Accept": "application/vnd.github+json"},
            timeout=8,
        )
        response.raise_for_status()
        latest = str((response.json() or {}).get("tag_name") or "").lstrip("v")
    except (requests.RequestException, ValueError):
        return jsonify({"ok": False, "error": "暂时无法检查更新。", "code": "update_check_failed"}), 502

    def version_tuple(value: str) -> tuple[int, ...]:
        return tuple(int(part) for part in value.split(".") if part.isdigit())

    return jsonify(
        {
            "ok": True,
            "data": {
                "current": VERSION,
                "latest": latest,
                "update_available": bool(latest and version_tuple(latest) > version_tuple(VERSION)),
                "url": "https://github.com/Lissa7zz/clipfetch/releases/latest",
            },
        }
    )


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


def create_local_server(port: int | None = None):
    from waitress import create_server

    selected_port = port or _find_port()
    server = create_server(app, host="127.0.0.1", port=selected_port, threads=8)
    app.config["SHUTDOWN_CALLBACK"] = server.close
    return server, selected_port
