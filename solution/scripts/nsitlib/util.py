"""Small shared helpers: project root, time, atomic writes, locking, token caps.

Standard library only, Python >= 3.9.
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import os
import tempfile

try:  # POSIX only; on other systems writes are simply not locked.
    import fcntl  # type: ignore
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore

NSIT_DIR = os.path.join(".claude", "nsit")
CHILD_ENV = "NSIT_CHILD"  # set by our own child processes; hooks exit early when present


def project_root(hint: str | None = None) -> str:
    """Resolve the project folder: explicit hint, NSIT_PROJECT_DIR, CLAUDE_PROJECT_DIR, git root, cwd."""
    for cand in (hint, os.environ.get("NSIT_PROJECT_DIR"), os.environ.get("CLAUDE_PROJECT_DIR")):
        if cand and os.path.isdir(cand):
            return os.path.abspath(cand)
    cur = os.path.abspath(os.getcwd())
    probe = cur
    while True:
        if os.path.exists(os.path.join(probe, ".git")):
            return probe
        parent = os.path.dirname(probe)
        if parent == probe:
            return cur
        probe = parent


def nsit_path(root: str, *parts: str) -> str:
    return os.path.join(root, NSIT_DIR, *parts)


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def today() -> str:
    return now_iso()[:10]


def read_text(path: str, default: str = "") -> str:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return default


def atomic_write(path: str, text: str) -> bool:
    """Write text atomically. Returns True if the file content changed."""
    if os.path.exists(path) and read_text(path, default="\0") == text:
        return False
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".nsit-", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return True


@contextlib.contextmanager
def locked(root: str):
    """Exclusive lock over the project's nsit store (hooks may run concurrently)."""
    folder = nsit_path(root)
    os.makedirs(folder, exist_ok=True)
    fh = open(os.path.join(folder, ".lock"), "a+")
    try:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()


def approx_tokens(text: str) -> int:
    """Cheap token estimate used for budgets (chars / 4, rounded up)."""
    return (len(text) + 3) // 4


def cap_text(text: str, max_tokens: int, marker: str = "\n[nsit: truncated to fit the context budget]") -> str:
    """Trim text to an approximate token budget, cutting at a line boundary."""
    limit = max_tokens * 4
    if len(text) <= limit:
        return text
    room = max(0, limit - len(marker))
    cut = text[:room]
    nl = cut.rfind("\n")
    if nl > room // 2:
        cut = cut[:nl]
    return cut + marker
