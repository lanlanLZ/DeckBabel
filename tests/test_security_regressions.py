"""Regression tests for the independent Phase 1A code-review findings."""

from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

from core.archive_zip import ArchiveReader
from core.classifier import load_recipe_for_archive
from core.errors import CoreError, InvalidStateError, TransactionError
from core.state_store import StateStore, read_journal_file
from core.tx_engine import TransactionEngine
from tests.support import Sandbox, action_add, base_manifest


def _load(sb: Sandbox, payload: dict[str, bytes], actions: list[dict]):
    manifest_dict = base_manifest(actions)
    zip_path = sb.make_zip(payload, add_manifest=manifest_dict)
    with ArchiveReader(zip_path) as reader:
        manifest, _ = load_recipe_for_archive(reader)
    return manifest, zip_path


def _make_dir_link(link: Path, target: Path) -> None:
    try:
        os.symlink(target, link, target_is_directory=True)
        return
    except OSError:
        if os.name != "nt":
            raise
    # No SeCreateSymbolicLinkPrivilege needed for a directory junction.
    cp = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if cp.returncode != 0:
        raise unittest.SkipTest(f"cannot create symlink/junction for test: {cp.stdout} {cp.stderr}")


def _remove_dir_link(link: Path) -> None:
    if not (link.exists() or link.is_symlink()):
        return
    is_junction = getattr(os.path, "isjunction", lambda p: False)(link)
    if os.name == "nt" and is_junction:
        os.rmdir(link)
    else:
        os.unlink(link)


class SecurityRegressionTests(unittest.TestCase):
    def test_file_add_creates_nested_parent_once_and_intent_precedes_mkdir(self):
        sb = Sandbox(self)
        payload = {"payload/a.txt": b"A", "payload/b.txt": b"B"}
        actions = [
            action_add("payload/a.txt", "new/deep/a.txt", b"A"),
            action_add("payload/b.txt", "new/deep/b.txt", b"B"),
        ]
        manifest, zip_path = _load(sb, payload, actions)
        store = StateStore(sb.state)
        plan = TransactionEngine(store).dry_run(manifest, zip_path, sb.game, buildid="100")
        dirs = [d for action in plan["actions"] for d in action["created_dirs"]]
        self.assertEqual(dirs, ["new", "new/deep"])

        class Crash(BaseException):
            pass

        def crash_before_mkdir(event):
            if event == "after_DIR_CREATE_INTENT_0":
                raise Crash("power loss after durable intent, before mkdir")

        engine = TransactionEngine(store, fault_hook=crash_before_mkdir)
        with self.assertRaises(Crash):
            engine.apply(manifest, zip_path, sb.game, sb.backups, buildid="100")
        self.assertFalse((sb.game / "new").exists())
        pending = store.pending_for_app(manifest.appid)
        self.assertEqual(len(pending), 1)
        tx_id, events = pending[0]
        kinds = [e["event"] for e in events]
        self.assertIn("DIR_CREATE_INTENT", kinds)
        self.assertNotIn("DIR_CREATED", kinds)
        self.assertIn({"event": "DIR_CREATE_INTENT", "path": "new"}, events)

        recovered = TransactionEngine(store).recover(appid=manifest.appid)
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["status"], "rolled_back")
        self.assertFalse((sb.game / "new").exists())
        self.assertEqual(store.pending_for_app(manifest.appid), [])

    def test_concurrent_new_directory_is_not_removed_as_ours(self):
        sb = Sandbox(self)
        payload = {"payload/a.txt": b"A"}
        actions = [action_add("payload/a.txt", "race/a.txt", b"A")]
        manifest, zip_path = _load(sb, payload, actions)
        store = StateStore(sb.state)

        def competitor_wins(event):
            if event == "after_DIR_CREATE_INTENT_0":
                # Simulate another process creating the directory between our
                # durable intent and our mkdir.
                (sb.game / "race").mkdir()

        engine = TransactionEngine(store, fault_hook=competitor_wins)
        with self.assertRaises(TransactionError) as cm:
            engine.apply(manifest, zip_path, sb.game, sb.backups, buildid="100")
        self.assertEqual(cm.exception.code, "TARGET_CHANGED")
        pending = store.pending_for_app(manifest.appid)
        self.assertEqual(len(pending), 1)
        _, events = pending[0]
        kinds = [e["event"] for e in events]
        self.assertIn("DIR_CREATE_INTENT", kinds)
        self.assertIn("DIR_CREATE_CONFLICT", kinds)
        self.assertNotIn("DIR_CREATED", kinds)
        recovered = TransactionEngine(store).recover(appid=manifest.appid)
        self.assertEqual(len(recovered), 1)
        self.assertTrue((sb.game / "race").is_dir(), "recovery removed a directory created by another process")
        self.assertFalse((sb.game / "race/a.txt").exists())

    def test_backup_purge_refuses_swapped_symlink_or_junction(self):
        sb = Sandbox(self)
        payload = {"payload/a.txt": b"A"}
        actions = [action_add("payload/a.txt", "a.txt", b"A")]
        manifest, zip_path = _load(sb, payload, actions)
        store = StateStore(sb.state)
        engine = TransactionEngine(store)
        engine.apply(manifest, zip_path, sb.game, sb.backups, buildid="100")
        rolled = engine.rollback(manifest.appid, purge_backup=False)
        self.assertFalse(rolled.get("backup_purged", False))
        state = store.load_state(manifest.appid)
        self.assertIsNotNone(state)
        backup_dir = Path(state["backup_tx_dir"])
        self.assertTrue(backup_dir.is_dir())
        held = backup_dir.with_name(backup_dir.name + "_held")
        backup_dir.rename(held)
        victim = sb.root / "victim"
        victim.mkdir()
        sentinel = victim / "do-not-delete.txt"
        sentinel.write_bytes(b"keep me")
        _make_dir_link(backup_dir, victim)
        try:
            with self.assertRaises(TransactionError) as cm:
                TransactionEngine._purgeable_backup_tx_dir(manifest.appid, state)
            self.assertEqual(cm.exception.code, "BACKUP_PURGE_REFUSED")
            self.assertEqual(sentinel.read_bytes(), b"keep me")
        finally:
            _remove_dir_link(backup_dir)

    def test_case_variant_existing_file_or_directory_is_rejected(self):
        # Existing parent directory differs only by case from the recipe path.
        sb = Sandbox(self)
        sb.write_game("Data/existing.txt", b"x")
        payload = {"payload/a.txt": b"A"}
        manifest, zip_path = _load(sb, payload, [action_add("payload/a.txt", "data/new.txt", b"A")])
        with self.assertRaises(CoreError) as cm:
            TransactionEngine(StateStore(sb.state)).dry_run(manifest, zip_path, sb.game, buildid="100")
        self.assertEqual(cm.exception.code, "TARGET_CASE_COLLISION")

        # Existing leaf filename differs only by case.
        sb = Sandbox(self)
        sb.write_game("data/Original.txt", b"old")
        payload = {"payload/a.txt": b"A"}
        manifest, zip_path = _load(sb, payload, [action_add("payload/a.txt", "data/original.txt", b"A")])
        with self.assertRaises(CoreError) as cm:
            TransactionEngine(StateStore(sb.state)).dry_run(manifest, zip_path, sb.game, buildid="100")
        self.assertEqual(cm.exception.code, "TARGET_CASE_COLLISION")
        self.assertEqual((sb.game / "data/Original.txt").read_bytes(), b"old")

    def test_case_variant_planned_new_directories_rejected_before_write(self):
        sb = Sandbox(self)
        payload = {"payload/a.txt": b"A", "payload/b.txt": b"B"}
        actions = [
            action_add("payload/a.txt", "NewFolder/a.txt", b"A"),
            action_add("payload/b.txt", "newfolder/b.txt", b"B"),
        ]
        manifest, zip_path = _load(sb, payload, actions)
        with self.assertRaises(CoreError) as cm:
            TransactionEngine(StateStore(sb.state)).dry_run(manifest, zip_path, sb.game, buildid="100")
        self.assertEqual(cm.exception.code, "TARGET_CASE_COLLISION")
        self.assertFalse((sb.game / "NewFolder").exists())
        self.assertFalse((sb.game / "newfolder").exists())

    def test_state_store_rejects_non_numeric_appid_with_domain_error(self):
        sb = Sandbox(self)
        store = StateStore(sb.state)
        self.assertEqual(store.state_path("4243940").name, "4243940.json")
        for bad in ("../escape", "abc", "", " 4243940", True, 0, -5, None, 1.5):
            with self.subTest(appid=bad):
                with self.assertRaises(InvalidStateError):
                    store.state_path(bad)
                with self.assertRaises(InvalidStateError):
                    store.pending_for_app(bad)
        store.append("bad_appid_tx", {"event": "TX_BEGIN", "appid": "not-a-number"})
        with self.assertRaises(InvalidStateError):
            store.pending_for_app(4243940)

    def test_journal_requires_lf_record_terminators(self):
        sb = Sandbox(self)
        path = sb.work / "strict.jsonl"
        rec1 = b'{"event":"A"}'
        rec2 = b'{"event":"B"}'

        path.write_bytes(rec1 + b"\n" + rec2 + b"\n")
        self.assertEqual([e["event"] for e in read_journal_file(path)], ["A", "B"])

        path.write_bytes(rec1 + b"\r\n" + rec2 + b"\r\n")
        self.assertEqual([e["event"] for e in read_journal_file(path)], ["A", "B"])

        # A control character is data, not a record terminator: the line is corrupt.
        path.write_bytes(rec1 + b"\x0b" + rec2 + b"\n")
        with self.assertRaises(InvalidStateError):
            read_journal_file(path)

        # Only the unterminated tail may be ignored (torn final append).
        path.write_bytes(rec1 + b"\n" + rec2)
        self.assertEqual([e["event"] for e in read_journal_file(path)], ["A"])
        path.write_bytes(rec1 + b"\n" + b'{"event":')
        self.assertEqual([e["event"] for e in read_journal_file(path)], ["A"])
        path.write_bytes(rec1 + b"\n" + b'{"event":"tail"}\r\x0b')
        self.assertEqual([e["event"] for e in read_journal_file(path)], ["A"])


if __name__ == "__main__":
    unittest.main()
