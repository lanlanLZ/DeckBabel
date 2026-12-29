"""Golden workflow tests modelled on the four RFC Phase 1A A-class projects."""

from __future__ import annotations

import unittest
from pathlib import Path

from core.archive_zip import ArchiveReader
from core.classifier import inspect_archive, load_recipe_for_archive
from core.errors import CoreError
from core.state_store import StateStore
from core.tx_engine import TransactionEngine
from tests.a_class_fixtures import (
    build_asamu,
    build_scheherazade,
    build_snowbot,
    build_tales,
    expected_installed,
    snapshot_tree,
)


class AClassFourProjectTests(unittest.TestCase):
    def _lifecycle(self, fx):
        """dry-run → apply → status → rollback → original hashes → re-apply."""
        sb = fx.sb
        before = snapshot_tree(sb.game)
        with ArchiveReader(fx.archive) as reader:
            self.assertIn("sd-patch.json", reader.entries)
        report = inspect_archive(fx.archive)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["classification"], "A")
        self.assertTrue(report["supported"])
        self.assertEqual(report["recipe"]["id"], fx.manifest["id"])
        self.assertEqual(report["recipe"]["appid"], fx.appid)
        with ArchiveReader(fx.archive) as reader:
            manifest, _ = load_recipe_for_archive(reader)
        self.assertEqual(manifest.id, fx.manifest["id"])
        self.assertEqual(list(manifest.platforms), fx.manifest["platforms"])
        store = StateStore(sb.state)
        engine = TransactionEngine(store)

        # Planning is strictly side-effect free.
        plan = engine.dry_run(manifest, fx.archive, sb.game)
        self.assertTrue(plan["ok"] and plan["dry_run"])
        self.assertEqual(plan["actions"][0]["op"], fx.manifest["actions"][0]["op"])
        self.assertEqual(snapshot_tree(sb.game), before)
        self.assertFalse(sb.state.exists())
        self.assertFalse(sb.backups.exists())

        # First installation: exact expected bytes and backups.
        first = engine.apply(manifest, fx.archive, sb.game, sb.backups)
        self.assertTrue(first["ok"])
        self.assertEqual(first["status"], "installed")
        self.assertEqual(snapshot_tree(sb.game), expected_installed(fx))
        created_dirs = [rel for a in first["actions"] for rel in a.get("created_dirs", [])]
        self.assertEqual(len(created_dirs), len(set(created_dirs)), "shared new parent planned more than once")
        for rel in created_dirs:
            self.assertTrue((sb.game / rel).is_dir(), rel)
        status = engine.status(fx.appid)
        self.assertEqual(status["status"], "installed")
        self.assertEqual(status["modified_targets"], [])
        backup_dir = Path(first["backup_tx_dir"])
        for i, action in enumerate(fx.manifest["actions"]):
            if action["op"] == "replace_file":
                self.assertEqual((backup_dir / "backups" / f"{i:04d}.orig").read_bytes(), before[action["target"]])
            elif action["op"] == "remove_if_exists" and action["target"] in before:
                self.assertEqual((backup_dir / "backups" / f"{i:04d}.orig").read_bytes(), before[action["target"]])
            else:
                self.assertFalse((backup_dir / "backups" / f"{i:04d}.orig").exists())

        # Rollback restores exact pre-install tree and removes only this transaction's backups.
        rolled = engine.rollback(fx.appid, purge_backup=True)
        self.assertTrue(rolled["backup_purged"])
        self.assertEqual(snapshot_tree(sb.game), before)
        self.assertEqual(engine.status(fx.appid)["status"], "rolled_back")
        self.assertFalse(backup_dir.exists())
        for rel in created_dirs:
            self.assertFalse((sb.game / rel).exists(), f"created directory was not rolled back: {rel}")

        # Re-apply on the restored tree succeeds identically.
        second = engine.apply(manifest, fx.archive, sb.game, sb.backups)
        self.assertTrue(second["ok"])
        self.assertEqual(snapshot_tree(sb.game), expected_installed(fx))
        self.assertEqual(engine.status(fx.appid)["status"], "installed")
        engine.rollback(fx.appid, purge_backup=True)
        self.assertEqual(snapshot_tree(sb.game), before)
        self.assertFalse(any(sb.backups.rglob("*.orig")))

    def test_snowbot_pure_add_zero_residue(self):
        fx = build_snowbot(self)
        self._lifecycle(fx)
        # Pure additive sample: lifecycle's final rollback leaves only original files.
        self.assertNotIn("SnowBot/Content/Paks/SnowBot_zh_P.pak", snapshot_tree(fx.sb.game))
        self.assertEqual(fx.manifest["actions"][0]["op"], "add_file")

    def test_asamu_replace_backup_restore(self):
        fx = build_asamu(self)
        self._lifecycle(fx)
        self.assertEqual(sum(a["op"] == "replace_file" for a in fx.manifest["actions"]), 3)

        # One mismatching original hash aborts before any write/state mutation.
        fx2 = build_asamu(self)
        before = snapshot_tree(fx2.sb.game)
        (fx2.sb.game / "ASAMU/CookedPC/Maps/AG-BeautifulCity_LOC_INT.upk").write_bytes(b"wrong original version")
        with ArchiveReader(fx2.archive) as reader:
            manifest, _ = load_recipe_for_archive(reader)
        engine = TransactionEngine(StateStore(fx2.sb.state))
        with self.assertRaises(CoreError) as cm:
            engine.apply(manifest, fx2.archive, fx2.sb.game, fx2.sb.backups)
        self.assertEqual(cm.exception.code, "ORIGINAL_HASH_MISMATCH")
        self.assertEqual(snapshot_tree(fx2.sb.game)["ASAMU/CookedPC/Maps/AG-BeautifulCity_LOC_INT.upk"], b"wrong original version")
        self.assertEqual(snapshot_tree(fx2.sb.game)["ASAMU/CookedPC/ASAMU.int"], before["ASAMU/CookedPC/ASAMU.int"])
        self.assertIsNone(StateStore(fx2.sb.state).load_state(fx2.appid))
        self.assertEqual(StateStore(fx2.sb.state).pending_journals(), [])

    def test_scheherazade_renpy_cache_delete_restore(self):
        fx = build_scheherazade(self)
        self._lifecycle(fx)
        ops = [a["op"] for a in fx.manifest["actions"]]
        self.assertEqual(ops, ["add_file", "add_file", "add_file", "remove_if_exists", "remove_if_exists", "add_file"])
        self.assertTrue(all(a.get("cache_of_source") is True for a in fx.manifest["actions"][3:5]))
        # Two files in the same new game/tl/chinese directory have distinct
        # action indices but only the first action owns that created directory.
        self.assertEqual(fx.manifest["actions"][2]["target"].rsplit("/", 1)[0], "game/tl/chinese")
        self.assertEqual(fx.manifest["actions"][5]["target"].rsplit("/", 1)[0], "game/tl/chinese")

    def test_tales_version_gate_and_lifecycle(self):
        fx = build_tales(self)
        self._lifecycle(fx)
        self.assertTrue(any(p["type"] == "file_contains" for p in fx.manifest["preconditions"]))

        # Wrong game version is rejected before edits and without state residue.
        fx2 = build_tales(self)
        options = fx2.sb.game / "game" / "options.rpy"
        options.write_text('define config.version = "0.8-beta"\n', encoding="utf-8")
        before = snapshot_tree(fx2.sb.game)
        with ArchiveReader(fx2.archive) as reader:
            manifest, _ = load_recipe_for_archive(reader)
        engine = TransactionEngine(StateStore(fx2.sb.state))
        with self.assertRaises(CoreError) as cm:
            engine.dry_run(manifest, fx2.archive, fx2.sb.game)
        self.assertEqual(cm.exception.code, "PRECONDITION_FAILED")
        self.assertEqual(snapshot_tree(fx2.sb.game), before)
        self.assertFalse(fx2.sb.state.exists())
        # Restoring the expected version makes the same fixture applicable.
        options.write_text('prefix\n' + 'define config.version = "0.7-beta"\n' + 'suffix\n', encoding="utf-8")
        plan = engine.dry_run(manifest, fx2.archive, fx2.sb.game)
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["actions"][1]["op"], "add_file")
        self.assertEqual(plan["actions"][2]["op"], "replace_file")

    def test_crash_after_new_directory_creation_recovers_and_removes_empty_dirs(self):
        """A power loss after mkdir but before file staging must leave no residue."""
        fx = build_tales(self)
        before = snapshot_tree(fx.sb.game)
        with ArchiveReader(fx.archive) as reader:
            manifest, _ = load_recipe_for_archive(reader)
        saw = {"hit": False}

        def fault(event):
            if event == "after_DIR_CREATED_1":
                saw["hit"] = True
                raise RuntimeError("simulated power loss immediately after mkdir")

        store = StateStore(fx.sb.state)
        engine = TransactionEngine(store, fault_hook=fault)
        with self.assertRaises(RuntimeError):
            engine.apply(manifest, fx.archive, fx.sb.game, fx.sb.backups)
        self.assertTrue(saw["hit"])
        self.assertTrue((fx.sb.game / "game/fonts").is_dir())
        self.assertTrue(store.pending_for_app(fx.appid))
        self.assertEqual(engine.status(fx.appid)["status"], "needs_recovery")

        recovered = TransactionEngine(StateStore(fx.sb.state)).recover(appid=fx.appid)
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["status"], "rolled_back")
        self.assertEqual(snapshot_tree(fx.sb.game), before)
        self.assertFalse((fx.sb.game / "game/fonts").exists())
        self.assertFalse(any(fx.sb.game.rglob(".deckpatch.*")))
        self.assertEqual(StateStore(fx.sb.state).pending_for_app(fx.appid), [])

    def test_rollback_crash_before_directory_cleanup_is_idempotent(self):
        class CrashBeforeCleanup(BaseException):
            pass

        fx = build_tales(self)
        before = snapshot_tree(fx.sb.game)
        with ArchiveReader(fx.archive) as reader:
            manifest, _ = load_recipe_for_archive(reader)
        store = StateStore(fx.sb.state)
        TransactionEngine(store).apply(manifest, fx.archive, fx.sb.game, fx.sb.backups)
        self.assertTrue((fx.sb.game / "game/fonts").is_dir())
        saw = {"hit": False}

        def fault(event):
            if event == "rollback_after_UNDO_OK_0":
                saw["hit"] = True
                raise CrashBeforeCleanup("simulated power loss before empty-dir cleanup")

        with self.assertRaises(CrashBeforeCleanup):
            TransactionEngine(store, fault_hook=fault).rollback(fx.appid)
        self.assertTrue(saw["hit"])
        # All file undo steps are done, but the newly created empty dir is
        # still on disk because the process died before the cleanup stage.
        self.assertEqual(snapshot_tree(fx.sb.game), before)
        self.assertTrue((fx.sb.game / "game/fonts").is_dir())
        self.assertTrue(store.pending_for_app(fx.appid))
        recovered = TransactionEngine(StateStore(fx.sb.state)).recover(appid=fx.appid)
        self.assertEqual(len(recovered), 1)
        self.assertFalse((fx.sb.game / "game/fonts").exists())
        self.assertEqual(TransactionEngine(StateStore(fx.sb.state)).status(fx.appid)["status"], "rolled_back")
        self.assertEqual(StateStore(fx.sb.state).pending_for_app(fx.appid), [])


if __name__ == "__main__":
    unittest.main()
