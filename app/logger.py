"""Consistent JSON logging for application, worker and standard-library logs."""

import logging
import sys
from threading import Lock

import structlog

from app.config import get_settings

_config_lock = Lock()
_configured = False


def configure_logging() -> None:
    """Call once at each API/worker entry point, before binding log context."""
    global _configured

    with _config_lock:
        if _configured:
            return

        # Use the same metadata for structlog and standard-library messages.
        shared_processors = [
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
        ]

        structlog.configure(
            processors=[
                structlog.stdlib.filter_by_level,
                *shared_processors,
                structlog.stdlib.PositionalArgumentsFormatter(),
                structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
            ],
            context_class=dict,
            logger_factory=structlog.stdlib.LoggerFactory(),
            wrapper_class=structlog.stdlib.BoundLogger,
            cache_logger_on_first_use=True,
        )

        # ProcessorFormatter unifies logs emitted by Uvicorn, ARQ and SQLAlchemy.
        formatter = structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared_processors,
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.StackInfoRenderer(),
                structlog.processors.format_exc_info,
                structlog.processors.JSONRenderer(),
            ],
        )

        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(formatter)

        # A single stdout handler prevents duplicate logs in Docker.
        root = logging.getLogger()
        root.handlers[:] = [handler]
        root.setLevel(get_settings().log_level)

        for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "arq"):
            library_logger = logging.getLogger(name)
            library_logger.handlers.clear()
            library_logger.setLevel(logging.NOTSET)
            library_logger.propagate = True

        _configured = True


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    # Lazy proxies allow modules to declare loggers before startup.
    return structlog.get_logger(name)
