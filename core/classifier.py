"""Read-only archive/recipe inspection and Phase 1A category detection."""

from __future__ import annotations

import json
from pathlib import Path

from .archive_zip import ArchiveReader
from .errors import CoreError, ManifestError, UnsupportedPatchError
from .manifest_v1 import Manifest, parse_manifest

_RUNTIME_EXTS = (".dll", ".exe", ".so", ".dylib", ".msi")
_RUNTIME_MARKERS = ("bepinex/", "doorstop", "winhttp.dll", "winmm.dll", "version.dll", ".doorstop_version")


def detect_traits(reader: ArchiveReader) -> list[str]:
    traits: set[str] = set()
    names = [e.name for e in reader.ordered if not e.is_dir]
    lower = [n.casefold() for n in names]
    if any(n.endswith(".dpk") or n.rsplit("/", 1)[-1] == "patch.bin" for n in lower):
        traits.add("binary_patch_payload")
    if any(n.endswith(".dll") or any(part in n.split("/") for part in ("bepinex", "doorstop")) or ".doorstop_version" in n for n in lower):
        traits.add("managed_or_runtime_payload")
    if any(n.endswith((".exe", ".so", ".dylib", ".msi")) or "winhttp.dll" in n for n in lower):
        traits.add("native_executable_payload")
    if any(n.endswith((".ps1", ".bat", ".cmd")) for n in lower):
        traits.add("windows_installer_script_present")
    if any("workshop" in n or n.endswith(".mod") for n in lower):
        traits.add("workshop_related_name_present")
    return sorted(traits)


MAX_MANIFEST_BYTES = 2 * 1024 * 1024


def _manifest_raw(reader: ArchiveReader, manifest_path: str | Path | None) -> tuple[bytes | None, str]:
    if manifest_path is not None:
        try:
            p = Path(manifest_path)
            if p.stat().st_size > MAX_MANIFEST_BYTES:
                raise ManifestError(f"manifest exceeds {MAX_MANIFEST_BYTES} byte limit: {manifest_path}", code="MANIFEST_TOO_LARGE")
            with p.open("rb") as fh:
                raw = fh.read(MAX_MANIFEST_BYTES + 1)
            if len(raw) > MAX_MANIFEST_BYTES:
                raise ManifestError(f"manifest exceeds {MAX_MANIFEST_BYTES} byte limit: {manifest_path}", code="MANIFEST_TOO_LARGE")
        except OSError as exc:
            raise ManifestError(f"cannot read manifest: {manifest_path}: {exc}") from exc
        return raw, "external"
    if "sd-patch.json" in reader.entries and not reader.entries["sd-patch.json"].is_dir:
        try:
            return reader.read_bytes("sd-patch.json", max_bytes=MAX_MANIFEST_BYTES), "archive-root"
        except CoreError as exc:
            raise ManifestError(f"embedded sd-patch.json rejected: {exc.message}", code="MANIFEST_TOO_LARGE") from exc
    return None, "none"


def load_recipe_for_archive(
    reader: ArchiveReader, manifest_path: str | Path | None = None
) -> tuple[Manifest, bytes]:
    raw, source = _manifest_raw(reader, manifest_path)
    if raw is None:
        raise ManifestError("sd-patch.json is required (archive root or --manifest PATH)", code="MANIFEST_REQUIRED")
    manifest = parse_manifest(raw)
    # Check source members and hashes during read-only inspection as well.
    for action in manifest.actions:
        if action.source is not None:
            try:
                reader.get(action.source)
            except CoreError as exc:
                raise ManifestError(
                    f"actions[{action.index}] {action.source}: referenced source member is missing or invalid: {exc.message}",
                    code="SOURCE_MEMBER_INVALID",
                ) from exc
            actual = reader.sha256(action.source)
            if actual != action.sha256:
                raise ManifestError(
                    f"actions[{action.index}] {action.source}: archive member SHA-256 mismatch "
                    f"(expected {action.sha256}, got {actual})",
                    code="SOURCE_HASH_MISMATCH",
                )
    return manifest, raw


def inspect_archive(
    archive_path: str | Path,
    manifest_path: str | Path | None = None,
    *,
    reader_options: dict | None = None,
) -> dict:
    try:
        with ArchiveReader(archive_path, **(reader_options or {})) as reader:
            traits = detect_traits(reader)
            raw, manifest_source = _manifest_raw(reader, manifest_path)
            base = {
                "ok": True,
                "archive": str(Path(archive_path)),
                "entry_count": len(reader.ordered),
                "total_uncompressed_bytes": reader.total_unpacked,
                "raw_backslash_entries_normalized": reader.raw_name_count_with_backslash,
                "detected_traits": traits,
                "manifest_source": manifest_source,
            }
            if raw is None:
                if "binary_patch_payload" in traits:
                    classification = "B"
                    supported = False
                    reason = "binary patch payload (3DMP/patch.bin) requires a specialised patcher; outside v0.1"
                elif "managed_or_runtime_payload" in traits or "native_executable_payload" in traits:
                    classification = "C"
                    supported = False
                    reason = "executable/runtime payload is outside Phase 1A; no automatic installation"
                else:
                    classification = "NEEDS_MANIFEST"
                    supported = False
                    reason = "explicit sd-patch.json is required in v0.1; read-only diagnostics only"
                code = "MANIFEST_REQUIRED" if classification == "NEEDS_MANIFEST" else "UNSUPPORTED_PATCH"
                return {
                    **base,
                    "ok": False,
                    "classification": classification,
                    "supported": supported,
                    "reason": reason,
                    "error": {"code": code, "message": reason},
                }
            # Parse category defensively for an informative result.
            declared_category = None
            try:
                obj = json.loads(raw.decode("utf-8-sig"))
                if isinstance(obj, dict) and isinstance(obj.get("category"), str):
                    declared_category = obj["category"]
            except Exception:
                pass
            try:
                manifest, _ = load_recipe_for_archive(reader, manifest_path if manifest_source == "external" else None)
            except UnsupportedPatchError as exc:
                return {**base, "ok": False, "classification": declared_category or "unsupported", "supported": False,
                        "error": {"code": exc.code, "message": exc.message}}
            except ManifestError as exc:
                return {**base, "ok": False, "classification": "invalid_manifest", "supported": False,
                        "error": {"code": exc.code, "message": exc.message}}
            return {
                **base,
                "classification": "A",
                "supported": True,
                "recipe": {
                    "id": manifest.id,
                    "name": manifest.name,
                    "version": manifest.version,
                    "appid": manifest.appid,
                    "platforms": list(manifest.platforms),
                    "category": manifest.category,
                    "target_builds": list(manifest.target_builds),
                    "manifest_sha256": manifest.sha256,
                    "preconditions": len(manifest.preconditions),
                    "actions": len(manifest.actions),
                },
            }
    except CoreError as exc:
        return {
            "ok": False,
            "archive": str(Path(archive_path)),
            "classification": "invalid_archive",
            "supported": False,
            "error": {"code": exc.code, "message": exc.message},
        }
    except Exception as exc:  # defensive boundary for CLI
        return {
            "ok": False,
            "archive": str(Path(archive_path)),
            "classification": "invalid_archive",
            "supported": False,
            "error": {"code": "UNEXPECTED_ERROR", "message": str(exc)},
        }
