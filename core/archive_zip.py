"""Safe ZIP inspection/streaming for Phase 1A.

Only regular files/directories, ZIP_STORED/ZIP_DEFLATED, unencrypted entries are
accepted. Nothing is extracted to disk by this module. Entry names are decoded
and normalized to '/' before path validation; we never rely on zipfile's
platform-dependent filename separator handling.
"""

from __future__ import annotations

import hashlib
import os
import stat
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .errors import ArchiveError
from .fsutil import CHUNK_SIZE
from .path_guard import validate_relpath

DEFAULT_MAX_FILES = 20_000
DEFAULT_MAX_UNPACKED_BYTES = 2 * 1024 * 1024 * 1024
DEFAULT_MAX_RATIO = 200.0
_RATIO_CHECK_MIN_SIZE = 8 * 1024 * 1024


@dataclass(frozen=True)
class ArchiveEntry:
    name: str
    raw_name: str
    is_dir: bool
    file_size: int
    compress_size: int
    compress_type: int
    flag_bits: int
    zinfo: zipfile.ZipInfo


def _decode_name(info: zipfile.ZipInfo) -> str:
    orig = info.orig_filename
    if info.flag_bits & 0x800:
        return orig
    # Python decoded non-UTF8-flagged names as cp437. Some Windows zip tools
    # emit UTF-8/GB18030 without setting bit 11; try strict UTF-8 then GB18030.
    try:
        raw = orig.encode("cp437")
    except UnicodeEncodeError:
        return orig
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return orig


class ArchiveReader:
    def __init__(
        self,
        path: os.PathLike[str] | str,
        *,
        max_files: int = DEFAULT_MAX_FILES,
        max_unpacked_bytes: int = DEFAULT_MAX_UNPACKED_BYTES,
        max_ratio: float = DEFAULT_MAX_RATIO,
    ) -> None:
        self.path = Path(path)
        self.max_files = max_files
        self.max_unpacked_bytes = max_unpacked_bytes
        self.max_ratio = max_ratio
        self._zip: zipfile.ZipFile | None = None
        self.entries: dict[str, ArchiveEntry] = {}
        self.ordered: tuple[ArchiveEntry, ...] = ()
        self.raw_name_count_with_backslash = 0
        try:
            self._zip = zipfile.ZipFile(self.path, "r")
        except (OSError, zipfile.BadZipFile) as exc:
            raise ArchiveError(f"not a readable ZIP archive: {self.path}: {exc}") from exc
        try:
            self._validate()
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self._zip is not None:
            try:
                self._zip.close()
            finally:
                self._zip = None

    def __enter__(self) -> "ArchiveReader":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _validate(self) -> None:
        assert self._zip is not None
        infos = self._zip.infolist()
        if len(infos) > self.max_files:
            raise ArchiveError(f"archive has too many entries ({len(infos)} > {self.max_files})", code="ARCHIVE_TOO_MANY_FILES")
        total_unpacked = 0
        total_compressed = 0
        entries: dict[str, ArchiveEntry] = {}
        folded: dict[str, str] = {}
        file_folded: set[str] = set()
        for info in infos:
            if info.flag_bits & 0x1 or info.flag_bits & 0x40:
                raise ArchiveError(f"encrypted ZIP entry is not supported: {info.orig_filename}", code="ARCHIVE_ENCRYPTED")
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise ArchiveError(
                    f"unsupported ZIP compression method {info.compress_type} for {info.orig_filename}",
                    code="ARCHIVE_COMPRESSION_UNSUPPORTED",
                )
            raw = _decode_name(info)
            if "\x00" in raw:
                raise ArchiveError("NUL byte in ZIP entry name", code="ARCHIVE_BAD_PATH")
            if "\\" in raw:
                self.raw_name_count_with_backslash += 1
            normalized = raw.replace("\\", "/")
            if normalized.startswith("/"):
                raise ArchiveError(f"absolute ZIP entry path is forbidden: {raw!r}", code="ARCHIVE_TRAVERSAL")
            is_dir = normalized.endswith("/")
            check_name = normalized[:-1] if is_dir else normalized
            try:
                name = validate_relpath(check_name, field="archive entry")
            except Exception as exc:
                raise ArchiveError(f"unsafe ZIP entry name {raw!r}: {exc}", code="ARCHIVE_TRAVERSAL") from exc
            if is_dir:
                # Keep the trailing slash for directory entry keys (the
                # validator intentionally receives the slash-trimmed form).
                name = normalized
            elif name != normalized:
                name = normalized  # defensive; validation never changes path
            # Unix mode bits, when supplied, must be regular/directory only.
            mode = (info.external_attr >> 16) & 0xFFFF
            fmt = stat.S_IFMT(mode)
            if fmt == stat.S_IFLNK:
                raise ArchiveError(f"symlink entry is forbidden: {name}", code="ARCHIVE_LINK_FORBIDDEN")
            if fmt not in (0, stat.S_IFREG, stat.S_IFDIR):
                raise ArchiveError(f"special file entry is forbidden: {name}", code="ARCHIVE_LINK_FORBIDDEN")
            if fmt == stat.S_IFDIR and not is_dir:
                raise ArchiveError(f"directory mode on non-directory entry: {name}", code="ARCHIVE_LINK_FORBIDDEN")
            if is_dir and info.file_size != 0:
                raise ArchiveError(f"directory entry has nonzero size: {name}", code="ARCHIVE_INVALID")
            if not is_dir and fmt == stat.S_IFDIR:
                raise ArchiveError(f"directory type on file entry: {name}", code="ARCHIVE_INVALID")
            cf = name.casefold()
            if cf in folded:
                raise ArchiveError(f"case-insensitive duplicate ZIP entry: {name!r} vs {folded[cf]!r}", code="ARCHIVE_DUPLICATE_NAME")
            folded[cf] = name
            size = int(info.file_size)
            csize = int(info.compress_size)
            total_unpacked += size
            total_compressed += csize
            if total_unpacked > self.max_unpacked_bytes:
                raise ArchiveError(
                    f"archive declared unpacked size exceeds limit ({self.max_unpacked_bytes} bytes)",
                    code="ARCHIVE_TOO_LARGE",
                )
            if not is_dir and size >= _RATIO_CHECK_MIN_SIZE:
                ratio = size / max(csize, 1)
                if ratio > self.max_ratio:
                    raise ArchiveError(
                        f"suspicious compression ratio {ratio:.1f} for {name}",
                        code="ARCHIVE_RATIO_TOO_HIGH",
                    )
            if not is_dir:
                file_folded.add(cf)
            entries[name] = ArchiveEntry(
                name=name,
                raw_name=raw,
                is_dir=is_dir,
                file_size=size,
                compress_size=csize,
                compress_type=info.compress_type,
                flag_bits=info.flag_bits,
                zinfo=info,
            )
        if total_unpacked >= _RATIO_CHECK_MIN_SIZE:
            # Forged headers may claim compress_size == 0; treat that as one
            # compressed byte (same fail-closed denominator as per-member
            # checks) instead of silently skipping the aggregate guard.
            total_ratio = total_unpacked / max(total_compressed, 1)
            if total_ratio > self.max_ratio:
                raise ArchiveError(
                    f"aggregate compression ratio {total_ratio:.1f} exceeds limit {self.max_ratio}",
                    code="ARCHIVE_RATIO_TOO_HIGH",
                )
        # A regular-file entry may not also be the parent path of another entry.
        for cf in folded:
            parts = cf.split("/")
            for n in range(1, len(parts)):
                if "/".join(parts[:n]) in file_folded:
                    raise ArchiveError(f"ZIP entry path conflicts with file parent: {folded[cf]}", code="ARCHIVE_PATH_CONFLICT")
        self.entries = entries
        self.ordered = tuple(entries.values())
        self.total_unpacked = total_unpacked
        self.total_compressed = total_compressed

    def get(self, name: str) -> ArchiveEntry:
        if not isinstance(name, str) or name not in self.entries:
            raise ArchiveError(f"archive member not found: {name!r}", code="ARCHIVE_MEMBER_MISSING")
        entry = self.entries[name]
        if entry.is_dir:
            raise ArchiveError(f"archive member is a directory, not a file: {name}", code="ARCHIVE_NOT_A_FILE")
        return entry

    def open(self, name: str):
        entry = self.get(name)
        assert self._zip is not None
        return self._zip.open(entry.zinfo, "r")

    def iter_chunks(self, name: str, chunk_size: int = CHUNK_SIZE):
        entry = self.get(name)
        seen = 0
        try:
            with self.open(name) as fh:
                while True:
                    chunk = fh.read(chunk_size)
                    if not chunk:
                        break
                    seen += len(chunk)
                    if seen > entry.file_size or seen > self.max_unpacked_bytes:
                        raise ArchiveError(f"member expanded beyond declared size: {name}", code="ARCHIVE_SIZE_MISMATCH")
                    yield chunk
        except ArchiveError:
            raise
        except (zipfile.BadZipFile, RuntimeError, EOFError, OSError) as exc:
            raise ArchiveError(f"failed to read archive member {name}: {exc}", code="ARCHIVE_READ_ERROR") from exc
        if seen != entry.file_size:
            raise ArchiveError(f"member read size mismatch for {name}: {seen} != {entry.file_size}", code="ARCHIVE_SIZE_MISMATCH")

    def read_bytes(self, name: str, *, max_bytes: int | None = None) -> bytes:
        entry = self.get(name)
        if max_bytes is not None and entry.file_size > max_bytes:
            raise ArchiveError(
                f"member {name} exceeds read limit ({entry.file_size} > {max_bytes} bytes)",
                code="ARCHIVE_LIMIT_EXCEEDED",
            )
        chunks = []
        seen = 0
        for chunk in self.iter_chunks(name):
            seen += len(chunk)
            if max_bytes is not None and seen > max_bytes:
                raise ArchiveError(
                    f"member {name} exceeds read limit (> {max_bytes} bytes)",
                    code="ARCHIVE_LIMIT_EXCEEDED",
                )
            chunks.append(chunk)
        if seen != entry.file_size:
            raise ArchiveError(f"member read size mismatch for {name}", code="ARCHIVE_SIZE_MISMATCH")
        return b"".join(chunks)

    def sha256(self, name: str) -> str:
        h = hashlib.sha256()
        for chunk in self.iter_chunks(name):
            h.update(chunk)
        return h.hexdigest()
