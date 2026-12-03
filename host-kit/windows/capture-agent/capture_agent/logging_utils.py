"""Console and rotating-file structured logging utilities (stdlib-only)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import sys
from typing import Any

from .config import LoggingConfig

LOGGER_NAME = "capture_agent"


class _JsonLogFormatter(logging.Formatter):
    """Formats log records as single-line JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        event = getattr(record, "event", None)
        if event:
            payload["event"] = event
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict) and fields:
            payload["fields"] = fields
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


class _HumanLogFormatter(logging.Formatter):
    """Formats log records concisely with optional structured key=value fields."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        base = f"{ts} [{record.levelname}] {record.name}: {record.getMessage()}"
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict) and fields:
            kv = " ".join(f"{k}={v}" for k, v in fields.items())
            base = f"{base} | {kv}"
        if record.exc_info:
            base = f"{base}\n{self.formatException(record.exc_info)}"
        return base


def close_logger_handlers(logger: logging.Logger) -> None:
    """Flush, close, and detach all handlers on logger."""
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.flush()
        except Exception:
            pass
        try:
            handler.close()
        except Exception:
            pass


def configure_logging(
    config: LoggingConfig,
    *,
    disable_file: bool = False,
    level_override: str | None = None,
) -> logging.Logger:
    """Configure the capture_agent root logger cleanly (safe to call on reload)."""
    logger = logging.getLogger(LOGGER_NAME)
    close_logger_handlers(logger)

    effective_level_name = (level_override or config.level).upper()
    level = getattr(logging, effective_level_name, logging.INFO)
    logger.setLevel(level)
    logger.propagate = False

    formatter: logging.Formatter = _JsonLogFormatter() if config.json_format else _HumanLogFormatter()

    if config.console:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setLevel(level)
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)

    if not disable_file and config.file is not None:
        try:
            config.file.parent.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                filename=str(config.file),
                maxBytes=config.max_bytes,
                backupCount=config.backup_count,
                encoding="utf-8",
            )
            file_handler.setLevel(level)
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
        except OSError as exc:
            # Fall back to console warning rather than crashing agent startup.
            if not config.console:
                fallback = logging.StreamHandler(sys.stderr)
                fallback.setLevel(level)
                fallback.setFormatter(formatter)
                logger.addHandler(fallback)
            logger.warning("Unable to open rotating log file %s: %s", config.file, exc)

    if not logger.handlers:
        logger.addHandler(logging.NullHandler())

    return logger


def log_event(
    logger: logging.Logger,
    level: int,
    event: str,
    message: str,
    **fields: Any,
) -> None:
    """Emit a structured log record with event name and key-value fields."""
    logger.log(level, message, extra={"event": event, "fields": fields})
