"""Phase 1B orchestration service layer (pure Python 3.10+ stdlib, zero Decky dependency)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from core.archive_zip import ArchiveReader
from core.classifier import MAX_MANIFEST_BYTES, inspect_archive
from core.errors import CoreError, ManifestError, PlanError, TransactionError
from core.fsutil import atomic_write_json, fsync_dir
from core.path_guard import is_link_like, lstat_or_none
from core.manifest_v1 import Manifest, parse_manifest
from core.state_store import StateStore
from core.steam_library import SteamGame, discover_steam_root, find_game, read_library_folders
from core.tx_engine import TransactionEngine

from .lan_upload import (
    DEFAULT_INBOX_QUOTA_BYTES,
    DEFAULT_MAX_PATCH_BYTES,
    DEFAULT_TTL_SEC,
    HARD_MAX_PATCH_BYTES,
    LanUploadServer,
    MIN_TTL_SEC,
    MAX_TTL_SEC,
    UploadedFileRecord,
)
from .net_interfaces import list_lan_interfaces
from .recipe_store import RecipeEntry, RecipeStore

_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_DANGEROUS_TRAITS = frozenset({
    "binary_patch_payload",
    "managed_or_runtime_payload",
    "native_executable_payload",
})
PLUGIN_VERSION = "0.1.0-phase1b"
MAX_USER_RECIPES = 50
CONFIRM_TOKEN_TTL_SEC = 300.0

_ALLOWED_SETTINGS_KEYS = frozenset({
    "backup_mode",
    "max_upload_mb",
    "upload_ttl_sec",
    "single_use",
    "preferred_port",
})


def _default_settings() -> dict:
    return {
        "backup_mode": "steam_library",  # "steam_library" | "state_dir"
        "max_upload_mb": 512,
        "upload_ttl_sec": DEFAULT_TTL_SEC,
        "single_use": True,
        "preferred_port": 0,
    }


def _validate_settings_patch(patch: dict, base: dict) -> dict:
    if not isinstance(patch, dict):
        raise ValueError("settings patch must be an object")
    unknown = set(patch) - _ALLOWED_SETTINGS_KEYS
    if unknown:
        raise ValueError(f"unknown settings keys: {sorted(unknown)}")
    merged = dict(base)
    if "backup_mode" in patch:
        bm = patch["backup_mode"]
        if bm not in {"steam_library", "state_dir"}:
            raise ValueError("backup_mode must be 'steam_library' or 'state_dir'")
        merged["backup_mode"] = bm
    if "max_upload_mb" in patch:
        mm = patch["max_upload_mb"]
        if isinstance(mm, bool) or not isinstance(mm, int) or mm < 1 or mm > (HARD_MAX_PATCH_BYTES // (1024 * 1024)):
            raise ValueError("max_upload_mb must be an integer between 1 and 1024")
        merged["max_upload_mb"] = mm
    if "upload_ttl_sec" in patch:
        ttl = patch["upload_ttl_sec"]
        if isinstance(ttl, bool) or not isinstance(ttl, int) or ttl < MIN_TTL_SEC or ttl > MAX_TTL_SEC:
            raise ValueError(f"upload_ttl_sec must be an integer between {MIN_TTL_SEC} and {MAX_TTL_SEC}")
        merged["upload_ttl_sec"] = ttl
    if "single_use" in patch:
        su = patch["single_use"]
        if not isinstance(su, bool):
            raise ValueError("single_use must be a boolean")
        merged["single_use"] = su
    if "preferred_port" in patch:
        pp = patch["preferred_port"]
        if isinstance(pp, bool) or not isinstance(pp, int) or (pp != 0 and not (1024 <= pp <= 65535)):
            raise ValueError("preferred_port must be 0 or an integer between 1024 and 65535")
        merged["preferred_port"] = pp
    return merged


def _check_game_running_proc(appid: int, game_dir: Path | None) -> str:
    """Best-effort read-only /proc check. Returns 'running' | 'not_running' | 'unavailable'."""
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return "unavailable"
    my_pid = os.getpid()
    real_game: str | None = None
    if game_dir is not None:
        try:
            real_game = os.path.realpath(str(game_dir))
        except OSError:
            real_game = None
    app_tokens = (f"SteamAppId={appid}".encode("ascii"), f"SteamGameId={appid}".encode("ascii"))
    readable_any = False

    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return "unavailable"

    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == my_pid:
            continue
        # Skip zombie processes.
        try:
            stat_text = (entry / "stat").read_text(encoding="ascii", errors="ignore")
            rparen = stat_text.rfind(")")
            if rparen != -1:
                fields = stat_text[rparen + 2:].split()
                if fields and fields[0] == "Z":
                    continue
            comm = stat_text[stat_text.find("(") + 1:rparen].casefold() if rparen != -1 else ""
            if comm in {"steamwebhelper", "steam", "gamescope", "mangohud"}:
                continue
        except OSError:
            continue

        # Primary signal: SteamAppId / SteamGameId in /proc/<pid>/environ.
        try:
            env_bytes = (entry / "environ").read_bytes()
            readable_any = True
            parts = env_bytes.split(b"\x00")
            if any(p in app_tokens for p in parts):
                return "running"
        except OSError:
            pass

        # Secondary signal: realpath of cwd or exe falls strictly inside game_dir.
        if real_game:
            for link_name in ("exe", "cwd"):
                try:
                    target = os.path.realpath(str(entry / link_name))
                    readable_any = True
                    if target == real_game or target.startswith(real_game + os.sep):
                        return "running"
                except OSError:
                    pass

    return "not_running" if readable_any else "unavailable"


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _validate_id(value: str, *, field: str) -> str:
    if not isinstance(value, str) or not _ID_RE.match(value) or ".." in value:
        raise PlanError(f"invalid {field}", code="INVALID_ID")
    return value


def _plan_digest(plan: dict, *, backup_mode: str, allow_unknown_original: bool = False) -> str:
    canonical = {
        "appid": plan.get("appid"),
        "manifest_sha256": (plan.get("patch") or {}).get("manifest_sha256"),
        "backup_mode": backup_mode,
        "allow_unknown_original": allow_unknown_original,
        "warnings": list(plan.get("warnings") or []),
        "actions": [
            {
                "op": a.get("op"),
                "mode": a.get("mode"),
                "target": a.get("target"),
                "source": a.get("source"),
                "original_sha256": a.get("original_sha256"),
                "new_sha256": a.get("new_sha256"),
            }
            for a in plan.get("actions", [])
        ],
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


@dataclass
class _ConfirmRecord:
    token_hash: str
    expires_mono: float
    inbox_id: str
    inbox_sha256: str
    recipe_id: str
    recipe_source: str
    manifest_sha256: str
    appid: int
    game_dir: str
    buildid: str | None
    backup_root: str
    backup_mode: str
    plan_digest: str


class DeckBabelService:
    """Thread-safe service backing Decky Loader main.py (and standalone tests)."""

    def __init__(
        self,
        runtime_dir: str | os.PathLike[str],
        settings_dir: str | os.PathLike[str],
        *,
        bundled_recipes_dir: str | os.PathLike[str] | None = None,
        steam_root: str | os.PathLike[str] | None = None,
        downloads_dir: str | os.PathLike[str] | None = None,
        allow_loopback_for_test: bool = False,
        logger: Callable[[str], None] | None = None,
        game_running_checker: Callable[[int, Path | None], str] = _check_game_running_proc,
    ):
        self.runtime_dir = Path(runtime_dir).resolve(strict=False)
        self.settings_dir = Path(settings_dir).resolve(strict=False)
        self.state_dir = self.runtime_dir / "state"
        self.inbox_dir = self.runtime_dir / "inbox"
        self.inbox_index_path = self.inbox_dir / "index.json"
        self.user_recipes_dir = self.runtime_dir / "recipes"
        self.settings_path = self.settings_dir / "settings.json"
        self.bundled_recipes_dir = Path(bundled_recipes_dir) if bundled_recipes_dir else None
        self.explicit_steam_root = Path(steam_root) if steam_root else None
        self.downloads_dir = Path(downloads_dir) if downloads_dir else (Path.home() / "Downloads")
        self.allow_loopback_for_test = bool(allow_loopback_for_test)
        self._log = logger or (lambda _msg: None)
        self._check_running = game_running_checker

        self._meta_lock = threading.Lock()
        self._tx_lock = threading.Lock()
        self._busy_op: str | None = None
        self._confirm_tokens: dict[str, _ConfirmRecord] = {}

        self._ensure_dirs()
        self._settings = self._load_settings()
        self._inbox = self._load_inbox()
        self.recipe_store = RecipeStore(
            bundled_dir=self.bundled_recipes_dir,
            user_dir=self.user_recipes_dir,
        )
        self.upload_server = LanUploadServer(
            self.inbox_dir,
            on_file_received=self._on_upload_received,
            get_inbox_bytes=self._inbox_total_bytes,
            max_patch_bytes=self._settings["max_upload_mb"] * 1024 * 1024,
            inbox_quota_bytes=DEFAULT_INBOX_QUOTA_BYTES,
            allow_loopback_for_test=self.allow_loopback_for_test,
            on_event=self._log,
        )
        # Sweep stale temp uploads left by crashes or sudden power loss.
        self.upload_server.cleanup_stale_tmp()

    def _ensure_dirs(self) -> None:
        for d in (self.runtime_dir, self.settings_dir, self.state_dir, self.inbox_dir, self.user_recipes_dir):
            d.mkdir(parents=True, exist_ok=True)
            if d.is_symlink():
                raise RuntimeError(f"plugin runtime directory must not be a symlink: {d}")

    def _load_settings(self) -> dict:
        base = _default_settings()
        if not self.settings_path.is_file():
            return base
        try:
            raw = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return _validate_settings_patch(
                    {k: v for k, v in raw.items() if k in _ALLOWED_SETTINGS_KEYS},
                    base,
                )
        except (OSError, ValueError):
            pass
        return base

    def _save_settings(self) -> None:
        atomic_write_json(self.settings_path, self._settings)

    def _load_inbox(self) -> dict[str, dict]:
        if not self.inbox_index_path.is_file():
            return {}
        try:
            data = json.loads(self.inbox_index_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("items"), dict):
                return data["items"]
        except (OSError, ValueError):
            pass
        return {}

    def _save_inbox_locked(self) -> None:
        atomic_write_json(self.inbox_index_path, {"schema_version": 1, "items": self._inbox})

    def _inbox_total_bytes(self) -> int:
        with self._meta_lock:
            return sum(int(item.get("size", 0)) for item in self._inbox.values())

    def _on_upload_received(self, rec: UploadedFileRecord) -> None:
        if rec.kind == "manifest":
            # Enforce user recipe quota.
            existing = list(self.user_recipes_dir.glob("*.json"))
            if len(existing) >= MAX_USER_RECIPES:
                rec.stored_path.unlink(missing_ok=True)
                raise ManifestError(f"user recipe quota exceeded ({MAX_USER_RECIPES})", code="RECIPE_QUOTA_EXCEEDED")
            dest = self.user_recipes_dir / f"{rec.upload_id}.sd-patch.json"
            os.replace(rec.stored_path, dest)
            stored = str(dest)
        else:
            stored = str(rec.stored_path)

        with self._meta_lock:
            self._confirm_tokens.clear()
            self._inbox[rec.upload_id] = {
                "id": rec.upload_id,
                "session_id": rec.session_id,
                "kind": rec.kind,
                "display_name": rec.display_name,
                "path": stored,
                "size": rec.size,
                "sha256": rec.sha256,
                "received_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "inspect": rec.inspect_report,
                "manifest": rec.manifest_summary,
            }
            self._save_inbox_locked()

    def _choose_backup_root(self, game: SteamGame | None) -> Path:
        with self._meta_lock:
            mode = self._settings["backup_mode"]
        if mode == "steam_library" and game is not None:
            cand = (game.library_path / ".steam-deck-l10n-backups").resolve(strict=False)
            try:
                cand.mkdir(parents=True, exist_ok=True)
                if os.access(cand, os.W_OK):
                    return cand
            except OSError:
                pass
        fallback = (self.runtime_dir / "backups").resolve(strict=False)
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback

    def _resolve_game(self, appid: int) -> SteamGame:
        root = discover_steam_root(self.explicit_steam_root)
        return find_game(appid, root)

    def _match_recipes_fast(self, archive_path: Path, session_id: str | None) -> list[RecipeEntry]:
        """Two-phase deterministic matching: metadata (name+size) filter, then cached SHA-256."""
        candidates = self.recipe_store.list_recipes()
        if not candidates:
            return []
        matched: list[RecipeEntry] = []
        sha_cache: dict[str, str] = {}
        with ArchiveReader(archive_path) as reader:
            # Phase 1: check source entries exist in archive (zero decompression).
            path_filtered: list[RecipeEntry] = []
            for entry in candidates:
                if all(
                    a.source is None or (a.source in reader.entries and not reader.entries[a.source].is_dir)
                    for a in entry.manifest.actions
                ):
                    path_filtered.append(entry)
            # Phase 2: verify exact SHA-256 for every referenced payload source.
            for entry in path_filtered:
                ok = True
                for a in entry.manifest.actions:
                    if a.source is None:
                        continue
                    digest = sha_cache.get(a.source)
                    if digest is None:
                        try:
                            digest = reader.sha256(a.source)
                        except CoreError:
                            ok = False
                            break
                        sha_cache[a.source] = digest
                    if digest != a.sha256:
                        ok = False
                        break
                if ok:
                    matched.append(entry)

        # Prefer manifest uploaded in the exact same LAN session if any.
        if session_id:
            with self._meta_lock:
                session_manifest_shas = {
                    (item.get("manifest") or {}).get("manifest_sha256")
                    for item in self._inbox.values()
                    if item.get("kind") == "manifest" and item.get("session_id") == session_id
                }
            matched.sort(key=lambda r: 0 if r.manifest.sha256 in session_manifest_shas else 1)
        return matched

    def _load_manifest_for_preview(self, item: dict, recipe_id: str | None) -> tuple[Manifest, str, Path | None]:
        archive_path = Path(item["path"])
        # Refuse archives carrying dangerous executable/runtime/binary traits (DSH P1-1).
        report = inspect_archive(archive_path)
        traits = set(report.get("detected_traits") or [])
        dangerous = sorted(traits & _DANGEROUS_TRAITS)
        if dangerous:
            raise ManifestError(
                f"archive contains forbidden payload traits: {', '.join(dangerous)}",
                code="UNSUPPORTED_PATCH",
            )
        if report.get("classification") == "invalid_archive":
            raise ManifestError("archive is invalid or unsafe", code="INVALID_ARCHIVE")

        # Explicit precedence (DSH P1-2):
        # 1. Explicit recipe_id passed by user
        # 2. External manifest uploaded in the same LAN session
        # 3. Embedded archive-root sd-patch.json
        # 4. Unique strict bundled/user match (ambiguous >1 raises AMBIGUOUS_RECIPE)
        if recipe_id is not None:
            _validate_id(recipe_id, field="recipe_id")
            entry = self.recipe_store.get_by_id(recipe_id)
            if entry is None:
                raise ManifestError(f"recipe not found: {recipe_id}", code="RECIPE_NOT_FOUND")
            return entry.manifest, entry.source_kind, entry.path

        session_id = item.get("session_id")
        if session_id:
            with self._meta_lock:
                session_manifests = [
                    it for it in self._inbox.values()
                    if it.get("kind") == "manifest" and it.get("session_id") == session_id
                ]
            if len(session_manifests) == 1:
                mpath = Path(session_manifests[0]["path"])
                if mpath.is_file():
                    m = parse_manifest(mpath.read_bytes())
                    return m, "session-external", mpath

        with ArchiveReader(archive_path) as reader:
            if "sd-patch.json" in reader.entries and not reader.entries["sd-patch.json"].is_dir:
                raw = reader.read_bytes("sd-patch.json", max_bytes=MAX_MANIFEST_BYTES)
                m = parse_manifest(raw)
                return m, "archive-root", None

        matched = self._match_recipes_fast(archive_path, session_id)
        if not matched:
            raise ManifestError("no matching strict A-class recipe found for this archive", code="MANIFEST_REQUIRED")
        if len(matched) > 1:
            raise ManifestError(
                "multiple recipes match this archive; select one explicitly",
                code="AMBIGUOUS_RECIPE",
            )
        chosen = matched[0]
        return chosen.manifest, chosen.source_kind, chosen.path

    def _prune_confirm_tokens_locked(self) -> None:
        now = time.monotonic()
        expired = [k for k, v in self._confirm_tokens.items() if v.expires_mono <= now]
        for k in expired:
            self._confirm_tokens.pop(k, None)

    # ------------------------------------------------------------ public API
    def shutdown(self) -> None:
        self.upload_server.stop(reason="plugin_unload", abort_active=True)

    def get_settings(self) -> dict:
        with self._meta_lock:
            return dict(self._settings)

    def update_settings(self, patch: dict) -> dict:
        with self._meta_lock:
            updated = _validate_settings_patch(patch, self._settings)
            self._settings = updated
            self._save_settings()
            self._confirm_tokens.clear()
            self.upload_server.max_patch_bytes = updated["max_upload_mb"] * 1024 * 1024
            return dict(updated)

    def list_lan_interfaces(self) -> list[dict]:
        return [i.to_dict() for i in list_lan_interfaces(allow_loopback_for_test=self.allow_loopback_for_test)]

    def start_lan_upload(
        self,
        ip: str,
        *,
        ttl_sec: int | None = None,
        single_use: bool | None = None,
        expect_manifest: bool = False,
    ) -> dict:
        st = self.get_settings()
        return self.upload_server.start(
            ip,
            ttl_sec=ttl_sec if ttl_sec is not None else st["upload_ttl_sec"],
            single_use=single_use if single_use is not None else st["single_use"],
            expect_manifest=expect_manifest,
            preferred_port=st["preferred_port"],
        )

    def stop_lan_upload(self) -> dict:
        self.upload_server.stop(reason="stopped_by_user", abort_active=True)
        return self.upload_server.get_status()

    def get_upload_status(self) -> dict:
        return self.upload_server.get_status()

    def list_inbox(self) -> list[dict]:
        with self._meta_lock:
            items = list(self._inbox.values())
        items.sort(key=lambda x: x.get("received_at", ""), reverse=True)
        out = []
        for item in items:
            row = {k: v for k, v in item.items() if k != "path"}
            if item.get("kind") == "patch":
                p = Path(item["path"])
                row["exists"] = p.is_file()
                if p.is_file():
                    try:
                        row["matched_recipes"] = [
                            r.to_summary() for r in self._match_recipes_fast(p, item.get("session_id"))
                        ]
                    except CoreError:
                        row["matched_recipes"] = []
                else:
                    row["matched_recipes"] = []
            out.append(row)
        return out

    def delete_inbox_item(self, item_id: str) -> dict:
        _validate_id(item_id, field="item_id")
        with self._meta_lock:
            item = self._inbox.pop(item_id, None)
            if item is None:
                raise PlanError(f"inbox item not found: {item_id}", code="INBOX_NOT_FOUND")
            # Invalidate any preview token tied to this item.
            stale = [k for k, v in self._confirm_tokens.items() if v.inbox_id == item_id]
            for k in stale:
                self._confirm_tokens.pop(k, None)
            self._save_inbox_locked()
        raw_path = item.get("path")
        if isinstance(raw_path, str) and raw_path:
            p = Path(raw_path)
            if p.is_file() and not p.is_symlink():
                p.unlink(missing_ok=True)
        return {"deleted": item_id}

    def clear_inbox(self) -> dict:
        with self._meta_lock:
            old_items = list(self._inbox.values())
            self._inbox.clear()
            self._confirm_tokens.clear()
            self._save_inbox_locked()
        removed = 0
        for item in old_items:
            raw_path = item.get("path")
            if isinstance(raw_path, str) and raw_path:
                p = Path(raw_path)
                try:
                    if p.is_file() and not p.is_symlink():
                        p.unlink(missing_ok=True)
                        removed += 1
                except OSError:
                    pass
        return {"cleared": removed}

    def list_downloads(self) -> list[dict]:
        """List top-level .zip and .sd-patch.json regular files in ~/Downloads (read-only)."""
        d = self.downloads_dir
        if not d.is_dir() or d.is_symlink():
            return []
        items: list[dict] = []
        try:
            entries = list(d.iterdir())
        except OSError:
            return []
        for entry in entries:
            name = entry.name
            low = name.casefold()
            if not (low.endswith(".zip") or low.endswith(".sd-patch.json")):
                continue
            st = lstat_or_none(entry)
            if st is None or is_link_like(entry, st) or not stat.S_ISREG(st.st_mode):
                continue
            items.append({
                "name": name,
                "kind": "manifest" if low.endswith(".sd-patch.json") else "patch",
                "size": st.st_size,
                "mtime": st.st_mtime,
            })
        items.sort(key=lambda x: x["mtime"], reverse=True)
        return items[:50]

    def import_download(self, filename: str) -> dict:
        """Safely import a single regular file from ~/Downloads into the inbox."""
        if not isinstance(filename, str) or not filename or "/" in filename or "\\" in filename or ".." in filename or "\x00" in filename:
            raise PlanError("invalid download filename", code="INVALID_FILENAME")
        low = filename.casefold()
        if low.endswith(".sd-patch.json"):
            kind = "manifest"
        elif low.endswith(".zip"):
            kind = "patch"
        else:
            raise PlanError("only .zip and .sd-patch.json files are supported", code="UNSUPPORTED_FILE_TYPE")
        d = self.downloads_dir
        if not d.is_dir() or d.is_symlink():
            raise PlanError("Downloads directory not available", code="DOWNLOADS_UNAVAILABLE")
        src = d / filename
        st = lstat_or_none(src)
        if st is None or is_link_like(src, st) or not stat.S_ISREG(st.st_mode):
            raise PlanError("file not found or is not a plain file", code="DOWNLOAD_NOT_FOUND")
        limit = (self.get_settings()["max_upload_mb"] * 1024 * 1024) if kind == "patch" else MAX_MANIFEST_BYTES
        if st.st_size <= 0 or st.st_size > limit:
            raise PlanError(f"file size out of allowed range (1..{limit} bytes)", code="FILE_TOO_LARGE")
        if self._inbox_total_bytes() + st.st_size > DEFAULT_INBOX_QUOTA_BYTES:
            raise PlanError("inbox quota exceeded; clear old items first", code="INBOX_QUOTA_EXCEEDED")

        self.upload_server._ensure_dirs()
        session_id = "local_" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "_" + secrets.token_hex(4)
        upload_id = f"{session_id}-{kind}-{secrets.token_hex(4)}"
        tmp_path = self.upload_server.tmp_dir / f"{upload_id}.part"
        hasher = hashlib.sha256()
        copied = 0
        try:
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with src.open("rb") as fin, os.fdopen(fd, "wb") as fout:
                while True:
                    chunk = fin.read(64 * 1024)
                    if not chunk:
                        break
                    copied += len(chunk)
                    if copied > limit:
                        raise PlanError("file grew past size limit during import", code="FILE_TOO_LARGE")
                    fout.write(chunk)
                    hasher.update(chunk)
                fout.flush()
                os.fsync(fout.fileno())
            digest = hasher.hexdigest()

            inspect_report: dict | None = None
            manifest_summary: dict | None = None
            if kind == "manifest":
                manifest = parse_manifest(tmp_path.read_bytes())
                manifest_summary = {
                    "id": manifest.id,
                    "name": manifest.name,
                    "version": manifest.version,
                    "appid": manifest.appid,
                    "manifest_sha256": manifest.sha256,
                    "action_count": len(manifest.actions),
                }
                final_name = f"{upload_id}.sd-patch.json"
            else:
                report = inspect_archive(tmp_path)
                report.pop("archive", None)
                if report.get("classification") == "invalid_archive":
                    raise PlanError("selected file is not a valid safe zip archive", code="INVALID_ARCHIVE")
                traits = set(report.get("detected_traits") or [])
                dangerous = sorted(traits & _DANGEROUS_TRAITS)
                if dangerous and report.get("classification") == "A":
                    report["ok"] = False
                    report["supported"] = False
                    report["classification"] = "B" if "binary_patch_payload" in dangerous else "C"
                    report["reason"] = "archive contains forbidden executable/runtime/binary payload"
                    report["error"] = {"code": "UNSUPPORTED_PATCH", "message": report["reason"]}
                inspect_report = report
                final_name = f"{upload_id}.zip"

            final_path = self.inbox_dir / final_name
            os.replace(tmp_path, final_path)
            tmp_path = None
            fsync_dir(self.inbox_dir)
            rec = UploadedFileRecord(
                upload_id=upload_id,
                session_id=session_id,
                kind=kind,
                display_name=filename[:120],
                stored_path=final_path,
                size=copied,
                sha256=digest,
                inspect_report=inspect_report,
                manifest_summary=manifest_summary,
            )
            self._on_upload_received(rec)
            return {
                "id": upload_id,
                "kind": kind,
                "display_name": filename[:120],
                "size": copied,
                "sha256": digest,
                "classification": inspect_report.get("classification") if inspect_report else "manifest",
                "supported": inspect_report.get("supported") if inspect_report else True,
            }
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def list_games(self) -> list[dict]:
        store = StateStore(self.state_dir)
        engine = TransactionEngine(store)
        seen_appids: set[int] = set()
        results: list[dict] = []

        if store.states_dir.is_dir():
            for path in sorted(store.states_dir.glob("*.json")):
                if not path.stem.isdigit():
                    continue
                appid = int(path.stem)
                seen_appids.add(appid)
                cur_build = None
                game_name = None
                try:
                    g = self._resolve_game(appid)
                    cur_build = g.buildid or None
                    game_name = g.name
                except CoreError:
                    pass
                st = engine.status(appid, current_buildid=cur_build)
                st["name"] = game_name or (st.get("state") or {}).get("patch_name") or f"AppID {appid}"
                results.append(st)

        # Also surface installed games that match known bundled/user A-class recipes.
        for recipe in self.recipe_store.list_recipes():
            appid = recipe.manifest.appid
            if appid in seen_appids:
                continue
            try:
                g = self._resolve_game(appid)
            except CoreError:
                continue
            seen_appids.add(appid)
            results.append({
                "appid": appid,
                "name": g.name,
                "status": "not_installed",
                "game_dir": str(g.game_dir),
                "current_buildid": g.buildid or None,
                "recipe_available": recipe.to_summary(),
            })
        return results

    def get_overview(self) -> dict:
        with self._meta_lock:
            busy = self._busy_op
        store = StateStore(self.state_dir)
        pending = [{"tx_id": t, "appid": e[0].get("appid")} for t, e in store.pending_journals()]
        return {
            "version": PLUGIN_VERSION,
            "busy_op": busy,
            "settings": self.get_settings(),
            "upload": self.get_upload_status(),
            "games": self.list_games(),
            "inbox": self.list_inbox(),
            "pending_transactions": pending,
            "recipes_count": len(self.recipe_store.list_recipes()),
        }

    def _assert_not_running(self, appid: int, game_dir: Path | None) -> str:
        """Fail-closed running check (DSH P0-4): refuses on both 'running' and 'unavailable'."""
        state = self._check_running(appid, game_dir)
        if state == "running":
            raise TransactionError(f"AppID {appid} appears to be running; close it first", code="GAME_RUNNING")
        if state != "not_running":
            raise TransactionError(
                f"cannot verify whether AppID {appid} is stopped; refusing write (fail-closed)",
                code="GAME_RUNNING_CHECK_UNAVAILABLE",
            )
        return state

    def preview_apply(self, inbox_id: str, recipe_id: str | None = None) -> dict:
        _validate_id(inbox_id, field="inbox_id")
        with self._meta_lock:
            item = self._inbox.get(inbox_id)
            backup_mode = self._settings["backup_mode"]
        if item is None or item.get("kind") != "patch":
            raise PlanError(f"patch inbox item not found: {inbox_id}", code="INBOX_NOT_FOUND")
        archive_path = Path(item["path"])
        if not archive_path.is_file():
            raise PlanError("patch archive file is missing from inbox", code="INBOX_FILE_MISSING")

        manifest, recipe_source, _ = self._load_manifest_for_preview(item, recipe_id)
        game = self._resolve_game(manifest.appid)
        backup_root = self._choose_backup_root(game)
        running_state = self._check_running(manifest.appid, game.game_dir)

        engine = TransactionEngine(StateStore(self.state_dir))
        plan = engine.dry_run(manifest, archive_path, game.game_dir, buildid=game.buildid or None)
        # Check whether this patch would stack on top of an already-installed layer.
        existing = StateStore(self.state_dir).load_state(manifest.appid)
        stack_parent_name: str | None = None
        if existing is not None and existing.get("status") != "rolled_back":
            if existing.get("status") not in {"installed", "outdated_game_build"}:
                raise TransactionError(
                    f"AppID {manifest.appid} has state {existing.get('status')!r}; resolve it before stacking another patch",
                    code="INVALID_STATE",
                )
            prior_layers = list(existing.get("stacked_below") or []) + [
                {k: v for k, v in existing.items() if k != "stacked_below"}
            ]
            if any(lyr.get("patch_id") == manifest.id for lyr in prior_layers):
                raise TransactionError(
                    f"patch {manifest.id} is already installed for AppID {manifest.appid}",
                    code="ALREADY_MANAGED",
                )
            owned = {
                str(a.get("target", "")).casefold()
                for lyr in prior_layers
                for a in (lyr.get("actions") or [])
            }
            overlap = sorted(owned & {str(a.get("target", "")).casefold() for a in plan.get("actions", [])})
            if overlap:
                raise TransactionError(
                    f"target conflict with existing patch layer(s): {', '.join(overlap[:5])}",
                    code="LAYER_CONFLICT",
                )
            stack_parent_name = str(existing.get("patch_name") or existing.get("patch_id") or "")
        digest = _plan_digest(plan, backup_mode=backup_mode, allow_unknown_original=False)

        confirm_token = secrets.token_urlsafe(32)
        thash = _token_hash(confirm_token)
        with self._meta_lock:
            self._prune_confirm_tokens_locked()
            # Invalidate prior preview tokens for the same inbox item.
            stale = [k for k, v in self._confirm_tokens.items() if v.inbox_id == inbox_id]
            for k in stale:
                self._confirm_tokens.pop(k, None)
            self._confirm_tokens[thash] = _ConfirmRecord(
                token_hash=thash,
                expires_mono=time.monotonic() + CONFIRM_TOKEN_TTL_SEC,
                inbox_id=inbox_id,
                inbox_sha256=item["sha256"],
                recipe_id=manifest.id,
                recipe_source=recipe_source,
                manifest_sha256=manifest.sha256,
                appid=manifest.appid,
                game_dir=str(game.game_dir),
                buildid=game.buildid or None,
                backup_root=str(backup_root),
                backup_mode=backup_mode,
                plan_digest=digest,
            )

        plan["recipe_source"] = recipe_source
        plan["backup_root"] = str(backup_root)
        plan["game_name"] = game.name
        plan["game_running_check"] = running_state
        plan["stack_on_patch"] = stack_parent_name
        plan["confirm_token"] = confirm_token
        plan["confirm_expires_in_sec"] = int(CONFIRM_TOKEN_TTL_SEC)
        return plan

    def confirm_apply(self, inbox_id: str, recipe_id: str | None, confirm_token: str) -> dict:
        _validate_id(inbox_id, field="inbox_id")
        if not isinstance(confirm_token, str) or not confirm_token:
            raise PlanError("confirm_token is required", code="CONFIRM_TOKEN_REQUIRED")
        if not self._tx_lock.acquire(blocking=False):
            raise TransactionError("another write operation is in progress", code="BUSY")
        try:
            thash = _token_hash(confirm_token)
            with self._meta_lock:
                self._busy_op = "apply"
                self._prune_confirm_tokens_locked()
                # Pop-before-verify: every confirm attempt consumes the token (DSH P0-1).
                rec = self._confirm_tokens.pop(thash, None)
                item = self._inbox.get(inbox_id)
                backup_mode = self._settings["backup_mode"]
            if rec is None:
                raise PlanError("invalid or expired confirm_token; run preview again", code="CONFIRM_TOKEN_INVALID")
            if rec.inbox_id != inbox_id or rec.backup_mode != backup_mode:
                raise PlanError("confirm_token does not match current preview state", code="CONFIRM_TOKEN_MISMATCH")
            if item is None or item.get("kind") != "patch" or item.get("sha256") != rec.inbox_sha256:
                raise PlanError("inbox item changed or missing since preview", code="INBOX_CHANGED")

            archive_path = Path(item["path"])
            manifest, recipe_source, _ = self._load_manifest_for_preview(item, recipe_id or rec.recipe_id)
            if manifest.id != rec.recipe_id or manifest.sha256 != rec.manifest_sha256 or recipe_source != rec.recipe_source:
                raise PlanError("recipe changed since preview", code="PREVIEW_MISMATCH")
            game = self._resolve_game(manifest.appid)
            if str(game.game_dir) != rec.game_dir or (game.buildid or None) != rec.buildid:
                raise PlanError("game directory or buildid changed since preview", code="PREVIEW_MISMATCH")
            running_state = self._assert_not_running(manifest.appid, game.game_dir)

            engine = TransactionEngine(StateStore(self.state_dir))
            plan = engine.dry_run(manifest, archive_path, game.game_dir, buildid=game.buildid or None)
            if _plan_digest(plan, backup_mode=backup_mode, allow_unknown_original=False) != rec.plan_digest:
                raise PlanError("planned actions changed since preview; please preview again", code="PREVIEW_MISMATCH")

            backup_root = Path(rec.backup_root)
            result = engine.apply(
                manifest,
                archive_path,
                game.game_dir,
                backup_root,
                buildid=game.buildid or None,
                allow_stack=True,
            )
            result["game_running_check"] = running_state
            return result
        finally:
            with self._meta_lock:
                self._busy_op = None
            self._tx_lock.release()

    def rollback_game(self, appid: int, *, purge_backup: bool = False) -> dict:
        if not self._tx_lock.acquire(blocking=False):
            raise TransactionError("another write operation is in progress", code="BUSY")
        try:
            with self._meta_lock:
                self._busy_op = "rollback"
            store = StateStore(self.state_dir)
            state = store.load_state(appid)
            game_dir = Path(state["game_dir"]) if state and state.get("game_dir") else None
            running_state = self._assert_not_running(appid, game_dir)
            engine = TransactionEngine(store)
            result = engine.rollback(appid, purge_backup=purge_backup)
            result["game_running_check"] = running_state
            return result
        finally:
            with self._meta_lock:
                self._busy_op = None
            self._tx_lock.release()

    def purge_game_backup(self, appid: int) -> dict:
        if not self._tx_lock.acquire(blocking=False):
            raise TransactionError("another write operation is in progress", code="BUSY")
        try:
            with self._meta_lock:
                self._busy_op = "purge_backup"
            store = StateStore(self.state_dir)
            engine = TransactionEngine(store)
            return engine.purge_backup(int(appid))
        finally:
            with self._meta_lock:
                self._busy_op = None
            self._tx_lock.release()

    def recover_all(self, appid: int | None = None) -> dict:
        if not self._tx_lock.acquire(blocking=False):
            raise TransactionError("another write operation is in progress", code="BUSY")
        try:
            with self._meta_lock:
                self._busy_op = "recover"
            store = StateStore(self.state_dir)
            pending = store.pending_journals() if appid is None else store.pending_for_app(appid)
            # Fail-closed check across ALL affected AppIDs BEFORE recovering any (DSH P0-4).
            checked: set[int] = set()
            for _tx_id, events in pending:
                if not events:
                    continue
                ev0 = events[0]
                p_appid = int(ev0.get("appid", 0))
                if p_appid <= 0 or p_appid in checked:
                    continue
                checked.add(p_appid)
                p_dir = Path(ev0["game_dir"]) if ev0.get("game_dir") else None
                self._assert_not_running(p_appid, p_dir)
            engine = TransactionEngine(store)
            return {"recovered": engine.recover(appid=appid)}
        finally:
            with self._meta_lock:
                self._busy_op = None
            self._tx_lock.release()
