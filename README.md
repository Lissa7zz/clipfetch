[English](README.md) | [简体中文](README.zh-CN.md)

[![CI](https://github.com/Lissa7zz/clipfetch/actions/workflows/ci.yml/badge.svg)](https://github.com/Lissa7zz/clipfetch/actions/workflows/ci.yml)
[![GitHub release](https://img.shields.io/github/v/release/Lissa7zz/clipfetch)](https://github.com/Lissa7zz/clipfetch/releases/latest)

**⬇️ [Download the latest Windows release](https://github.com/Lissa7zz/clipfetch/releases/latest)**

# 📥 ClipFetch

&nbsp;&nbsp;&nbsp;&nbsp;ClipFetch, known in Chinese as **净取**, is a local Windows utility for
saving publicly accessible videos and image posts from Douyin and Bilibili.
Paste a share message or link, review the available content, choose a quality or
image set, and save it to a directory you control.

&nbsp;&nbsp;&nbsp;&nbsp;The interface runs in the browser, while the parser and downloader
run locally in a process bound only to `127.0.0.1`. Media files are not uploaded
to a third-party service.

## 🖼️Demo

![ClipFetch desktop interface](assets/demo.png)

![ClipFetch mobile layout](assets/demo-mobile.png)

## 💾Download for Windows

The latest release provides a portable Windows x64 package:

- Complete `净取.exe` application
- Bundled extractor dependencies and FFmpeg
- Desktop and mobile-responsive local interface
- Chinese usage guide

[Download the latest Windows release](https://github.com/Lissa7zz/clipfetch/releases/latest)

Windows 10 and Windows 11 x64 are supported. Extract the entire ZIP, keep the
`_internal` directory next to `净取.exe`, and then double-click `净取.exe`. No
separate Python or FFmpeg installation is required for the packaged build.

## ✨Features

- Extracts links from complete Douyin and Bilibili share text
- Resolves `v.douyin.com` and `b23.tv` short links
- Saves public Douyin videos using the normal playback stream
- Saves public Douyin image posts
- Downloads public Bilibili videos with selectable available resolutions
- Merges Bilibili video and audio streams without re-encoding
- Saves Bilibili dynamic images and article covers
- Live download queue with progress, speed, and ETA
- Custom save directory and automatic filename cleanup
- Local-only Flask service with an explicit application exit control

## 🚀Quick start

Python 3.10 or newer is required when running from source.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

The local interface opens automatically in the default browser. Use
`--no-browser` to suppress automatic opening:

```powershell
.\.venv\Scripts\python.exe run.py --no-browser
```

The default download directory is `Downloads\净取`. It can be changed from the
interface before a download starts.

## 🧩How it works

ClipFetch does not record the screen or repair pixels to erase a watermark. It
finds media endpoints exposed by public web/share pages and downloads the bytes
returned by those endpoints.

- Douyin share pages expose structured `_ROUTER_DATA` containing metadata,
  image URLs, and playback addresses. ClipFetch requests the normal playback
  endpoint rather than the `playwm` variant when it is offered.
- Bilibili video details are obtained through yt-dlp. Separate DASH video and
  audio streams are downloaded and remuxed into MP4 by FFmpeg without
  re-encoding.
- Bilibili dynamic images and covers are collected from public dynamic data and
  downloaded directly.
- Every download runs as a background local job so the interface can report
  progress and remain responsive.

The downloader does not unlock private, deleted, region-restricted, DRM-protected,
or login-only content. Public API behavior can change when a platform updates
its services.

## 🛠️Development

Run the unit tests from the project root:

```powershell
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Build the portable Windows release:

```powershell
.\build.ps1
```

The packaged application is written to `outputs\JingQu-Windows`. The build uses
PyInstaller and includes yt-dlp, Flask, imageio-ffmpeg, templates, and static UI
assets.

Key modules:

- `app/extractors.py` normalizes links and parses Douyin/Bilibili metadata
- `app/downloads.py` manages jobs, direct downloads, image sets, and FFmpeg merge
- `app/server.py` provides the local Flask API and image proxy
- `app/static/` and `app/templates/` contain the responsive local interface

## 🗺️Roadmap

- Optional user-authorized login cookies for resolutions available to that account
- Batch parsing for multiple links
- More Bilibili image-post formats
- Download history and retry controls

## 📚Third-party components

- yt-dlp: public Bilibili extraction and format selection
- FFmpeg via imageio-ffmpeg: lossless stream remuxing
- Flask: local HTTP interface
- Lucide: interface icons

These components remain subject to their respective licenses.

## 👤Developer

- Developer: Lissa7zz
- AI collaboration: OpenAI Codex
- Contact: [millergordon72@gmail.com](mailto:millergordon72@gmail.com)

## ⚖️License

Copyright (C) 2026 Lissa7zz

This project is released under the [MIT License](LICENSE). You may copy, modify,
and distribute the project under its terms.

The software is provided "AS IS", without any express or implied warranty. Only
download content that you have permission to save and use, and follow the
applicable platform rules and copyright requirements.

---

<p align="center"><em>Save only what you have the right to keep.</em></p>
