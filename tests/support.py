"""Shared test helpers: offline synthetic game/archive factories (no third-party deps)."""

from __future__ import annotations

import hashlib
import json
import tempfile
import zipfile
from pathlib import Path


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def action_add(source: str, target: str, content: bytes, **extra) -> dict:
    d = {"op": "add_file", "source": source, "target": target, "sha256": sha(content)}
    d.update(extra)
    return d


def action_replace(source: str, target: str, old: bytes, new: bytes, **extra) -> dict:
    d = {
        "op": "replace_file", "source": source, "target": target, "sha256": sha(new),
        "expected_original_sha256": sha(old),
    }
    d.update(extra)
    return d


def action_remove(target: str, old: bytes | None, **extra) -> dict:
    d = {"op": "remove_if_exists", "target": target}
    if old is not None:
        d["expected_original_sha256"] = sha(old)
    d.update(extra)
    return d


def base_manifest(actions: list[dict], *, appid: int = 4243940, preconditions: list[dict] | None = None, **overrides) -> dict:
    m = {
        "schema_version": 1,
        "id": "lanlanlz.synthetic_fixture",
        "name": "Synthetic Phase 1A fixture",
        "version": "1.0.0",
        "appid": appid,
        "platforms": ["proton"],
        "category": "A",
        "target_builds": ["100"],
        "license": {"translations": "CC-BY-4.0", "code": "MIT", "notice": "synthetic test fixture"},
        "preconditions": preconditions or [],
        "actions": actions,
        "notes": "synthetic",
    }
    m.update(overrides)
    return m


class Sandbox:
    def __init__(self, testcase):
        self.tmp = tempfile.TemporaryDirectory(prefix="sdl10n_test_")
        testcase.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.game = self.root / "steamapps" / "common" / "TestGame"
        self.game.mkdir(parents=True, exist_ok=True)
        self.work = self.root / "work"
        self.work.mkdir(parents=True, exist_ok=True)
        self.state = self.root / "state"
        self.backups = self.root / "backups"

    def write_game(self, rel: str, data: bytes | str) -> Path:
        p = self.game / Path(*rel.split("/"))
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            data = data.encode("utf-8")
        p.write_bytes(data)
        return p

    def make_zip(self, files: dict[str, bytes | str | zipfile.ZipInfo], name: str = "patch.zip", *,
                 add_manifest: dict | None = None, compression: int = zipfile.ZIP_DEFLATED) -> Path:
        path = self.work / name
        entries = dict(files)
        if add_manifest is not None:
            entries["sd-patch.json"] = json.dumps(add_manifest, ensure_ascii=False, indent=2).encode("utf-8")
        with zipfile.ZipFile(path, "w", compression=compression) as zf:
            for arcname, value in entries.items():
                if isinstance(value, zipfile.ZipInfo):
                    zi = value
                    zi.compress_type = compression
                    zf.writestr(zi, b"")
                else:
                    if isinstance(value, str):
                        value = value.encode("utf-8")
                    zf.writestr(arcname, value)
        return path
