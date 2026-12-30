"""Strict local recipe library and deterministic archive matching."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from core.archive_zip import ArchiveReader
from core.errors import CoreError, ManifestError
from core.manifest_v1 import Manifest, parse_manifest


@dataclass(frozen=True)
class RecipeEntry:
    recipe_id: str
    path: Path
    source_kind: str  # "bundled" | "user"
    manifest: Manifest

    def to_summary(self) -> dict:
        m = self.manifest
        return {
            "id": m.id,
            "name": m.name,
            "version": m.version,
            "appid": m.appid,
            "category": m.category,
            "platforms": list(m.platforms),
            "target_builds": list(m.target_builds),
            "manifest_sha256": m.sha256,
            "source_kind": self.source_kind,
            "action_count": len(m.actions),
            "precondition_count": len(m.preconditions),
        }


class RecipeStore:
    """Loads strictly validated A-class recipes from bundled and user directories."""

    def __init__(self, *, bundled_dir: str | os.PathLike[str] | None = None, user_dir: str | os.PathLike[str] | None = None):
        self.bundled_dir = Path(bundled_dir) if bundled_dir else None
        self.user_dir = Path(user_dir) if user_dir else None

    def _scan_dir(self, directory: Path | None, source_kind: str) -> tuple[list[RecipeEntry], list[dict]]:
        entries: list[RecipeEntry] = []
        skipped: list[dict] = []
        if directory is None or not directory.is_dir():
            return entries, skipped
        for path in sorted(directory.glob("*.json")):
            if not path.is_file() or path.is_symlink():
                continue
            try:
                raw = path.read_bytes()
                if len(raw) > 2 * 1024 * 1024:
                    raise ManifestError("recipe exceeds 2 MiB limit")
                manifest = parse_manifest(raw)
                entries.append(
                    RecipeEntry(
                        recipe_id=manifest.id,
                        path=path.resolve(),
                        source_kind=source_kind,
                        manifest=manifest,
                    )
                )
            except (OSError, CoreError) as exc:
                skipped.append({"file": path.name, "source_kind": source_kind, "reason": str(exc)})
        return entries, skipped

    def list_recipes(self) -> list[RecipeEntry]:
        bundled, _ = self._scan_dir(self.bundled_dir, "bundled")
        user, _ = self._scan_dir(self.user_dir, "user")
        by_key: dict[tuple[str, str], RecipeEntry] = {}
        # Deduplicate by (id, manifest_sha256); bundled takes precedence if identical.
        for item in bundled + user:
            key = (item.recipe_id, item.manifest.sha256)
            by_key.setdefault(key, item)
        return list(by_key.values())

    def get_by_id(self, recipe_id: str, *, manifest_sha256: str | None = None) -> RecipeEntry | None:
        matches = [r for r in self.list_recipes() if r.recipe_id == recipe_id]
        if manifest_sha256 is not None:
            for r in matches:
                if r.manifest.sha256 == manifest_sha256:
                    return r
            return None
        return matches[0] if len(matches) == 1 else (matches[0] if matches else None)

    def match_archive(self, archive_path: str | os.PathLike[str], *, reader_options: dict | None = None) -> list[RecipeEntry]:
        """Return recipes whose payload source entries ALL exist and match SHA-256 exactly."""
        recipes = self.list_recipes()
        if not recipes:
            return []
        matched: list[RecipeEntry] = []
        sha_cache: dict[str, str] = {}
        with ArchiveReader(archive_path, **(reader_options or {})) as reader:
            for entry in recipes:
                ok = True
                for action in entry.manifest.actions:
                    if action.source is None:
                        continue
                    try:
                        reader.get(action.source)
                    except CoreError:
                        ok = False
                        break
                    digest = sha_cache.get(action.source)
                    if digest is None:
                        try:
                            digest = reader.sha256(action.source)
                        except CoreError:
                            ok = False
                            break
                        sha_cache[action.source] = digest
                    if digest != action.sha256:
                        ok = False
                        break
                if ok:
                    matched.append(entry)
        return matched
