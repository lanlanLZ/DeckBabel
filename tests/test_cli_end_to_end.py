"""Black-box CLI tests: inspect -> dry-run -> apply -> status -> rollback.

These tests exercise the same subprocess interface a Decky adapter (or a user)
will call. They use only synthetic files in a temporary directory.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from tests.support import Sandbox, action_add, action_remove, action_replace, base_manifest, sha

ROOT = Path(__file__).resolve().parents[1]
APPID = 4243940
OLD = b"original translation data\n"
NEW = b"new translated data\n"
NEW_PAK = b"NEW PAK\x00\x01"
NEW_RPY = b"init -1 python:\n    pass\n"
OLD_CACHE = b"stale generated cache"


class CliEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox(self)
        sb = self.sb
        sb.write_game("data/original.txt", OLD)
        sb.write_game("data/cache.rpyc", OLD_CACHE)
        sb.write_game("data/zz_cn.rpyc", OLD_CACHE)
        sb.write_game("config.rpy", 'config.version = "test"\n')
        actions = [
            action_add("payload/new.pak", "data/new.pak", NEW_PAK),
            action_replace("payload/original.txt", "data/original.txt", OLD, NEW),
            action_add("payload/zz_cn.rpy", "data/zz_cn.rpy", NEW_RPY),
            action_remove("data/zz_cn.rpyc", None, cache_of_source=True),
            action_remove("data/cache.rpyc", OLD_CACHE),
            action_remove("data/missing.rpyc", OLD_CACHE),
        ]
        preconditions = [
            {"type": "dir_exists", "path": "data"},
            {"type": "file_exists", "path": "data/original.txt", "sha256": sha(OLD)},
            {"type": "file_contains", "path": "config.rpy", "substring": "test"},
        ]
        manifest = base_manifest(actions, appid=APPID, preconditions=preconditions)
        self.archive = sb.make_zip(
            {
                "payload/new.pak": NEW_PAK,
                "payload/original.txt": NEW,
                "payload/zz_cn.rpy": NEW_RPY,
            },
            name="cli_patch.zip",
            add_manifest=manifest,
        )

    def cli(self, *args: str, expect: int | None = 0) -> tuple[int, dict | None, str, str]:
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        cp = subprocess.run(
            [sys.executable, "-m", "cli", *args],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            stdin=subprocess.DEVNULL,
            timeout=30,
        )
        if expect is not None:
            self.assertEqual(cp.returncode, expect, msg=f"args={args}\nstdout={cp.stdout}\nstderr={cp.stderr}")
        try:
            payload = json.loads(cp.stdout) if cp.stdout.strip() else None
        except json.JSONDecodeError:
            payload = None
        return cp.returncode, payload, cp.stdout, cp.stderr

    def common(self) -> list[str]:
        return ["--game-dir", str(self.sb.game), "--state-dir", str(self.sb.state)]

    def test_full_offline_lifecycle(self):
        sb = self.sb

        _, report, _, _ = self.cli("inspect", str(self.archive), "--json")
        self.assertTrue(report["ok"])
        self.assertTrue(report["supported"])
        self.assertEqual(report["classification"], "A")
        self.assertIsNotNone(report["recipe"])

        code, plan, _, _ = self.cli("dry-run", str(self.archive), *self.common(), "--json")
        self.assertEqual(code, 0)
        self.assertTrue(plan["dry_run"])
        self.assertEqual([a["mode"] for a in plan["actions"]], ["add", "replace", "add", "remove", "remove", "noop_absent"])
        # dry-run is read-only
        self.assertEqual((sb.game / "data/original.txt").read_bytes(), OLD)
        self.assertFalse((sb.game / "data/new.pak").exists())
        self.assertEqual((sb.game / "data/zz_cn.rpyc").read_bytes(), OLD_CACHE)
        self.assertFalse((sb.state / "tx").exists())

        # Without --yes a non-interactive apply must stop before any writes.
        code_no_yes, err, out_no_yes, err_no_yes = self.cli(
            "apply", str(self.archive), *self.common(), "--json", expect=2
        )
        self.assertIsNotNone(err, msg=f"code={code_no_yes} stdout={out_no_yes!r} stderr={err_no_yes!r}")
        self.assertEqual(err["error"]["code"], "CONFIRMATION_REQUIRED")
        self.assertEqual((sb.game / "data/original.txt").read_bytes(), OLD)

        _, result, _, _ = self.cli(
            "apply", str(self.archive), *self.common(), "--backup-root", str(sb.backups), "--yes", "--json"
        )
        self.assertEqual(result["appid"], APPID)
        self.assertEqual(result["patch_id"], "lanlanlz.synthetic_fixture")
        self.assertEqual((sb.game / "data/new.pak").read_bytes(), NEW_PAK)
        self.assertEqual((sb.game / "data/original.txt").read_bytes(), NEW)
        self.assertEqual((sb.game / "data/zz_cn.rpy").read_bytes(), NEW_RPY)
        self.assertFalse((sb.game / "data/zz_cn.rpyc").exists())
        self.assertFalse((sb.game / "data/cache.rpyc").exists())
        self.assertTrue(Path(result["backup_tx_dir"]).is_dir())

        _, status, _, _ = self.cli("status", "--appid", str(APPID), "--state-dir", str(sb.state), "--json")
        self.assertTrue(status["ok"])
        self.assertIn("installed", status["status"])
        self.assertEqual(status["modified_targets"], [])

        # External edit is surfaced by status, never silently fixed.
        changed = sb.write_game("data/original.txt", b"edited by user or game update")
        _, after_edit, _, _ = self.cli("status", "--appid", str(APPID), "--state-dir", str(sb.state), "--json")
        self.assertTrue(after_edit["ok"])
        self.assertIn("data/original.txt", after_edit["modified_targets"])
        self.assertEqual(changed.read_bytes(), b"edited by user or game update")

        # Rollback must refuse to overwrite the user's/game update's edit.
        _, conflict, _, _ = self.cli(
            "rollback", "--appid", str(APPID), "--state-dir", str(sb.state),
            "--purge-backup", "--yes", "--json", expect=2,
        )
        self.assertEqual(conflict["error"]["code"], "ROLLBACK_CONFLICT")
        self.assertEqual(changed.read_bytes(), b"edited by user or game update")
        _, pending_state, _, _ = self.cli("status", "--appid", str(APPID), "--state-dir", str(sb.state), "--json")
        self.assertEqual(pending_state["status"], "needs_recovery")
        sb.write_game("data/original.txt", NEW)  # user restores the managed patched state

        # `recover` is the only supported completion path for the interrupted
        # rollback, and it finishes the remaining undo steps from the journal.
        _, recovered, _, _ = self.cli("recover", "--appid", str(APPID), "--state-dir", str(sb.state), "--json")
        self.assertEqual(len(recovered["recovered"]), 1)
        self.assertEqual(recovered["recovered"][0]["status"], "rolled_back")
        self.assertEqual((sb.game / "data/original.txt").read_bytes(), OLD)
        self.assertFalse((sb.game / "data/new.pak").exists())
        self.assertFalse((sb.game / "data/zz_cn.rpy").exists())
        self.assertEqual((sb.game / "data/zz_cn.rpyc").read_bytes(), OLD_CACHE)
        self.assertEqual((sb.game / "data/cache.rpyc").read_bytes(), OLD_CACHE)
        self.assertTrue(Path(result["backup_tx_dir"]).is_dir())  # recovery never purges backups

        _, rec, _, _ = self.cli("recover", "--state-dir", str(sb.state), "--json")
        self.assertEqual(rec["recovered"], [])

        # Rollback was verified, so applying the same recipe succeeds again.
        _, again, _, _ = self.cli(
            "apply", str(self.archive), *self.common(), "--backup-root", str(sb.backups), "--yes", "--json"
        )
        self.assertEqual(again["appid"], APPID)
        self.assertEqual((sb.game / "data/original.txt").read_bytes(), NEW)

        # Machine-readable rollback stays prompt-free and requires --yes.
        _, need_yes, _, _ = self.cli(
            "rollback", "--appid", str(APPID), "--state-dir", str(sb.state), "--json", expect=2
        )
        self.assertEqual(need_yes["error"]["code"], "CONFIRMATION_REQUIRED")
        _, rb, _, _ = self.cli(
            "rollback", "--appid", str(APPID), "--state-dir", str(sb.state), "--purge-backup", "--yes", "--json"
        )
        self.assertEqual(rb["appid"], APPID)
        self.assertTrue(rb["backup_purged"])
        self.assertEqual((sb.game / "data/original.txt").read_bytes(), OLD)
        self.assertFalse((sb.game / "data/new.pak").exists())
        self.assertFalse((sb.game / "data/zz_cn.rpy").exists())
        self.assertEqual((sb.game / "data/zz_cn.rpyc").read_bytes(), OLD_CACHE)
        self.assertEqual((sb.game / "data/cache.rpyc").read_bytes(), OLD_CACHE)
        self.assertFalse(Path(again["backup_tx_dir"]).exists())
        self.assertTrue(Path(result["backup_tx_dir"]).is_dir())  # previous recovered tx keeps its backup

    def test_wrong_original_fails_closed_without_touching_game(self):
        sb = self.sb
        sb.write_game("data/original.txt", b"different build")
        _, plan, out, err = self.cli("dry-run", str(self.archive), *self.common(), "--json", expect=2)
        # json output goes to stdout; stderr is empty on --json
        self.assertEqual(err, "")
        self.assertEqual(plan["error"]["code"], "PRECONDITION_FAILED")
        self.assertEqual(sb.game.joinpath("data/new.pak").exists(), False)
        self.assertEqual((sb.game / "data/cache.rpyc").read_bytes(), OLD_CACHE)

    def test_version_and_no_pending_status(self):
        cp = subprocess.run(
            [sys.executable, "-m", "cli", "--version"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=15
        )
        self.assertEqual(cp.returncode, 0)
        self.assertIn("steam-deck-l10n", cp.stdout)
        _, none, _, _ = self.cli("status", "--state-dir", str(self.sb.state), "--json")
        self.assertEqual(none["states"], [])
        self.assertEqual(none["pending_transactions"], [])

    def test_inspect_unsupported_is_nonzero_and_pure_json(self):
        """Unsupported archives are diagnostics, never a green light/exit 0."""
        for files, cls, code in (
            ({"payload/a.dat": b"plain"}, "NEEDS_MANIFEST", "MANIFEST_REQUIRED"),
            ({"payload/patch.bin": b"binary"}, "B", "UNSUPPORTED_PATCH"),
            ({"Game/Managed/Assembly-CSharp.dll": b"pe"}, "C", "UNSUPPORTED_PATCH"),
        ):
            with self.subTest(classification=cls):
                archive = self.sb.make_zip(files, name=f"unsupported_{cls}.zip")
                rc, payload, stdout, stderr = self.cli("inspect", str(archive), "--json", expect=2)
                self.assertEqual(stderr, "")
                self.assertIsNotNone(payload)
                self.assertFalse(payload["ok"])
                self.assertFalse(payload["supported"])
                self.assertEqual(payload["classification"], cls)
                self.assertEqual(payload["error"]["code"], code)


if __name__ == "__main__":
    unittest.main()
