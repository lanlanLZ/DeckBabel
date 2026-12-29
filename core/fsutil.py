"""Small, cross-platform durability helpers used by the transaction engine."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path

CHUNK_SIZE = 1024 * 1024


def sha256_file(path: os.PathLike[str] | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def lstat_or_none(path: os.PathLike[str] | str):
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def fsync_dir(path: os.PathLike[str] | str) -> None:
    """Persist directory entries when the OS supports directory fsync.

    Windows cannot open arbitrary directories with os.open; on that platform
    best-effort directory sync is skipped. File contents are always fsynced.
    """

    if os.name == "nt":
        return
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    try:
        fd = os.open(os.fspath(path), flags)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        n = os.write(fd, view)
        if n <= 0:
            raise OSError("short write")
        view = view[n:]


def copy_file_fsync(src: os.PathLike[str] | str, dst: os.PathLike[str] | str) -> tuple[int, str]:
    """Create a new destination file (must not exist), copy, fsync, return (size, sha256)."""

    h = hashlib.sha256()
    size = 0
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(os.fspath(dst), flags, 0o600)
    try:
        with open(src, "rb") as inp:
            while True:
                chunk = inp.read(CHUNK_SIZE)
                if not chunk:
                    break
                write_all(fd, chunk)
                h.update(chunk)
                size += len(chunk)
        os.fsync(fd)
    finally:
        os.close(fd)
    return size, h.hexdigest()


def write_bytes_fsync_new(dst: os.PathLike[str] | str, data: bytes, mode: int = 0o600) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(os.fspath(dst), flags, mode)
    try:
        write_all(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_write_json(path: os.PathLike[str] | str, value: object) -> None:
    """Write JSON using a same-directory temp file, fsync, os.replace, fsync dir."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        try:
            write_all(fd, payload)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
        fsync_dir(path.parent)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def require_regular_or_absent(path: os.PathLike[str] | str) -> os.stat_result | None:
    """Return lstat for an existing regular file, None if absent; reject symlinks/non-files."""

    st = lstat_or_none(path)
    if st is None:
        return None
    if stat.S_ISLNK(st.st_mode):
        raise OSError(f"symbolic link not allowed: {path}")
    if not stat.S_ISREG(st.st_mode):
        raise OSError(f"not a regular file: {path}")
    return st
