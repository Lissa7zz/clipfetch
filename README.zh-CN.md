[English](README.md) | [简体中文](README.zh-CN.md)

[![CI](https://github.com/Lissa7zz/clipfetch/actions/workflows/ci.yml/badge.svg)](https://github.com/Lissa7zz/clipfetch/actions/workflows/ci.yml)
[![GitHub release](https://img.shields.io/github/v/release/Lissa7zz/clipfetch)](https://github.com/Lissa7zz/clipfetch/releases/latest)

**⬇️ [下载最新 Windows 版本](https://github.com/Lissa7zz/clipfetch/releases/latest)**

# 📥 ClipFetch · 净取

&nbsp;&nbsp;&nbsp;&nbsp;ClipFetch（中文名：**净取**）是一个在 Windows 本机运行的抖音与哔哩哔哩
公开内容下载工具。粘贴分享文案或链接，查看识别到的视频和图集，选择可用清晰度后，
即可保存到自己指定的目录。

&nbsp;&nbsp;&nbsp;&nbsp;操作页面在浏览器中打开，解析和下载逻辑运行在本机进程中，服务只监听
`127.0.0.1`。软件不会把媒体文件上传到第三方服务。

## 🖼️界面演示

![ClipFetch 桌面界面](assets/demo.png)

![ClipFetch 手机界面](assets/demo-mobile.png)

## 💾下载 Windows 版

最新版本提供完整的 Windows x64 便携包：

- `净取.exe` 主程序
- 内置解析依赖与 FFmpeg
- 支持桌面与手机宽度的本地界面
- 中文使用说明

[下载最新 Windows 版本](https://github.com/Lissa7zz/clipfetch/releases/latest)

支持 Windows 10 和 Windows 11 x64。请完整解压压缩包，保留与 `净取.exe` 同级的
`_internal` 文件夹，然后双击 `净取.exe`。便携版不需要另外安装 Python 或 FFmpeg。

## ✨功能

- 从完整的抖音、哔哩哔哩分享文案中提取链接
- 自动展开 `v.douyin.com` 和 `b23.tv` 短链接
- 保存抖音公开视频，优先请求普通播放流
- 保存抖音公开图集
- 下载哔哩哔哩公开视频，并显示当前可用的分辨率
- 使用流复制合并 B 站音视频，不重新编码画面和声音
- 保存 B 站动态图片和图文作品封面
- 显示下载进度、实时速度和预计剩余时间
- 支持自定义保存目录并自动清理非法文件名
- 只在本机运行的 Flask 服务，支持一键退出后台程序

## 🚀快速开始

从源码运行时需要 Python 3.10 或更高版本。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

程序会自动在默认浏览器中打开操作页面。使用 `--no-browser` 可以禁止自动打开：

```powershell
.\.venv\Scripts\python.exe run.py --no-browser
```

默认保存目录为 `下载\净取`，可以在开始下载前在页面中更换。

## 🧩工作原理

ClipFetch 不会录屏，也不会逐帧修补画面来擦除水印。程序寻找公开网页或分享页中
已经提供给浏览器的媒体地址，再直接下载这些地址返回的数据。

- 抖音分享页会在 `_ROUTER_DATA` 中返回作品元数据、图片地址和播放地址。平台提供
  普通播放地址时，程序优先请求普通播放流，而不是 `playwm` 水印播放变体。
- B 站视频信息通过 yt-dlp 获取。高清画面和声音通常以独立 DASH 流存在，程序
  分别下载后交由 FFmpeg 合并到 MP4，不重新编码。
- B 站动态图片与图文封面通过公开动态数据收集，然后直接下载。
- 每个下载任务都在本机后台线程中执行，因此页面可以持续刷新进度并保持响应。

程序不会解锁私密、已删除、地区限制、DRM 保护或必须登录才能访问的内容。平台更新
服务后，公开接口和解析行为可能需要同步调整。

## 🛠️开发

在项目根目录运行单元测试：

```powershell
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

构建 Windows 便携版：

```powershell
.\build.ps1
```

打包结果会写入 `outputs\JingQu-Windows`。构建脚本使用 PyInstaller，并打包
yt-dlp、Flask、imageio-ffmpeg、页面模板和静态资源。

主要模块：

- `app/extractors.py`：链接归一化与抖音、B 站元数据解析
- `app/downloads.py`：任务队列、直链下载、图集保存与 FFmpeg 合并
- `app/server.py`：本机 Flask API、图片代理与目录选择
- `app/static/`、`app/templates/`：响应式本地操作界面

## 🗺️路线图

- 可选地使用用户主动授权的登录 Cookie，访问该账号本来有权限的画质
- 一次解析多个链接
- 支持更多 B 站图文内容格式
- 下载历史与失败任务重试

## 📚第三方组件

- yt-dlp：B 站公开内容解析与格式选择
- FFmpeg（通过 imageio-ffmpeg）：无损流复制与封装
- Flask：本地 HTTP 接口
- Lucide：界面图标

这些组件仍分别遵循各自的开源许可证。

## 👤开发者

- 开发者：Lissa7zz
- AI 协作：OpenAI Codex
- 联系邮箱：[millergordon72@gmail.com](mailto:millergordon72@gmail.com)

## ⚖️许可证

Copyright (C) 2026 Lissa7zz

本项目基于 [MIT License](LICENSE) 发布，可以在许可证条款允许的范围内复制、修改和
分发。

软件按“现状”提供，不附带任何明示或暗示担保。请只下载你有权保存和使用的内容，
并遵守适用平台规则与著作权要求。

---

<p align="center"><em>只保存你有权保留的内容。</em></p>
