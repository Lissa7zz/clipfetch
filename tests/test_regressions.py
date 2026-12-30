from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

_TEST_STATE_DIR = tempfile.TemporaryDirectory()
os.environ.setdefault("CLIPFETCH_DATA_DIR", _TEST_STATE_DIR.name)

from app import downloads, server
from app.downloads import (
    MediaValidationError,
    _download_ytdlp,
    _stream_to_file,
    create_job,
    safe_filename,
    store_result,
)
from app.extractors import (
    BILIBILI_COMPAT_HEADERS,
    ExtractError,
    _extract_with_ytdlp,
    extract_first_url,
)

JPEG_BODY = b"\xff\xd8\xff\xe0" + b"0" * 256
PNG_BODY = b"\x89PNG\r\n\x1a\n" + b"0" * 256
MP4_BODY = (24).to_bytes(4, "big") + b"ftypisom" + b"\x00" * 2048


class FakeResponse:
    def __init__(self, body: bytes, content_type: str = "", content_length: int | None = None):
        self.body = body
        self.headers: dict[str, str] = {}
        if content_type:
            self.headers["content-type"] = content_type
        if content_length is not None:
            self.headers["content-length"] = str(content_length)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def raise_for_status(self):
        return None

    def iter_content(self, chunk_size: int = 65536):
        yield self.body


class LinkBoundaryTests(unittest.TestCase):
    def test_bare_b23_short_link_without_scheme(self):
        self.assertEqual(extract_first_url("b23.tv/AbCdEf"), "https://b23.tv/AbCdEf")

    def test_strips_chinese_closing_quote(self):
        self.assertEqual(
            extract_first_url("看「https://v.douyin.com/abc/」"),
            "https://v.douyin.com/abc/",
        )

    def test_stops_before_adjacent_chinese_text(self):
        self.assertEqual(
            extract_first_url("https://v.douyin.com/abc/复制此链接"),
            "https://v.douyin.com/abc/",
        )

    def test_supports_schemeless_bilibili_full_url(self):
        self.assertEqual(
            extract_first_url("bilibili.com/video/BV1qo2LzGE4X/"),
            "https://bilibili.com/video/BV1qo2LzGE4X/",
        )

    def test_keeps_query_parameters(self):
        url = "https://www.bilibili.com/video/BV1qo2LzGE4X/?p=2&share_source=copy_web"
        self.assertEqual(extract_first_url(f"看这里：{url} 分享"), url)


class FilenameBoundaryTests(unittest.TestCase):
    def test_reserved_names_with_extensions_are_prefixed(self):
        for value in ("CON.foo", "NUL.mp3", "aux.log", "COM1.txt"):
            self.assertTrue(safe_filename(value).startswith("_"), value)

    def test_normal_dotted_name_is_not_changed(self):
        self.assertEqual(safe_filename("CONcert 2026.mp4"), "CONcert 2026.mp4")


class BilibiliFallbackTests(unittest.TestCase):
    URL = "https://www.bilibili.com/video/BV1qo2LzGE4X/"

    def test_retries_412_with_compat_headers(self):
        calls = []

        def fake_extract(url, headers=None):
            calls.append(headers)
            if len(calls) == 1:
                raise RuntimeError(
                    "ERROR: [BiliBili] 1qo2LzGE4X: Unable to download webpage: "
                    "HTTP Error 412: Precondition Failed"
                )
            return {"id": "BV1qo2LzGE4X", "title": "测试视频", "formats": []}

        with patch("app.extractors._run_ytdlp_extract", side_effect=fake_extract):
            info = _extract_with_ytdlp(self.URL)

        self.assertEqual(info["title"], "测试视频")
        self.assertEqual(calls, [None, BILIBILI_COMPAT_HEADERS])

    def test_412_after_retry_has_actionable_message(self):
        error = RuntimeError("Unable to download webpage: HTTP Error 412: Precondition Failed")
        with patch("app.extractors._run_ytdlp_extract", side_effect=error) as mocked:
            with self.assertRaises(ExtractError) as caught:
                _extract_with_ytdlp(self.URL)

        self.assertEqual(mocked.call_count, 2)
        self.assertIn("412", str(caught.exception))
        self.assertIn("风控", str(caught.exception))

    def test_non_risk_error_does_not_retry(self):
        error = RuntimeError("ERROR: [BiliBili] video is deleted")
        with patch("app.extractors._run_ytdlp_extract", side_effect=error) as mocked:
            with self.assertRaises(ExtractError) as caught:
                _extract_with_ytdlp(self.URL)

        self.assertEqual(mocked.call_count, 1)
        self.assertIn("删除", str(caught.exception))


class FakeYDL:
    seen_options: ClassVar[list[dict]] = []

    def __init__(self, options):
        self.options = options
        FakeYDL.seen_options.append(options)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def extract_info(self, url, download):
        return {"requested_downloads": [{"filepath": str(self.options["_test_output"])}]}

    def sanitize_info(self, info):
        return info


class YtdlpDownloadTests(unittest.TestCase):
    def test_bilibili_download_uses_compat_headers_and_validated_output(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            output = folder / "sample.mp4"
            output.write_bytes(MP4_BODY)
            FakeYDL.seen_options = []

            class LocalFakeYDL(FakeYDL):
                def __init__(self, options):
                    options["_test_output"] = output
                    super().__init__(options)

            result = {
                "platform": "bilibili",
                "video": {"url": "https://www.bilibili.com/video/BV1qo2LzGE4X/"},
            }
            with (
                patch("app.downloads.YoutubeDL", LocalFakeYDL),
                patch("app.downloads.imageio_ffmpeg.get_ffmpeg_exe", return_value="ffmpeg"),
            ):
                _download_ytdlp("job-id", result, "720", folder)

            self.assertTrue(FakeYDL.seen_options)
            self.assertEqual(
                FakeYDL.seen_options[-1].get("http_headers"),
                BILIBILI_COMPAT_HEADERS,
            )

    def test_missing_ytdlp_output_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)

            class MissingOutputYDL(FakeYDL):
                def extract_info(self, url, download):
                    return {"requested_downloads": [{"filepath": str(folder / "missing.mp4")}]}

            result = {
                "platform": "bilibili",
                "video": {"url": "https://www.bilibili.com/video/BV1qo2LzGE4X/"},
            }
            with (
                patch("app.downloads.YoutubeDL", MissingOutputYDL),
                patch("app.downloads.imageio_ffmpeg.get_ffmpeg_exe", return_value="ffmpeg"),
            ):
                with self.assertRaises(MediaValidationError):
                    _download_ytdlp("job-id", result, "720", folder)


class MediaDownloadTests(unittest.TestCase):
    def _call(self, body, content_type="", content_length=None, expected="image", name="cover"):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / name
            response = FakeResponse(body, content_type, content_length)
            with patch("app.downloads.requests.get", return_value=response):
                result = _stream_to_file(
                    "job-id",
                    "https://example.invalid/media",
                    target,
                    {},
                    expected_kind=expected,
                )
            self.assertTrue(result.exists())
            self.assertEqual(result.read_bytes(), body)
            return result.name, list(Path(temp).iterdir())

    def test_html_page_is_rejected_before_writing(self):
        with tempfile.TemporaryDirectory() as temp:
            response = FakeResponse(b"<html>blocked</html>", "text/html")
            with patch("app.downloads.requests.get", return_value=response):
                with self.assertRaisesRegex(MediaValidationError, "不是可下载的媒体文件"):
                    _stream_to_file(
                        "job-id",
                        "https://example.invalid/media",
                        Path(temp) / "clip.mp4",
                        {},
                        expected_kind="video",
                    )
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_html_body_with_video_mime_is_rejected_and_temp_cleaned(self):
        html_body = b"<html>" + b"blocked " * 300 + b"</html>"
        with tempfile.TemporaryDirectory() as temp:
            response = FakeResponse(html_body, "video/mp4", len(html_body))
            with patch("app.downloads.requests.get", return_value=response):
                with self.assertRaisesRegex(MediaValidationError, "不是有效的图片或视频"):
                    _stream_to_file(
                        "job-id",
                        "https://example.invalid/video",
                        Path(temp) / "clip.mp4",
                        {},
                        expected_kind="video",
                    )
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_empty_body_is_rejected_and_temp_cleaned(self):
        with tempfile.TemporaryDirectory() as temp:
            response = FakeResponse(b"", "", 0)
            with patch("app.downloads.requests.get", return_value=response):
                with self.assertRaisesRegex(MediaValidationError, "为空或不完整"):
                    _stream_to_file(
                        "job-id",
                        "https://example.invalid/image",
                        Path(temp) / "01",
                        {},
                        expected_kind="image",
                    )
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_content_length_mismatch_is_rejected_and_temp_cleaned(self):
        with tempfile.TemporaryDirectory() as temp:
            response = FakeResponse(JPEG_BODY, "image/jpeg", len(JPEG_BODY) + 100)
            with patch("app.downloads.requests.get", return_value=response):
                with self.assertRaisesRegex(MediaValidationError, "下载不完整"):
                    _stream_to_file(
                        "job-id",
                        "https://example.invalid/image",
                        Path(temp) / "01",
                        {},
                        expected_kind="image",
                    )
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_valid_image_uses_detected_extension(self):
        name, files = self._call(PNG_BODY, "application/octet-stream", len(PNG_BODY))
        self.assertEqual(name, "cover.png")
        self.assertEqual([item.name for item in files], ["cover.png"])

    def test_valid_mp4_is_accepted(self):
        name, files = self._call(
            MP4_BODY,
            "video/mp4",
            len(MP4_BODY),
            expected="video",
            name="clip.mp4",
        )
        self.assertEqual(name, "clip.mp4")
        self.assertEqual([item.name for item in files], ["clip.mp4"])


class ServerGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.app.config["API_TOKEN"] = ""
        cls.client = server.app.test_client()

    def setUp(self):
        with downloads.LOCK:
            downloads.JOBS.clear()
            downloads.RESULTS.clear()

    def tearDown(self):
        with downloads.LOCK:
            downloads.JOBS.clear()
            downloads.RESULTS.clear()

    def _add_job(self, status="running"):
        with downloads.LOCK:
            downloads.JOBS["test-job"] = {
                "id": "test-job",
                "status": status,
                "created_at": 0,
                "mode": "video",
            }

    def test_security_headers_present(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("frame-ancestors 'none'", response.headers.get("Content-Security-Policy", ""))

    def test_cross_origin_quit_is_rejected(self):
        self._add_job()
        with patch("app.server.threading.Timer") as timer:
            response = self.client.post(
                "/api/quit",
                json={},
                headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
            )
        self.assertEqual(response.status_code, 403)
        timer.assert_not_called()
        self.assertEqual(downloads.active_job_count(), 1)

    def test_cross_origin_parse_is_rejected(self):
        response = self.client.post(
            "/api/parse",
            json={"text": "https://v.douyin.com/abc/"},
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(response.status_code, 403)

    def test_quit_requires_force_when_jobs_active(self):
        self._add_job()
        with patch("app.server.threading.Timer") as timer:
            response = self.client.post(
                "/api/quit",
                json={},
                headers={"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"},
            )
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.get_json()["code"], "active_jobs")
            self.assertEqual(response.get_json()["active"], 1)
            timer.assert_not_called()

            forced = self.client.post(
                "/api/quit",
                json={"force": True},
                headers={"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"},
            )
            self.assertEqual(forced.status_code, 200)
            timer.assert_called_once()

    def test_quit_without_jobs_succeeds(self):
        with patch("app.server.threading.Timer") as timer:
            response = self.client.post("/api/quit", json={})
        self.assertEqual(response.status_code, 200)
        timer.assert_called_once()

    def test_top_level_json_strings_do_not_500(self):
        for path in ("/api/parse", "/api/download"):
            response = self.client.post(path, data='"abc"', content_type="application/json")
            self.assertEqual(response.status_code, 400, path)
            self.assertTrue(response.is_json, path)

    def test_non_object_json_is_rejected_for_folder_picker(self):
        response = self.client.post("/api/choose-folder", data="[]", content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.is_json)

    def test_image_allowlist_accepts_biliimg_and_blocks_spoofing(self):
        self.assertTrue(server._image_url_allowed("https://archive.biliimg.com/bfs/archive/a.jpg"))
        self.assertFalse(server._image_url_allowed("https://evil-douyin.com/a.jpg"))
        self.assertFalse(server._image_url_allowed("https://i0.hdslb.com.evil.example/a.jpg"))

    def test_duplicate_active_job_is_rejected(self):
        result_id = store_result(
            {
                "platform": "douyin",
                "title": "测试视频",
                "video": {"source": "direct", "candidates": []},
                "images": [],
            }
        )
        with tempfile.TemporaryDirectory() as temp, patch.object(
            downloads.EXECUTOR, "submit"
        ) as submit:
            create_job(result_id, "video", "0", temp)
            with self.assertRaisesRegex(ValueError, "已经在下载队列"):
                create_job(result_id, "video", "0", temp)
            self.assertEqual(submit.call_count, 1)
            self.assertEqual(downloads.active_job_count(), 1)


if __name__ == "__main__":
    unittest.main()
