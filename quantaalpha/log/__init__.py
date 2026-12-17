"""
AlphaAgent logging module - compatibility layer.

Maps alphaagent.log to rdagent.log so all alphaagent.log imports work.
Provides AlphaAgent-specific APIs: log_trace_path, set_trace_path.
"""

from pathlib import Path
try:
    from rdagent.log import rdagent_logger as _rdagent_logger
    from rdagent.log.utils import LogColors
    _has_rdagent = True
except ModuleNotFoundError as exc:
    if exc.name != "rdagent":
        raise
    from contextlib import nullcontext
    from types import SimpleNamespace
    import logging

    class LogColors:
        MAGENTA = CYAN = BOLD = END = ""

    class LocalLog:
        """Keep the native loop usable without installing the RD-Agent services."""
        storage = SimpleNamespace(path=Path("data/results"))

        def tag(self, *args, **kwargs):
            return nullcontext()

        def log_object(self, obj, *, tag):
            logging.getLogger("quantaalpha").debug("%s: %s", tag, type(obj).__name__)

        def __getattr__(self, name):
            return getattr(logging.getLogger("quantaalpha"), name)

        def info(self, message, *args, tag=None, **kwargs):
            logging.getLogger("quantaalpha").info(message, *args, **kwargs)

    _has_rdagent = False
    _rdagent_logger = LocalLog()


class _AlphaAgentLoggerWrapper:
    """
    Wraps rdagent_logger and adds log_trace_path / set_trace_path. Other attributes/methods delegate to rdagent_logger.
    """

    def __init__(self, inner):
        object.__setattr__(self, "_inner", inner)

    # ---------- AlphaAgent extension ----------
    @property
    def log_trace_path(self) -> Path:
        """Return current log trace path."""
        return self._inner.storage.path

    def set_trace_path(self, path) -> None:
        """Set new log trace path."""
        if self._inner.storage is None:
            raise RuntimeError("No log storage")
        if not _has_rdagent:
            self._inner.storage.path = Path(path)
            return
        from rdagent.log.storage import FileStorage
        self._inner.storage = FileStorage(Path(path))

    # ---------- Delegate to rdagent_logger ----------
    def __getattr__(self, name):
        return getattr(self._inner, name)

    def __setattr__(self, name, value):
        if name in ("_inner",):
            object.__setattr__(self, name, value)
        else:
            setattr(self._inner, name, value)


logger = _AlphaAgentLoggerWrapper(_rdagent_logger)

__all__ = ["logger", "LogColors"]
