from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def wait_for_instance(path: Path) -> str:
    for _ in range(120):
        try:
            return str(json.loads(path.read_text(encoding="utf-8"))["url"])
        except (OSError, KeyError, ValueError):
            time.sleep(0.1)
    raise RuntimeError("Local server did not become ready.")


def main() -> int:
    with tempfile.TemporaryDirectory() as temp:
        data_dir = Path(temp)
        env = {
            **os.environ,
            "CLIPFETCH_DATA_DIR": str(data_dir),
            "CLIPFETCH_DISABLE_TRAY": "1",
            "CLIPFETCH_DISABLE_SINGLE_INSTANCE": "1",
            "PYTHONPATH": str(ROOT),
        }
        process = subprocess.Popen(
            [sys.executable, str(ROOT / "run.py"), "--no-browser", "--no-tray"],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            url = wait_for_instance(data_dir / "instance.json")
            images = [
                {
                    "proxy_url": "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==",
                    "width": 1,
                    "height": 1,
                    "role": "image",
                }
                for _ in range(3)
            ]
            result = {
                "result_id": "e2e-result",
                "platform": "bilibili",
                "kind": "images",
                "title": "端到端图集",
                "author": "ClipFetch",
                "thumbnail": None,
                "thumbnail_proxy": None,
                "source_url": "https://www.bilibili.com/opus/1",
                "content_id": "1",
                "duration": None,
                "video": None,
                "images": images,
            }
            task = {
                "id": "e2e-parse",
                "status": "completed",
                "stage": "解析完成",
                "elapsed": 0.1,
                "result": result,
                "error": None,
                "detail": None,
                "cached": False,
            }
            with sync_playwright() as playwright:
                browser_path = next(
                    (
                        path
                        for path in (
                            Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
                            Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
                        )
                        if path.is_file()
                    ),
                    None,
                )
                browser = playwright.chromium.launch(headless=True, executable_path=browser_path)
                page = browser.new_page(viewport={"width": 390, "height": 844})
                page_errors: list[str] = []
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.route(
                    "**/api/parse/start",
                    lambda route: route.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps({"ok": True, "data": task}),
                    ),
                )
                page.route(
                    "**/api/parse/e2e-parse",
                    lambda route: route.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps({"ok": True, "data": task}),
                    ),
                )
                page.goto(url, wait_until="domcontentloaded")
                page.locator("#link-input").fill("https://www.bilibili.com/opus/1")
                page.locator("#parse-button").click()
                page.locator(".image-grid").wait_for(timeout=10_000)
                assert page.locator(".image-tile").count() == 3
                page.locator('[data-image-index="0"]').uncheck()
                assert page.locator("#image-selection-summary").inner_text() == "已选 2 / 3 张"
                assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") == 0
                assert page.locator("#mobile-primary-action").is_visible()
                assert not page_errors
                page.locator("#more-button").click()
                page.locator("#quit-button").click()
                browser.close()
            process.wait(timeout=15)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
    print("e2e-smoke-ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
