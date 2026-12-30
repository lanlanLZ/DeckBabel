import unittest
from pathlib import Path

from core.archive_zip import ArchiveReader
from core.classifier import load_recipe_for_archive
from core.errors import CoreError, RecoveryError, TransactionError
from core.state_store import StateStore
from core.tx_engine import TransactionEngine
from tests.support import Sandbox, action_add, action_remove, action_replace, base_manifest, sha

OLD = b"original data v1\n"
REPLACED = b"new translated data v2\n"
STALE = b"old generated cache bytes"
NEW_PAK = b"NEW PAK PAYLOAD \x00\x01\x02"
NEW_RPY = b"init -1 python:\n    pass\n"
GENERATED = b"preexisting compiled cache"
ABSENT = "data/not_there.rpyc"
APPID = 4243940


class Boom(BaseException):
    pass


class TxFixture:
    def __init__(self, test):
        self.sb = Sandbox(test)
        sb = self.sb
        sb.write_game("data/original.txt", OLD)
        sb.write_game("data/stale.dat", STALE)
        sb.write_game("data/new.rpyc", GENERATED)
        sb.write_game("config.rpy", 'config.version = "0.7-beta"\n')
        self.payload = {
            "payload/new.pak": NEW_PAK,
            "payload/replaced.dat": REPLACED,
            "payload/new.rpy": NEW_RPY,
        }
        self.actions = [
            action_add("payload/new.pak", "data/added.pak", NEW_PAK),
            action_replace("payload/replaced.dat", "data/original.txt", OLD, REPLACED),
            action_remove("data/stale.dat", STALE),
            action_add("payload/new.rpy", "data/new.rpy", NEW_RPY),
            action_remove("data/new.rpyc", None, cache_of_source=True),
            action_remove(ABSENT, STALE),
        ]
        self.preconditions = [
            {"type": "dir_exists", "path": "data"},
            {"type": "file_exists", "path": "data/original.txt", "sha256": sha(OLD)},
            {"type": "file_contains", "path": "config.rpy", "substring": "0.7-beta"},
        ]
        self.manifest_dict = base_manifest(self.actions, appid=APPID, preconditions=self.preconditions)
        self.zip = sb.make_zip(self.payload, add_manifest=self.manifest_dict)
        with ArchiveReader(self.zip) as r:
            self.manifest, _ = load_recipe_for_archive(r)
        self.store = StateStore(sb.state)
        self.engine = TransactionEngine(self.store)

    def apply(self, **kwargs):
        return self.engine.apply(self.manifest, self.zip, self.sb.game, self.sb.backups, buildid="100", **kwargs)

    def assert_original(self, case):
        sb = self.sb
        case.assertEqual((sb.game / "data" / "original.txt").read_bytes(), OLD)
        case.assertEqual((sb.game / "data" / "stale.dat").read_bytes(), STALE)
        case.assertEqual((sb.game / "data" / "new.rpyc").read_bytes(), GENERATED)
        case.assertFalse((sb.game / "data" / "added.pak").exists())
        case.assertFalse((sb.game / "data" / "new.rpy").exists())
        case.assertFalse((sb.game / "data" / "not_there.rpyc").exists())
        case.assertEqual(list(sb.game.rglob(".deckpatch.tmp.*")), [])
        case.assertEqual(list(sb.game.rglob(".deckpatch.restore.tmp.*")), [])

    def assert_installed_bytes(self, case):
        sb = self.sb
        case.assertEqual((sb.game / "data" / "original.txt").read_bytes(), REPLACED)
        case.assertEqual((sb.game / "data" / "added.pak").read_bytes(), NEW_PAK)
        case.assertEqual((sb.game / "data" / "new.rpy").read_bytes(), NEW_RPY)
        case.assertFalse((sb.game / "data" / "stale.dat").exists())
        case.assertFalse((sb.game / "data" / "new.rpyc").exists())
        case.assertFalse((sb.game / "data" / "not_there.rpyc").exists())


class TransactionCoreTests(unittest.TestCase):
    def test_dry_run_is_side_effect_free_and_reports_plan(self):
        fx = TxFixture(self)
        plan = fx.engine.dry_run(fx.manifest, fx.zip, fx.sb.game, buildid="100")
        self.assertTrue(plan["ok"] and plan["dry_run"])
        self.assertEqual([a["mode"] for a in plan["actions"]], ["add", "replace", "remove", "add", "remove", "noop_absent"])
        self.assertEqual(plan["space"]["target_bytes"], len(NEW_PAK) + len(REPLACED) + len(NEW_RPY))
        self.assertEqual(plan["space"]["backup_bytes"], len(OLD) + len(STALE) + len(GENERATED))
        self.assertIn("generated_cache_will_be_removed_and_backed_up", plan["warnings"])
        # No state or backup directory was created by planning.
        self.assertFalse(fx.sb.state.exists())
        self.assertFalse(fx.sb.backups.exists())
        fx.assert_original(self)
        self.assertIsNone(fx.store.load_state(APPID))

    def test_apply_verify_status_and_rollback_with_backup_purge(self):
        fx = TxFixture(self)
        result = fx.apply()
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "installed")
        self.assertEqual(len(result["tx_id"]), len("20261228T000000000000Z_abcdef"))
        fx.assert_installed_bytes(self)
        backup_dir = Path(result["backup_tx_dir"])
        self.assertEqual((backup_dir / "backups" / "0001.orig").read_bytes(), OLD)
        self.assertEqual((backup_dir / "backups" / "0002.orig").read_bytes(), STALE)
        self.assertEqual((backup_dir / "backups" / "0004.orig").read_bytes(), GENERATED)
        self.assertFalse((backup_dir / "backups" / "0000.orig").exists())
        self.assertEqual(fx.store.pending_journals(), [])
        events = [e["event"] for e in fx.store.read_journal(result["tx_id"])]
        self.assertEqual(events[0], "TX_BEGIN")
        self.assertEqual(events[-1], "TX_COMMIT")
        self.assertIn("VERIFY_OK", events)
        self.assertEqual(events.count("APPLY_OK"), 5)
        self.assertEqual(events.count("ACTION_SKIPPED"), 1)
        self.assertEqual(events.count("BACKUP_OK"), 3)
        st = fx.engine.status(APPID, current_buildid="100")
        self.assertEqual(st["status"], "installed")
        self.assertEqual(st["modified_targets"], [])
        self.assertEqual(fx.engine.status(APPID, current_buildid="200")["status"], "outdated_game_build")
        # Only one managed patch may be applied at a time.
        with self.assertRaises(TransactionError) as cm:
            fx.apply()
        self.assertEqual(cm.exception.code, "ALREADY_MANAGED")
        # External modification is surfaced, and refused during rollback without data loss.
        (fx.sb.game / "data" / "added.pak").write_bytes(b"user changed this file")
        self.assertEqual(fx.engine.status(APPID)["status"], "modified_externally")
        with self.assertRaises(RecoveryError) as cm:
            fx.engine.rollback(APPID)
        self.assertEqual(cm.exception.code, "ROLLBACK_CONFLICT")
        self.assertEqual(fx.store.load_state(APPID)["status"], "rollback_failed")
        # Restoring our exact installed content lets recovery complete cleanly.
        (fx.sb.game / "data" / "added.pak").write_bytes(NEW_PAK)
        self.assertEqual(len(fx.engine.recover()), 1)
        fx.assert_original(self)
        self.assertEqual(fx.engine.status(APPID)["status"], "rolled_back")
        # Reapply, then normal rollback + purge of this transaction's backup only.
        second = fx.apply()
        fx.assert_installed_bytes(self)
        self.assertNotEqual(second["tx_id"], result["tx_id"])
        rb = fx.engine.rollback(APPID, purge_backup=True)
        self.assertTrue(rb["backup_purged"])
        fx.assert_original(self)
        self.assertFalse(Path(second["backup_tx_dir"]).exists())
        self.assertEqual(fx.engine.status(APPID)["status"], "rolled_back")
        # Prior backup dir is not touched by the purge of a later transaction.
        self.assertTrue((backup_dir / "backups" / "0001.orig").exists())
        with self.assertRaises(TransactionError) as cm:
            fx.engine.rollback(APPID)
        self.assertEqual(cm.exception.code, "INVALID_STATE")

    def test_precondition_and_original_hash_failures_make_no_changes(self):
        fx = TxFixture(self)
        (fx.sb.game / "data" / "original.txt").write_bytes(b"different content")
        with self.assertRaises(CoreError) as cm:
            fx.apply()
        self.assertEqual(cm.exception.code, "PRECONDITION_FAILED")
        self.assertEqual((fx.sb.game / "data" / "original.txt").read_bytes(), b"different content")
        self.assertIsNone(fx.store.load_state(APPID))
        self.assertEqual(fx.store.pending_journals(), [])

        fx2 = TxFixture(self)
        (fx2.sb.game / "config.rpy").write_text('config.version = "0.8-beta"\n', encoding="utf-8")
        with self.assertRaises(CoreError) as cm:
            fx2.apply()
        self.assertEqual(cm.exception.code, "PRECONDITION_FAILED")
        self.assertFalse((fx2.sb.game / "data" / "added.pak").exists())
        self.assertEqual((fx2.sb.game / "data" / "original.txt").read_bytes(), OLD)

    def test_buildid_and_target_conflict_checks(self):
        fx = TxFixture(self)
        # RFC: buildid is an auxiliary hint; per-file SHA-256 is the gate.
        plan = fx.engine.dry_run(fx.manifest, fx.zip, fx.sb.game, buildid="999")
        self.assertIn("buildid_not_in_target_builds_warning_only", plan["warnings"])
        # If a different file already exists at an add_file target, stop before writing anything.
        (fx.sb.game / "data" / "added.pak").write_bytes(b"preexisting other file")
        with self.assertRaises(CoreError) as cm:
            fx.apply()
        self.assertEqual(cm.exception.code, "TARGET_CONFLICT")
        self.assertEqual((fx.sb.game / "data" / "added.pak").read_bytes(), b"preexisting other file")
        self.assertEqual((fx.sb.game / "data" / "original.txt").read_bytes(), OLD)
        self.assertFalse(fx.sb.state.exists())

    def test_noop_existing_and_allow_unknown_original(self):
        sb = Sandbox(self)
        sb.write_game("data/existing.dat", NEW_PAK)
        sb.write_game("data/unknown.orig", b"mystery version")
        unknown_replace = action_replace(
            "payload/new.pak", "data/unknown.orig", b"unused", NEW_PAK,
            allow_unknown_original=True,
        )
        unknown_replace.pop("expected_original_sha256", None)
        actions = [
            action_add("payload/new.pak", "data/existing.dat", NEW_PAK),
            unknown_replace,
        ]
        m = base_manifest(actions, preconditions=[{"type": "file_exists", "path": "data/existing.dat"}])
        p = sb.make_zip({"payload/new.pak": NEW_PAK}, add_manifest=m)
        with ArchiveReader(p) as r:
            manifest, _ = load_recipe_for_archive(r)
        store = StateStore(sb.state)
        engine = TransactionEngine(store)
        self.assertEqual(engine.dry_run(manifest, p, sb.game, allow_unknown_original=True)["actions"][0]["mode"], "noop_existing")
        with self.assertRaises(CoreError) as cm:
            engine.apply(manifest, p, sb.game, sb.backups)
        self.assertEqual(cm.exception.code, "UNKNOWN_ORIGINAL_NOT_ALLOWED")
        res = engine.apply(manifest, p, sb.game, sb.backups, allow_unknown_original=True)
        self.assertEqual(res["actions"][1]["original_sha256"], sha(b"mystery version"))
        self.assertEqual((sb.game / "data" / "unknown.orig").read_bytes(), NEW_PAK)
        rb = engine.rollback(manifest.appid)
        self.assertEqual((sb.game / "data" / "unknown.orig").read_bytes(), b"mystery version")
        self.assertEqual((sb.game / "data" / "existing.dat").read_bytes(), NEW_PAK)
        self.assertEqual(rb["status"], "rolled_back")

    def test_precheck_failure_after_tx_begin_marks_transaction_closed(self):
        fx = TxFixture(self)

        def mutate_at_begin(event):
            if event == "after_TX_BEGIN":
                (fx.sb.game / "data" / "original.txt").write_bytes(b"raced change")

        eng = TransactionEngine(fx.store, fault_hook=mutate_at_begin)
        with self.assertRaises(TransactionError) as cm:
            eng.apply(fx.manifest, fx.zip, fx.sb.game, fx.sb.backups, buildid="100")
        self.assertEqual(cm.exception.code, "TARGET_CHANGED")
        self.assertEqual(fx.store.pending_journals(), [])
        self.assertIsNone(fx.store.load_state(APPID))
        self.assertEqual((fx.sb.game / "data" / "original.txt").read_bytes(), b"raced change")
        self.assertFalse((fx.sb.game / "data" / "added.pak").exists())

    def test_regenerated_cache_of_source_status_and_rollback(self):
        sb = Sandbox(self)
        orig_rpyc = b"original compiled bytecode v0.7"
        sb.write_game("game/existing.rpy", OLD)
        sb.write_game("game/existing.rpyc", orig_rpyc)
        actions = [
            action_replace("payload/existing.rpy", "game/existing.rpy", OLD, REPLACED),
            action_remove("game/existing.rpyc", None, cache_of_source=True),
            action_add("payload/zz_cn.rpy", "game/zz_cn.rpy", NEW_RPY),
            action_remove("game/zz_cn.rpyc", None, cache_of_source=True),
        ]
        m = base_manifest(actions, appid=2461990, preconditions=[{"type": "dir_exists", "path": "game"}])
        p = sb.make_zip({"payload/existing.rpy": REPLACED, "payload/zz_cn.rpy": NEW_RPY}, add_manifest=m)
        with ArchiveReader(p) as r:
            manifest, _ = load_recipe_for_archive(r)
        engine = TransactionEngine(StateStore(sb.state))
        res = engine.apply(manifest, p, sb.game, sb.backups)
        self.assertEqual([a["mode"] for a in res["actions"]], ["replace", "remove", "add", "noop_absent"])
        # Simulate running the game: Ren'Py regenerates both .rpyc caches.
        (sb.game / "game" / "existing.rpyc").write_bytes(b"recompiled from translated rpy")
        (sb.game / "game" / "zz_cn.rpyc").write_bytes(b"compiled from newly added zz_cn.rpy")
        st = engine.status(2461990)
        self.assertEqual(st["status"], "installed")
        self.assertEqual(st["modified_targets"], [])
        rb = engine.rollback(2461990, purge_backup=True)
        self.assertEqual(rb["status"], "rolled_back")
        self.assertEqual((sb.game / "game" / "existing.rpy").read_bytes(), OLD)
        self.assertEqual((sb.game / "game" / "existing.rpyc").read_bytes(), orig_rpyc)
        self.assertFalse((sb.game / "game" / "zz_cn.rpy").exists())
        self.assertFalse((sb.game / "game" / "zz_cn.rpyc").exists())

    def test_non_cache_removed_target_reappearance_still_refuses_rollback(self):
        fx = TxFixture(self)
        fx.apply()
        # data/stale.dat is a non-cache remove_if_exists target: unexpected file must still fail closed.
        (fx.sb.game / "data" / "stale.dat").write_bytes(b"unexpected foreign file")
        self.assertEqual(fx.engine.status(APPID)["status"], "modified_externally")
        with self.assertRaises(RecoveryError) as cm:
            fx.engine.rollback(APPID)
        self.assertEqual(cm.exception.code, "ROLLBACK_CONFLICT")

    def test_stackable_patch_layers_lifo_and_conflict_checks(self):
        sb = Sandbox(self)
        sb.write_game("game/base.rpyc", b"orig base")
        sb.write_game("game/fix.rpyc", b"orig fix")
        m_main_dict = base_manifest(
            [
                action_add("payload/cn.ttf", "game/fonts/cn.ttf", b"font bytes"),
                action_replace("payload/base.rpyc", "game/base.rpyc", b"orig base", b"zh base"),
            ],
            appid=334850,
            id="sd-l10n.sim-main.v1",
            preconditions=[{"type": "dir_exists", "path": "game"}],
        )
        m_fix_dict = base_manifest(
            [
                action_replace("payload/fix.rpyc", "game/fix.rpyc", b"orig fix", b"fixed rpyc"),
                action_add("payload/zz_fix.rpy", "game/zz_fix.rpy", b"fix script"),
            ],
            appid=334850,
            id="sd-l10n.sim-fixpack.v1",
            preconditions=[{"type": "file_exists", "path": "game/fonts/cn.ttf"}],
        )
        m_conflict_dict = base_manifest(
            [action_replace("payload/base.rpyc", "game/base.rpyc", b"zh base", b"conflicting")],
            appid=334850,
            id="sd-l10n.sim-conflict.v1",
            preconditions=[{"type": "dir_exists", "path": "game"}],
        )
        z_main = sb.make_zip({"payload/cn.ttf": b"font bytes", "payload/base.rpyc": b"zh base"}, name="main.zip", add_manifest=m_main_dict)
        z_fix = sb.make_zip({"payload/fix.rpyc": b"fixed rpyc", "payload/zz_fix.rpy": b"fix script"}, name="fix.zip", add_manifest=m_fix_dict)
        z_conflict = sb.make_zip({"payload/base.rpyc": b"conflicting"}, name="conflict.zip", add_manifest=m_conflict_dict)
        with ArchiveReader(z_main) as r:
            m_main, _ = load_recipe_for_archive(r)
        with ArchiveReader(z_fix) as r:
            m_fix, _ = load_recipe_for_archive(r)
        with ArchiveReader(z_conflict) as r:
            m_conflict, _ = load_recipe_for_archive(r)

        engine = TransactionEngine(StateStore(sb.state))
        # FixPack alone must fail precondition (missing main pack font).
        with self.assertRaises(CoreError) as cm_pre:
            engine.apply(m_fix, z_fix, sb.game, sb.backups, allow_stack=True)
        self.assertEqual(cm_pre.exception.code, "PRECONDITION_FAILED")

        # Install main pack first.
        res_main = engine.apply(m_main, z_main, sb.game, sb.backups, allow_stack=True)
        self.assertEqual(res_main["status"], "installed")
        self.assertEqual(engine.status(334850)["layer_count"], 1)

        # Default apply without allow_stack still fails closed.
        with self.assertRaises(TransactionError) as cm_nostack:
            engine.apply(m_fix, z_fix, sb.game, sb.backups)
        self.assertEqual(cm_nostack.exception.code, "ALREADY_MANAGED")

        # Overlapping target fails closed with LAYER_CONFLICT.
        with self.assertRaises(TransactionError) as cm_ov:
            engine.apply(m_conflict, z_conflict, sb.game, sb.backups, allow_stack=True)
        self.assertEqual(cm_ov.exception.code, "LAYER_CONFLICT")

        # Stack FixPack cleanly on top of main pack.
        res_fix = engine.apply(m_fix, z_fix, sb.game, sb.backups, allow_stack=True)
        self.assertEqual(res_fix["status"], "installed")
        st2 = engine.status(334850)
        self.assertEqual(st2["status"], "installed")
        self.assertEqual(st2["layer_count"], 2)
        self.assertEqual([l["patch_id"] for l in st2["layers"]], ["sd-l10n.sim-main.v1", "sd-l10n.sim-fixpack.v1"])

        # Duplicate layer id rejected.
        with self.assertRaises(TransactionError) as cm_dup:
            engine.apply(m_fix, z_fix, sb.game, sb.backups, allow_stack=True)
        self.assertEqual(cm_dup.exception.code, "ALREADY_MANAGED")

        # First rollback pops FixPack only; main pack stays installed!
        rb1 = engine.rollback(334850, purge_backup=True)
        self.assertEqual(rb1["status"], "installed")
        self.assertEqual((sb.game / "game" / "fix.rpyc").read_bytes(), b"orig fix")
        self.assertFalse((sb.game / "game" / "zz_fix.rpy").exists())
        self.assertTrue((sb.game / "game" / "fonts" / "cn.ttf").is_file())
        self.assertEqual((sb.game / "game" / "base.rpyc").read_bytes(), b"zh base")
        self.assertEqual(engine.status(334850)["layer_count"], 1)

        # Second rollback removes main pack and returns to original clean state.
        rb2 = engine.rollback(334850, purge_backup=True)
        self.assertEqual(rb2["status"], "rolled_back")
        self.assertFalse((sb.game / "game" / "fonts" / "cn.ttf").exists())
        self.assertEqual((sb.game / "game" / "base.rpyc").read_bytes(), b"orig base")
        self.assertEqual(engine.status(334850)["layer_count"], 0)


class CrashRecoveryTests(unittest.TestCase):
    APPLY_EVENTS = [
        "after_TX_BEGIN",
        "after_PRECHECK_PASS",
        "after_state_installing",
        "after_ACTION_INTENT_0",
        "after_tmp_written_before_TMP_READY_0",
        "after_TMP_READY_0",
        "after_replace_before_APPLY_OK_0",
        "after_APPLY_OK_0",
        "after_ACTION_INTENT_1",
        "after_backup_copied_before_rename_1",
        "after_backup_final_before_BACKUP_OK_1",
        "after_BACKUP_OK_1",
        "after_APPLY_OK_1",
        "after_ACTION_INTENT_2",
        "after_remove_before_APPLY_OK_2",
        "after_APPLY_OK_2",
        "after_ACTION_INTENT_3",
        "after_tmp_written_before_TMP_READY_3",
        "after_APPLY_OK_3",
        "after_ACTION_INTENT_4",
        "after_ACTION_SKIPPED_5",
        "after_VERIFY_OK",
        "after_state_installed",
        "after_TX_COMMIT",
    ]

    def test_every_apply_crash_hook_recovers_or_is_already_terminal(self):
        for event in self.APPLY_EVENTS:
            with self.subTest(event=event):
                fx = TxFixture(self)

                def hook(ev, wanted=event):
                    if ev == wanted:
                        raise Boom(ev)

                eng = TransactionEngine(fx.store, fault_hook=hook)
                with self.assertRaises(Boom):
                    eng.apply(fx.manifest, fx.zip, fx.sb.game, fx.sb.backups, buildid="100")
                fresh = TransactionEngine(fx.store)
                results = fresh.recover()
                if event == "after_TX_COMMIT":
                    self.assertEqual(results, [])
                    self.assertEqual(fresh.status(APPID)["status"], "installed")
                    fx.assert_installed_bytes(self)
                    self.assertEqual(fx.store.pending_journals(), [])
                else:
                    self.assertEqual(len(results), 1)
                    self.assertEqual(fresh.status(APPID)["status"], "rolled_back")
                    fx.assert_original(self)
                    self.assertEqual(fx.store.pending_journals(), [])
                    # No .part backup files remain after recovery.
                    backups = list((fx.sb.backups).rglob("*.part"))
                    self.assertEqual(backups, [])

    def test_rollback_crash_hooks_are_idempotent(self):
        events = [
            "rollback_after_ROLLBACK_BEGIN",
            "rollback_after_tmp_before_replace_4",
            "rollback_after_replace_before_UNDO_OK_4",
            "rollback_after_UNDO_OK_4",
            "rollback_after_unlink_before_UNDO_OK_3",
            "rollback_after_UNDO_OK_3",
            "rollback_after_tmp_before_replace_2",
            "rollback_after_replace_before_UNDO_OK_2",
            "rollback_after_UNDO_OK_2",
            "rollback_after_tmp_before_replace_1",
            "rollback_after_replace_before_UNDO_OK_1",
            "rollback_after_UNDO_OK_1",
            "rollback_after_unlink_before_UNDO_OK_0",
            "rollback_after_UNDO_OK_0",
            "rollback_after_state_write",
            "rollback_after_ROLLBACK_DONE",
        ]
        for event in events:
            with self.subTest(event=event):
                fx = TxFixture(self)
                fx.apply()
                fx.assert_installed_bytes(self)

                def hook(ev, wanted=event):
                    if ev == wanted:
                        raise Boom(ev)

                eng = TransactionEngine(fx.store, fault_hook=hook)
                with self.assertRaises(Boom):
                    eng.rollback(APPID)
                fresh = TransactionEngine(fx.store)
                if event == "rollback_after_ROLLBACK_DONE":
                    self.assertEqual(fresh.recover(), [])
                else:
                    self.assertEqual(len(fresh.recover()), 1)
                self.assertEqual(fresh.status(APPID)["status"], "rolled_back")
                fx.assert_original(self)
                self.assertEqual(fx.store.pending_journals(), [])

    def test_pending_transaction_blocks_new_apply_until_recovered(self):
        fx = TxFixture(self)

        def hook(ev):
            if ev == "after_APPLY_OK_0":
                raise Boom(ev)

        eng = TransactionEngine(fx.store, fault_hook=hook)
        with self.assertRaises(Boom):
            eng.apply(fx.manifest, fx.zip, fx.sb.game, fx.sb.backups, buildid="100")
        self.assertEqual(fx.engine.status(APPID)["status"], "needs_recovery")
        with self.assertRaises(TransactionError) as cm:
            fx.apply()
        self.assertEqual(cm.exception.code, "NEEDS_RECOVERY")
        self.assertEqual(len(fx.engine.recover(appid=APPID)), 1)
        fx.assert_original(self)

    def test_corrupt_backup_refuses_rollback_then_recovers_when_backup_restored(self):
        fx = TxFixture(self)
        res = fx.apply()
        bdir = Path(res["backup_tx_dir"]) / "backups"
        (bdir / "0001.orig").write_bytes(b"corrupted backup")
        with self.assertRaises(RecoveryError) as cm:
            fx.engine.rollback(APPID)
        self.assertEqual(cm.exception.code, "BACKUP_CORRUPT")
        self.assertEqual(fx.store.load_state(APPID)["status"], "rollback_failed")
        # Original files still partly patched; rollback target data was not silently overwritten.
        self.assertEqual((fx.sb.game / "data" / "original.txt").read_bytes(), REPLACED)
        (bdir / "0001.orig").write_bytes(OLD)
        self.assertEqual(len(fx.engine.recover()), 1)
        fx.assert_original(self)
        self.assertEqual(fx.engine.status(APPID)["status"], "rolled_back")


if __name__ == "__main__":
    unittest.main()
