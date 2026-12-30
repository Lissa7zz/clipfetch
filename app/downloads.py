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

from .extractors import BILIBILI_COMPAT_HEADERS, DESKTOP_UA, MOBILE_UA, ytdlp_options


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
ACTIVE_STATUSES = {"queued", "running"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}
VIDEO_EXTENSIONS = {".mp4", ".mov"}
MIN_MEDIA_BYTES = {"image": 32, "video": 1024}


class JobCancelled(RuntimeError):
    pass


class MediaValidationError(RuntimeError):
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
    # Windows reserves CON, NUL, COM1... even when an extension follows.
    if cleaned.split(".", 1)[0].strip().upper() in RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned[:limit].rstrip(" .") or fallback


def _sniff_media(data: bytes) -> tuple[str, str] | None:
    """Identify common image/video containers from their leading bytes."""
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
        if brand.startswith(b"qt"):
            return "video", ".mov"
        return "video", ".mp4"
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return "video", ".webm"
    return None


def _content_type_allowed(content_type: str, expected_kind: str) -> bool:
    content_type = content_type.lower()
    if not content_type:
        return True
    if expected_kind == "image":
        return content_type.startswith("image/") or "octet-stream" in content_type
    return content_type.startswith(("video/", "application/mp4")) or "octet-stream" in content_type


def _validate_media_file(path: Path, expected_kind: str, total: int | None, downloaded: int) -> str:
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
    allowed = IMAGE_EXTENSIONS if expected_kind == "image" else VIDEO_EXTENSIONS
    if extension not in allowed:
        raise MediaValidationError("服务器返回了暂不支持的媒体格式，本次未保存该文件。")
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
        for existing in JOBS.values():
            if (
                existing.get("result_id") == result_id
                and existing.get("mode") == mode
                and existing.get("status") in ACTIVE_STATUSES
            ):
                raise ValueError("这个作品已经在下载队列中，请等待当前任务完成。")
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


def active_job_count() -> int:
    with LOCK:
        return sum(1 for job in JOBS.values() if job.get("status") in ACTIVE_STATUSES)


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
    expected_kind: str | None = None,
) -> Path:
    if expected_kind is None:
        expected_kind = "video" if target.suffix.lower() in VIDEO_EXTENSIONS else "image"
    # Per-job temp names avoid two concurrent downloads writing the same .part.
    temporary = target.with_name(f".{target.name}.{uuid4().hex[:8]}.part")
    downloaded = 0
    total: int | None = None
    try:
        with requests.get(url, headers=headers, stream=True, timeout=(20, 120)) as response:
            response.raise_for_status()
            content_type = response.headers.get("content-type", "")
            if not _content_type_allowed(content_type, expected_kind):
                raise MediaValidationError("服务器返回的不是可下载的媒体文件，链接可能已失效，请重新解析。")
            try:
                total = int(response.headers.get("content-length") or 0) or None
            except (TypeError, ValueError):
                total = None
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
        extension = _validate_media_file(temporary, expected_kind, total, downloaded)
        final_target = target.with_suffix(extension)
        with LOCK:
            final_target = _unique_path(final_target)
            os.replace(temporary, final_target)
        return final_target
    except Exception:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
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
        raise RuntimeError("没有找到可下载的视频地址。")
    filename = safe_filename(result.get("title") or "抖音视频") + ".mp4"
    target = destination / filename
    _set_job(job_id, stage="正在下载视频")
    final_path = _stream_to_file(
        job_id,
        selected["url"],
        target,
        headers={"User-Agent": MOBILE_UA, "Referer": "https://www.douyin.com/"},
        expected_kind="video",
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
    compat_options: dict[str, Any] = {}
    if result.get("platform") == "bilibili":
        compat_options["http_headers"] = BILIBILI_COMPAT_HEADERS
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
        **compat_options,
    )
    _set_job(job_id, stage="正在获取视频流")
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(video["url"], download=True)
        info = ydl.sanitize_info(info)
        if not final_paths:
            requested = (info or {}).get("requested_downloads") or []
            if requested and requested[0].get("filepath"):
                final_paths.append(requested[0]["filepath"])
    if not final_paths:
        raise MediaValidationError("下载未生成视频文件，请稍后重试。")
    final_path = Path(final_paths[-1])
    _validate_video_output(final_path)
    _set_job(job_id, output_path=str(final_path))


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
            expected_kind="image",
        )
        _set_job(job_id, downloaded_items=index + 1)


def result_id_fallback(result: dict[str, Any]) -> str:
    return result.get("content_id") or "images"
