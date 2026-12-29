"""Local rotating log (max ~1 MB total). Never logs draft text or file contents."""
import logging
from logging.handlers import RotatingFileHandler

from .paths import LOG_DIR, LOG_PATH

_log = None


def get_log() -> logging.Logger:
    global _log
    if _log is None:
        _log = logging.getLogger("avengers")
        _log.setLevel(logging.INFO)
        if not _log.handlers:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            h = RotatingFileHandler(LOG_PATH, maxBytes=512_000, backupCount=1, encoding="utf-8")
            h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            _log.addHandler(h)
        _log.propagate = False
    return _log
