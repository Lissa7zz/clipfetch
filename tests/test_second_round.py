from __future__ import annotations

import io
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

_TEST_STATE_DIR = tempfile.TemporaryDirectory()
os.environ.setdefault("CLIPFETCH_DATA_DIR", _TEST_STATE_DIR.name)

import requests
from PIL import Image

from app import downloads, server
from app.extractors import (
    ExtractError,
    _bilibili_api_qualities,
    _douyin_item,
    _video_qualities,
    parse_link,
)
from app.state import get_setting, set_setting


def _png_bytes() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (8, 8), "#087f6b").save(output, format="PNG")
    return output.getvalue()


class ResponseStream:
    def __init__(self, chunks, *, status=200, content_type="image/png", length=None, headers=None):
        self.chunks = list(chunks)
        self.status_code = status
        self.headers = {"content-type": content_type}
        if length is not None:
            self.headers["content-length"] = str(length)
        if headers:
            self.headers.update(headers)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            error = requests.HTTPError(f"HTTP {self.status_code}")
            error.response = self
            raise error

    def iter_content(self, chunk_size=1):
        yield from self.chunks

    def close(self):
        return None


class StrictTargetTests(unittest.TestCase):
    def test_generic_bilibili_page_is_rejected_without_fetching_html(self):
        with self.assertRaises(ExtractError) as caught:
            parse_link("https://www.bilibili.com/")
        self.assertEqual(caught.exception.code, "invalid_target")

    def test_douyin_wrong_candidate_is_not_downloaded(self):
        router = {"loaderData": {"page": {"videoInfoRes": {"item_list": [{"aweme_id": "999"}]}}}}
        with self.assertRaises(ExtractError) as caught:
            _douyin_item(router, "123")
        self.assertEqual(caught.exception.code, "target_mismatch")

    def test_douyin_filter_reason_is_classified(self):
        router = {"videoInfoRes": {"filter_reason": "private_self", "item_list": []}}
        with self.assertRaises(ExtractError) as caught:
            _douyin_item(router, "123")
        self.assertEqual(caught.exception.code, "private_content")


class BilibiliQualityTests(unittest.TestCase):
    def test_api_qualities_keep_4k_hevc_instead_of_falling_back_to_1080p(self):
        payload = {
            "dash": {
                "video": [
                    {"height": 2160, "width": 3840, "bandwidth": 30_000_000, "codecs": "hev1.1", "frameRate": "60", "baseUrl": "https://cdn/4k"},
                    {"height": 1080, "width": 1920, "bandwidth": 5_000_000, "codecs": "avc1.6400", "frameRate": "60", "baseUrl": "https://cdn/1080"},
                ],
                "audio": [{"bandwidth": 192_000, "baseUrl": "https://cdn/audio"}],
            }
        }
        qualities = _bilibili_api_qualities(payload, 100)
        self.assertEqual([item["height"] for item in qualities], [2160, 1080])
        self.assertEqual(qualities[0]["codec"], "HEVC")
        self.assertEqual(qualities[0]["audio_url"], "https://cdn/audio")

    def test_ytdlp_quality_metadata_and_nonstandard_resolution(self):
        info = {
            "formats": [
                {"height": 838, "width": 1920, "vcodec": "avc1.6400", "acodec": "none", "tbr": 2000, "fps": 30, "url": "https://v"},
                {"height": 838, "width": 1920, "vcodec": "av01.0", "acodec": "none", "tbr": 1800, "fps": 30, "url": "https://v2"},
                {"vcodec": "none", "acodec": "mp4a", "abr": 128, "url": "https://a"},
            ]
        }
        quality = _video_qualities(info)[0]
        self.assertEqual(quality["label"], "1920×838")
        self.assertEqual(quality["codec"], "H.264")
        self.assertEqual(quality["audio_url"], "https://a")

    def test_explicit_quality_selector_does_not_prefer_1080p_avc_for_4k(self):
        selector = downloads._format_selector(2160)
        self.assertNotIn("vcodec^=avc1", selector)
        self.assertTrue(selector.startswith("bestvideo[height<=2160]"))


class StreamSafetyTests(unittest.TestCase):
    def test_truncated_response_retries_with_range_and_resumes(self):
        body = _png_bytes()
        first = ResponseStream([body[:20]], length=len(body), content_type="image/png")

        def broken_chunks():
            yield body[:20]
            raise requests.ConnectionError("connection dropped")

        first.iter_content = lambda chunk_size=1: broken_chunks()
        second = ResponseStream(
            [body[20:]],
            status=206,
            content_type="image/png",
            length=len(body) - 20,
        )
        with tempfile.TemporaryDirectory() as temp, patch(
            "app.downloads.requests.get", side_effect=[first, second]
        ) as mocked, patch("app.downloads.time.sleep"):
            result = downloads._stream_to_file(
                "network-job",
                "https://example.invalid/image",
                Path(temp) / "image",
                {},
                expected_kind="image",
                deep_validate=True,
            )
            self.assertEqual(result.read_bytes(), body)
            range_header = mocked.call_args_list[1].kwargs["headers"].get("Range")
            self.assertEqual(range_header, "bytes=20-")

    def test_deep_image_validation_rejects_header_only_file(self):
        with tempfile.TemporaryDirectory() as temp:
            response = ResponseStream([b"\x89PNG\r\n\x1a\n" + b"0" * 100], length=108, content_type="image/png")
            with patch("app.downloads.requests.get", return_value=response):
                with self.assertRaisesRegex(downloads.MediaValidationError, "解码失败"):
                    downloads._stream_to_file(
                        "bad-image",
                        "https://example.invalid/image",
                        Path(temp) / "image",
                        {},
                        expected_kind="image",
                        deep_validate=True,
                    )
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_cancelled_job_does_not_leave_part_file(self):
        with tempfile.TemporaryDirectory() as temp:
            downloads.JOBS["cancel-test"] = {
                "id": "cancel-test",
                "_cancel_event": threading.Event(),
                "_temp_files": set(),
            }
            downloads.JOBS["cancel-test"]["_cancel_event"].set()
            with self.assertRaises(downloads.JobCancelled):
                downloads._stream_to_file(
                    "cancel-test",
                    "https://example.invalid/image",
                    Path(temp) / "image",
                    {},
                    expected_kind="image",
                )
            self.assertEqual(list(Path(temp).iterdir()), [])
            downloads.JOBS.pop("cancel-test", None)

    def test_retry_classification_handles_429_and_connection_error(self):
        response = ResponseStream([], status=429)
        error = requests.HTTPError("rate limited")
        error.response = response
        self.assertTrue(downloads._retryable_request_error(error))
        self.assertTrue(downloads._retryable_request_error(requests.ConnectionError("lost")))


class PersistenceAndServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = server.app.test_client()

    def setUp(self):
        server.app.config["API_TOKEN"] = ""
        with downloads.LOCK:
            downloads.JOBS.clear()
            downloads.RESULTS.clear()
        server.PARSE_TASKS.clear()
        server.PARSE_CACHE.clear()

    def tearDown(self):
        server.app.config["API_TOKEN"] = server.API_TOKEN

    def test_setting_is_persisted(self):
        set_setting("notifications", False)
        self.assertIs(get_setting("notifications"), False)

    def test_configured_worker_count_reads_persisted_setting(self):
        set_setting("max_workers", 4)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CLIPFETCH_MAX_WORKERS", None)
            self.assertEqual(downloads.configured_worker_count(), 4)

    def test_api_token_is_required_for_writes(self):
        server.app.config["API_TOKEN"] = "secret-token"
        denied = self.client.post("/api/parse", json={"text": "x"})
        self.assertEqual(denied.status_code, 403)
        allowed = self.client.post(
            "/api/parse",
            json={},
            headers={"X-ClipFetch-Token": "secret-token"},
        )
        self.assertEqual(allowed.status_code, 400)

    def test_untrusted_host_is_rejected(self):
        response = self.client.get("/api/ping", base_url="http://evil.example")
        self.assertEqual(response.status_code, 403)

    def test_async_parse_completes_and_reuses_cache(self):
        raw = {
            "platform": "douyin",
            "kind": "video",
            "title": "测试",
            "author": "",
            "thumbnail": None,
            "source_url": "https://www.douyin.com/video/1",
            "content_id": "1",
            "duration": 1,
            "video": {"source": "direct", "candidates": [], "qualities": []},
            "images": [],
        }
        with patch("app.server.parse_extract", return_value=raw) as mocked:
            started = self.client.post("/api/parse/start", json={"text": "same link"}).get_json()["data"]
            task = started
            for _ in range(100):
                task = self.client.get(f"/api/parse/{started['id']}").get_json()["data"]
                if task["status"] in {"completed", "failed"}:
                    break
                time.sleep(0.01)
            self.assertEqual(task["status"], "completed")
            cached = self.client.post("/api/parse/start", json={"text": "same link"}).get_json()["data"]
            self.assertTrue(cached["cached"])
            self.assertEqual(mocked.call_count, 1)

    def test_private_dns_resolution_is_rejected_for_image_proxy(self):
        private = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
        with patch("app.server.socket.getaddrinfo", return_value=private):
            self.assertFalse(server._safe_remote_image_url("https://i0.hdslb.com/a.jpg"))

    def test_public_dns_resolution_is_allowed_for_image_proxy(self):
        public = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]
        with patch("app.server.socket.getaddrinfo", return_value=public):
            self.assertTrue(server._safe_remote_image_url("https://i0.hdslb.com/a.jpg"))


if __name__ == "__main__":
    unittest.main()
