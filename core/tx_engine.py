"""Deterministic file transaction engine with backups, durable WAL and recovery.

Safety model (Phase 1A):
- A manifest is explicit, whitelisted, and only touches regular files below one
  resolved game directory. Intermediate symlinks/reparse points are forbidden.
- Every target is hashed and checked before TX_BEGIN and again right before
  replacement. Backups are completed and fsynced before any destructive step.
- New contents are written to a temp file in the target's own directory, fsynced,
  verified, then atomically renamed. No script from an archive is executed.
- An uncommitted TX_BEGIN journal is rolled back from on-disk evidence; every
  undo operation is idempotent. A committed TX_COMMIT journal is never rolled back
  by recovery.
"""

from __future__ import annotations

import math
import os
import secrets
import shutil
import stat
import time
from datetime import datetime, timezone
from pathlib import Path

from .archive_zip import ArchiveReader
from .errors import CoreError, InvalidStateError, ManifestError, PathSecurityError, PlanError, RecoveryError, TransactionError
from .fsutil import (
    CHUNK_SIZE,
    copy_file_fsync,
    fsync_dir,
    lstat_or_none,
    require_regular_or_absent,
    sha256_file,
    write_all,
)
from .manifest_v1 import Action, Manifest
from .path_guard import guard_path, is_link_like, validate_relpath
from .state_store import StateStore

_SPACE_FACTOR = 1.2
_MAX_PRECONDITION_TEXT_BYTES = 16 * 1024 * 1024


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TransactionEngine:
    def __init__(self, store: StateStore, *, fault_hook=None, reader_options: dict | None = None):
        self.store = store
        self.fault_hook = fault_hook
        self.reader_options = dict(reader_options or {})

    def _tick(self, event_name: str) -> None:
        if self.fault_hook is not None:
            self.fault_hook(event_name)

    # ------------------------------------------------------------------ planning
    def _check_preconditions(self, manifest: Manifest, root: Path) -> None:
        for i, pre in enumerate(manifest.preconditions):
            field = f"preconditions[{i}] ({pre.kind} {pre.path})"
            try:
                g = guard_path(
                    root, pre.path, field=field,
                    allow_missing_parents=True,
                    must_be_file_if_exists=False,
                )
            except PathSecurityError as exc:
                raise PlanError(f"{field}: {exc.message}", code=exc.code) from exc
            if pre.kind == "dir_exists":
                if not g.exists or not stat.S_ISDIR(g.stat.st_mode):
                    raise PlanError(f"{field}: required directory is missing", code="PRECONDITION_FAILED")
            elif pre.kind == "file_absent":
                if g.exists:
                    raise PlanError(f"{field}: path must be absent", code="PRECONDITION_FAILED")
            elif pre.kind in {"file_exists", "file_contains"}:
                if not g.exists or not stat.S_ISREG(g.stat.st_mode):
                    raise PlanError(f"{field}: required file is missing", code="PRECONDITION_FAILED")
                if pre.kind == "file_exists":
                    if pre.sha256 is not None:
                        actual = sha256_file(g.path)
                        if actual != pre.sha256:
                            raise PlanError(f"{field}: SHA-256 mismatch (expected {pre.sha256}, got {actual})", code="PRECONDITION_FAILED")
                else:
                    if g.stat.st_size > _MAX_PRECONDITION_TEXT_BYTES:
                        raise PlanError(
                            f"{field}: file is too large for literal text precondition "
                            f"({g.stat.st_size} > {_MAX_PRECONDITION_TEXT_BYTES})",
                            code="PRECONDITION_FAILED",
                        )
                    try:
                        text = g.path.read_bytes().decode(pre.encoding)
                    except (OSError, UnicodeDecodeError) as exc:
                        raise PlanError(f"{field}: cannot decode text as {pre.encoding}: {exc}", code="PRECONDITION_FAILED") from exc
                    if pre.substring is None or pre.substring not in text:
                        raise PlanError(f"{field}: required substring was not found", code="PRECONDITION_FAILED")

    def build_plan(
        self,
        manifest: Manifest,
        archive_path: str | os.PathLike[str],
        game_dir: str | os.PathLike[str],
        *,
        buildid: str | None = None,
        allow_unknown_original: bool = False,
    ) -> dict:
        try:
            root = Path(game_dir).resolve(strict=True)
        except OSError as exc:
            raise PlanError(f"game directory does not exist: {game_dir}") from exc
        if not root.is_dir():
            raise PlanError(f"game path is not a directory: {root}")
        self._check_preconditions(manifest, root)
        try:
            with ArchiveReader(archive_path, **self.reader_options) as reader:
                internal = []
                seen_targets: set[str] = set()
                earlier_new_hashes: dict[str, str] = {}
                planned_dirs: dict[str, str] = {}
                for action in manifest.actions:
                    cf = action.target.casefold()
                    if cf in seen_targets:
                        raise PlanError(f"duplicate target: {action.target}")
                    field = f"actions[{action.index}]"
                    if action.source is not None:
                        entry = reader.get(action.source)
                        actual_archive_sha = reader.sha256(action.source)
                        if actual_archive_sha != action.sha256:
                            raise PlanError(
                                f"{field}: archive member {action.source} SHA-256 mismatch "
                                f"(expected {action.sha256}, got {actual_archive_sha})",
                                code="SOURCE_HASH_MISMATCH",
                            )
                        new_size = entry.file_size
                    else:
                        actual_archive_sha = None
                        new_size = 0
                    try:
                        g = guard_path(
                            root,
                            action.target,
                            field=f"{field}.target",
                            allow_missing_parents=(action.op == "add_file"),
                        )
                    except PathSecurityError as exc:
                        raise PlanError(f"{field}.target: {exc.message}", code=exc.code) from exc
                    original_sha = None
                    original_size = 0
                    if action.op == "add_file":
                        if g.exists:
                            original_sha = sha256_file(g.path)
                            original_size = g.stat.st_size
                            if original_sha == action.sha256:
                                mode = "noop_existing"
                            else:
                                raise PlanError(f"{field}: add_file target already exists with different content: {action.target}", code="TARGET_CONFLICT")
                        else:
                            mode = "add"
                    elif action.op == "replace_file":
                        if not g.exists:
                            raise PlanError(f"{field}: replace_file target is missing: {action.target}", code="TARGET_MISSING")
                        original_sha = sha256_file(g.path)
                        original_size = g.stat.st_size
                        if action.expected_original_sha256 is not None and original_sha != action.expected_original_sha256:
                            raise PlanError(
                                f"{field}: original SHA-256 mismatch for {action.target} "
                                f"(expected {action.expected_original_sha256}, got {original_sha})",
                                code="ORIGINAL_HASH_MISMATCH",
                            )
                        if action.allow_unknown_original and action.expected_original_sha256 is None and not allow_unknown_original:
                            raise PlanError(f"{field}: allow_unknown_original requires explicit --allow-unknown-original consent", code="UNKNOWN_ORIGINAL_NOT_ALLOWED")
                        if original_sha == action.sha256 and action.expected_original_sha256 is None:
                            raise PlanError(f"{field}: target already has the replacement hash without a recorded original; refusing ambiguous replace", code="TARGET_CONFLICT")
                        mode = "replace"
                    else:  # remove_if_exists
                        if not g.exists:
                            mode = "noop_absent"
                        else:
                            original_sha = sha256_file(g.path)
                            original_size = g.stat.st_size
                            if action.cache_of_source:
                                source_hash = earlier_new_hashes.get(action.target[:-1])
                                if source_hash is None:
                                    raise PlanError(f"{field}: cache_of_source source was not written earlier in recipe", code="PRECONDITION_FAILED")
                            else:
                                if action.expected_original_sha256 is not None and original_sha != action.expected_original_sha256:
                                    raise PlanError(
                                        f"{field}: original SHA-256 mismatch for {action.target} "
                                        f"(expected {action.expected_original_sha256}, got {original_sha})",
                                        code="ORIGINAL_HASH_MISMATCH",
                                    )
                                if action.allow_unknown_original and action.expected_original_sha256 is None and not allow_unknown_original:
                                    raise PlanError(f"{field}: allow_unknown_original requires explicit --allow-unknown-original consent", code="UNKNOWN_ORIGINAL_NOT_ALLOWED")
                            mode = "remove"
                    backup_rel = f"backups/{action.index:04d}.orig" if mode in {"replace", "remove"} else None
                    created_dirs: list[str] = []
                    if action.op == "add_file" and mode == "add":
                        # add_file may create nested payload directories (for
                        # example Ren'Py game/tl/<language>/ or game/fonts/).
                        # Record the exact chain so rollback removes only the
                        # empty directories that this transaction created.
                        cur = root
                        parent_parts = action.target.split("/")[:-1]
                        for n, part in enumerate(parent_parts, start=1):
                            cur = cur / part
                            rel_dir = "/".join(parent_parts[:n])
                            dir_key = rel_dir.casefold()
                            if lstat_or_none(cur) is None:
                                prior = planned_dirs.get(dir_key)
                                if prior is None:
                                    created_dirs.append(rel_dir)
                                    planned_dirs[dir_key] = rel_dir
                                elif prior != rel_dir:
                                    raise PlanError(
                                        f"{field}: case-insensitive directory collision: "
                                        f"{rel_dir!r} conflicts with planned {prior!r}",
                                        code="TARGET_CASE_COLLISION",
                                    )
                    rec = {
                        "index": action.index,
                        "op": action.op,
                        "target": action.target,
                        "source": action.source,
                        "new_sha256": action.sha256,
                        "source_sha256": actual_archive_sha,
                        "original_sha256": original_sha,
                        "original_size": original_size,
                        "new_size": new_size,
                        "mode": mode,
                        "backup_rel": backup_rel,
                        "cache_of_source": action.cache_of_source,
                        "created_dirs": created_dirs,
                    }
                    internal.append(rec)
                    seen_targets.add(cf)
                    if action.op in {"add_file", "replace_file"} and action.sha256:
                        earlier_new_hashes[action.target] = action.sha256
        except CoreError:
            raise
        except OSError as exc:
            raise PlanError(f"failed while planning: {exc}") from exc

        backup_bytes = sum(a["original_size"] for a in internal if a["mode"] in {"replace", "remove"})
        target_bytes = sum(a["new_size"] for a in internal if a["mode"] in {"add", "replace"})
        warnings = []
        if manifest.target_builds and buildid is None:
            warnings.append("game_buildid_unavailable")
        if manifest.target_builds and buildid is not None and str(buildid) not in manifest.target_builds:
            # RFC: AppManifest buildid is an auxiliary hint, never a substitute
            # for per-file SHA-256 verification.
            warnings.append("buildid_not_in_target_builds_warning_only")
        if any(a["mode"] == "replace" and a["original_sha256"] == a["new_sha256"] for a in internal):
            warnings.append("replace_with_identical_content")
        if any(a["op"] == "remove_if_exists" and a["mode"] == "remove" and a["cache_of_source"] for a in internal):
            warnings.append("generated_cache_will_be_removed_and_backed_up")
        return {
            "ok": True,
            "dry_run": True,
            "appid": manifest.appid,
            "patch": {"id": manifest.id, "name": manifest.name, "version": manifest.version, "manifest_sha256": manifest.sha256},
            "category": manifest.category,
            "game_dir": str(root),
            "game_buildid": str(buildid) if buildid is not None else None,
            "target_builds": list(manifest.target_builds),
            "actions": internal,
            "warnings": warnings,
            "space": {"target_bytes": target_bytes, "backup_bytes": backup_bytes},
            "allow_unknown_original_requested": bool(allow_unknown_original),
        }

    def dry_run(
        self,
        manifest: Manifest,
        archive_path: str | os.PathLike[str],
        game_dir: str | os.PathLike[str],
        *,
        buildid: str | None = None,
        allow_unknown_original: bool = False,
    ) -> dict:
        plan = self.build_plan(
            manifest, archive_path, game_dir, buildid=buildid, allow_unknown_original=allow_unknown_original
        )
        plan["dry_run"] = True
        return plan

    # -------------------------------------------------------------------- space
    @staticmethod
    def _existing_ancestor(path: Path) -> Path:
        p = path
        while lstat_or_none(p) is None:
            if p.parent == p:
                break
            p = p.parent
        return p

    @staticmethod
    def _device_key(path: Path) -> tuple[int, str]:
        if os.name == "nt":
            drive = os.path.splitdrive(str(Path(path).resolve(strict=False)))[0]
            return (0, drive.casefold())
        st = os.stat(path)
        return (int(getattr(st, "st_dev", 0)), "")

    def _check_space(self, target_parent: Path, backup_root: Path, plan: dict) -> None:
        allocations: dict[tuple[int, str], tuple[int, Path]] = {}

        def add(path: Path, amount: int):
            if amount <= 0:
                return
            key = self._device_key(path)
            prev = allocations.get(key)
            if prev is None:
                allocations[key] = (amount, path)
            else:
                allocations[key] = (prev[0] + amount, prev[1])

        add(target_parent, int(plan["space"]["target_bytes"]))
        backup_ancestor = self._existing_ancestor(backup_root)
        add(backup_ancestor, int(plan["space"]["backup_bytes"]))
        for amount, path in allocations.values():
            need = int(math.ceil(amount * _SPACE_FACTOR))
            try:
                free = shutil.disk_usage(path).free
            except OSError as exc:
                raise PlanError(f"cannot determine free space for {path}: {exc}", code="SPACE_CHECK_FAILED") from exc
            if free < need:
                raise PlanError(
                    f"insufficient free space at {path}: need {need} bytes (1.2x safety factor), free {free}",
                    code="INSUFFICIENT_SPACE",
                )

    # -------------------------------------------------------------------- apply
    def _write_member_temp(self, reader: ArchiveReader, source: str, tmp_path: Path, expected_sha: str, expected_size: int) -> None:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        fd = os.open(os.fspath(tmp_path), flags, 0o600)
        got = 0
        h = __import__("hashlib").sha256()
        try:
            for chunk in reader.iter_chunks(source):
                write_all(fd, chunk)
                h.update(chunk)
                got += len(chunk)
                if got > expected_size:
                    raise TransactionError(f"source member expanded beyond expected size: {source}")
            os.fsync(fd)
        finally:
            os.close(fd)
        if got != expected_size:
            raise TransactionError(f"source member size mismatch: {source}: {got} != {expected_size}")
        if h.hexdigest() != expected_sha:
            raise TransactionError(f"source member SHA-256 mismatch while writing: {source}")

    def _temp_path(self, guarded_path: Path, tx_id: str, index: int) -> Path:
        return guarded_path.parent / f".deckpatch.tmp.{tx_id}.{index}"

    def _cleanup_own_temp(self, temp: Path) -> None:
        st = lstat_or_none(temp)
        if st is None:
            return
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise RecoveryError(f"refusing to remove non-regular temp path: {temp}", code="ROLLBACK_CONFLICT")
        os.unlink(temp)

    def _ensure_created_dirs(self, root: Path, tx_id: str, idx: int, dirs: list[str]) -> None:
        """Create planned missing parents with full-chain guards and WAL intents."""
        for rel in dirs:
            rel_checked = validate_relpath(rel, field="created_dirs")
            try:
                # Checks every existing ancestor for links/reparse points and
                # case-insensitive collisions before we create the new leaf.
                g = guard_path(
                    root, rel_checked, field="created_dirs",
                    allow_missing_parents=True, must_be_file_if_exists=False,
                )
            except PathSecurityError as exc:
                raise TransactionError(f"new directory path is unsafe ({rel}): {exc.message}", code="TARGET_CHANGED") from exc
            if g.exists:
                raise TransactionError(f"planned new parent appeared concurrently: {rel}", code="TARGET_CHANGED")
            parent_st = lstat_or_none(g.path.parent)
            if (
                parent_st is None or is_link_like(g.path.parent, parent_st)
                or not stat.S_ISDIR(parent_st.st_mode)
            ):
                raise TransactionError(f"parent for new directory is unsafe: {rel}", code="TARGET_CHANGED")
            # The intent is durable before mkdir so recovery can remove an
            # empty directory in the mkdir->DIR_CREATED crash window. A
            # concurrent creator is recorded explicitly and never treated as
            # ours during cleanup.
            self.store.append(tx_id, {"event": "DIR_CREATE_INTENT", "path": rel_checked})
            self._tick(f"after_DIR_CREATE_INTENT_{idx}")
            try:
                os.mkdir(g.path, 0o755)
            except FileExistsError as exc:
                self.store.append(tx_id, {"event": "DIR_CREATE_CONFLICT", "path": rel_checked})
                raise TransactionError(f"planned new parent appeared concurrently: {rel}", code="TARGET_CHANGED") from exc
            fsync_dir(g.path.parent)
            self.store.append(tx_id, {"event": "DIR_CREATED", "path": rel})
            self._tick(f"after_DIR_CREATED_{idx}")

    def _remove_created_dirs_if_empty(self, root: Path, source_tx_id: str) -> None:
        """Best-effort rollback of directories created for added files.

        Only empty directories with our own DIR_CREATE_INTENT/DIR_CREATED WAL
        records are removed, deepest first. A directory whose mkdir raced with
        another creator (DIR_CREATE_CONFLICT) is never touched.
        """
        try:
            events = self.store.read_journal(source_tx_id)
        except InvalidStateError:
            return
        owned: dict[str, bool] = {}
        for ev in events:
            rel = ev.get("path")
            if not isinstance(rel, str):
                continue
            kind = ev.get("event")
            if kind in {"DIR_CREATE_INTENT", "DIR_CREATED"}:
                owned.setdefault(rel, True)
            elif kind == "DIR_CREATE_CONFLICT":
                owned[rel] = False
        rels = {rel for rel, ours in owned.items() if ours}
        for rel in sorted(rels, key=lambda x: (x.count("/"), x), reverse=True):
            try:
                rel_checked = validate_relpath(rel, field="created_dirs")
                g = guard_path(
                    root, rel_checked, field="created_dirs",
                    allow_missing_parents=True, must_be_file_if_exists=False,
                )
            except (PathSecurityError, CoreError):
                continue
            if not g.exists or not stat.S_ISDIR(g.stat.st_mode):
                continue
            try:
                os.rmdir(g.path)
            except OSError:
                # Non-empty or no longer removable: never recursively delete it.
                continue
            fsync_dir(g.path.parent)

    def apply(
        self,
        manifest: Manifest,
        archive_path: str | os.PathLike[str],
        game_dir: str | os.PathLike[str],
        backup_root: str | os.PathLike[str],
        *,
        buildid: str | None = None,
        allow_unknown_original: bool = False,
        allow_stack: bool = False,
    ) -> dict:
        pending = self.store.pending_for_app(manifest.appid)
        if pending:
            raise TransactionError(
                f"AppID {manifest.appid} has an incomplete transaction ({pending[0][0]}); run recover first",
                code="NEEDS_RECOVERY",
            )
        existing = self.store.load_state(manifest.appid)
        stacked_below: list[dict] = []
        if existing is not None and existing.get("status") != "rolled_back":
            if not allow_stack:
                raise TransactionError(
                    f"AppID {manifest.appid} already has state {existing.get('status')!r}; only one managed patch is allowed (rollback first)",
                    code="ALREADY_MANAGED",
                )
            if existing.get("status") not in {"installed", "outdated_game_build"}:
                raise TransactionError(
                    f"AppID {manifest.appid} has state {existing.get('status')!r}; cannot stack another patch until resolved",
                    code="INVALID_STATE",
                )
            # Build LIFO snapshot stack of active layers below the new patch.
            prior_below = list(existing.get("stacked_below") or [])
            base_snapshot = {k: v for k, v in existing.items() if k != "stacked_below"}
            active_layers = prior_below + [base_snapshot]
            if any(layer.get("patch_id") == manifest.id for layer in active_layers):
                raise TransactionError(
                    f"patch {manifest.id} is already installed in AppID {manifest.appid} layer stack",
                    code="ALREADY_MANAGED",
                )
            owned_targets = {
                str(a.get("target", "")).casefold()
                for layer in active_layers
                for a in (layer.get("actions") or [])
            }
            new_targets = {a.target.casefold() for a in manifest.actions}
            overlap = sorted(owned_targets & new_targets)
            if overlap:
                raise TransactionError(
                    f"cannot stack {manifest.id}: target conflict with existing layer(s): {', '.join(overlap[:5])}",
                    code="LAYER_CONFLICT",
                )
            stacked_below = active_layers
        plan = self.build_plan(
            manifest, archive_path, game_dir, buildid=buildid, allow_unknown_original=allow_unknown_original
        )
        root = Path(plan["game_dir"])
        backup_root_path = Path(backup_root).expanduser().resolve(strict=False)
        self._check_space(root, backup_root_path, plan)
        tx_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "_" + secrets.token_hex(3)
        backup_tx_dir = backup_root_path / str(manifest.appid) / manifest.id / tx_id
        started = _utc_now()
        spec = {
            "tx_id": tx_id,
            "appid": manifest.appid,
            "tx_kind": "apply",
            "started_at": started,
            "manifest_sha256": manifest.sha256,
            "patch": {"id": manifest.id, "name": manifest.name, "version": manifest.version},
            "game_dir": str(root),
            "original_buildid": str(buildid) if buildid is not None else None,
            "backup_root": str(backup_root_path),
            "backup_tx_dir": str(backup_tx_dir),
            "actions": plan["actions"],
            "stacked_below": stacked_below,
        }
        self.store.append(tx_id, {"event": "TX_BEGIN", **spec})
        self._tick("after_TX_BEGIN")
        # Revalidate all preconditions/targets after WAL record; if anything moved, abort cleanly.
        try:
            recheck = self.build_plan(
                manifest, archive_path, root, buildid=buildid, allow_unknown_original=allow_unknown_original
            )
            if recheck["actions"] != plan["actions"]:
                raise PlanError("target state changed between WAL begin and precheck", code="TARGET_CHANGED")
        except Exception as exc:
            self.store.append(tx_id, {"event": "PRECHECK_FAILED", "reason": str(exc)})
            self.store.append(tx_id, {"event": "ROLLBACK_DONE", "finished_at": _utc_now(), "reason": "precheck_failed"})
            raise TransactionError(f"precheck failed after TX_BEGIN; no files were changed: {exc}", code="TARGET_CHANGED") from exc
        (backup_tx_dir / "backups").mkdir(parents=True, exist_ok=True)
        self.store.append(tx_id, {"event": "PRECHECK_PASS", "checked_at": _utc_now()})
        self._tick("after_PRECHECK_PASS")
        state = {
            "schema_version": 1,
            "appid": manifest.appid,
            "status": "installing",
            "patch_id": manifest.id,
            "patch_name": manifest.name,
            "patch_version": manifest.version,
            "manifest_sha256": manifest.sha256,
            "tx_id": tx_id,
            "started_at": started,
            "original_buildid": spec["original_buildid"],
            "game_dir": str(root),
            "backup_root": str(backup_root_path),
            "backup_tx_dir": str(backup_tx_dir),
            "actions": plan["actions"],
            "journal_file": f"{tx_id}.jsonl",
            "stacked_below": stacked_below,
        }
        self.store.save_state(manifest.appid, state)
        self._tick("after_state_installing")

        with ArchiveReader(archive_path, **self.reader_options) as reader:
            for a in plan["actions"]:
                idx = a["index"]
                mode = a["mode"]
                if mode in {"noop_existing", "noop_absent"}:
                    self.store.append(tx_id, {"event": "ACTION_SKIPPED", "index": idx, "mode": mode})
                    self._tick(f"after_ACTION_SKIPPED_{idx}")
                    continue
                target_rel = a["target"]
                if mode == "add":
                    self._ensure_created_dirs(root, tx_id, idx, list(a.get("created_dirs") or []))
                g = guard_path(root, target_rel, field=f"actions[{idx}].target", allow_missing_parents=False)
                self.store.append(tx_id, {"event": "ACTION_INTENT", "index": idx, "op": a["op"], "mode": mode, "target": target_rel})
                self._tick(f"after_ACTION_INTENT_{idx}")
                backup_path: Path | None = None
                if mode in {"replace", "remove"}:
                    backup_path = backup_tx_dir / Path(*validate_relpath(a["backup_rel"], field="backup_rel").split("/"))
                    backup_path.parent.mkdir(parents=True, exist_ok=True)
                    part_path = backup_path.with_name(backup_path.name + ".part")
                    # A retry cannot happen for the same tx id while pending; remove stale .part defensively.
                    st_part = lstat_or_none(part_path)
                    if st_part is not None:
                        if not stat.S_ISREG(st_part.st_mode) or stat.S_ISLNK(st_part.st_mode):
                            raise TransactionError(f"unsafe backup temp path: {part_path}", code="BACKUP_FAILED")
                        os.unlink(part_path)
                    if g.stat is None or sha256_file(g.path) != a["original_sha256"]:
                        raise TransactionError(f"target changed before backup: {target_rel}", code="TARGET_CHANGED")
                    size, digest = copy_file_fsync(g.path, part_path)
                    if digest != a["original_sha256"]:
                        raise TransactionError(f"backup content hash mismatch for {target_rel}", code="BACKUP_FAILED")
                    self._tick(f"after_backup_copied_before_rename_{idx}")
                    os.replace(part_path, backup_path)
                    fsync_dir(backup_path.parent)
                    self._tick(f"after_backup_final_before_BACKUP_OK_{idx}")
                    self.store.append(tx_id, {"event": "BACKUP_OK", "index": idx, "backup_rel": a["backup_rel"], "sha256": digest, "size": size})
                    self._tick(f"after_BACKUP_OK_{idx}")
                if mode in {"add", "replace"}:
                    tmp_path = self._temp_path(g.path, tx_id, idx)
                    self._write_member_temp(reader, a["source"], tmp_path, a["new_sha256"], a["new_size"])
                    self._tick(f"after_tmp_written_before_TMP_READY_{idx}")
                    self.store.append(tx_id, {"event": "TMP_READY", "index": idx, "sha256": a["new_sha256"], "size": a["new_size"]})
                    self._tick(f"after_TMP_READY_{idx}")
                    # Revalidate the leaf immediately before atomic replace.
                    g2 = guard_path(root, target_rel, field=f"actions[{idx}].target", allow_missing_parents=False)
                    if mode == "add":
                        if g2.exists:
                            raise TransactionError(f"target appeared concurrently before add: {target_rel}", code="TARGET_CHANGED")
                    else:
                        if not g2.exists or sha256_file(g2.path) != a["original_sha256"]:
                            raise TransactionError(f"target changed concurrently before replace: {target_rel}", code="TARGET_CHANGED")
                    os.replace(tmp_path, g2.path)
                    fsync_dir(g2.path.parent)
                    self._tick(f"after_replace_before_APPLY_OK_{idx}")
                    self.store.append(tx_id, {"event": "APPLY_OK", "index": idx, "op": mode, "target": target_rel, "sha256": a["new_sha256"]})
                    self._tick(f"after_APPLY_OK_{idx}")
                elif mode == "remove":
                    g2 = guard_path(root, target_rel, field=f"actions[{idx}].target", allow_missing_parents=False)
                    if not g2.exists or sha256_file(g2.path) != a["original_sha256"]:
                        raise TransactionError(f"target changed concurrently before remove: {target_rel}", code="TARGET_CHANGED")
                    os.unlink(g2.path)
                    fsync_dir(g2.path.parent)
                    self._tick(f"after_remove_before_APPLY_OK_{idx}")
                    self.store.append(tx_id, {"event": "APPLY_OK", "index": idx, "op": "remove", "target": target_rel, "sha256": None})
                    self._tick(f"after_APPLY_OK_{idx}")
        self._verify_targets(root, plan["actions"], stage="installed")
        self.store.append(tx_id, {"event": "VERIFY_OK", "verified_at": _utc_now()})
        self._tick("after_VERIFY_OK")
        finished = _utc_now()
        final_state = dict(state)
        final_state.update({
            "status": "installed",
            "installed_at": finished,
        })
        self.store.save_state(manifest.appid, final_state)
        self._tick("after_state_installed")
        self.store.append(tx_id, {"event": "TX_COMMIT", "committed_at": finished})
        self._tick("after_TX_COMMIT")
        return {"ok": True, "status": "installed", "tx_id": tx_id, "appid": manifest.appid, "patch_id": manifest.id,
                "backup_tx_dir": str(backup_tx_dir), "actions": plan["actions"]}

    def _verify_targets(self, root: Path, actions: list[dict], *, stage: str) -> None:
        for a in actions:
            idx = a["index"]
            mode = a["mode"]
            try:
                g = guard_path(root, a["target"], field=f"actions[{idx}].target", allow_missing_parents=True)
            except PathSecurityError as exc:
                raise TransactionError(f"verification path error: {exc.message}", code="VERIFY_FAILED") from exc
            if stage == "installed":
                if mode in {"add", "replace", "noop_existing"}:
                    if not g.exists or not stat.S_ISREG(g.stat.st_mode) or sha256_file(g.path) != a["new_sha256"]:
                        raise TransactionError(f"installed verification failed for {a['target']}", code="VERIFY_FAILED")
                else:  # remove, noop_absent
                    if g.exists:
                        raise TransactionError(f"target should be absent after install: {a['target']}", code="VERIFY_FAILED")
            else:  # original
                if mode == "add":
                    if g.exists:
                        raise TransactionError(f"rollback verification failed: added target remains {a['target']}", code="ROLLBACK_VERIFY_FAILED")
                elif mode in {"replace", "remove"}:
                    if not g.exists or not stat.S_ISREG(g.stat.st_mode) or sha256_file(g.path) != a["original_sha256"]:
                        raise TransactionError(f"rollback verification failed for {a['target']}", code="ROLLBACK_VERIFY_FAILED")
                elif mode == "noop_existing":
                    if not g.exists or not stat.S_ISREG(g.stat.st_mode) or sha256_file(g.path) != a["new_sha256"]:
                        raise TransactionError(f"rollback verification failed for pre-existing target {a['target']}", code="ROLLBACK_VERIFY_FAILED")
                elif mode == "noop_absent":
                    if g.exists:
                        raise TransactionError(f"rollback verification failed: absent target appeared {a['target']}", code="ROLLBACK_VERIFY_FAILED")

    # ----------------------------------------------------------------- rollback
    def _spec_from_events(self, events: list[dict]) -> dict:
        if not events or events[0].get("event") not in {"TX_BEGIN", "ROLLBACK_BEGIN"}:
            raise RecoveryError("journal has no TX_BEGIN/ROLLBACK_BEGIN record", code="JOURNAL_CORRUPT")
        return events[0]

    def _restore_backup(self, root: Path, tx_id: str, action: dict, backup_tx_dir: Path, idx: int) -> None:
        target_rel = action["target"]
        g = guard_path(root, target_rel, field=f"actions[{idx}].target", allow_missing_parents=False)
        backup_rel = validate_relpath(action.get("backup_rel"), field="backup_rel")
        backup_path = backup_tx_dir / Path(*backup_rel.split("/"))
        st_b = lstat_or_none(backup_path)
        if st_b is None or not stat.S_ISREG(st_b.st_mode) or stat.S_ISLNK(st_b.st_mode):
            raise RecoveryError(f"backup missing for {target_rel}", code="BACKUP_MISSING")
        if sha256_file(backup_path) != action["original_sha256"]:
            raise RecoveryError(f"backup hash mismatch for {target_rel}", code="BACKUP_CORRUPT")
        tmp_restore = g.path.parent / f".deckpatch.restore.tmp.{tx_id}.{idx}"
        st_tmp = lstat_or_none(tmp_restore)
        if st_tmp is not None:
            if stat.S_ISLNK(st_tmp.st_mode) or not stat.S_ISREG(st_tmp.st_mode):
                raise RecoveryError(f"unsafe restore temp path: {tmp_restore}", code="ROLLBACK_CONFLICT")
            os.unlink(tmp_restore)
        size, digest = copy_file_fsync(backup_path, tmp_restore)
        if digest != action["original_sha256"] or size != action["original_size"]:
            raise RecoveryError(f"restore temp verification failed for {target_rel}", code="ROLLBACK_FAILED")
        self._tick(f"rollback_after_tmp_before_replace_{idx}")
        os.replace(tmp_restore, g.path)
        fsync_dir(g.path.parent)

    def _rollback_from_spec(self, tx_id: str, spec: dict, *, update_state: bool = True) -> dict:
        appid = int(spec["appid"])
        root = Path(spec["game_dir"])
        try:
            root = root.resolve(strict=True)
            if not root.is_dir():
                raise RecoveryError(f"game directory missing during rollback: {root}", code="ROLLBACK_CONFLICT")
            backup_tx_dir = Path(spec["backup_tx_dir"])
            actions = list(spec["actions"])
            # Undo in reverse recipe order; skip operations already in original state.
            for a in reversed(actions):
                idx = a["index"]
                mode = a["mode"]
                if mode == "noop_existing":
                    continue
                if mode == "noop_absent" and not a.get("cache_of_source"):
                    continue
                target_rel = a["target"]
                g = guard_path(root, target_rel, field=f"actions[{idx}].target", allow_missing_parents=True)
                # A crash can leave only our own fsynced staging file next to the
                # target (or a backup .part in the backup directory). They are
                # deterministic and safe to remove; never remove anything else.
                if mode in {"add", "replace"}:
                    self._cleanup_own_temp(self._temp_path(g.path, tx_id, idx))
                if mode in {"replace", "remove"} and a.get("backup_rel"):
                    backup_rel = validate_relpath(a["backup_rel"], field="backup_rel")
                    backup_part = backup_tx_dir / Path(*backup_rel.split("/"))
                    backup_part = backup_part.with_name(backup_part.name + ".part")
                    self._cleanup_own_temp(backup_part)
                if mode == "add":
                    if g.exists:
                        if not stat.S_ISREG(g.stat.st_mode) or sha256_file(g.path) != a["new_sha256"]:
                            raise RecoveryError(f"added target was modified externally; refusing rollback: {target_rel}", code="ROLLBACK_CONFLICT")
                        os.unlink(g.path)
                        fsync_dir(g.path.parent)
                        self._tick(f"rollback_after_unlink_before_UNDO_OK_{idx}")
                        self.store.append(tx_id, {"event": "UNDO_OK", "index": idx, "action": "remove_added", "target": target_rel})
                        self._tick(f"rollback_after_UNDO_OK_{idx}")
                elif mode == "replace":
                    original = a["original_sha256"]
                    if g.exists:
                        if not stat.S_ISREG(g.stat.st_mode):
                            raise RecoveryError(f"replace target is no longer regular: {target_rel}", code="ROLLBACK_CONFLICT")
                        actual = sha256_file(g.path)
                        if actual == original:
                            self._cleanup_own_temp(g.path.parent / f".deckpatch.restore.tmp.{tx_id}.{idx}")
                            self.store.append(tx_id, {"event": "UNDO_SKIPPED", "index": idx, "reason": "already_original"})
                            continue
                        if actual != a["new_sha256"]:
                            raise RecoveryError(f"replaced target was modified externally; refusing rollback: {target_rel}", code="ROLLBACK_CONFLICT")
                    # target missing or still contains our new content -> restore verified backup
                    self._restore_backup(root, tx_id, a, backup_tx_dir, idx)
                    self._tick(f"rollback_after_replace_before_UNDO_OK_{idx}")
                    self.store.append(tx_id, {"event": "UNDO_OK", "index": idx, "action": "restore_backup", "target": target_rel})
                    self._tick(f"rollback_after_UNDO_OK_{idx}")
                elif mode == "noop_absent":
                    # cache_of_source=True: game engines (e.g. Ren'Py) compile
                    # bytecode caches (.rpyc) from newly added source files at
                    # runtime. Remove regenerated regular cache files so
                    # rollback leaves zero residue.
                    if g.exists:
                        if not stat.S_ISREG(g.stat.st_mode):
                            raise RecoveryError(
                                f"regenerated cache target is not a regular file; refusing rollback: {target_rel}",
                                code="ROLLBACK_CONFLICT",
                            )
                        os.unlink(g.path)
                        fsync_dir(g.path.parent)
                        self._tick(f"rollback_after_unlink_before_UNDO_OK_{idx}")
                        self.store.append(tx_id, {"event": "UNDO_OK", "index": idx, "action": "remove_generated_cache", "target": target_rel})
                        self._tick(f"rollback_after_UNDO_OK_{idx}")
                elif mode == "remove":
                    original = a["original_sha256"]
                    if g.exists:
                        if not stat.S_ISREG(g.stat.st_mode):
                            raise RecoveryError(f"removed target path now holds unexpected content; refusing rollback: {target_rel}", code="ROLLBACK_CONFLICT")
                        if sha256_file(g.path) == original:
                            self._cleanup_own_temp(g.path.parent / f".deckpatch.restore.tmp.{tx_id}.{idx}")
                            self.store.append(tx_id, {"event": "UNDO_SKIPPED", "index": idx, "reason": "already_original"})
                            continue
                        if not a.get("cache_of_source"):
                            raise RecoveryError(f"removed target path now holds unexpected content; refusing rollback: {target_rel}", code="ROLLBACK_CONFLICT")
                    self._restore_backup(root, tx_id, a, backup_tx_dir, idx)
                    self._tick(f"rollback_after_replace_before_UNDO_OK_{idx}")
                    self.store.append(tx_id, {"event": "UNDO_OK", "index": idx, "action": "restore_backup", "target": target_rel})
                    self._tick(f"rollback_after_UNDO_OK_{idx}")
            self._remove_created_dirs_if_empty(root, str(spec.get("original_tx_id") or tx_id))
            self._verify_targets(root, actions, stage="original")
            existing = self.store.load_state(appid)
            if update_state:
                prior_stack = list(spec.get("stacked_below") or [])
                if prior_stack:
                    # Pop top layer and promote previous active layer cleanly.
                    promoted = dict(prior_stack[-1])
                    promoted["stacked_below"] = prior_stack[:-1]
                    promoted["last_journal"] = f"{tx_id}.jsonl"
                    promoted["last_popped_patch_id"] = spec.get("patch", {}).get("id")
                    promoted["last_popped_at"] = _utc_now()
                    state = promoted
                    final_status = str(promoted.get("status") or "installed")
                else:
                    state = dict(existing) if existing is not None else {
                        "schema_version": 1,
                        "appid": appid,
                        "patch_id": spec.get("patch", {}).get("id"),
                        "patch_name": spec.get("patch", {}).get("name"),
                        "patch_version": spec.get("patch", {}).get("version"),
                        "manifest_sha256": spec.get("manifest_sha256"),
                        "game_dir": str(root),
                        "backup_tx_dir": spec.get("backup_tx_dir"),
                        "actions": actions,
                    }
                    state.update({
                        "status": "rolled_back",
                        "rolled_back_at": _utc_now(),
                        "last_journal": f"{tx_id}.jsonl",
                        "stacked_below": [],
                    })
                    if existing is not None:
                        state["rolled_back_tx_id"] = tx_id
                    final_status = "rolled_back"
                self.store.save_state(appid, state)
                self._tick("rollback_after_state_write")
            else:
                final_status = "rolled_back"
            self.store.append(tx_id, {"event": "ROLLBACK_DONE", "rolled_back_at": _utc_now()})
            self._tick("rollback_after_ROLLBACK_DONE")
            return {"ok": True, "status": final_status, "appid": appid, "tx_id": tx_id}
        except BaseException as exc:
            # Do not swallow simulated crashes used by tests; they bypass failure bookkeeping intentionally.
            if not isinstance(exc, Exception):
                raise
            message = str(exc)
            try:
                self.store.append(tx_id, {"event": "ROLLBACK_FAILED", "failed_at": _utc_now(), "reason": message})
            except Exception:
                pass
            try:
                existing = self.store.load_state(appid)
                if existing is not None:
                    existing["status"] = "rollback_failed"
                    existing["rollback_error"] = message
                    existing["rollback_failed_at"] = _utc_now()
                else:
                    existing = {
                        "schema_version": 1, "appid": appid, "status": "rollback_failed",
                        "patch_id": spec.get("patch", {}).get("id"), "game_dir": str(root),
                        "backup_tx_dir": spec.get("backup_tx_dir"), "actions": spec.get("actions", []),
                        "rollback_error": message, "rollback_failed_at": _utc_now(),
                    }
                self.store.save_state(appid, existing)
            except Exception:
                pass
            if isinstance(exc, RecoveryError):
                raise
            if isinstance(exc, CoreError):
                raise RecoveryError(message, code="ROLLBACK_FAILED") from exc
            raise RecoveryError(f"rollback failed: {message}", code="ROLLBACK_FAILED") from exc

    def recover(self, *, appid: int | None = None) -> list[dict]:
        if appid is None:
            pending = self.store.pending_journals()
        else:
            pending = self.store.pending_for_app(appid)
        results = []
        for tx_id, events in pending:
            spec = self._spec_from_events(events)
            result = self._rollback_from_spec(tx_id, spec, update_state=True)
            results.append(result)
        return results

    def rollback(self, appid: int, *, purge_backup: bool = False) -> dict:
        if self.store.pending_for_app(appid):
            raise TransactionError(f"AppID {appid} has an incomplete transaction; run recover first", code="NEEDS_RECOVERY")
        state = self.store.load_state(appid)
        if state is None:
            raise TransactionError(f"no managed patch state for AppID {appid}", code="NOT_INSTALLED")
        if state.get("status") not in {"installed", "outdated_game_build", "modified_externally"}:
            raise TransactionError(f"cannot rollback from status {state.get('status')!r}", code="INVALID_STATE")
        rb_tx_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "_rb_" + secrets.token_hex(3)
        spec = {
            "tx_id": rb_tx_id,
            "appid": int(appid),
            "tx_kind": "rollback",
            "started_at": _utc_now(),
            "original_tx_id": state.get("tx_id"),
            "manifest_sha256": state.get("manifest_sha256"),
            "patch": {"id": state.get("patch_id"), "name": state.get("patch_name"), "version": state.get("patch_version")},
            "game_dir": state["game_dir"],
            "backup_root": state.get("backup_root"),
            "backup_tx_dir": state["backup_tx_dir"],
            "actions": state["actions"],
            "original_buildid": state.get("original_buildid"),
            "stacked_below": list(state.get("stacked_below") or []),
        }
        self.store.append(rb_tx_id, {"event": "ROLLBACK_BEGIN", **spec})
        self._tick("rollback_after_ROLLBACK_BEGIN")
        result = self._rollback_from_spec(rb_tx_id, spec, update_state=True)
        if purge_backup:
            # Only remove the exact, non-link transaction backup subtree after
            # verified restoration; never resolve/replace an attacker swap.
            tx_dir = self._purgeable_backup_tx_dir(appid, state)
            if tx_dir is not None:
                shutil.rmtree(tx_dir, ignore_errors=False)
                # Best-effort remove empty <patch_id> and <appid> parents strictly inside backup_root.
                stored_root = state.get("backup_root")
                backup_root = Path(stored_root) if isinstance(stored_root, str) and stored_root else tx_dir.parents[2]
                for parent in (tx_dir.parent, tx_dir.parent.parent):
                    try:
                        if parent == backup_root:
                            break
                        parent.relative_to(backup_root)
                        pst = lstat_or_none(parent)
                        if pst is None or is_link_like(parent, pst) or not stat.S_ISDIR(pst.st_mode):
                            break
                        parent.rmdir()
                    except (ValueError, OSError):
                        break
            st = self.store.load_state(appid)
            if st is not None:
                if not state.get("stacked_below"):
                    st["backup_purged"] = True
                    self.store.save_state(appid, st)
            result["backup_purged"] = True
        return result

    @staticmethod
    def _purgeable_backup_tx_dir(appid: int, state: dict) -> Path | None:
        """Validate the stored backup directory without following links."""
        raw = state.get("backup_tx_dir")
        tx_id = state.get("tx_id")
        patch_id = state.get("patch_id")
        if not isinstance(raw, str) or not raw or not isinstance(tx_id, str) or not tx_id:
            raise TransactionError("backup directory metadata is missing; refusing purge", code="BACKUP_PURGE_REFUSED")
        tx_dir = Path(raw)
        if not tx_dir.is_absolute() or tx_dir.name != tx_id:
            raise TransactionError("backup directory does not match this transaction; refusing purge", code="BACKUP_PURGE_REFUSED")
        stored_root = state.get("backup_root")
        if stored_root is None:
            # Backward compatibility for early Phase 1A states:
            # <backup_root>/<appid>/<patch_id>/<tx_id>.
            try:
                backup_root = tx_dir.parents[2]
            except IndexError as exc:
                raise TransactionError("backup directory structure is invalid; refusing purge", code="BACKUP_PURGE_REFUSED") from exc
        elif isinstance(stored_root, str) and stored_root:
            backup_root = Path(stored_root)
        else:
            raise TransactionError("backup root metadata is invalid; refusing purge", code="BACKUP_PURGE_REFUSED")
        if not backup_root.is_absolute():
            raise TransactionError("backup root is not absolute; refusing purge", code="BACKUP_PURGE_REFUSED")
        root_st = lstat_or_none(backup_root)
        if root_st is None or is_link_like(backup_root, root_st) or not stat.S_ISDIR(root_st.st_mode):
            raise TransactionError("backup root is missing or is a link; refusing purge", code="BACKUP_PURGE_REFUSED")
        try:
            rel = tx_dir.relative_to(backup_root)
        except ValueError as exc:
            raise TransactionError("backup directory escapes backup root; refusing purge", code="BACKUP_PURGE_REFUSED") from exc
        if len(rel.parts) != 3 or rel.parts[0] != str(appid) or rel.parts[1] != patch_id or rel.parts[2] != tx_id:
            raise TransactionError("backup directory layout does not match transaction; refusing purge", code="BACKUP_PURGE_REFUSED")
        cur = backup_root
        for part in rel.parts:
            cur = cur / part
            st = lstat_or_none(cur)
            if st is None:
                return None  # Already absent: nothing to purge.
            if is_link_like(cur, st) or not stat.S_ISDIR(st.st_mode):
                raise TransactionError(f"backup path is not a plain directory: {cur}; refusing purge", code="BACKUP_PURGE_REFUSED")
        return cur

    @staticmethod
    def _validate_backup_root_and_app_dir(appid: int, state: dict) -> tuple[Path, Path] | None:
        """Return (backup_root, app_dir) only when both are non-link plain directories."""
        raw = state.get("backup_tx_dir")
        stored_root = state.get("backup_root")
        if isinstance(stored_root, str) and stored_root:
            backup_root = Path(stored_root)
        elif isinstance(raw, str) and raw:
            tx_dir = Path(raw)
            if not tx_dir.is_absolute():
                return None
            try:
                backup_root = tx_dir.parents[2]
            except IndexError:
                return None
        else:
            return None
        if not backup_root.is_absolute():
            return None
        root_st = lstat_or_none(backup_root)
        if root_st is None or is_link_like(backup_root, root_st) or not stat.S_ISDIR(root_st.st_mode):
            return None
        app_dir = backup_root / str(int(appid))
        app_st = lstat_or_none(app_dir)
        if app_st is None:
            return None
        if is_link_like(app_dir, app_st) or not stat.S_ISDIR(app_st.st_mode):
            raise TransactionError(f"backup app directory is not a plain directory: {app_dir}; refusing access", code="BACKUP_PURGE_REFUSED")
        try:
            app_dir.relative_to(backup_root)
        except ValueError as exc:
            raise TransactionError("backup app directory escapes backup root; refusing access", code="BACKUP_PURGE_REFUSED") from exc
        return backup_root, app_dir

    @staticmethod
    def _measure_plain_dir(root: Path) -> tuple[int, int]:
        """Count regular non-symlink files and total bytes inside root."""
        total_bytes = 0
        file_count = 0
        stack = [root]
        while stack:
            cur = stack.pop()
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        try:
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        p = Path(entry.path)
                        if is_link_like(p, st):
                            continue
                        if stat.S_ISDIR(st.st_mode):
                            stack.append(p)
                        elif stat.S_ISREG(st.st_mode):
                            total_bytes += st.st_size
                            file_count += 1
            except OSError:
                continue
        return total_bytes, file_count

    @classmethod
    def _inspect_backup(cls, appid: int, state: dict | None) -> dict:
        if not state:
            return {
                "backup_exists": False,
                "backup_bytes": 0,
                "backup_file_count": 0,
                "backup_purged": False,
                "backup_root": None,
            }
        backup_root_str = state.get("backup_root")
        try:
            pair = cls._validate_backup_root_and_app_dir(appid, state)
        except TransactionError:
            return {
                "backup_exists": False,
                "backup_bytes": 0,
                "backup_file_count": 0,
                "backup_purged": bool(state.get("backup_purged")),
                "backup_root": backup_root_str,
            }
        if pair is None:
            return {
                "backup_exists": False,
                "backup_bytes": 0,
                "backup_file_count": 0,
                "backup_purged": bool(state.get("backup_purged")),
                "backup_root": backup_root_str,
            }
        backup_root, app_dir = pair
        total_bytes, file_count = cls._measure_plain_dir(app_dir)
        return {
            "backup_exists": file_count > 0 or app_dir.exists(),
            "backup_bytes": total_bytes,
            "backup_file_count": file_count,
            "backup_purged": bool(state.get("backup_purged")) and file_count == 0,
            "backup_root": str(backup_root),
        }

    def purge_backup(self, appid: int) -> dict:
        """Delete stored backups for an already rolled-back AppID (fail-closed)."""
        if self.store.pending_for_app(appid):
            raise TransactionError(
                f"AppID {appid} has an incomplete transaction; run recover first",
                code="NEEDS_RECOVERY",
            )
        state = self.store.load_state(appid)
        if state is None:
            raise TransactionError(f"no managed patch state for AppID {appid}", code="NOT_INSTALLED")
        if state.get("status") != "rolled_back":
            raise TransactionError(
                f"cannot delete backup while AppID {appid} is in status {state.get('status')!r}; rollback first",
                code="BACKUP_IN_USE",
            )
        freed_bytes = 0
        removed_files = 0

        # 1) Remove the state's exact validated transaction directory if still present.
        tx_dir = self._purgeable_backup_tx_dir(appid, state)
        if tx_dir is not None:
            b, c = self._measure_plain_dir(tx_dir)
            freed_bytes += b
            removed_files += c
            shutil.rmtree(tx_dir, ignore_errors=False)
            stored_root = state.get("backup_root")
            backup_root = Path(stored_root) if isinstance(stored_root, str) and stored_root else tx_dir.parents[2]
            for parent in (tx_dir.parent, tx_dir.parent.parent):
                try:
                    if parent == backup_root:
                        break
                    parent.relative_to(backup_root)
                    pst = lstat_or_none(parent)
                    if pst is None or is_link_like(parent, pst) or not stat.S_ISDIR(pst.st_mode):
                        break
                    parent.rmdir()
                except (ValueError, OSError):
                    break

        # 2) Clean any leftover rolled-back layer backups strictly under <backup_root>/<appid>.
        pair = self._validate_backup_root_and_app_dir(appid, state)
        if pair is not None:
            backup_root, app_dir = pair
            for patch_dir in list(app_dir.iterdir()):
                pst = lstat_or_none(patch_dir)
                if pst is None or is_link_like(patch_dir, pst) or not stat.S_ISDIR(pst.st_mode):
                    raise TransactionError(
                        f"unexpected non-directory entry in backup directory: {patch_dir}; refusing purge",
                        code="BACKUP_PURGE_REFUSED",
                    )
                for layer_tx_dir in list(patch_dir.iterdir()):
                    lst = lstat_or_none(layer_tx_dir)
                    if lst is None or is_link_like(layer_tx_dir, lst) or not stat.S_ISDIR(lst.st_mode):
                        raise TransactionError(
                            f"unexpected non-directory entry in backup layer directory: {layer_tx_dir}; refusing purge",
                            code="BACKUP_PURGE_REFUSED",
                        )
                    layer_tx_dir.relative_to(backup_root)
                    b, c = self._measure_plain_dir(layer_tx_dir)
                    freed_bytes += b
                    removed_files += c
                    shutil.rmtree(layer_tx_dir, ignore_errors=False)
                try:
                    patch_dir.rmdir()
                except OSError:
                    pass
            try:
                app_dir.rmdir()
            except OSError:
                pass

        state["backup_purged"] = True
        state["backup_purged_at"] = _utc_now()
        self.store.save_state(appid, state)
        return {
            "appid": int(appid),
            "status": "rolled_back",
            "backup_purged": True,
            "freed_bytes": freed_bytes,
            "removed_files": removed_files,
        }

    # -------------------------------------------------------------------- status
    def status(self, appid: int, *, current_buildid: str | None = None) -> dict:
        pending = self.store.pending_for_app(appid)
        state = self.store.load_state(appid)
        if pending:
            base_status = state.get("status") if state else "not_installed"
            return {
                "appid": appid,
                "status": "needs_recovery",
                "base_status": base_status,
                "pending_transactions": [tx for tx, _ in pending],
                "state": state,
            }
        if state is None:
            return {"appid": appid, "status": "not_installed"}
        status = state.get("status")
        modified = []
        prior_layers = list(state.get("stacked_below") or [])
        if status in {"installed", "outdated_game_build", "modified_externally"}:
            root = Path(state["game_dir"])
            all_layers_actions = [a for lyr in prior_layers for a in (lyr.get("actions") or [])] + list(state.get("actions", []))
            for a in all_layers_actions:
                try:
                    g = guard_path(root, a["target"], allow_missing_parents=True)
                except PathSecurityError:
                    modified.append(a["target"])
                    continue
                mode = a["mode"]
                if mode in {"add", "replace", "noop_existing"}:
                    if not g.exists or not stat.S_ISREG(g.stat.st_mode) or sha256_file(g.path) != a["new_sha256"]:
                        modified.append(a["target"])
                elif g.exists:
                    if a.get("cache_of_source") and stat.S_ISREG(g.stat.st_mode):
                        continue
                    modified.append(a["target"])
            if modified:
                status = "modified_externally"
            elif current_buildid is not None and state.get("original_buildid") and str(current_buildid) != str(state.get("original_buildid")):
                status = "outdated_game_build"
        layer_summaries = [
            {
                "patch_id": lyr.get("patch_id"),
                "patch_name": lyr.get("patch_name"),
                "patch_version": lyr.get("patch_version"),
                "tx_id": lyr.get("tx_id"),
            }
            for lyr in prior_layers
        ]
        if state.get("patch_id"):
            layer_summaries.append({
                "patch_id": state.get("patch_id"),
                "patch_name": state.get("patch_name"),
                "patch_version": state.get("patch_version"),
                "tx_id": state.get("tx_id"),
            })
        return {
            "appid": appid,
            "status": status,
            "patch_id": state.get("patch_id"),
            "patch_version": state.get("patch_version"),
            "game_dir": state.get("game_dir"),
            "original_buildid": state.get("original_buildid"),
            "tx_id": state.get("tx_id"),
            "backup_tx_dir": state.get("backup_tx_dir"),
            "modified_targets": modified,
            "rolled_back_at": state.get("rolled_back_at"),
            "layer_count": len(layer_summaries) if status != "rolled_back" else 0,
            "layers": layer_summaries if status != "rolled_back" else [],
            **self._inspect_backup(appid, state),
            "state": state,
        }


def resolve_recipe_raw(reader: ArchiveReader, manifest_path: str | os.PathLike[str] | None = None) -> tuple[Manifest, bytes]:
    """Load and validate a manifest from external path or archive root."""

    from .manifest_v1 import parse_manifest

    if manifest_path is not None:
        try:
            raw = Path(manifest_path).read_bytes()
        except OSError as exc:
            raise ManifestError(f"cannot read manifest: {manifest_path}: {exc}") from exc
    elif "sd-patch.json" in reader.entries and not reader.entries["sd-patch.json"].is_dir:
        raw = reader.read_bytes("sd-patch.json")
    else:
        raise ManifestError("sd-patch.json is required (archive root or --manifest PATH)", code="MANIFEST_REQUIRED")
    return parse_manifest(raw), raw
