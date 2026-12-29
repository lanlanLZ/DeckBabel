"""Path validation and symlink/reparse-point guards for all target locations."""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from .errors import PathSecurityError
from .fsutil import lstat_or_none

_DRIVE = re.compile(r"^[A-Za-z]:")
_WINDOWS_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.IGNORECASE)
_BIDI_CONTROLS = {"\u202a", "\u202b", "\u202c", "\u202d", "\u202e", "\u2066", "\u2067", "\u2068", "\u2069"}
_FORBIDDEN_SUFFIXES = {
    ".dll", ".exe", ".so", ".dylib", ".bat", ".cmd", ".com", ".ps1", ".psm1",
    ".psd1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msi", ".msp",
    ".scr", ".cpl", ".pif", ".lnk", ".reg", ".jar", ".py", ".pyw", ".sh",
    ".asi", ".pyd", ".pyc", ".pyo", ".ocx", ".sys", ".drv", ".hta", ".dpk",
}
_FORBIDDEN_COMPONENTS = {
    "bepinex", "doorstop", "winhttp.dll", "winmm.dll", "version.dll",
    "dsound.dll", "dinput8.dll", "dbghelp.dll", "doorstop_config.ini",
}


def validate_relpath(value: object, *, field: str = "path") -> str:
    """Validate a manifest/target path. Returns canonical forward-slash form."""

    if not isinstance(value, str) or not value:
        raise PathSecurityError(f"{field}: must be a non-empty string")
    if len(value) > 1024:
        raise PathSecurityError(f"{field}: path too long")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise PathSecurityError(f"{field}: control character or NUL is forbidden")
    if any(ch in _BIDI_CONTROLS for ch in value):
        raise PathSecurityError(f"{field}: Unicode bidirectional control character is forbidden")
    if "\\" in value:
        raise PathSecurityError(f"{field}: backslash is forbidden; use '/'")
    if value.startswith("/"):
        raise PathSecurityError(f"{field}: absolute path is forbidden")
    if _DRIVE.match(value):
        raise PathSecurityError(f"{field}: drive letter is forbidden")
    if "//" in value:
        raise PathSecurityError(f"{field}: empty path component is forbidden")
    if ":" in value:
        raise PathSecurityError(f"{field}: colon is forbidden")
    parts = value.split("/")
    for part in parts:
        if part in ("", ".", ".."):
            raise PathSecurityError(f"{field}: '.' and '..' components are forbidden")
        if part.endswith(" ") or part.endswith("."):
            raise PathSecurityError(f"{field}: trailing space/dot in component is forbidden")
        if part.strip() == "":
            raise PathSecurityError(f"{field}: blank path component is forbidden")
        if len(part.encode("utf-8")) > 255:
            raise PathSecurityError(f"{field}: single path component exceeds 255 UTF-8 bytes")
        if _WINDOWS_RESERVED.match(part):
            raise PathSecurityError(f"{field}: Windows reserved device name is forbidden")
    return value


def is_forbidden_payload_path(relpath: str) -> bool:
    """Return True for executable/runtime-injection payloads banned in v0.1."""

    low = relpath.casefold()
    parts = low.split("/")
    if any(p in _FORBIDDEN_COMPONENTS for p in parts):
        return True
    if any(p.startswith("bepinex") for p in parts):
        return True
    if low.endswith(".doorstop_version") or "winhttp" in parts[-1]:
        return True
    if any(parts[-1].endswith(sfx) for sfx in _FORBIDDEN_SUFFIXES):
        return True
    # Versioned shared objects (libfoo.so.1, libfoo.so.1.2) are still native code.
    return ".so." in parts[-1]


def is_link_like(path: Path, st: os.stat_result | None = None) -> bool:
    st = st if st is not None else lstat_or_none(path)
    if st is None:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    if os.name == "nt":
        try:
            if os.path.isjunction(os.fspath(path)):
                return True
        except (AttributeError, OSError):
            pass
        attrs = getattr(st, "st_file_attributes", 0)
        if attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            return True
    return False


@dataclass(frozen=True)
class GuardedPath:
    root: Path
    relative: str
    path: Path
    stat: os.stat_result | None

    @property
    def exists(self) -> bool:
        return self.stat is not None


def guard_path(
    root: os.PathLike[str] | str,
    relpath: str,
    *,
    field: str = "path",
    allow_missing_parents: bool = False,
    must_be_file_if_exists: bool = True,
) -> GuardedPath:
    """Resolve relpath under root without traversing symlinks/reparse points.

    The root itself may be a user-selected directory path (resolved once).
    Intermediate components must be real directories; the leaf may be absent.
    """

    rel = validate_relpath(relpath, field=field)
    try:
        root_path = Path(root).resolve(strict=True)
    except OSError as exc:
        raise PathSecurityError(f"root cannot be resolved: {root}", code="TARGET_ROOT_INVALID") from exc
    if not root_path.is_dir():
        raise PathSecurityError(f"root is not a directory: {root_path}", code="TARGET_ROOT_INVALID")
    def exact_case_matches(directory: Path, component: str, field: str) -> list[str]:
        """Return all entries equal under casefold; detect Linux case ambiguity.

        v0.1 recipes use canonical case from the archive. On a case-sensitive
        filesystem, writing ``Content/Paks`` when ``content/paks`` already
        exists would create a second tree that Windows/Wine may resolve
        differently. Refuse both an unmatched variant and duplicate variants.
        """
        try:
            with os.scandir(directory) as it:
                matches = [entry.name for entry in it if entry.name.casefold() == component.casefold()]
        except OSError as exc:
            raise PathSecurityError(f"{field}: cannot inspect directory {directory}: {exc}", code="TARGET_CASE_CHECK_FAILED") from exc
        if any(name != component for name in matches):
            raise PathSecurityError(
                f"{field}: case-insensitive path collision for {component!r} under {directory}: {matches!r}",
                code="TARGET_CASE_COLLISION",
            )
        return matches

    cur = root_path
    parts = rel.split("/")
    for part in parts[:-1]:
        matches = exact_case_matches(cur, part, field)
        cur = cur / part
        st = lstat_or_none(cur)
        if st is None and matches:
            # Defense in depth for case-insensitive filesystems whose scandir
            # spelling differs from the requested component.
            raise PathSecurityError(f"{field}: case-insensitive path collision for {part!r}", code="TARGET_CASE_COLLISION")
        if st is None:
            if allow_missing_parents:
                return GuardedPath(root_path, rel, root_path / Path(*parts), None)
            raise PathSecurityError(
                f"{field}: target parent directory is missing: {Path(*parts[:-1]).as_posix()}",
                code="TARGET_PARENT_MISSING",
            )
        if is_link_like(cur, st):
            raise PathSecurityError(f"{field}: symbolic link/reparse point component is forbidden", code="TARGET_SYMLINK")
        if not stat.S_ISDIR(st.st_mode):
            raise PathSecurityError(f"{field}: path component is not a directory", code="TARGET_PARENT_NOT_DIR")
    leaf_matches = exact_case_matches(cur, parts[-1], field)
    leaf = cur / parts[-1]
    st = lstat_or_none(leaf)
    if st is None and leaf_matches:
        raise PathSecurityError(f"{field}: case-insensitive path collision for {parts[-1]!r}", code="TARGET_CASE_COLLISION")
    if st is not None:
        if is_link_like(leaf, st):
            raise PathSecurityError(f"{field}: symbolic link/reparse point target is forbidden", code="TARGET_SYMLINK")
        if must_be_file_if_exists and not stat.S_ISREG(st.st_mode):
            raise PathSecurityError(f"{field}: target exists but is not a regular file", code="TARGET_NOT_REGULAR")
    return GuardedPath(root_path, rel, leaf, st)
