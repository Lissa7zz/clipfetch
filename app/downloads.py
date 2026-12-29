from __future__ import annotations

import copy
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import uuid4

import imageio_ffmpeg
import requests
from yt_dlp import YoutubeDL

from .extractors import DESKTOP_UA, MOBILE_UA, ytdlp_options


RESULTS: dict[str, dict[str, Any]] = {}
JOBS: dict[str, dict[str, Any]] = {}
LOCK = threading.RLock()
EXECUTOR = ThreadPoolExecutor(max_workers=3, thread_name_prefix="download")
INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class JobCancelled(RuntimeError):
    pass


def default_save_dir() -> str:
    downloads = Path.home() / "Downloads"
    return str(downloads / "净取")


def store_result(result: dict[str, Any]) -> str:
    result_id = uuid4().hex
    with LOCK:
        RESULTS[result_id] = result
        # Keep this lightweight in-memory cache bounded for long-running sessions.
        if len(RESULTS) > 80:
            oldest = next(iter(RESULTS))
            RESULTS.pop(oldest, None)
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
    if cleaned.upper() in RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned[:limit].rstrip(" .") or fallback


def _url_extension(url: str, content_type: str | None = None) -> str:
    content_type = (content_type or "").lower()
    mapping = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "image/avif": ".avif",
    }
    for mime, ext in mapping.items():
        if mime in content_type:
            return ext
    path = url.split("?", 1)[0].lower()
    for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"):
        if path.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    return ".jpg"


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for index in range(1, 10_000):
        candidate = path.with_name(f"{path.stem} ({index}){path.suffix}")
        if not candidate.exists():
            return candidate
    return path.with_name(f"{path.stem} ({uuid4().hex[:6]}){path.suffix}")


def _set_job(job_id: str, **fields: Any) -> None:
    with LOCK:
        job = JOBS.get(job_id)
        if job:
            job.update(fields)
            job["updated_at"] = time.time()


def create_job(result_id: str, mode: str, quality: str, save_dir: str) -> str:
    result = get_result(result_id)
    if not result:
        raise ValueError("解析结果已经过期，请重新解析链接。")
    if mode not in {"video", "images"}:
        raise ValueError("不支持的下载类型。")
    if mode == "video" and not result.get("video"):
        raise ValueError("这个作品没有可下载的视频。")
    if mode == "images" and not result.get("images"):
        raise ValueError("这个作品没有可下载的图片。")
    destination = Path(save_dir).expanduser()
    try:
        destination.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError("保存目录不可用，请换一个文件夹。") from exc
    if not destination.is_dir():
        raise ValueError("保存位置不是文件夹。")

    job_id = uuid4().hex
    total_images = len(result.get("images") or [])
    job = {
        "id": job_id,
        "result_id": result_id,
        "title": result.get("title") or "未命名作品",
        "platform": result.get("platform"),
        "mode": mode,
        "status": "queued",
        "stage": "等待开始",
        "percent": 0.0,
        "speed": None,
        "eta": None,
        "downloaded": 0,
        "total": None,
        "downloaded_items": 0,
        "total_items": total_images if mode == "images" else 1,
        "output_path": str(destination),
        "error": None,
        "created_at": time.time(),
        "updated_at": time.time(),
    }
    with LOCK:
        JOBS[job_id] = job
    EXECUTOR.submit(_run_job, job_id, result, mode, quality, destination)
    return job_id


def get_job(job_id: str) -> dict[str, Any] | None:
    with LOCK:
        job = JOBS.get(job_id)
        return copy.deepcopy(job) if job else None


def list_jobs() -> list[dict[str, Any]]:
    with LOCK:
        values = [copy.deepcopy(job) for job in JOBS.values()]
    return sorted(values, key=lambda item: item["created_at"], reverse=True)[:30]


def _run_job(
    job_id: str,
    result: dict[str, Any],
    mode: str,
    quality: str,
    destination: Path,
) -> None:
    try:
        _set_job(job_id, status="running", stage="正在准备")
        if mode == "video":
            if (result.get("video") or {}).get("source") == "direct":
                _download_direct_video(job_id, result, quality, destination)
            else:
                _download_ytdlp(job_id, result, quality, destination)
        else:
            _download_images(job_id, result, destination)
        _set_job(job_id, status="completed", stage="已完成", percent=100.0, eta=0)
    except JobCancelled:
        _set_job(job_id, status="cancelled", stage="已取消")
    except Exception as exc:
        message = str(exc).strip() or "下载失败，请稍后重试。"
        _set_job(job_id, status="failed", stage="下载失败", error=message)


def _stream_to_file(
    job_id: str,
    url: str,
    target: Path,
    headers: dict[str, str],
    item_progress_range: tuple[float, float] | None = None,
) -> Path:
    target = _unique_path(target)
    temporary = target.with_suffix(target.suffix + ".part")
    with requests.get(url, headers=headers, stream=True, timeout=(20, 120)) as response:
        response.raise_for_status()
        extension = _url_extension(url, response.headers.get("content-type"))
        if target.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".mp4", ".mov"}:
            target = _unique_path(target.with_suffix(extension))
            temporary = target.with_suffix(target.suffix + ".part")
        total = int(response.headers.get("content-length") or 0) or None
        downloaded = 0
        started = time.monotonic()
        last_update = 0.0
        with temporary.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=256 * 1024):
                if not chunk:
                    continue
                handle.write(chunk)
                downloaded += len(chunk)
                now = time.monotonic()
                if now - last_update >= 0.18:
                    elapsed = max(now - started, 0.05)
                    speed = downloaded / elapsed
                    raw_percent = (downloaded / total * 100) if total else 0.0
                    if item_progress_range:
                        start, end = item_progress_range
                        percent = start + (end - start) * raw_percent / 100
                    else:
                        percent = raw_percent
                    _set_job(
                        job_id,
                        percent=round(min(percent, 99.5), 1),
                        speed=round(speed),
                        eta=max(0, round(((total or downloaded) - downloaded) / max(speed, 1))),
                        downloaded=downloaded,
                        total=total,
                    )
                    last_update = now
    temporary.replace(target)
    return target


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
        raise RuntimeError("没有找到可下载的视频地址。")
    filename = safe_filename(result.get("title") or "抖音视频") + ".mp4"
    target = destination / filename
    _set_job(job_id, stage="正在下载视频")
    final_path = _stream_to_file(
        job_id,
        selected["url"],
        target,
        headers={"User-Agent": MOBILE_UA, "Referer": "https://www.douyin.com/"},
    )
    _set_job(job_id, output_path=str(final_path))


def _format_selector(height: int | None) -> str:
    if height:
        return (
            f"bestvideo[vcodec^=avc1][height<={height}]+bestaudio[ext=m4a]/"
            f"bestvideo[height<={height}]+bestaudio/"
            f"best[height<={height}][vcodec^=avc1]/best[height<={height}]/best"
        )
    return (
        "bestvideo[vcodec^=avc1]+bestaudio[ext=m4a]/"
        "bestvideo+bestaudio/best[vcodec^=avc1]/best"
    )


def _download_ytdlp(
    job_id: str,
    result: dict[str, Any],
    quality: str,
    destination: Path,
) -> None:
    video = result["video"]
    height = int(quality) if quality.isdigit() else None
    final_paths: list[str] = []

    def progress_hook(data: dict[str, Any]) -> None:
        status = data.get("status")
        if status == "downloading":
            downloaded = data.get("downloaded_bytes") or 0
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            percent = data.get("_percent_str", "0%").strip().replace("%", "")
            try:
                parsed_percent = float(percent)
            except ValueError:
                parsed_percent = (downloaded / total * 100) if total else 0.0
            _set_job(
                job_id,
                stage="正在下载视频",
                percent=round(min(parsed_percent * 0.94, 94.0), 1),
                speed=data.get("speed"),
                eta=data.get("eta"),
                downloaded=downloaded,
                total=total,
            )
        elif status == "finished":
            _set_job(job_id, stage="正在合并音视频", percent=96.0, eta=0)

    def postprocessor_hook(data: dict[str, Any]) -> None:
        if data.get("status") == "finished":
            filepath = (data.get("info_dict") or {}).get("filepath")
            if filepath:
                final_paths.append(filepath)
            _set_job(job_id, stage="正在完成文件", percent=98.0)

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    escaped_home = str(destination).replace("%", "%%")
    options = ytdlp_options(
        skip_download=False,
        format=_format_selector(height),
        merge_output_format="mp4",
        ffmpeg_location=ffmpeg,
        nooverwrites=True,
        continuedl=True,
        progress_hooks=[progress_hook],
        postprocessor_hooks=[postprocessor_hook],
        paths={"home": escaped_home},
        outtmpl={"default": "%(title).72B [%(id)s].%(ext)s"},
    )
    _set_job(job_id, stage="正在获取视频流")
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(video["url"], download=True)
        info = ydl.sanitize_info(info)
        if not final_paths:
            requested = (info or {}).get("requested_downloads") or []
            if requested and requested[0].get("filepath"):
                final_paths.append(requested[0]["filepath"])
    if final_paths:
        _set_job(job_id, output_path=final_paths[-1])


def _download_images(job_id: str, result: dict[str, Any], destination: Path) -> None:
    images = result.get("images") or []
    folder = destination / safe_filename(
        f"{result.get('title') or '图集'} [{result.get('content_id') or result_id_fallback(result)}]"
    )
    folder.mkdir(parents=True, exist_ok=True)
    headers = {
        "User-Agent": DESKTOP_UA,
        "Referer": "https://www.bilibili.com/" if result.get("platform") == "bilibili" else "https://www.douyin.com/",
    }
    _set_job(job_id, output_path=str(folder))
    for index, image in enumerate(images):
        start = index / len(images) * 100
        end = (index + 1) / len(images) * 100
        _set_job(
            job_id,
            stage=f"正在保存第 {index + 1}/{len(images)} 张",
            percent=round(start, 1),
            downloaded_items=index,
        )
        target = folder / f"{index + 1:02d}"
        _stream_to_file(
            job_id,
            image["url"],
            target,
            headers=headers,
            item_progress_range=(start, end),
        )
        _set_job(job_id, downloaded_items=index + 1)


def result_id_fallback(result: dict[str, Any]) -> str:
    return result.get("content_id") or "images"
