"""Strict parser for sd-patch.json schema v1 (Phase 1A subset)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import ManifestError, UnsupportedPatchError
from .fsutil import sha256_bytes
from .path_guard import is_forbidden_payload_path, validate_relpath

MAX_MANIFEST_BYTES = 2 * 1024 * 1024
_SHA = re.compile(r"^[0-9a-f]{64}$")
_PATCH_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_ALLOWED_ROOTS = {"schema_version", "id", "name", "version", "appid", "platforms", "category", "target_builds", "license", "preconditions", "actions", "notes"}
_ALLOWED_PRECOND = {"dir_exists", "file_exists", "file_absent", "file_contains"}
_ALLOWED_OPS = {"add_file", "replace_file", "remove_if_exists"}


def _no_duplicate_keys(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ManifestError(f"duplicate JSON key: {key!r}")
        out[key] = value
    return out


def _parse_json(raw: bytes) -> Any:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ManifestError("manifest is not valid UTF-8") from exc
    try:
        return json.loads(text, object_pairs_hook=_no_duplicate_keys)
    except ManifestError:
        raise
    except json.JSONDecodeError as exc:
        raise ManifestError(f"manifest JSON parse error: {exc}") from exc


def _check_keys(value: dict, allowed: set[str], field: str) -> None:
    extra = set(value) - allowed
    if extra:
        raise ManifestError(f"{field}: unknown field(s): {', '.join(sorted(extra))}")


def _str(value: Any, field: str, *, max_len: int = 4096, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ManifestError(f"{field}: must be a string")
    if not allow_empty and not value.strip():
        raise ManifestError(f"{field}: must not be empty")
    if len(value) > max_len:
        raise ManifestError(f"{field}: too long")
    return value


def _sha(value: Any, field: str) -> str:
    s = _str(value, field, max_len=64)
    if not _SHA.fullmatch(s.lower()):
        raise ManifestError(f"{field}: must be a 64-character hexadecimal SHA-256")
    return s.lower()


def _bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ManifestError(f"{field}: must be a boolean")
    return value


def _int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ManifestError(f"{field}: must be an integer")
    return value


def _str_list(value: Any, field: str, *, unique: bool = True) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ManifestError(f"{field}: must be an array of strings")
    out = []
    for i, item in enumerate(value):
        out.append(_str(item, f"{field}[{i}]", max_len=256))
    if unique and len({x.casefold() for x in out}) != len(out):
        raise ManifestError(f"{field}: duplicate entries")
    return tuple(out)


@dataclass(frozen=True)
class Precondition:
    kind: str
    path: str
    sha256: str | None = None
    substring: str | None = None
    encoding: str = "utf-8"


@dataclass(frozen=True)
class Action:
    index: int
    op: str
    target: str
    source: str | None = None
    sha256: str | None = None
    expected_original_sha256: str | None = None
    cache_of_source: bool = False
    allow_unknown_original: bool = False


@dataclass(frozen=True)
class Manifest:
    schema_version: int
    id: str
    name: str
    version: str
    appid: int
    platforms: tuple[str, ...]
    category: str
    target_builds: tuple[str, ...]
    license: dict
    preconditions: tuple[Precondition, ...]
    actions: tuple[Action, ...]
    notes: str
    sha256: str


def _parse_license(value: Any) -> dict:
    if not isinstance(value, dict):
        raise ManifestError("license: must be an object")
    allowed = {"translations", "code", "notice", "source"}
    _check_keys(value, allowed, "license")
    out = {}
    for k, v in value.items():
        out[k] = _str(v, f"license.{k}", max_len=2048, allow_empty=True)
    return out


def _parse_precondition(item: Any, i: int) -> Precondition:
    field = f"preconditions[{i}]"
    if not isinstance(item, dict):
        raise ManifestError(f"{field}: must be an object")
    kind = _str(item.get("type"), f"{field}.type", max_len=32)
    if kind not in _ALLOWED_PRECOND:
        raise ManifestError(f"{field}.type: unsupported precondition {kind!r}")
    base = {"type", "path"}
    if kind == "file_exists":
        allowed = base | {"sha256"}
        _check_keys(item, allowed, field)
        path = validate_relpath(item.get("path"), field=f"{field}.path")
        digest = _sha(item["sha256"], f"{field}.sha256") if "sha256" in item else None
        return Precondition(kind=kind, path=path, sha256=digest)
    if kind == "file_contains":
        allowed = base | {"substring", "encoding"}
        _check_keys(item, allowed, field)
        path = validate_relpath(item.get("path"), field=f"{field}.path")
        substring = _str(item.get("substring"), f"{field}.substring", max_len=1024)
        encoding = _str(item.get("encoding", "utf-8"), f"{field}.encoding", max_len=32)
        if encoding not in {"utf-8", "utf-8-sig", "ascii"}:
            raise ManifestError(f"{field}.encoding: only utf-8, utf-8-sig and ascii are supported")
        return Precondition(kind=kind, path=path, substring=substring, encoding=encoding)
    allowed = base
    _check_keys(item, allowed, field)
    path = validate_relpath(item.get("path"), field=f"{field}.path")
    if is_forbidden_payload_path(path):
        raise ManifestError(f"{field}.path: executable/runtime path is not allowed in v0.1")
    return Precondition(kind=kind, path=path)


def _parse_action(item: Any, i: int) -> Action:
    field = f"actions[{i}]"
    if not isinstance(item, dict):
        raise ManifestError(f"{field}: must be an object")
    op = _str(item.get("op"), f"{field}.op", max_len=32)
    if op not in _ALLOWED_OPS:
        raise ManifestError(f"{field}.op: unsupported operation {op!r}")
    target = validate_relpath(item.get("target"), field=f"{field}.target")
    if is_forbidden_payload_path(target):
        raise ManifestError(f"{field}.target: executable/runtime payload is outside v0.1", code="UNSUPPORTED_PAYLOAD")
    if op == "add_file":
        _check_keys(item, {"op", "source", "target", "sha256"}, field)
        source = validate_relpath(item.get("source"), field=f"{field}.source")
        if is_forbidden_payload_path(source):
            raise ManifestError(f"{field}.source: executable/runtime payload is outside v0.1", code="UNSUPPORTED_PAYLOAD")
        digest = _sha(item.get("sha256"), f"{field}.sha256")
        return Action(i, op, target, source=source, sha256=digest)
    if op == "replace_file":
        _check_keys(item, {"op", "source", "target", "sha256", "expected_original_sha256", "allow_unknown_original"}, field)
        source = validate_relpath(item.get("source"), field=f"{field}.source")
        if is_forbidden_payload_path(source):
            raise ManifestError(f"{field}.source: executable/runtime payload is outside v0.1", code="UNSUPPORTED_PAYLOAD")
        digest = _sha(item.get("sha256"), f"{field}.sha256")
        expected = _sha(item["expected_original_sha256"], f"{field}.expected_original_sha256") if "expected_original_sha256" in item else None
        allow_unknown = _bool(item.get("allow_unknown_original", False), f"{field}.allow_unknown_original")
        if expected is None and not allow_unknown:
            raise ManifestError(f"{field}: replace_file requires expected_original_sha256 or allow_unknown_original=true")
        return Action(i, op, target, source=source, sha256=digest, expected_original_sha256=expected, allow_unknown_original=allow_unknown)
    # remove_if_exists
    _check_keys(item, {"op", "target", "expected_original_sha256", "cache_of_source", "allow_unknown_original"}, field)
    expected = _sha(item["expected_original_sha256"], f"{field}.expected_original_sha256") if "expected_original_sha256" in item else None
    allow_unknown = _bool(item.get("allow_unknown_original", False), f"{field}.allow_unknown_original")
    cache_of_source = _bool(item.get("cache_of_source", False), f"{field}.cache_of_source")
    if cache_of_source:
        if not target.endswith(".rpyc"):
            raise ManifestError(f"{field}.cache_of_source: only .rpyc generated-cache removals are permitted")
        if expected is not None or allow_unknown:
            raise ManifestError(f"{field}: cache_of_source cannot be combined with explicit hash/allow_unknown_original")
    elif expected is None and not allow_unknown:
        raise ManifestError(f"{field}: remove_if_exists requires expected_original_sha256, cache_of_source or allow_unknown_original=true")
    return Action(i, op, target, expected_original_sha256=expected, cache_of_source=cache_of_source, allow_unknown_original=allow_unknown)


def parse_manifest(raw: bytes) -> Manifest:
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ManifestError("manifest exceeds 2 MiB limit")
    data = _parse_json(raw)
    if not isinstance(data, dict):
        raise ManifestError("manifest root must be an object")
    _check_keys(data, _ALLOWED_ROOTS, "manifest")
    schema_version = _int(data.get("schema_version"), "schema_version")
    if schema_version != 1:
        raise ManifestError("schema_version: only 1 is supported")
    patch_id = _str(data.get("id"), "id", max_len=128)
    if not _PATCH_ID.fullmatch(patch_id):
        raise ManifestError("id: must match [A-Za-z0-9][A-Za-z0-9._-]{0,127}")
    name = _str(data.get("name"), "name", max_len=256)
    version = _str(data.get("version"), "version", max_len=128)
    appid = _int(data.get("appid"), "appid")
    if not (0 < appid < 2**31):
        raise ManifestError("appid: must be a positive 32-bit Steam AppID")
    platforms = _str_list(data.get("platforms"), "platforms")
    if not platforms:
        raise ManifestError("platforms: at least one is required")
    if set(platforms) - {"proton", "linux-native"}:
        raise ManifestError("platforms: only 'proton' and 'linux-native' are recognised")
    category = _str(data.get("category"), "category", max_len=8)
    if category != "A":
        raise UnsupportedPatchError(
            f"category {category!r} is outside v0.1; only category A (pure data file operations) is supported"
        )
    target_builds = _str_list(data.get("target_builds", []), "target_builds")
    for i, b in enumerate(target_builds):
        if len(b) > 128:
            raise ManifestError(f"target_builds[{i}]: too long")
    license_obj = _parse_license(data.get("license", {}))
    pre_raw = data.get("preconditions", [])
    if not isinstance(pre_raw, list):
        raise ManifestError("preconditions: must be an array")
    preconditions = tuple(_parse_precondition(x, i) for i, x in enumerate(pre_raw))
    act_raw = data.get("actions")
    if not isinstance(act_raw, list) or not act_raw:
        raise ManifestError("actions: must be a non-empty array")
    if len(act_raw) > 20000:
        raise ManifestError("actions: too many entries")
    actions = tuple(_parse_action(x, i) for i, x in enumerate(act_raw))
    notes = _str(data.get("notes", ""), "notes", max_len=8192, allow_empty=True)

    # Target conflicts: duplicate (casefold) targets and target being a parent of another target.
    seen: dict[str, int] = {}
    for a in actions:
        key = a.target.casefold()
        if key in seen:
            raise ManifestError(f"actions[{a.index}].target: duplicates actions[{seen[key]}] (case-insensitive)")
        seen[key] = a.index
    for a in actions:
        parts = a.target.casefold().split("/")
        for n in range(1, len(parts)):
            parent = "/".join(parts[:n])
            if parent in seen:
                raise ManifestError(f"actions[{a.index}].target: conflicts with file target actions[{seen[parent]}]")
    # cache references must point to an earlier add/replace target within this recipe.
    written: dict[int, str] = {}
    for a in actions:
        if a.cache_of_source:
            expected_source = a.target[:-1]  # foo.rpyc -> foo.rpy
            candidates = []
            for prev in actions[: a.index]:
                if prev.op in {"add_file", "replace_file"} and prev.target == expected_source:
                    candidates.append(prev)
            if not candidates:
                raise ManifestError(
                    f"actions[{a.index}].cache_of_source: no earlier add_file/replace_file writes {expected_source!r}"
                )
    return Manifest(
        schema_version=schema_version,
        id=patch_id,
        name=name,
        version=version,
        appid=appid,
        platforms=platforms,
        category=category,
        target_builds=target_builds,
        license=license_obj,
        preconditions=preconditions,
        actions=actions,
        notes=notes,
        sha256=sha256_bytes(raw),
    )


def load_manifest(path: os.PathLike[str] | str) -> Manifest:
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise ManifestError(f"cannot read manifest: {path}: {exc}") from exc
    return parse_manifest(raw)
