from __future__ import annotations

import logging
import os
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

APP_NAME = "ClipFetch"
VERSION = "1.1.0"

_URL_RE = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)
_SECRET_QUERY_RE = re.compile(
    r"(?i)(token|signature|sig|auth|key|expires|expire|deadline|w_rid|buvid)=([^&\s]+)"
)
_LOGGING_READY = False


def data_dir() -> Path:
    override = os.environ.get("CLIPFETCH_DATA_DIR")
    if override:
        root = Path(override)
    elif os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_NAME
    else:
        root = Path.home() / ".local" / "share" / APP_NAME.lower()
    root.mkdir(parents=True, exist_ok=True)
    return root


def logs_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def temp_dir() -> Path:
    path = data_dir() / "temp"
    path.mkdir(parents=True, exist_ok=True)
    return path


def sanitize_log_text(value: object) -> str:
    text = str(value)

    def replace_url(match: re.Match[str]) -> str:
        url = match.group(0)
        base = url.split("?", 1)[0]
        return _SECRET_QUERY_RE.sub(r"\1=[redacted]", base)

    return _URL_RE.sub(replace_url, text)[:6000]


def configure_logging() -> logging.Logger:
    global _LOGGING_READY
    logger = logging.getLogger("clipfetch")
    if _LOGGING_READY:
        return logger
    logger.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    handler = RotatingFileHandler(
        logs_dir() / "clipfetch.log",
        maxBytes=1_500_000,
        backupCount=3,
        encoding="utf-8",
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    logger.propagate = False
    _LOGGING_READY = True
    return logger


def log_event(level: int, message: str, *args: object) -> None:
    logger = configure_logging()
    safe_message = sanitize_log_text(message)
    safe_args = tuple(sanitize_log_text(arg) for arg in args)
    logger.log(level, safe_message, *safe_args)

