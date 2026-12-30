# Third-Party Notices

ClipFetch bundles or depends on the following open-source components. Their
licenses remain in effect; this notice does not replace the original license
texts.

| Component | Version | License | Project |
| --- | --- | --- | --- |
| Flask | 3.1.3 | BSD-3-Clause | https://github.com/pallets/flask |
| requests | 2.34.2 | Apache-2.0 | https://github.com/psf/requests |
| yt-dlp | 2026.12.12 | Unlicense | https://github.com/yt-dlp/yt-dlp |
| imageio-ffmpeg | 0.8.2 | BSD-2-Clause | https://github.com/imageio/imageio-ffmpeg |
| Pillow | 13.0.0 | MIT-CMU | https://github.com/python-pillow/Pillow |
| Waitress | 3.0.2 | ZPL-2.1 | https://github.com/Pylons/waitress |
| pystray | 0.19.5 | LGPL-3.0 | https://github.com/moses-palmer/pystray |
| Lucide | current bundled build | ISC | https://github.com/lucide-icons/lucide |

## FFmpeg binary

The Windows package includes the FFmpeg 9.0.2 essentials build distributed by
imageio-ffmpeg and built by gyan.dev. The embedded build was compiled with
`--enable-gpl --enable-version3` and is distributed under GPL-3.0-or-later.

- FFmpeg source: https://github.com/FFmpeg/FFmpeg
- FFmpeg license information: https://ffmpeg.org/legal.html
- Windows build and corresponding source information: https://www.gyan.dev/ffmpeg/builds/
- imageio-ffmpeg binary provenance: https://github.com/imageio/imageio-ffmpeg

The FFmpeg executable is used only as a local child process for stream-copy
remuxing and quick validation. ClipFetch's own source is licensed separately
under the MIT License in `LICENSE`.
