from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlparse

import requests
from yt_dlp import YoutubeDL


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
    r"[A-Za-z0-9\-._~:/?#@!$&*+,;=%]+"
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
    pass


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
    return host == "douyin.com" or host.endswith(".douyin.com") or host == "iesdouyin.com" or host.endswith(
        ".iesdouyin.com"
    )


def _is_bilibili(url: str) -> bool:
    host = _host(url)
    return host == "bilibili.com" or host.endswith(".bilibili.com") or host == "b23.tv" or host.endswith(
        ".b23.tv"
    )


def _resolve_short_url(url: str) -> str:
    host = _host(url)
    if host in {"b23.tv", "www.b23.tv"} or host == "v.douyin.com" or host.endswith(".v.douyin.com"):
        response = requests.get(
            url,
            headers={"User-Agent": MOBILE_UA if _is_douyin(url) else DESKTOP_UA},
            timeout=18,
            allow_redirects=True,
        )
        response.raise_for_status()
        return response.url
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
            response = requests.get(
                resolved,
                headers={"User-Agent": MOBILE_UA, "Referer": "https://www.douyin.com/"},
                timeout=18,
            )
            response.raise_for_status()
            match = DOUYIN_ID_RE.search(response.url) or DOUYIN_MODAL_RE.search(response.text)
        if not match:
            raise ExtractError("这是一段抖音链接，但没有识别到作品编号。")
        return ParsedLink(resolved, "douyin", match.group(1))

    if _is_bilibili(resolved):
        opus = BILIBILI_OPUS_RE.search(resolved)
        if opus:
            return ParsedLink(resolved, "bilibili", f"opus:{opus.group(1)}")
        video = BILIBILI_ID_RE.search(resolved)
        if video:
            return ParsedLink(resolved, "bilibili", video.group(1))
        response = requests.get(
            resolved,
            headers={"User-Agent": DESKTOP_UA},
            timeout=18,
        )
        response.raise_for_status()
        final_url = response.url
        opus = BILIBILI_OPUS_RE.search(final_url)
        if opus:
            return ParsedLink(final_url, "bilibili", f"opus:{opus.group(1)}")
        video = BILIBILI_ID_RE.search(final_url) or BILIBILI_ID_RE.search(response.text)
        if not video:
            raise ExtractError("这是一段哔哩哔哩链接，但没有识别到视频或图文编号。")
        return ParsedLink(final_url, "bilibili", video.group(1))

    raise ExtractError("目前支持抖音和哔哩哔哩公开链接，请检查链接是否来自这两个平台。")


class _QuietLogger:
    def debug(self, message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        pass

    def error(self, message: str) -> None:
        pass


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
    extra: dict[str, Any] = {"http_headers": headers} if headers else {}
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


def _extract_with_ytdlp(url: str) -> dict[str, Any]:
    try:
        info = _run_ytdlp_extract(url)
    except Exception as exc:
        if _is_bilibili(url) and _is_bilibili_risk_error(exc):
            try:
                info = _run_ytdlp_extract(url, BILIBILI_COMPAT_HEADERS)
            except Exception as retry_exc:
                raise ExtractError(_ytdlp_error_message(retry_exc)) from retry_exc
        else:
            raise ExtractError(_ytdlp_error_message(exc)) from exc
    if not info:
        raise ExtractError("没有解析到可下载内容。")
    return _first_video_info(info)


def _video_qualities(info: dict[str, Any]) -> list[dict[str, Any]]:
    heights: set[int] = set()
    for fmt in info.get("formats") or []:
        height = fmt.get("height")
        if isinstance(height, int) and height > 0 and fmt.get("vcodec") != "none":
            heights.add(height)
    qualities = [
        {"value": str(height), "label": f"{height}P", "height": height}
        for height in sorted(heights, reverse=True)
    ]
    if not qualities:
        return [{"value": "best", "label": "最佳画质", "height": None}]
    return qualities


def _ytdlp_result(url: str, platform: str) -> dict[str, Any]:
    info = _extract_with_ytdlp(url)
    webpage_url = info.get("webpage_url") or url
    duration = info.get("duration")
    return {
        "platform": platform,
        "kind": "video",
        "title": info.get("title") or info.get("id") or "未命名视频",
        "author": info.get("uploader") or info.get("channel") or "",
        "thumbnail": _clean_image_url(info.get("thumbnail")),
        "source_url": webpage_url,
        "content_id": str(info.get("id") or ""),
        "duration": round(float(duration), 1) if duration else None,
        "video": {
            "source": "yt-dlp",
            "url": webpage_url,
            "qualities": _video_qualities(info),
        },
        "images": [],
    }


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
                }
            )
        opus = major.get("opus") or {}
        for entry in opus.get("pics") or []:
            found.append(
                {
                    "url": entry.get("url") or entry.get("src"),
                    "width": entry.get("width"),
                    "height": entry.get("height"),
                }
            )
        article = major.get("article") or {}
        for url in article.get("covers") or []:
            found.append({"url": url})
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
        raise ExtractError("该图文可能已删除、设为私密或需要登录。")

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
            video_result = _ytdlp_result(archive["url"], "bilibili")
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
    for obj in _walk_dicts(router_data):
        item_list = obj.get("item_list")
        if isinstance(item_list, list):
            candidates.extend(x for x in item_list if isinstance(x, dict))
    for item in candidates:
        if str(item.get("aweme_id") or item.get("group_id_str") or "") == content_id:
            return item
    if candidates:
        return candidates[0]
    raise ExtractError("作品可能已删除、设为私密，或分享链接已经失效。")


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
    return _ytdlp_result(link.url, "bilibili")


def proxied_image_url(url: str | None) -> str | None:
    if not url:
        return None
    return "/api/image?url=" + quote(url, safe="")
