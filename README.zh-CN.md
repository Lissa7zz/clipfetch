[English](README.md) | [简体中文](README.zh-CN.md)

[![CI](https://github.com/Lissa7zz/clipfetch/actions/workflows/ci.yml/badge.svg)](https://github.com/Lissa7zz/clipfetch/actions/workflows/ci.yml)
[![GitHub release](https://img.shields.io/github/v/release/Lissa7zz/clipfetch)](https://github.com/Lissa7zz/clipfetch/releases/latest)

**⬇️ [下载最新 Windows 版本](https://github.com/Lissa7zz/clipfetch/releases/latest)**

# 📥 ClipFetch · 净取

&nbsp;&nbsp;&nbsp;&nbsp;ClipFetch（中文名：**净取**）是一个在 Windows 本机运行的抖音与哔哩哔哩
公开内容下载工具。可以粘贴一条或最多 20 条分享链接，查看实际可用清晰度、分 P 与图片，
选择需要的媒体后保存到自己的目录。

&nbsp;&nbsp;&nbsp;&nbsp;操作页面在默认浏览器打开，解析和下载由只监听 `127.0.0.1` 的 Waitress
进程执行。页面支持手机宽度，但不是远程或局域网服务，也不会把媒体上传到第三方服务器。

v1.2 界面采用 **安静的工作台** 节奏：开始态聚焦粘贴链接，解析成功后收起大标题与完整输入区，
把作品、规格、保存去向和最终文件名收进一张交付卡；下载工作进入有高度限制的“当前任务”栏，
完整记录放入任务中心。视频与图片模式各自只保留一个主操作，加入队列后变为持久的“查看进度”。

## 🖼️界面演示

![ClipFetch 桌面界面](assets/demo.png)

![ClipFetch 手机界面](assets/demo-mobile.png)

## 💾下载 Windows 版

最新版本提供完整的 Windows x64 便携包：

- `净取.exe` 主程序
- 内置 yt-dlp、FFmpeg、Flask、Waitress、Pillow 与托盘支持
- `SHA256SUMS.txt` 和 ZIP 的独立 SHA-256 文件
- MIT 许可证、中文使用说明和第三方组件声明

[下载最新 Windows 版本](https://github.com/Lissa7zz/clipfetch/releases/latest)

支持 Windows 10 和 Windows 11 x64。请完整解压压缩包，保留与 `净取.exe` 同级的
`_internal` 文件夹，然后双击 `净取.exe`。便携版不需要另外安装 Python 或 FFmpeg。

当前可执行文件没有代码签名，Windows SmartScreen 可能显示“未知发布者”。运行前请用
Release 中的 SHA-256 校验 ZIP，再选择“更多信息 → 仍要运行”。

## ✨功能

- 提取并严格校验具体的抖音、哔哩哔哩作品链接
- 开始 / 确认 / 执行三态渐进布局，结果态折叠为紧凑“解析下一条”
- 确认卡展示保存目录、预计文件名或图集文件夹，每种模式只有主操作按钮
- 混合内容用视频/图片模式切换，不再并排两个同权重 CTA
- 右栏限制在视口内，只保留当前任务与最近完成；全部任务进入任务中心
- 批量托盘显示成功/失败总数，失败链接可展开原因并原地重试
- 修复图片-only 结果对视频控件的错误假设；图集支持灯箱、左右键切换和懒加载
- 入队后保持“已加入队列 · 查看进度”，移动端提供可点击进度条和吸底主操作
- 顶栏收口为任务、设置与“更多”，诊断、更新和退出移入菜单
- 设置按基础、下载、高级 Cookie 与关于支持分组，Cookie 可通过本机文件选择器指定
- 取消解析使用中性提示并保留旧结果，新解析失败也不会丢失当前工作上下文
- 展开 `v.douyin.com`、`b23.tv` 短链接，不再从任意页面 HTML 抓取第一个作品
- 保存抖音公开视频的普通播放流
- 抖音图集缩略图预览、多选和单张/部分下载
- B 站视频展示真实分辨率、编码、FPS、预计大小与音轨信息
- 支持 B 站多 P 选择
- 4K 仅提供 HEVC/AV1 时不会静默降成 1080P H.264
- 解析后复用 B 站媒体地址，下载阶段不再完整重复提取
- yt-dlp 被风控时回退到公开 `view`/`playurl` 接口
- FFmpeg 流复制合并音视频，不重新编码，并在完成后执行解码校验
- 408/425/429/5xx/连接中断自动退避重试，并通过 HTTP Range 续传
- Pillow 深校验图片、FFmpeg 深校验视频，伪装 MIME、截断和空文件不会标记完成
- 任务取消、失败重试、移除、打开文件夹、复制路径
- 任务与设置原子 JSON 持久化；上次中断的任务会标记并支持重试
- 最多 20 条链接批量解析，并可在多个成功结果之间切换
- 异步解析阶段、耗时、取消、单飞去重与 3 分钟短缓存
- 队列筛选、增量轮询、多标签同步和移动端迷你进度条
- 可选 Netscape `cookies.txt`，只读取用户明确选择的文件，绝不自动读取浏览器 Cookie
- Windows 单实例锁、系统托盘、服务就绪后再打开浏览器
- 随机会话令牌、Host/Origin 校验、CSP、图片白名单与逐跳/内网/大小限制
- 版本诊断、脱敏轮转日志、更新检查与日志一键导出

## 🚀快速开始

从源码运行时需要 Python 3.11 或更高版本。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

本机服务就绪后会自动打开页面。开发时可使用：

```powershell
.\.venv\Scripts\python.exe run.py --no-browser
.\.venv\Scripts\python.exe run.py --no-tray
```

默认保存目录为 `下载\净取`，可以在页面、设置对话框或系统文件夹窗口中更换。关闭浏览器
标签页不会退出后台服务；可以点击“退出程序”、使用托盘菜单，或者再次双击程序回到已有的
单实例。

## 🧩工作原理

ClipFetch 不会录屏、不会逐像素擦除水印，也不会绕过 DRM。程序请求公开网页或分享页
已经提供的媒体地址，再下载服务器返回的数据。

- 抖音分享页中的 `_ROUTER_DATA` 提供作品元数据、图片与播放地址。程序要求作品编号与
  链接一致，找不到时拒绝使用推荐作品的第一项。
- B 站优先使用 yt-dlp 解析。遇到 HTTP 412/风控时，使用匿名会话调用公开
  `view` 与 `playurl` 接口，并为风控、地区、登录、删除等状态返回不同错误码与文案。
- 独立 DASH 视频/音频流会直接下载并由 FFmpeg 流复制合并；不同质量使用独立临时文件，
  旧文件不会冒充新画质的成功结果。
- 图片与直链视频使用随机任务临时文件、Range 续传、文件头识别、真实解码校验与原子重命名。
- 解析与下载都在请求线程之外运行；直链在分块之间检查取消，FFmpeg 进程也会被终止和清理。

私密、已删除、仅好友可见、地区限制、DRM 或必须登录的内容不会被解锁。用户主动选择的
`cookies.txt` 只用于访问该账号本来已有权限的媒体。平台规则和接口可能随时变化。

## 🛠️开发

安装固定版本的开发依赖并运行全部检查：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe -m ruff check app tests run.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tests\e2e_smoke.py
```

构建 Windows 便携版与 ZIP：

```powershell
.\build.ps1
```

构建产物：

- `outputs\ClipFetch-Windows\`
- `outputs\ClipFetch-Windows-x64.zip`
- `outputs\ClipFetch-Windows-x64.zip.sha256`

CI 覆盖 Python 3.11–3.14、ruff、浏览器 E2E 和 Windows 打包程序启动冒烟。手动触发的
**Live Link Matrix** 工作流可输入最多 20 条公开链接，并生成 `live-matrix.json`，记录
成功、预期失败与意外异常。

主要模块：

- `app/extractors.py`：严格链接校验、抖音/B 站解析、API 回退、画质元数据
- `app/downloads.py`：任务、持久化、取消、重试、校验、图集选择与 FFmpeg 合并
- `app/server.py`：带令牌的本机 API、异步解析、诊断与安全图片代理
- `app/state.py` / `app/runtime.py`：原子状态、日志、脱敏和版本信息
- `run.py`：Waitress 生命周期、单实例、就绪探测、托盘与浏览器失败兜底
- `app/static/`、`app/templates/`：响应式本地界面

## 🗺️路线图

- MSI 安装包与可选 Authenticode 代码签名
- 仅音频、字幕和封面导出模式
- 命名模板、深色主题与完整英文界面
- 更多图文内容格式与持续维护的平台适配器

## 📚第三方组件

- yt-dlp：B 站公开内容解析与可选的账号授权 Cookie
- FFmpeg（imageio-ffmpeg）：流复制封装与解码校验
- Flask、Waitress：本机 HTTP 服务
- Pillow：图片解码校验与托盘图标生成
- pystray：系统托盘
- Lucide：界面图标

FFmpeg 源码、GPL 分发信息和各组件许可证见
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。

## 👤开发者

- 开发者：Lissa7zz
- AI 协作：OpenAI Codex
- 联系邮箱：[millergordon72@gmail.com](mailto:millergordon72@gmail.com)

## ⚖️许可证

Copyright (C) 2026 Lissa7zz

ClipFetch 自身源码基于 [MIT License](LICENSE) 发布。随包提供的第三方程序与组件仍遵循
各自许可证。

软件按“现状”提供，不附带任何明示或暗示担保。请只下载你有权保存和使用的内容，并遵守
适用平台规则与著作权要求。

---

<p align="center"><em>只保存你有权保留的内容。</em></p>
