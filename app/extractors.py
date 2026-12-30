from __future__ import annotations

import html
import json
import logging
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import requests
from yt_dlp import YoutubeDL

from .runtime import log_event
from .state import get_setting

DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
    "MicroMessenger/8.0.47"
)

URL_RE = re.compile(
    r"(?:https?://[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?::\d+)?/|"
    r"(?:(?:www|v|m)\.)?(?:douyin\.com|bilibili\.com|b23\.tv)/)"
    r"[A-Za-z0-9\-._~:/?#@!$&*+,;=%]*"
)
URL_TRAILING_PUNCTUATION = ".,;!?)]}，。；！？）】」』》”’"
BILIBILI_COMPAT_UA = "Wget/1.21"
BILIBILI_COMPAT_HEADERS = {"User-Agent": BILIBILI_COMPAT_UA}
BILIBILI_RISK_MARKERS = ("http error 412", "precondition failed", "risk control", "风控")
DOUYIN_ID_RE = re.compile(r"/(?:video|note|slides)/(\d+)")
DOUYIN_MODAL_RE = re.compile(r"(?:[?&](?:modal_id|aweme_id)=)(\d+)")
BILIBILI_ID_RE = re.compile(r"(BV[0-9A-Za-z]{10})")
BILIBILI_OPUS_RE = re.compile(r"(?:bilibili\.com/opus/|t\.bilibili\.com/)(\d+)")


class ExtractError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        code: str = "extract_failed",
        detail: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.detail = detail


@dataclass
class ParsedLink:
    url: str
    platform: str
    content_id: str


def extract_first_url(text: str) -> str:
    match = URL_RE.search(text or "")
    if not match:
        raise ExtractError("没有找到有效链接，请粘贴完整分享文案或网址。")
    url = html.unescape(match.group(0)).rstrip(URL_TRAILING_PUNCTUATION)
    if not re.match(r"https?://", url, flags=re.IGNORECASE):
        url = "https://" + url
    return url


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def _is_douyin(url: str) -> bool:
    host = _host(url)
    return host in {"douyin.com", "iesdouyin.com"} or host.endswith(
        (".douyin.com", ".iesdouyin.com")
    )


def _is_bilibili(url: str) -> bool:
    host = _host(url)
    return host in {"bilibili.com", "b23.tv"} or host.endswith(
        (".bilibili.com", ".b23.tv")
    )


def _resolve_short_url(url: str) -> str:
    host = _host(url)
    if host in {"b23.tv", "www.b23.tv"} or host == "v.douyin.com" or host.endswith(".v.douyin.com"):
        response = requests.get(
            url,
            headers={"User-Agent": MOBILE_UA if _is_douyin(url) else DESKTOP_UA},
            timeout=18,
            allow_redirects=True,
            stream=True,
        )
        try:
            response.raise_for_status()
            return response.url
        finally:
            response.close()
    return url


def parse_link(text: str) -> ParsedLink:
    original = extract_first_url(text)
    try:
        resolved = _resolve_short_url(original)
    except requests.RequestException as exc:
        raise ExtractError("短链接暂时无法打开，请检查网络或改用完整作品链接。") from exc

    if _is_douyin(resolved):
        match = DOUYIN_ID_RE.search(resolved) or DOUYIN_MODAL_RE.search(resolved)
        if not match:
            raise ExtractError(
                "链接已打开，但没有识别到抖音作品编号。请使用具体作品分享链接，不要使用主页或搜索页。",
                code="invalid_target",
            )
        return ParsedLink(resolved, "douyin", match.group(1))

    if _is_bilibili(resolved):
        opus = BILIBILI_OPUS_RE.search(resolved)
        if opus:
            return ParsedLink(resolved, "bilibili", f"opus:{opus.group(1)}")
        video = BILIBILI_ID_RE.search(resolved)
        if video:
            return ParsedLink(resolved, "bilibili", video.group(1))
        raise ExtractError(
            "链接没有指向具体的 B 站视频或图文作品。请使用 /video/BV…、/opus/… 或作品短链接。",
            code="invalid_target",
        )

    raise ExtractError("目前支持抖音和哔哩哔哩公开链接，请检查链接是否来自这两个平台。")


class _QuietLogger:
    def debug(self, message: str) -> None:
        if message and not str(message).startswith("[debug] "):
            log_event(logging.DEBUG, "yt-dlp: %s", message)

    def warning(self, message: str) -> None:
        log_event(logging.WARNING, "yt-dlp: %s", message)

    def error(self, message: str) -> None:
        log_event(logging.ERROR, "yt-dlp: %s", message)


def ytdlp_options(**extra: Any) -> dict[str, Any]:
    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "socket_timeout": 25,
        "retries": 3,
        "windowsfilenames": True,
        "logger": _QuietLogger(),
    }
    cookie_file = get_setting("cookie_file")
    if cookie_file:
        path = cookie_file if isinstance(cookie_file, str) else str(cookie_file)
        try:
            from pathlib import Path

            if Path(path).is_file():
                options["cookiefile"] = path
        except OSError:
            pass
    options.update(extra)
    return options


def _first_video_info(info: dict[str, Any]) -> dict[str, Any]:
    if info.get("_type") == "playlist":
        entries = list(info.get("entries") or [])
        if entries:
            first = entries[0]
            if first.get("_type") == "playlist":
                return _first_video_info(first)
            return first
    return info


def _is_bilibili_risk_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return any(marker in message for marker in BILIBILI_RISK_MARKERS)


def _run_ytdlp_extract(url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    extra: dict[str, Any] = {"noplaylist": False}
    if headers:
        extra["http_headers"] = headers
    with YoutubeDL(ytdlp_options(**extra)) as ydl:
        return ydl.extract_info(url, download=False)


def _ytdlp_error_message(exc: Exception) -> str:
    lowered = str(exc).lower()
    if _is_bilibili_risk_error(exc):
        return "哔哩哔哩暂时限制了当前网络的访问（HTTP 412 风控），请稍后重试或切换网络。"
    if "login" in lowered or "cookie" in lowered:
        return "该内容需要登录或已限制公开访问，暂时无法解析。"
    if "geo" in lowered or "region" in lowered:
        return "该内容存在地区限制，当前网络无法解析。"
    if "deleted" in lowered or "unavailable" in lowered:
        return "作品可能已删除、设为私密或暂时不可用。"
    return "平台没有返回可下载内容，请稍后重试或换用完整作品链接。"


def _ytdlp_error_code(exc: Exception) -> str:
    lowered = str(exc).lower()
    if _is_bilibili_risk_error(exc):
        return "bilibili_risk"
    if "login" in lowered or "cookie" in lowered:
        return "login_required"
    if "geo" in lowered or "region" in lowered:
        return "region_restricted"
    if "deleted" in lowered or "unavailable" in lowered:
        return "unavailable"
    return "extract_failed"


def _extract_with_ytdlp(url: str) -> dict[str, Any]:
    try:
        info = _run_ytdlp_extract(url)
    except Exception as exc:
        if _is_bilibili(url) and _is_bilibili_risk_error(exc):
            try:
                info = _run_ytdlp_extract(url, BILIBILI_COMPAT_HEADERS)
            except Exception as retry_exc:
                raise ExtractError(
                    _ytdlp_error_message(retry_exc),
                    code=_ytdlp_error_code(retry_exc),
                    detail=str(retry_exc),
                ) from retry_exc
        else:
            raise ExtractError(
                _ytdlp_error_message(exc),
                code=_ytdlp_error_code(exc),
                detail=str(exc),
            ) from exc
    if not info:
        raise ExtractError("没有解析到可下载内容。", code="empty_extract")
    return info


def _format_size(fmt: dict[str, Any]) -> int | None:
    for key in ("filesize", "filesize_approx"):
        value = fmt.get(key)
        if isinstance(value, (int, float)) and value > 0:
            return int(value)
    return None


def _codec_name(value: Any) -> str:
    codec = str(value or "").lower()
    if codec.startswith("avc") or "h264" in codec:
        return "H.264"
    if codec.startswith(("hev", "hvc")) or "hevc" in codec:
        return "HEVC"
    if codec.startswith("av01") or "av1" in codec:
        return "AV1"
    if codec.startswith("vp9"):
        return "VP9"
    if codec:
        return codec.split(".", 1)[0].upper()
    return "未知"


def _resolution_label(width: Any, height: Any, fallback_height: int) -> str:
    if isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0:
        short_side, long_side = sorted((width, height))
        standard = {
            (360, 640): "360P",
            (480, 854): "480P",
            (540, 960): "540P",
            (720, 1280): "720P",
            (1080, 1920): "1080P",
            (1440, 2560): "1440P",
            (2160, 3840): "2160P",
        }
        if (short_side, long_side) in standard:
            return standard[(short_side, long_side)]
        if abs(width - 1920) <= 8 and 800 <= height <= 900:
            return f"1920×{height}"
        return f"{width}×{height}"
    return f"{fallback_height}P"


def _video_qualities(info: dict[str, Any]) -> list[dict[str, Any]]:
    formats = list(info.get("formats") or [])
    video_formats: dict[int, list[dict[str, Any]]] = {}
    for fmt in formats:
        height = fmt.get("height")
        if isinstance(height, int) and height > 0 and fmt.get("vcodec") != "none":
            video_formats.setdefault(height, []).append(fmt)
    audio_formats = [
        fmt
        for fmt in formats
        if fmt.get("acodec") not in (None, "none") and fmt.get("vcodec") == "none"
    ]
    audio_formats.sort(
        key=lambda fmt: (fmt.get("abr") or fmt.get("tbr") or 0, _format_size(fmt) or 0),
        reverse=True,
    )
    best_audio = audio_formats[0] if audio_formats else None
    qualities: list[dict[str, Any]] = []
    for height in sorted(video_formats, reverse=True):
        candidates = video_formats[height]
        candidates.sort(
            key=lambda fmt: (fmt.get("tbr") or fmt.get("vbr") or 0, _format_size(fmt) or 0),
            reverse=True,
        )
        fmt = candidates[0]
        needs_audio = fmt.get("acodec") == "none"
        audio_url = None
        size = _format_size(fmt)
        if needs_audio and best_audio:
            audio_url = best_audio.get("url")
            audio_size = _format_size(best_audio)
            if size and audio_size:
                size += audio_size
        video_url = fmt.get("url")
        quality = {
            "value": str(height),
            "label": _resolution_label(fmt.get("width"), height, height),
            "height": height,
            "width": fmt.get("width"),
            "codec": _codec_name(fmt.get("vcodec")),
            "fps": round(float(fmt.get("fps")), 2) if fmt.get("fps") else None,
            "size": size,
            "has_audio": not needs_audio or bool(best_audio),
            "video_url": video_url,
            "audio_url": audio_url,
        }
        qualities.append(quality)
    if not qualities:
        return [{"value": "best", "label": "最佳画质", "height": None}]
    return qualities


def _ytdlp_result(url: str, platform: str) -> dict[str, Any]:
    raw_info = _extract_with_ytdlp(url)
    entries = [entry for entry in (raw_info.get("entries") or []) if isinstance(entry, dict)]
    pages: list[dict[str, Any]] = []
    if raw_info.get("_type") == "playlist" and entries:
        pages = [
            {
                "index": index + 1,
                "title": entry.get("title") or f"P{index + 1}",
                "id": entry.get("id"),
                "duration": entry.get("duration"),
            }
            for index, entry in enumerate(entries)
        ]
        requested_page = int((parse_qs(urlparse(url).query).get("p") or ["1"])[0] or 1)
        requested_page = max(1, min(requested_page, len(entries)))
        info = entries[requested_page - 1]
    else:
        requested_page = 1
        info = _first_video_info(raw_info)
    webpage_url = info.get("webpage_url") or url
    duration = info.get("duration")
    qualities = _video_qualities(info)
    source = (
        "bilibili-direct"
        if platform == "bilibili" and any(item.get("video_url") for item in qualities)
        else "yt-dlp"
    )
    content_id = str(info.get("id") or "")
    if platform == "bilibili":
        bv_match = BILIBILI_ID_RE.search(webpage_url) or BILIBILI_ID_RE.search(content_id)
        if bv_match:
            content_id = bv_match.group(1) if bv_match.lastindex else bv_match.group(0)
    return {
        "platform": platform,
        "kind": "video",
        "title": info.get("title") or info.get("id") or "未命名视频",
        "author": info.get("uploader") or info.get("channel") or "",
        "thumbnail": _clean_image_url(info.get("thumbnail")),
        "source_url": url,
        "content_id": content_id,
        "duration": round(float(duration), 1) if duration else None,
        "video": {
            "source": source,
            "url": webpage_url,
            "qualities": qualities,
            "pages": pages,
            "selected_page": requested_page,
        },
        "images": [],
    }


def _bilibili_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": DESKTOP_UA,
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": "https://www.bilibili.com/",
        }
    )
    try:
        response = session.get("https://www.bilibili.com/", timeout=12, stream=True)
        response.close()
    except requests.RequestException:
        pass
    return session


def _bilibili_api_json(
    session: requests.Session,
    endpoint: str,
    params: dict[str, Any],
    referer: str,
) -> dict[str, Any]:
    response = session.get(
        f"https://api.bilibili.com{endpoint}",
        params=params,
        headers={"Referer": referer},
        timeout=22,
    )
    response.raise_for_status()
    payload = response.json()
    code = payload.get("code")
    if code in {-352, -412, -509, 412}:
        raise ExtractError(
            "B 站接口暂时触发风控或限流，请稍后重试或切换网络。",
            code="bilibili_risk",
            detail=f"code={code}",
        )
    if code == -404:
        raise ExtractError("B 站作品不存在或已被删除。", code="unavailable")
    if code in {-403, -10403}:
        raise ExtractError("该 B 站内容存在地区或账号权限限制。", code="region_restricted")
    if code != 0:
        raise ExtractError(
            "B 站公开接口没有返回可用的作品数据。",
            code="bilibili_api_error",
            detail=f"code={code} message={payload.get('message')}",
        )
    return payload


def _api_play_url(item: dict[str, Any]) -> str | None:
    for key in ("baseUrl", "base_url", "url"):
        value = _clean_image_url(item.get(key))
        if value:
            return value
    for key in ("backupUrl", "backup_url"):
        values = item.get(key) or []
        for value in values:
            cleaned = _clean_image_url(value)
            if cleaned:
                return cleaned
    return None


def _bilibili_api_qualities(
    play_data: dict[str, Any],
    duration: float | None,
) -> list[dict[str, Any]]:
    dash = play_data.get("dash") or {}
    videos = list(dash.get("video") or [])
    audios = list(dash.get("audio") or [])
    audios.sort(key=lambda item: int(item.get("bandwidth") or 0), reverse=True)
    audio_url = _api_play_url(audios[0]) if audios else None
    grouped: dict[int, list[dict[str, Any]]] = {}
    for item in videos:
        height = item.get("height")
        if isinstance(height, int) and height > 0:
            grouped.setdefault(height, []).append(item)
    qualities: list[dict[str, Any]] = []
    for height in sorted(grouped, reverse=True):
        candidates = grouped[height]
        candidates.sort(key=lambda item: int(item.get("bandwidth") or 0), reverse=True)
        item = candidates[0]
        video_url = _api_play_url(item)
        if not video_url:
            continue
        bandwidth = int(item.get("bandwidth") or 0)
        size = round(bandwidth * duration / 8) if bandwidth and duration else None
        fps_value = item.get("frameRate") or item.get("frame_rate")
        try:
            fps = round(float(str(fps_value).rstrip("f")), 2)
        except (TypeError, ValueError):
            fps = None
        qualities.append(
            {
                "value": str(height),
                "label": _resolution_label(item.get("width"), height, height),
                "height": height,
                "width": item.get("width"),
                "codec": _codec_name(item.get("codecs") or item.get("codecid")),
                "fps": fps,
                "size": size,
                "has_audio": bool(audio_url),
                "video_url": video_url,
                "audio_url": audio_url,
            }
        )
    if not qualities:
        durl = play_data.get("durl") or []
        if durl and isinstance(durl[0], dict):
            url = _api_play_url(durl[0])
            if url:
                qualities.append(
                    {
                        "value": "best",
                        "label": "公开接口画质",
                        "height": None,
                        "width": None,
                        "codec": "未知",
                        "fps": None,
                        "size": durl[0].get("size"),
                        "has_audio": True,
                        "video_url": url,
                        "audio_url": None,
                    }
                )
    return qualities


def _bilibili_api_fallback(url: str) -> dict[str, Any]:
    match = BILIBILI_ID_RE.search(url)
    if not match:
        raise ExtractError("这不是具体的 B 站视频链接。", code="invalid_target")
    bvid = match.group(1)
    requested_page = int((parse_qs(urlparse(url).query).get("p") or ["1"])[0] or 1)
    requested_page = max(1, requested_page)
    session = _bilibili_session()
    view_payload = _bilibili_api_json(
        session,
        "/x/web-interface/view",
        {"bvid": bvid},
        f"https://www.bilibili.com/video/{bvid}/",
    )
    data = view_payload.get("data") or {}
    pages_raw = list(data.get("pages") or [])
    if not pages_raw:
        raise ExtractError("B 站没有返回分 P 信息。", code="bilibili_api_changed")
    requested_page = min(requested_page, len(pages_raw))
    page = pages_raw[requested_page - 1]
    cid = page.get("cid")
    if not cid:
        raise ExtractError("B 站没有返回可播放的分 P 标识。", code="bilibili_api_changed")
    play_payload = _bilibili_api_json(
        session,
        "/x/player/playurl",
        {
            "bvid": bvid,
            "cid": cid,
            "qn": 127,
            "fnval": 4048,
            "fourk": 1,
            "from_client": "BROWSER",
        },
        f"https://www.bilibili.com/video/{bvid}/?p={requested_page}",
    )
    play_data = play_payload.get("data") or {}
    duration = float(page.get("duration") or data.get("duration") or 0) or None
    qualities = _bilibili_api_qualities(play_data, duration)
    if not qualities:
        raise ExtractError(
            "B 站公开接口没有返回可下载的视频流，可能需要登录、会员权限或受到地区限制。",
            code="login_required",
        )
    pages = [
        {
            "index": index + 1,
            "title": entry.get("part") or f"P{index + 1}",
            "id": entry.get("cid"),
            "duration": entry.get("duration"),
        }
        for index, entry in enumerate(pages_raw)
    ]
    return {
        "platform": "bilibili",
        "kind": "video",
        "title": data.get("title") or f"B 站视频 {bvid}",
        "author": (data.get("owner") or {}).get("name") or "",
        "thumbnail": _clean_image_url(data.get("pic")),
        "source_url": url,
        "content_id": bvid,
        "duration": duration,
        "video": {
            "source": "bilibili-direct",
            "url": url,
            "qualities": qualities,
            "pages": pages,
            "selected_page": requested_page,
            "fallback": "bilibili-api",
        },
        "images": [],
    }


def _parse_bilibili_video(url: str) -> dict[str, Any]:
    try:
        return _ytdlp_result(url, "bilibili")
    except ExtractError as first_error:
        if first_error.code not in {"bilibili_risk", "extract_failed"}:
            raise
        try:
            return _bilibili_api_fallback(url)
        except ExtractError as fallback_error:
            log_event(
                logging.WARNING,
                "Bilibili API fallback failed after yt-dlp error. yt-dlp=%s; fallback=%s",
                first_error.detail or first_error,
                fallback_error.detail or fallback_error,
            )
            raise fallback_error from first_error


def _clean_image_url(url: str | None) -> str | None:
    if not url or not isinstance(url, str):
        return None
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http://"):
        return "https://" + url[7:]
    return url if url.startswith("https://") else None


def _dedupe_images(images: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for image in images:
        url = _clean_image_url(image.get("url"))
        if not url or url in seen:
            continue
        seen.add(url)
        result.append(
            {
                "url": url,
                "width": image.get("width"),
                "height": image.get("height"),
                "role": image.get("role") or "image",
            }
        )
    return result


def _walk_dicts(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_dicts(child)


def _pick_bili_images(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for item in items:
        major = (
            ((item.get("modules") or {}).get("module_dynamic") or {}).get("major")
            or {}
        )
        draw = major.get("draw") or {}
        for entry in draw.get("items") or []:
            found.append(
                {
                    "url": entry.get("src") or entry.get("url"),
                    "width": entry.get("width"),
                    "height": entry.get("height"),
                    "role": "dynamic_image",
                }
            )
        opus = major.get("opus") or {}
        for entry in opus.get("pics") or []:
            found.append(
                {
                    "url": entry.get("url") or entry.get("src"),
                    "width": entry.get("width"),
                    "height": entry.get("height"),
                    "role": "dynamic_image",
                }
            )
        article = major.get("article") or {}
        for url in article.get("covers") or []:
            found.append({"url": url, "role": "article_cover"})
    return _dedupe_images(found)


def _bili_archive(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    for item in items:
        major = (
            ((item.get("modules") or {}).get("module_dynamic") or {}).get("major")
            or {}
        )
        archive = major.get("archive") or major.get("pgc") or {}
        jump_url = archive.get("jump_url")
        if jump_url:
            if jump_url.startswith("//"):
                jump_url = "https:" + jump_url
            return {
                "url": jump_url,
                "title": archive.get("title"),
                "thumbnail": archive.get("cover"),
                "duration": _duration_text_seconds(archive.get("duration_text")),
            }
    return None


def _duration_text_seconds(value: Any) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    parts = value.split(":")
    try:
        numbers = [int(part) for part in parts]
    except ValueError:
        return None
    if len(numbers) == 2:
        return float(numbers[0] * 60 + numbers[1])
    if len(numbers) == 3:
        return float(numbers[0] * 3600 + numbers[1] * 60 + numbers[2])
    return None


def _parse_bilibili_opus(link: ParsedLink) -> dict[str, Any]:
    post_id = link.content_id.split(":", 1)[1]
    try:
        session = requests.Session()
        headers = {"User-Agent": DESKTOP_UA, "Accept-Language": "zh-CN,zh;q=0.9"}
        page_url = f"https://www.bilibili.com/opus/{post_id}"
        # An anonymous buvid cookie from the public page avoids routine risk-control
        # responses from the detail endpoint.
        session.get(page_url, headers=headers, timeout=20)
        response = session.get(
            "https://api.bilibili.com/x/polymer/web-dynamic/v1/detail",
            params={"id": post_id},
            headers={**headers, "Referer": page_url},
            timeout=20,
        )
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise ExtractError("哔哩哔哩图文页面暂时无法读取，请稍后重试。") from exc
    if payload.get("code") != 0:
        raise ExtractError("该图文可能已删除、设为私密或需要登录。", code="bilibili_unavailable")

    item = ((payload.get("data") or {}).get("item") or {})
    items = [item]
    if isinstance(item.get("orig"), dict):
        items.insert(0, item["orig"])
    images = _pick_bili_images(items)
    archive = _bili_archive(items)

    content_item = items[0]
    modules = content_item.get("modules") or {}
    author_module = modules.get("module_author") or {}
    dynamic_module = modules.get("module_dynamic") or {}
    major = dynamic_module.get("major") or {}
    article = major.get("article") or {}
    description = (dynamic_module.get("desc") or {}).get("text") if isinstance(
        dynamic_module.get("desc"), dict
    ) else dynamic_module.get("desc")
    if not description:
        description = article.get("desc")
    title = (archive or {}).get("title") or article.get("title") or (description or "").strip().splitlines()[0:1]
    if isinstance(title, list):
        title = title[0] if title else ""
    title = title or f"哔哩哔哩图文 {post_id}"
    author = author_module.get("name") or ""

    video = None
    thumbnail = (archive or {}).get("thumbnail") or (images[0]["url"] if images else None)
    duration = (archive or {}).get("duration")
    if archive and archive.get("url"):
        try:
            video_result = _parse_bilibili_video(archive["url"])
        except ExtractError:
            video_result = None
        if video_result:
            video = video_result["video"]
            title = video_result["title"] or title
            author = video_result["author"] or author
            duration = video_result["duration"] or duration
            thumbnail = video_result["thumbnail"] or thumbnail

    if not images and not video:
        raise ExtractError("这条动态里没有识别到可保存的视频或图片。")
    if not thumbnail and images:
        thumbnail = images[0]["url"]

    return {
        "platform": "bilibili",
        "kind": "mixed" if images and video else ("images" if images else "video"),
        "title": str(title),
        "author": author,
        "thumbnail": _clean_image_url(thumbnail),
        "source_url": link.url,
        "content_id": post_id,
        "duration": duration,
        "video": video,
        "images": images,
    }


def _douyin_router_data(html_text: str) -> dict[str, Any]:
    match = re.search(
        r"window\._ROUTER_DATA\s*=\s*(\{.*?\})\s*</script>",
        html_text,
        flags=re.DOTALL,
    )
    if not match:
        raise ExtractError("抖音分享页结构发生变化，暂时无法解析这条作品。")
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise ExtractError("抖音返回的数据不完整，请稍后重试。") from exc


def _douyin_item(router_data: dict[str, Any], content_id: str) -> dict[str, Any]:
    candidates: list[dict[str, Any]] = []
    filter_reason = None
    is_oversea = False
    for obj in _walk_dicts(router_data):
        if obj.get("filter_reason"):
            filter_reason = obj.get("filter_reason")
        if obj.get("is_oversea") is True:
            is_oversea = True
        item_list = obj.get("item_list")
        if isinstance(item_list, list):
            candidates.extend(x for x in item_list if isinstance(x, dict))
    for item in candidates:
        if str(item.get("aweme_id") or item.get("group_id_str") or "") == content_id:
            return item
    if is_oversea:
        raise ExtractError("该抖音作品在当前地区不可用。", code="region_restricted")
    reason_text = str(filter_reason or "").lower()
    if any(marker in reason_text for marker in ("risk", "verify", "rate", "limit")):
        raise ExtractError("抖音暂时限制了该分享页的访问，请稍后重试。", code="douyin_risk")
    if any(marker in reason_text for marker in ("private", "friend", "self")):
        raise ExtractError("该作品是私密或仅好友可见内容，公开链接无法读取。", code="private_content")
    if candidates:
        raise ExtractError(
            "分享页返回了其他推荐作品，但没有找到链接指定的作品；已拒绝下载无关内容。",
            code="target_mismatch",
        )
    raise ExtractError("作品可能已删除、设为私密，或分享链接已经失效。", code="unavailable")


def _first_url(value: Any) -> str | None:
    if isinstance(value, dict):
        for key in ("url_list", "urlList"):
            urls = value.get(key)
            if isinstance(urls, list):
                for url in urls:
                    cleaned = _clean_image_url(url)
                    if cleaned:
                        return cleaned
        for key in ("origin_url", "url", "src"):
            cleaned = _clean_image_url(value.get(key))
            if cleaned:
                return cleaned
    return _clean_image_url(value if isinstance(value, str) else None)


def _douyin_images(item: dict[str, Any]) -> list[dict[str, Any]]:
    raw = item.get("images") or item.get("image_infos") or []
    if isinstance(raw, dict):
        raw = raw.get("images") or raw.get("image_list") or [raw]
    images: list[dict[str, Any]] = []
    for image in raw if isinstance(raw, list) else []:
        if not isinstance(image, dict):
            cleaned = _clean_image_url(image if isinstance(image, str) else None)
            if cleaned:
                images.append({"url": cleaned})
            continue
        # Some image payloads wrap the real image inside "image_info".
        nested = image.get("image_info") if isinstance(image.get("image_info"), dict) else image
        url = _first_url(nested) or _first_url(image)
        if url:
            images.append(
                {
                    "url": url,
                    "width": nested.get("width") or image.get("width"),
                    "height": nested.get("height") or image.get("height"),
                    "role": "image",
                }
            )
    return _dedupe_images(images)


def _strip_douyin_watermark_endpoint(url: str) -> str:
    url = re.sub(r"(/aweme/v1/)playwm(?=/|\?)", r"\1play", url)
    url = re.sub(r"/playwm(?=/|\?)", "/play", url)
    return url


def _douyin_video_candidates(item: dict[str, Any]) -> list[dict[str, Any]]:
    video = item.get("video") or {}
    candidates: list[dict[str, Any]] = []
    bit_rates = video.get("bit_rate") or video.get("bitRateList") or []
    for index, entry in enumerate(bit_rates if isinstance(bit_rates, list) else []):
        if not isinstance(entry, dict):
            continue
        play_addr = entry.get("play_addr") or entry.get("playAddr") or entry
        url = _first_url(play_addr)
        if not url:
            continue
        candidates.append(
            {
                "value": str(index),
                "label": "",
                "url": _strip_douyin_watermark_endpoint(url),
                "width": play_addr.get("width") or entry.get("width"),
                "height": play_addr.get("height") or entry.get("height") or video.get("height"),
                "bitrate": entry.get("bit_rate") or entry.get("bitrate"),
            }
        )
    fallback = _first_url(video.get("play_addr") or video.get("playAddr"))
    if fallback:
        candidates.append(
            {
                "value": str(len(candidates)),
                "label": "",
                "url": _strip_douyin_watermark_endpoint(fallback),
                "width": video.get("width"),
                "height": video.get("height"),
                "bitrate": video.get("bit_rate"),
                "fallback": True,
            }
        )

    unique: list[dict[str, Any]] = []
    seen: set[str] = set()
    for candidate in sorted(
        candidates,
        key=lambda value: (
            int(value.get("height") or 0),
            int(value.get("bitrate") or 0),
        ),
        reverse=True,
    ):
        if candidate["url"] in seen:
            continue
        seen.add(candidate["url"])
        height = candidate.get("height")
        candidate["height"] = height if isinstance(height, int) else None
        is_fallback = candidate.pop("fallback", False)
        candidate["label"] = (
            "原始画质"
            if is_fallback or not height
            else f"{height}P"
        )
        unique.append(candidate)
    for index, candidate in enumerate(unique):
        candidate["value"] = str(index)
    return unique


def _parse_douyin(link: ParsedLink) -> dict[str, Any]:
    headers = {"User-Agent": MOBILE_UA, "Referer": "https://www.douyin.com/"}
    last_error: Exception | None = None
    router_data: dict[str, Any] | None = None
    for path in ("video", "note", "slides"):
        share_url = f"https://www.iesdouyin.com/share/{path}/{link.content_id}/"
        try:
            response = requests.get(share_url, headers=headers, timeout=22)
            response.raise_for_status()
            router_data = _douyin_router_data(response.text)
            break
        except (requests.RequestException, ExtractError) as exc:
            last_error = exc
    if router_data is None:
        raise ExtractError("抖音分享页暂时无法打开，请检查网络后重试。") from last_error

    item = _douyin_item(router_data, link.content_id)
    images = _douyin_images(item)
    video_candidates = [] if images else _douyin_video_candidates(item)
    if not images and not video_candidates:
        raise ExtractError("这条作品里没有识别到可保存的视频或图片。")

    author = item.get("author") or {}
    title = (item.get("desc") or "").strip() or f"抖音作品 {link.content_id}"
    video_data = item.get("video") or {}
    thumbnail = _first_url(video_data.get("cover") or video_data.get("origin_cover"))
    if not thumbnail and images:
        thumbnail = images[0]["url"]
    duration_ms = video_data.get("duration")
    duration = round(float(duration_ms) / 1000, 1) if isinstance(duration_ms, (int, float)) else None

    video = None
    if video_candidates:
        video = {
            "source": "direct",
            "url": link.url,
            "candidates": video_candidates,
            "qualities": [
                {"value": value["value"], "label": value["label"], "height": value["height"]}
                for value in video_candidates
            ],
        }

    return {
        "platform": "douyin",
        "kind": "mixed" if images and video else ("images" if images else "video"),
        "title": title,
        "author": author.get("nickname") or "",
        "thumbnail": _clean_image_url(thumbnail),
        "source_url": link.url,
        "content_id": link.content_id,
        "duration": duration,
        "video": video,
        "images": images,
    }


def parse_media(text: str) -> dict[str, Any]:
    link = parse_link(text)
    if link.platform == "douyin":
        return _parse_douyin(link)
    if link.content_id.startswith("opus:"):
        return _parse_bilibili_opus(link)
    return _parse_bilibili_video(link.url)


def proxied_image_url(url: str | None) -> str | None:
    if not url:
        return None
    return "/api/image?url=" + quote(url, safe="")
