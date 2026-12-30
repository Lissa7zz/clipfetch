from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

_TEST_STATE_DIR = tempfile.TemporaryDirectory()
os.environ.setdefault("CLIPFETCH_DATA_DIR", _TEST_STATE_DIR.name)

from app.downloads import normalize_save_dir, safe_filename
from app.extractors import (
    _pick_bili_images,
    _strip_douyin_watermark_endpoint,
    extract_first_url,
)


class LinkTests(unittest.TestCase):
    def test_extracts_url_from_share_text(self):
        text = "打开抖音看看【作品】 https://v.douyin.com/abcDEF/ 复制此链接"
        self.assertEqual(extract_first_url(text), "https://v.douyin.com/abcDEF/")

    def test_adds_scheme_to_short_link(self):
        self.assertEqual(
            extract_first_url("v.douyin.com/abcDEF/"),
            "https://v.douyin.com/abcDEF/",
        )

    def test_strips_chinese_punctuation(self):
        self.assertEqual(
            extract_first_url("看这里：https://b23.tv/AbCdEf，"),
            "https://b23.tv/AbCdEf",
        )


class ParserHelpers(unittest.TestCase):
    def test_collects_bilibili_draw_images(self):
        item = {
            "modules": {
                "module_dynamic": {
                    "major": {
                        "draw": {
                            "items": [
                                {"src": "//i0.hdslb.com/a.jpg", "width": 100},
                                {"src": "https://i1.hdslb.com/b.jpg", "width": 200},
                            ]
                        }
                    }
                }
            }
        }
        images = _pick_bili_images([item])
        self.assertEqual(len(images), 2)
        self.assertTrue(images[0]["url"].startswith("https://"))

    def test_collects_bilibili_article_cover(self):
        item = {
            "modules": {
                "module_dynamic": {
                    "major": {
                        "article": {
                            "covers": ["https://i0.hdslb.com/bfs/article/cover.jpg"]
                        }
                    }
                }
            }
        }
        images = _pick_bili_images([item])
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0]["url"], "https://i0.hdslb.com/bfs/article/cover.jpg")

    def test_removes_douyin_watermark_endpoint(self):
        self.assertEqual(
            _strip_douyin_watermark_endpoint(
                "https://aweme.snssdk.com/aweme/v1/playwm/?video_id=1"
            ),
            "https://aweme.snssdk.com/aweme/v1/play/?video_id=1",
        )


class FilenameTests(unittest.TestCase):
    def test_removes_windows_invalid_characters(self):
        self.assertEqual(safe_filename('a:b/c*?<>|"'), "a_b_c______")

    def test_handles_reserved_name(self):
        self.assertEqual(safe_filename("CON"), "_CON")

    def test_limits_length(self):
        self.assertLessEqual(len(safe_filename("a" * 200, limit=20)), 20)

    def test_save_dir_is_normalized_and_quoted_path_is_accepted(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "新 目录"
            normalized = normalize_save_dir(f'"{target}"')
            self.assertEqual(normalized, target.resolve())
            self.assertTrue(target.is_dir())

    def test_relative_save_dir_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "绝对路径"):
            normalize_save_dir("relative-output")
