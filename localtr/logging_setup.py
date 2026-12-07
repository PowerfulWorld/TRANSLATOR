"""Rotating file + console logging, UTF-8 safe on Windows consoles.

The file gets one JSON object per line, the console stays human-readable.
That split matters: the question worth asking of these logs is "which formats
fail most often, and which documents needed a human", and grep over prose
cannot answer it.  Anything passed in ``extra={"fields": {...}}`` is merged
into the object, which is how per-document quality counters get there.
"""
from __future__ import annotations

import datetime
import json
import logging
import logging.handlers
import sys
from pathlib import Path

_configured = False

FORMAT = "%(asctime)s %(levelname)-7s [%(name)s] %(message)s"
DATEFMT = "%Y-%m-%d %H:%M:%S"

# Attributes LogRecord always carries; anything else was added by the caller.
_STANDARD = frozenset(vars(logging.LogRecord("", 0, "", 0, "", (), None)))


class JsonFormatter(logging.Formatter):
    """One self-contained JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "time": datetime.datetime.fromtimestamp(
                record.created, datetime.timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload.update(fields)
        for key, value in vars(record).items():
            if key not in _STANDARD and key != "fields":
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        # default=str so a Path or a datetime never costs us a log line.
        return json.dumps(payload, ensure_ascii=False, default=str)


def setup_logging(component: str = "app", level: str | None = None) -> logging.Logger:
    """Configure root logging once; return the logger for this component."""
    global _configured
    from .config import get_config

    cfg = get_config()
    lvl = getattr(logging, (level or cfg.get("logging.level", "INFO")).upper(), logging.INFO)

    if not _configured:
        log_dir: Path = cfg.log_dir
        log_dir.mkdir(parents=True, exist_ok=True)
        root = logging.getLogger()
        root.setLevel(lvl)
        root.handlers.clear()

        fh = logging.handlers.RotatingFileHandler(
            log_dir / f"{component}.log",
            maxBytes=int(cfg.get("logging.max_bytes", 5000000)),
            backupCount=int(cfg.get("logging.backup_count", 5)),
            encoding="utf-8",
        )
        fh.setFormatter(JsonFormatter() if cfg.get("logging.json", True)
                        else logging.Formatter(FORMAT, DATEFMT))
        root.addHandler(fh)

        stream = sys.stderr
        try:  # Windows consoles default to cp1252 and choke on Cyrillic
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
        ch = logging.StreamHandler(stream)
        ch.setFormatter(logging.Formatter(FORMAT, DATEFMT))
        root.addHandler(ch)

        for noisy in ("werkzeug", "urllib3", "PIL", "pdfminer", "fontTools", "pymorphy3"):
            logging.getLogger(noisy).setLevel(logging.WARNING)

        _configured = True

    return logging.getLogger(component)
