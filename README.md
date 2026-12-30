[English](README.md) | [简体中文](README.zh-CN.md)

[![CI](https://github.com/Lissa7zz/clipfetch/actions/workflows/ci.yml/badge.svg)](https://github.com/Lissa7zz/clipfetch/actions/workflows/ci.yml)
[![GitHub release](https://img.shields.io/github/v/release/Lissa7zz/clipfetch)](https://github.com/Lissa7zz/clipfetch/releases/latest)

**⬇️ [Download the latest Windows release](https://github.com/Lissa7zz/clipfetch/releases/latest)**

# 📥 ClipFetch

&nbsp;&nbsp;&nbsp;&nbsp;ClipFetch, known in Chinese as **净取**, is a local Windows utility for
saving publicly accessible videos and image posts from Douyin and Bilibili.
Paste one or more share messages, choose a specific available quality or image
selection, and save it to a directory you control.

&nbsp;&nbsp;&nbsp;&nbsp;The interface runs in the default browser, while parsing and downloading
run in a Waitress process bound only to `127.0.0.1`. The responsive layout works
at phone widths, but it is not a remote or LAN service. Media files are never
uploaded to a third-party server.

The v1.2 interface follows a **Quiet Workspace** layout: the start state focuses
on pasting links, a completed result collapses the composer and becomes a single
delivery card, and running work moves into a bounded current-task rail plus a
full task center. Each content mode exposes one primary action and a persistent
"view progress" state after enqueueing.

## 🖼️Demo

![ClipFetch desktop interface](assets/demo.png)

![ClipFetch mobile layout](assets/demo-mobile.png)

## 💾Download for Windows

The latest release provides a portable Windows x64 package:

- Complete `净取.exe` application
- Bundled yt-dlp, FFmpeg, Flask, Waitress, Pillow, and tray support
- `SHA256SUMS.txt` and a detached ZIP SHA-256 file
- MIT license, usage guide, and third-party notices

[Download the latest Windows release](https://github.com/Lissa7zz/clipfetch/releases/latest)

Windows 10 and Windows 11 x64 are supported. Extract the complete ZIP, keep
`_internal` next to `净取.exe`, then double-click `净取.exe`. No separate Python
or FFmpeg installation is required.

The executable is not code-signed, so Windows SmartScreen may show an unknown
publisher warning. Verify the downloaded ZIP against the published SHA-256
value before choosing **More info → Run anyway**.

## ✨Features

- Extracts and strictly validates concrete Douyin/Bilibili work links
- Progressive start / confirm / execute layout with a compact next-link composer after results
- Delivery card with destination path, predicted filename or folder, and one primary CTA per mode
- Mixed video/image results use a mode switch instead of two competing primary buttons
- Bounded current-task rail, full task center dialog, modal task actions, and 12px minimum operational text
- Batch tray with visible success/failure totals and inline retry for failed links
- Image-only results render without video assumptions; image thumbnail lightbox supports keyboard navigation
- Persistent "queued · view progress" state, clickable mobile progress bar, sticky mobile primary action, and bottom-sheet dialogs
- Top bar reduced to tasks, settings, and a More menu; diagnostics, updates, and exit live in the menu
- Grouped settings with collapsed advanced Cookie file picker and About/Support actions
- Neutral parse cancellation that preserves the previous result instead of treating cancellation as an error
- Resolves `v.douyin.com` and `b23.tv` short links without remote HTML scanning
- Saves public Douyin videos using the normal playback stream
- Saves Douyin image posts with thumbnail preview and per-image selection
- Downloads Bilibili videos with exact available heights, codec, FPS, estimated size, and audio details
- Supports multi-part Bilibili videos through a page selector
- Keeps HEVC/AV1 4K streams instead of silently selecting a 1080p H.264 stream
- Reuses parsed media URLs to avoid a second full Bilibili extraction
- Falls back to public `view`/`playurl` APIs when yt-dlp is rate-limited
- Merges audio and video without re-encoding and validates the result with FFmpeg
- Retries transient 408/425/429/5xx/connection failures and resumes with HTTP Range
- Validates images through Pillow and videos through FFmpeg before marking complete
- Cancels running jobs, retries failures, removes history entries, opens output folders, and copies paths
- Persists recent tasks and settings in atomic local JSON; interrupted jobs are marked for retry
- Batch parses up to 20 links, with a selector for completed results
- Async parse stages, elapsed time, cancellation, in-flight deduplication, and a short-lived cache
- Download history filters, keyed queue rendering, multi-tab synchronization, and mobile mini-progress
- Optional user-selected Netscape `cookies.txt`; browser cookies are never read automatically
- Single-instance Windows mutex, system tray menu, and a ready-before-open browser launch
- Session token, Host/origin checks, CSP, image allowlist, redirect checks, public-IP enforcement, and response-size limits
- Versioned diagnostics, redacted rotating logs, update check, and one-click log export

## 🚀Quick start

Python 3.11 or newer is required when running from source.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

The interface opens after the local server is ready. Useful switches:

```powershell
.\.venv\Scripts\python.exe run.py --no-browser
.\.venv\Scripts\python.exe run.py --no-tray
```

The default download directory is `Downloads\净取`. It can be changed from the
interface or Settings dialog. Closing the browser tab does not stop the local
service; click **退出程序**, use the tray menu, or launch the app again to return
to the existing single instance.

## 🧩How it works

ClipFetch does not record the screen, remove overlays in pixels, or bypass DRM.
It requests media endpoints that public web/share pages already expose, then
downloads the returned bytes.

- Douyin share data is read from `_ROUTER_DATA`. The program requires the item
  ID to match the requested work and rejects unrelated recommendation items.
- Bilibili parsing prefers yt-dlp. HTTP 412/risk responses trigger an anonymous
  public `view` + `playurl` fallback with distinct error codes and actionable text.
- Separate DASH video/audio streams are downloaded directly and remuxed with
  FFmpeg stream copy. Existing files never suppress a newly requested quality.
- Images and direct videos use resumable temporary files with random per-job
  names, media-signature checks, real decode validation, and atomic rename.
- Every job and parse task runs outside the HTTP request thread. Cancellation is
  checked between chunks and while FFmpeg runs.

Private, deleted, friends-only, region-restricted, DRM-protected, and login-only
content is not unlocked. Optional `cookies.txt` credentials only expose streams
that the selected account is already allowed to access. Public platform behavior
can change at any time.

## 🛠️Development

Install pinned development dependencies and run all checks:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe -m ruff check app tests run.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tests\e2e_smoke.py
```

Build the portable Windows package and ZIP:

```powershell
.\build.ps1
```

Build outputs:

- `outputs\ClipFetch-Windows\`
- `outputs\ClipFetch-Windows-x64.zip`
- `outputs\ClipFetch-Windows-x64.zip.sha256`

CI tests Python 3.11–3.14, lint, browser E2E, and a packaged Windows executable.
The manual **Live Link Matrix** workflow accepts up to 20 public links and writes
a structured `live-matrix.json` report with expected and unexpected failures.

Key modules:

- `app/extractors.py` — strict link validation, Douyin/Bilibili parsing, API fallback, quality metadata
- `app/downloads.py` — jobs, persistence, cancellation, retries, validation, image selection, FFmpeg merge
- `app/server.py` — token-protected local API, async parsing, diagnostics, safe image proxy
- `app/state.py` / `app/runtime.py` — atomic state, logging, sanitization, version information
- `run.py` — Waitress lifecycle, single instance, readiness, tray, and browser fallback
- `app/static/` and `app/templates/` — responsive local interface

## 🗺️Roadmap

- Signed MSI installer and optional Authenticode signing
- Audio-only, subtitle, and cover export modes
- Configurable naming templates, dark theme, and full English interface
- Additional image-post formats and carefully maintained platform adapters

## 📚Third-party components

- yt-dlp: public Bilibili extraction and optional account-authorized cookies
- FFmpeg via imageio-ffmpeg: stream-copy remuxing and decode validation
- Flask and Waitress: local HTTP interface
- Pillow: image decoding validation and tray icon generation
- pystray: system tray integration
- Lucide: interface icons

See [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md), including FFmpeg source
and GPL distribution information. These components remain subject to their own
licenses.

## 👤Developer

- Developer: Lissa7zz
- AI collaboration: OpenAI Codex
- Contact: [millergordon72@gmail.com](mailto:millergordon72@gmail.com)

## ⚖️License

Copyright (C) 2026 Lissa7zz

ClipFetch source is released under the [MIT License](LICENSE). Bundled
third-party binaries and components remain under their respective licenses.

The software is provided "AS IS", without any express or implied warranty. Only
download content that you have permission to save and use, and follow applicable
platform rules and copyright requirements.

---

<p align="center"><em>Save only what you have the right to keep.</em></p>
