from __future__ import annotations

import contextlib
import copy
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import uuid4

import imageio_ffmpeg
import requests
from PIL import Image, UnidentifiedImageError
from yt_dlp import YoutubeDL

from .extractors import (
    BILIBILI_COMPAT_HEADERS,
    DESKTOP_UA,
    MOBILE_UA,
    ExtractError,
    parse_media,
    ytdlp_options,
)
from .runtime import log_event, temp_dir
from .state import get_setting, persisted_jobs, save_persisted_jobs

LOGGER = logging.getLogger("clipfetch")
RESULTS: dict[str, dict[str, Any]] = {}
JOBS: dict[str, dict[str, Any]] = {}
LOCK = threading.RLock()

def configured_worker_count() -> int:
    raw = os.environ.get("CLIPFETCH_MAX_WORKERS")
    if raw is None:
        raw = get_setting("max_workers", 2)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 2
    return max(1, min(value, 8))


MAX_WORKERS = configured_worker_count()
EXECUTOR = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="download")
MAX_JOBS = 200
INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
ACTIVE_STATUSES = {"queued", "running", "cancelling"}
TERMINAL_STATUSES = {"completed", "failed", "cancelled", "interrupted"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".heic"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm"}
AUDIO_EXTENSIONS = {".m4a", ".aac", ".mp3", ".opus", ".ogg", ".wav", ".flac"}
MIN_MEDIA_BYTES = {"image": 32, "video": 1024, "audio": 256}
INTERNAL_KEYS = {"_cancel_event", "_result", "_temp_files", "_process", "_last_persist"}


class JobCancelled(RuntimeError):
    pass


class MediaValidationError(RuntimeError):
    pass


class RefreshRequired(RuntimeError):
    pass


def default_save_dir() -> str:
    return str(Path.home() / "Downloads" / "净取")


def _persistable_job(job: dict[str, Any]) -> dict[str, Any]:
    return {key: copy.deepcopy(value) for key, value in job.items() if key not in INTERNAL_KEYS}


def _persist_jobs() -> None:
    with LOCK:
        values = sorted(
            JOBS.values(),
            key=lambda item: float(item.get("created_at") or 0),
            reverse=True,
        )
        persisted = {
            str(job.get("id")): _persistable_job(job)
            for job in values[:MAX_JOBS]
            if job.get("id")
        }
    try:
        save_persisted_jobs(persisted)
    except OSError as exc:
        log_event(logging.WARNING, "Could not persist job history: %s", exc)


def _restore_jobs() -> None:
    for job_id, raw in persisted_jobs().items():
        if not isinstance(raw, dict):
            continue
        job = copy.deepcopy(raw)
        job["id"] = str(job.get("id") or job_id)
        if job.get("status") in ACTIVE_STATUSES or job.get("status") == "cancelling":
            job["status"] = "interrupted"
            job["stage"] = "上次运行被中断"
            job["error"] = "程序上次退出时任务尚未完成，可以使用“重试”重新开始。"
            job["error_code"] = "interrupted"
        job.setdefault("created_at", time.time())
        job.setdefault("updated_at", job["created_at"])
        job["_cancel_event"] = threading.Event()
        job["_temp_files"] = set()
        JOBS[job["id"]] = job
    _persist_jobs()


def _clean_stale_parts() -> None:
    roots = {temp_dir()}
    for job in list(JOBS.values()):
        output = job.get("output_path")
        if output:
            path = Path(str(output))
            roots.add(path if path.is_dir() else path.parent)
    cutoff = time.time() - 24 * 60 * 60
    for root in roots:
        try:
            for path in root.glob(".clipfetch-*.part"):
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
        except OSError:
            continue


_restore_jobs()
_clean_stale_parts()

def store_result(result: dict[str, Any]) -> str:
    result_id = uuid4().hex
    with LOCK:
        RESULTS[result_id] = result
        if len(RESULTS) > 80:
            RESULTS.pop(next(iter(RESULTS)), None)
    return result_id


def get_result(result_id: str) -> dict[str, Any] | None:
    with LOCK:
        value = RESULTS.get(result_id)
        return copy.deepcopy(value) if value else None


def safe_filename(value: str, fallback: str = "未命名作品", limit: int = 72) -> str:
    cleaned = INVALID_FILENAME.sub("_", value or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        cleaned = fallback
    if cleaned.split(".", 1)[0].strip().upper() in RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned[:limit].rstrip(" .") or fallback


def normalize_save_dir(value: str | Path) -> Path:
    raw = str(value or "").strip().strip('"\'“”‘’')
    if not raw:
        raw = default_save_dir()
    raw = os.path.expandvars(os.path.expanduser(raw))
    path = Path(raw)
    if not path.is_absolute():
        raise ValueError("保存目录必须是绝对路径，例如 C:\\Users\\你的名字\\Downloads\\净取。")
    path = path.resolve(strict=False)
    lowered = str(path).lower().replace("/", "\\")
    if os.name == "nt" and path.parent == path:
        raise ValueError("不能直接保存到磁盘根目录，请选择一个子文件夹。")
    if os.name == "nt" and any(
        lowered.startswith(prefix)
        for prefix in ("c:\\windows", "c:\\program files", "c:\\program files (x86)")
    ):
        raise ValueError("不能保存到 Windows 或 Program Files 等受保护目录。")
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".clipfetch-write-{uuid4().hex}.tmp"
        probe.write_bytes(b"ok")
        probe.unlink(missing_ok=True)
    except OSError as exc:
        raise ValueError("保存目录不可写，请换一个文件夹。") from exc
    try:
        if shutil.disk_usage(path).free < 50 * 1024 * 1024:
            raise ValueError("保存目录剩余空间不足 50 MB，请先释放磁盘空间。")
    except OSError:
        pass
    return path


def _sniff_media(data: bytes) -> tuple[str, str] | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image", ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", ".png"
    if data[:6] in {b"GIF87a", b"GIF89a"}:
        return "image", ".gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image", ".webp"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        brand = data[8:12].lower()
        if brand in {b"avif", b"avis"}:
            return "image", ".avif"
        if brand in {b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1"}:
            return "image", ".heic"
        if brand in {b"m4a ", b"m4b ", b"f4a "}:
            return "audio", ".m4a"
        if brand.startswith(b"qt"):
            return "video", ".mov"
        return "video", ".mp4"
    if data.startswith(b"OggS"):
        return "audio", ".ogg"
    if data.startswith(b"fLaC"):
        return "audio", ".flac"
    if data.startswith(b"ID3") or data[:2] in {b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"}:
        return "audio", ".mp3"
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return "video", ".webm"
    return None


def _content_type_allowed(content_type: str, expected_kind: str) -> bool:
    content_type = content_type.lower()
    if not content_type:
        return True
    if expected_kind == "image":
        return content_type.startswith("image/") or "octet-stream" in content_type
    if expected_kind == "audio":
        return content_type.startswith("audio/") or "octet-stream" in content_type or "mp4" in content_type
    return content_type.startswith(("video/", "application/mp4")) or "octet-stream" in content_type


def _deep_validate_image(path: Path) -> None:
    try:
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            image.load()
            if image.width < 1 or image.height < 1:
                raise MediaValidationError("图片尺寸无效，本次未保存该文件。")
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise MediaValidationError("图片解码失败，文件可能已损坏或被截断。") from exc


def _deep_validate_video(path: Path) -> None:
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    command = [
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-frames:v",
        "1",
        "-f",
        "null",
        "-",
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            timeout=40,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MediaValidationError("视频校验程序运行失败，文件可能未完整写入。") from exc
    if completed.returncode != 0:
        raise MediaValidationError("视频无法解码，文件可能已损坏或被截断。")


def _validate_media_file(
    path: Path,
    expected_kind: str,
    total: int | None,
    downloaded: int,
    deep_validate: bool = False,
) -> str:
    if total is not None and downloaded != total:
        raise MediaValidationError("下载不完整（文件大小与服务器声明不一致），请重试。")
    if downloaded < MIN_MEDIA_BYTES[expected_kind]:
        raise MediaValidationError("服务器返回的文件为空或不完整，请重新解析后再试。")
    with path.open("rb") as handle:
        detected = _sniff_media(handle.read(64))
    if not detected:
        raise MediaValidationError("下载内容不是有效的图片或视频，链接可能已失效，请重新解析。")
    kind, extension = detected
    if kind != expected_kind:
        raise MediaValidationError("下载内容与预期的媒体类型不符，本次未保存该文件。")
    allowed = {
        "image": IMAGE_EXTENSIONS,
        "video": VIDEO_EXTENSIONS,
        "audio": AUDIO_EXTENSIONS,
    }[expected_kind]
    if extension not in allowed:
        raise MediaValidationError("服务器返回了暂不支持的媒体格式，本次未保存该文件。")
    if deep_validate and expected_kind == "image":
        _deep_validate_image(path)
    return extension


def _validate_video_output(path: Path) -> None:
    if not path.is_file():
        raise MediaValidationError("下载未生成视频文件，请稍后重试。")
    if path.stat().st_size < MIN_MEDIA_BYTES["video"]:
        raise MediaValidationError("下载生成的视频文件为空或不完整，请稍后重试。")
    with path.open("rb") as handle:
        detected = _sniff_media(handle.read(64))
    if not detected or detected[0] != "video":
        raise MediaValidationError("下载生成的视频文件校验失败，请稍后重试。")


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for index in range(1, 10_000):
        candidate = path.with_name(f"{path.stem} ({index}){path.suffix}")
        if not candidate.exists():
            return candidate
    return path.with_name(f"{path.stem} ({uuid4().hex[:6]}){path.suffix}")


def _set_job(job_id: str, *, persist: bool = False, **fields: Any) -> None:
    should_persist = persist
    with LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        old_status = job.get("status")
        job.update(fields)
        job["updated_at"] = time.time()
        if fields.get("status") and fields.get("status") != old_status:
            should_persist = True
        if should_persist or time.time() - float(job.get("_last_persist") or 0) > 2.5:
            job["_last_persist"] = time.time()
            should_persist = True
    if should_persist:
        _persist_jobs()


def _job_cancel_event(job_id: str) -> threading.Event | None:
    with LOCK:
        job = JOBS.get(job_id)
        event = job.get("_cancel_event") if job else None
        return event if isinstance(event, threading.Event) else None


def _check_cancelled(job_id: str) -> None:
    event = _job_cancel_event(job_id)
    if event and event.is_set():
        raise JobCancelled("任务已取消")


def _register_temp(job_id: str, path: Path) -> None:
    with LOCK:
        job = JOBS.get(job_id)
        if job is not None:
            job.setdefault("_temp_files", set()).add(path)


def _unregister_temp(job_id: str, path: Path) -> None:
    with LOCK:
        job = JOBS.get(job_id)
        if job is not None:
            job.setdefault("_temp_files", set()).discard(path)


def _cleanup_job_temps(job_id: str) -> None:
    with LOCK:
        job = JOBS.get(job_id)
        paths = list(job.get("_temp_files") or []) if job else []
        if job:
            job["_temp_files"] = set()
    for path in paths:
        with contextlib.suppress(OSError):
            Path(path).unlink(missing_ok=True)


def create_job(
    result_id: str,
    mode: str,
    quality: str,
    save_dir: str,
    *,
    image_indices: list[int] | None = None,
    page: int = 1,
    retry_of: str | None = None,
) -> str:
    result = get_result(result_id)
    if not result:
        raise ValueError("解析结果已经过期，请重新解析链接。")
    if mode not in {"video", "images"}:
        raise ValueError("不支持的下载类型。")
    if mode == "video" and not result.get("video"):
        raise ValueError("这个作品没有可下载的视频。")
    if mode == "images" and not result.get("images"):
        raise ValueError("这个作品没有可下载的图片。")
    destination = normalize_save_dir(save_dir)
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,24}", quality):
        raise ValueError("画质参数不正确，请重新解析后再试。")
    try:
        page_number = max(1, int(page))
    except (TypeError, ValueError) as exc:
        raise ValueError("分 P 参数不正确。") from exc

    all_images = list(result.get("images") or [])
    selected_indices = list(range(len(all_images)))
    if image_indices is not None:
        try:
            selected_indices = sorted({int(index) for index in image_indices})
        except (TypeError, ValueError) as exc:
            raise ValueError("图片选择参数不正确。") from exc
        if not selected_indices or any(index < 0 or index >= len(all_images) for index in selected_indices):
            raise ValueError("请选择至少一张有效图片。")

    job_id = uuid4().hex
    now = time.time()
    job = {
        "id": job_id,
        "result_id": result_id,
        "title": result.get("title") or "未命名作品",
        "platform": result.get("platform"),
        "mode": mode,
        "quality": quality,
        "page": page_number,
        "status": "queued",
        "stage": "等待开始",
        "percent": 0.0,
        "speed": None,
        "eta": None,
        "downloaded": 0,
        "total": None,
        "downloaded_items": 0,
        "total_items": len(selected_indices) if mode == "images" else 1,
        "completed_items": [],
        "failed_items": [],
        "selected_image_indices": selected_indices,
        "output_path": str(destination),
        "source_url": result.get("source_url"),
        "content_id": result.get("content_id"),
        "error": None,
        "error_code": None,
        "error_detail": None,
        "retry_of": retry_of,
        "created_at": now,
        "updated_at": now,
        "queue_position": 0,
    }
    with LOCK:
        for existing in JOBS.values():
            if (
                existing.get("content_id") == job.get("content_id")
                and existing.get("platform") == job.get("platform")
                and existing.get("mode") == mode
                and existing.get("status") in ACTIVE_STATUSES
            ):
                raise ValueError("这个作品已经在下载队列中，请等待当前任务完成。")
        job["_cancel_event"] = threading.Event()
        job["_result"] = copy.deepcopy(result)
        job["_temp_files"] = set()
        JOBS[job_id] = job
        if len(JOBS) > MAX_JOBS:
            terminal = sorted(
                (item for item in JOBS.values() if item.get("status") in TERMINAL_STATUSES),
                key=lambda item: float(item.get("created_at") or 0),
            )
            for old in terminal[: max(0, len(JOBS) - MAX_JOBS)]:
                JOBS.pop(old.get("id"), None)
    _persist_jobs()
    EXECUTOR.submit(_run_job, job_id, result, mode, quality, destination, page_number)
    return job_id


def _public_job(job: dict[str, Any]) -> dict[str, Any]:
    return {key: copy.deepcopy(val) for key, val in job.items() if key not in INTERNAL_KEYS}


def get_job(job_id: str) -> dict[str, Any] | None:
    with LOCK:
        job = JOBS.get(job_id)
        return _public_job(job) if job else None


def _queue_positions_locked() -> dict[str, int]:
    queued = sorted(
        (job for job in JOBS.values() if job.get("status") == "queued"),
        key=lambda item: float(item.get("created_at") or 0),
    )
    return {str(job.get("id")): index + 1 for index, job in enumerate(queued)}


def list_jobs(limit: int = 100) -> list[dict[str, Any]]:
    with LOCK:
        positions = _queue_positions_locked()
        values = [_public_job(job) for job in JOBS.values()]
    for job in values:
        job["queue_position"] = positions.get(job["id"], 0)
    values.sort(
        key=lambda item: (item.get("status") not in ACTIVE_STATUSES, -float(item.get("created_at") or 0))
    )
    return values[: max(1, min(int(limit), MAX_JOBS))]


def jobs_snapshot(since: float | None = None, limit: int = 100) -> dict[str, Any]:
    with LOCK:
        total = len(JOBS)
        active = sum(1 for job in JOBS.values() if job.get("status") in ACTIVE_STATUSES)
        positions = _queue_positions_locked()
        changed = []
        for job in JOBS.values():
            if since is None or float(job.get("updated_at") or 0) > since:
                value = _public_job(job)
                value["queue_position"] = positions.get(value["id"], 0)
                changed.append(value)
    changed.sort(key=lambda item: -float(item.get("created_at") or 0))
    return {
        "jobs": changed[: max(1, min(int(limit), MAX_JOBS))],
        "total": total,
        "active": active,
        "server_time": time.time(),
    }


def active_job_count() -> int:
    with LOCK:
        return sum(1 for job in JOBS.values() if job.get("status") in ACTIVE_STATUSES)


def cancel_job(job_id: str) -> dict[str, Any] | None:
    with LOCK:
        job = JOBS.get(job_id)
        if not job:
            return None
        if job.get("status") in TERMINAL_STATUSES:
            return _public_job(job)
        event = job.get("_cancel_event")
        if isinstance(event, threading.Event):
            event.set()
        if job.get("status") == "queued":
            job["status"] = "cancelled"
            job["stage"] = "已取消"
        else:
            job["status"] = "cancelling"
            job["stage"] = "正在取消"
        job["updated_at"] = time.time()
        result = _public_job(job)
    _persist_jobs()
    return result


def remove_job(job_id: str) -> bool:
    with LOCK:
        job = JOBS.get(job_id)
        if not job:
            return False
        if job.get("status") in ACTIVE_STATUSES:
            raise ValueError("正在进行或等待中的任务不能移除，请先取消。")
        JOBS.pop(job_id, None)
    _persist_jobs()
    return True


def retry_job(job_id: str) -> str:
    with LOCK:
        old = JOBS.get(job_id)
        if not old:
            raise ValueError("任务不存在。")
        if old.get("status") in ACTIVE_STATUSES:
            raise ValueError("任务仍在运行，不能重试。")
        old_copy = copy.deepcopy(old)
    source_url = old_copy.get("source_url")
    if not source_url:
        raise ValueError("原任务缺少作品链接，请重新解析后下载。")
    try:
        fresh_result = parse_media(str(source_url))
    except ExtractError as exc:
        raise ValueError(f"重新解析失败：{exc}") from exc
    result_id = store_result(fresh_result)
    mode = str(old_copy.get("mode") or "video")
    quality = str(old_copy.get("quality") or "best")
    page = int(old_copy.get("page") or 1)
    image_indices = None
    if mode == "images":
        completed = {int(index) for index in old_copy.get("completed_items") or []}
        image_indices = [
            index
            for index in range(len(fresh_result.get("images") or []))
            if index not in completed
        ]
        if not image_indices:
            raise ValueError("这个图集任务已经全部完成。")
    return create_job(
        result_id,
        mode,
        quality,
        str(old_copy.get("output_path") or default_save_dir()),
        image_indices=image_indices,
        page=page,
        retry_of=job_id,
    )


def _error_fields(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, JobCancelled):
        return "cancelled", "任务已取消"
    if isinstance(exc, MediaValidationError):
        return "media_invalid", str(exc)
    text = str(exc).strip()
    lowered = text.lower()
    if "412" in lowered or "风控" in text:
        return "bilibili_risk", "B 站限制了当前网络访问，请稍后重试或切换网络。"
    if "403" in lowered or "expired" in lowered:
        return "link_expired", "媒体链接已过期，请重试以刷新链接。"
    if "429" in lowered or "too many" in lowered:
        return "rate_limited", "平台暂时限流，请稍后再试。"
    if "space" in lowered or "磁盘" in text:
        return "disk_full", "磁盘空间不足，请清理后重试。"
    if "connection" in lowered or "timeout" in lowered or "timed out" in lowered:
        return "network", "网络连接中断，请检查网络后重试。"
    return "download_failed", text[:500] or "下载失败，请稍后重试。"


def _run_job(
    job_id: str,
    result: dict[str, Any],
    mode: str,
    quality: str,
    destination: Path,
    page: int = 1,
) -> None:
    refreshed = False
    try:
        _check_cancelled(job_id)
        _set_job(job_id, status="running", stage="正在准备")
        while True:
            try:
                if mode == "video":
                    video_meta = result.get("video") or {}
                    if (
                        video_meta.get("source") == "bilibili-direct"
                        and page != int(video_meta.get("selected_page") or 1)
                    ):
                        source = str(result.get("source_url") or "")
                        separator = "&" if "?" in source else "?"
                        fresh = parse_media(f"{source}{separator}p={page}")
                        with LOCK:
                            job = JOBS.get(job_id)
                            if job is not None:
                                job["_result"] = fresh
                        result = fresh
                    source = (result.get("video") or {}).get("source")
                    if source == "direct":
                        _download_direct_video(job_id, result, quality, destination)
                    elif source == "bilibili-direct":
                        _download_bilibili_direct(job_id, result, quality, destination, page)
                    else:
                        _download_ytdlp(job_id, result, quality, destination, page)
                else:
                    _download_images(job_id, result, destination)
                break
            except RefreshRequired:
                if refreshed:
                    if (result.get("video") or {}).get("source") == "bilibili-direct":
                        _set_job(job_id, stage="直连流不可用，改用 yt-dlp 下载", percent=0.0, eta=None)
                        _download_ytdlp(job_id, result, quality, destination, page)
                        break
                    raise
                refreshed = True
                _set_job(job_id, stage="正在刷新过期链接", percent=0.0, eta=None)
                fresh = parse_media(str(result.get("source_url") or ""))
                with LOCK:
                    job = JOBS.get(job_id)
                    if job is not None:
                        job["_result"] = fresh
                result = fresh
        output = get_job(job_id) or {}
        output_path = output.get("output_path")
        if mode == "video" and output_path and Path(str(output_path)).is_file():
            _deep_validate_video(Path(str(output_path)))
        _set_job(job_id, status="completed", stage="已完成", percent=100.0, eta=0, error=None)
    except JobCancelled:
        _cleanup_job_temps(job_id)
        _set_job(job_id, status="cancelled", stage="已取消", error="任务已取消", error_code="cancelled")
    except Exception as exc:
        _cleanup_job_temps(job_id)
        code, message = _error_fields(exc)
        log_event(logging.ERROR, "Job %s failed (%s): %s", job_id, code, exc)
        _set_job(
            job_id,
            status="failed",
            stage="下载失败",
            error=message,
            error_code=code,
            error_detail=str(exc)[:1000],
        )


def _sleep_with_cancel(seconds: float, job_id: str) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        _check_cancelled(job_id)
        time.sleep(min(0.15, max(0.0, deadline - time.monotonic())))


def _retryable_request_error(exc: Exception) -> bool:
    if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
        return True
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return exc.response.status_code in {408, 425, 429, 500, 502, 503, 504}
    return False


def _stream_to_file(
    job_id: str,
    url: str,
    target: Path,
    headers: dict[str, str],
    item_progress_range: tuple[float, float] | None = None,
    expected_kind: str | None = None,
    *,
    deep_validate: bool = False,
    max_attempts: int = 3,
) -> Path:
    if expected_kind is None:
        expected_kind = "video" if target.suffix.lower() in VIDEO_EXTENSIONS else "image"
    temporary = target.with_name(f".clipfetch-{uuid4().hex[:10]}-{target.name}.part")
    _register_temp(job_id, temporary)
    downloaded = 0
    total: int | None = None
    last_error: Exception | None = None
    try:
        for attempt in range(1, max_attempts + 1):
            _check_cancelled(job_id)
            request_headers = dict(headers)
            existing = temporary.stat().st_size if temporary.exists() else 0
            if existing:
                request_headers["Range"] = f"bytes={existing}-"
            try:
                with requests.get(url, headers=request_headers, stream=True, timeout=(20, 120)) as response:
                    response.raise_for_status()
                    content_type = response.headers.get("content-type", "")
                    if not _content_type_allowed(content_type, expected_kind):
                        raise MediaValidationError(
                            "服务器返回的不是可下载的媒体文件，链接可能已失效，请重新解析。"
                        )
                    status_code = int(getattr(response, "status_code", 200))
                    if existing and status_code == 206:
                        mode = "ab"
                        downloaded = existing
                    else:
                        mode = "wb"
                        downloaded = 0
                        temporary.unlink(missing_ok=True)
                    try:
                        response_total = int(response.headers.get("content-length") or 0) or None
                    except (TypeError, ValueError):
                        response_total = None
                    total = response_total + downloaded if status_code == 206 and response_total else response_total
                    started = time.monotonic()
                    last_update = 0.0
                    with temporary.open(mode) as handle:
                        for chunk in response.iter_content(chunk_size=256 * 1024):
                            _check_cancelled(job_id)
                            if not chunk:
                                continue
                            handle.write(chunk)
                            downloaded += len(chunk)
                            now = time.monotonic()
                            if now - last_update >= 0.18:
                                elapsed = max(now - started, 0.05)
                                speed = max(downloaded - (existing if mode == "ab" else 0), 1) / elapsed
                                raw_percent = (downloaded / total * 100) if total else 0.0
                                if item_progress_range:
                                    start, end = item_progress_range
                                    percent = start + (end - start) * raw_percent / 100
                                    ceiling = end
                                else:
                                    percent = raw_percent
                                    ceiling = 99.5
                                _set_job(
                                    job_id,
                                    percent=round(min(percent, ceiling), 1),
                                    speed=round(speed),
                                    eta=max(0, round(((total or downloaded) - downloaded) / max(speed, 1))),
                                    downloaded=downloaded,
                                    total=total,
                                )
                                last_update = now
                extension = _validate_media_file(
                    temporary,
                    expected_kind,
                    total,
                    downloaded,
                    deep_validate=deep_validate,
                )
                final_target = target.with_suffix(extension)
                with LOCK:
                    final_target = _unique_path(final_target)
                    os.replace(temporary, final_target)
                _unregister_temp(job_id, temporary)
                return final_target
            except MediaValidationError:
                raise
            except Exception as exc:
                last_error = exc
                if not _retryable_request_error(exc) or attempt >= max_attempts:
                    raise
                _set_job(job_id, stage=f"网络重试 {attempt + 1}/{max_attempts}", speed=None, eta=None)
                _sleep_with_cancel(min(4.0, 0.5 * 2 ** (attempt - 1)), job_id)
        if last_error:
            raise last_error
        raise MediaValidationError("下载失败，请稍后重试。")
    except Exception:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)
        _unregister_temp(job_id, temporary)
        raise


def _download_direct_video(
    job_id: str,
    result: dict[str, Any],
    quality: str,
    destination: Path,
) -> None:
    video = result["video"]
    candidates = video.get("candidates") or []
    selected = next(
        (candidate for candidate in candidates if candidate.get("value") == quality),
        candidates[0] if candidates else None,
    )
    if not selected:
        raise MediaValidationError("没有找到可下载的视频地址。")
    filename = safe_filename(result.get("title") or "抖音视频") + ".mp4"
    target = destination / filename
    _set_job(job_id, stage="正在下载视频")
    headers = {"User-Agent": MOBILE_UA, "Referer": "https://www.douyin.com/"}
    try:
        final_path = _stream_to_file(
            job_id,
            selected["url"],
            target,
            headers,
            expected_kind="video",
            deep_validate=True,
        )
    except requests.HTTPError as exc:
        if exc.response is None or exc.response.status_code not in {403, 404, 410}:
            raise
        _set_job(job_id, stage="媒体链接已过期，正在刷新")
        fresh = parse_media(str(result.get("source_url") or ""))
        candidates = (fresh.get("video") or {}).get("candidates") or []
        selected = next(
            (candidate for candidate in candidates if candidate.get("value") == quality),
            candidates[0] if candidates else None,
        )
        if not selected:
            raise
        final_path = _stream_to_file(
            job_id,
            selected["url"],
            target,
            headers,
            expected_kind="video",
            deep_validate=True,
        )
    _set_job(job_id, output_path=str(final_path))


def _format_selector(height: int | None) -> str:
    if height:
        return (
            f"bestvideo[height<={height}]+bestaudio[ext=m4a]/"
            f"bestvideo[height<={height}]+bestaudio/"
            f"best[height<={height}]/best"
        )
    return "bestvideo+bestaudio[ext=m4a]/bestvideo+bestaudio/best"


def _download_ytdlp(
    job_id: str,
    result: dict[str, Any],
    quality: str,
    destination: Path,
    page: int = 1,
) -> None:
    video = result["video"]
    height = int(quality) if quality.isdigit() else None
    final_paths: list[str] = []
    max_percent = 0.0

    def progress_hook(data: dict[str, Any]) -> None:
        nonlocal max_percent
        _check_cancelled(job_id)
        status = data.get("status")
        if status == "downloading":
            downloaded = data.get("downloaded_bytes") or 0
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            info = data.get("info_dict") or {}
            is_audio_only = info.get("acodec") != "none" and info.get("vcodec") == "none"
            stream_percent = 100 * downloaded / total if total else 0.0
            percent = 55 + stream_percent * 0.35 if is_audio_only else stream_percent * 0.55
            max_percent = max(max_percent, min(percent, 90.0))
            _set_job(
                job_id,
                stage="正在下载音频" if is_audio_only else "正在下载视频",
                percent=round(max_percent, 1),
                speed=data.get("speed"),
                eta=data.get("eta"),
                downloaded=downloaded,
                total=total,
            )
        elif status == "finished":
            max_percent = max(max_percent, 92.0)
            _set_job(job_id, stage="正在合并音视频", percent=max_percent, eta=0)

    def postprocessor_hook(data: dict[str, Any]) -> None:
        if data.get("status") == "finished":
            filepath = (data.get("info_dict") or {}).get("filepath")
            if filepath:
                final_paths.append(filepath)
            _set_job(job_id, stage="正在完成文件", percent=96.0)

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    escaped_home = str(destination).replace("%", "%%")
    compat_options: dict[str, Any] = {}
    if result.get("platform") == "bilibili":
        compat_options["http_headers"] = BILIBILI_COMPAT_HEADERS
    download_url = str(video.get("url") or "")
    if page > 1:
        separator = "&" if "?" in download_url else "?"
        download_url = f"{download_url}{separator}p={page}"
    temp_template = f".clipfetch-{job_id}-%(id)s.%(ext)s"
    options = ytdlp_options(
        skip_download=False,
        format=_format_selector(height),
        merge_output_format="mp4",
        ffmpeg_location=ffmpeg,
        nooverwrites=False,
        continuedl=True,
        progress_hooks=[progress_hook],
        postprocessor_hooks=[postprocessor_hook],
        paths={"home": escaped_home},
        outtmpl={"default": temp_template},
        **compat_options,
    )
    _set_job(job_id, stage="正在获取视频流")
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(download_url, download=True)
        info = ydl.sanitize_info(info)
        if not final_paths:
            requested = (info or {}).get("requested_downloads") or []
            if requested and requested[0].get("filepath"):
                final_paths.append(requested[0]["filepath"])
    if not final_paths:
        raise MediaValidationError("下载未生成视频文件，请稍后重试。")
    temp_path = Path(final_paths[-1])
    _validate_video_output(temp_path)
    final_name = safe_filename(
        f"{result.get('title') or '视频'} [{result.get('content_id') or 'video'}] {quality}"
    ) + temp_path.suffix
    with LOCK:
        final_path = _unique_path(destination / final_name)
        os.replace(temp_path, final_path)
    _set_job(job_id, output_path=str(final_path))


def _select_bilibili_format(video: dict[str, Any], quality: str, page: int) -> dict[str, Any]:
    qualities = video.get("qualities") or []
    selected = next((item for item in qualities if str(item.get("value")) == quality), None)
    if selected is None:
        selected = qualities[0] if qualities else None
    if not selected:
        raise MediaValidationError("没有找到所选清晰度的 B 站媒体流。")
    if page > 1 and selected.get("pages"):
        page_data = next((item for item in selected["pages"] if int(item.get("index", 0)) == page), None)
        if page_data:
            return page_data
    return selected


def _run_ffmpeg_merge(job_id: str, video_path: Path, audio_path: Path, output_path: Path) -> Path:
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    temporary = output_path.with_name(f".clipfetch-merge-{uuid4().hex[:10]}.mp4")
    _register_temp(job_id, temporary)
    command = [
        ffmpeg,
        "-y",
        "-v",
        "error",
        "-i",
        str(video_path),
        "-i",
        str(audio_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c",
        "copy",
        "-movflags",
        "+faststart",
        str(temporary),
    ]
    process = subprocess.Popen(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    with LOCK:
        if job_id in JOBS:
            JOBS[job_id]["_process"] = process
    try:
        while process.poll() is None:
            _check_cancelled(job_id)
            _set_job(job_id, stage="正在合并音视频", percent=95.0)
            time.sleep(0.12)
        if process.returncode != 0:
            raise MediaValidationError("音视频合并失败，请稍后重试。")
        with LOCK:
            final_path = _unique_path(output_path)
            os.replace(temporary, final_path)
        _unregister_temp(job_id, temporary)
        return final_path
    except Exception:
        if process.poll() is None:
            process.terminate()
        temporary.unlink(missing_ok=True)
        _unregister_temp(job_id, temporary)
        raise
    finally:
        with LOCK:
            if job_id in JOBS:
                JOBS[job_id].pop("_process", None)


def _download_bilibili_direct(
    job_id: str,
    result: dict[str, Any],
    quality: str,
    destination: Path,
    page: int,
) -> None:
    selected = _select_bilibili_format(result["video"], quality, page)
    headers = BILIBILI_COMPAT_HEADERS
    label = safe_filename(str(selected.get("label") or quality))
    base_name = safe_filename(
        f"{result.get('title') or 'B站视频'} [{result.get('content_id') or 'video'}] {label}"
    )
    video_url = selected.get("video_url")
    if not video_url:
        raise RefreshRequired("B 站视频地址已失效，需要重新解析。")
    video_target = destination / f".clipfetch-video-{job_id}"
    _set_job(job_id, stage="正在下载视频流", percent=0.0)
    try:
        video_path = _stream_to_file(
            job_id,
            str(video_url),
            video_target,
            headers,
            item_progress_range=(0.0, 62.0),
            expected_kind="video",
            deep_validate=True,
        )
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code in {403, 404, 410}:
            raise RefreshRequired("B 站签名视频流已过期。") from exc
        raise
    audio_url = selected.get("audio_url")
    if audio_url:
        audio_target = destination / f".clipfetch-audio-{job_id}"
        _set_job(job_id, stage="正在下载音频流", percent=62.0)
        try:
            audio_path = _stream_to_file(
                job_id,
                str(audio_url),
                audio_target,
                headers,
                item_progress_range=(62.0, 90.0),
                expected_kind="audio",
                deep_validate=False,
            )
        except requests.HTTPError as exc:
            video_path.unlink(missing_ok=True)
            if exc.response is not None and exc.response.status_code in {403, 404, 410}:
                raise RefreshRequired("B 站签名音频流已过期。") from exc
            raise
        final_path = _run_ffmpeg_merge(job_id, video_path, audio_path, destination / f"{base_name}.mp4")
        video_path.unlink(missing_ok=True)
        audio_path.unlink(missing_ok=True)
    else:
        final_path = _unique_path(destination / f"{base_name}{video_path.suffix}")
        os.replace(video_path, final_path)
    _set_job(job_id, output_path=str(final_path))

def _download_images(job_id: str, result: dict[str, Any], destination: Path) -> None:
    all_images = result.get("images") or []
    with LOCK:
        job = JOBS.get(job_id) or {}
        indices = list(job.get("selected_image_indices") or range(len(all_images)))
        completed = {int(index) for index in job.get("completed_items") or []}
    folder = destination / safe_filename(
        f"{result.get('title') or '图集'} [{result.get('content_id') or result_id_fallback(result)}]"
    )
    folder.mkdir(parents=True, exist_ok=True)
    headers = {
        "User-Agent": DESKTOP_UA,
        "Referer": "https://www.bilibili.com/"
        if result.get("platform") == "bilibili"
        else "https://www.douyin.com/",
    }
    _set_job(job_id, output_path=str(folder))
    total_items = len(indices)
    for position, index in enumerate(indices):
        if index in completed:
            continue
        _check_cancelled(job_id)
        start = position / total_items * 100
        end = (position + 1) / total_items * 100
        _set_job(
            job_id,
            stage=f"正在保存第 {position + 1}/{total_items} 张",
            percent=round(start, 1),
            downloaded_items=len(completed),
        )
        target = folder / f"{index + 1:02d}"
        try:
            _stream_to_file(
                job_id,
                all_images[index]["url"],
                target,
                headers,
                item_progress_range=(start, end),
                expected_kind="image",
                deep_validate=True,
            )
        except Exception as exc:
            with LOCK:
                current = JOBS.get(job_id)
                if current is not None:
                    failed = list(current.get("failed_items") or [])
                    failed.append({"index": index, "error": str(exc)[:200]})
                    current["failed_items"] = failed
            raise
        completed.add(index)
        _set_job(job_id, completed_items=sorted(completed), downloaded_items=len(completed))


def result_id_fallback(result: dict[str, Any]) -> str:
    return str(result.get("content_id") or "images")


def shutdown_downloads(force: bool = False, timeout: float = 4.0) -> None:
    with LOCK:
        active_ids = [job_id for job_id, job in JOBS.items() if job.get("status") in ACTIVE_STATUSES]
    for job_id in active_ids:
        event = _job_cancel_event(job_id)
        if event:
            event.set()
        with LOCK:
            process = (JOBS.get(job_id) or {}).get("_process")
        if force and process is not None and process.poll() is None:
            with contextlib.suppress(OSError):
                process.terminate()
    deadline = time.monotonic() + (0 if force else timeout)
    while time.monotonic() < deadline and active_job_count():
        time.sleep(0.1)
    for job_id in active_ids:
        _cleanup_job_temps(job_id)
    EXECUTOR.shutdown(wait=False, cancel_futures=True)
    _persist_jobs()
