import asyncio
import hashlib
import importlib.util
import io
import json
import socket
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path

from core.errors import PlanError, TransactionError

_ROOT = Path(__file__).resolve().parents[1]
_BACKEND_DIR = _ROOT / "decky-plugin" / "backend"


def _load_backend_service():
    pkg_name = "decky_plugin_backend"
    if pkg_name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            pkg_name,
            _BACKEND_DIR / "__init__.py",
            submodule_search_locations=[str(_BACKEND_DIR)],
        )
        pkg = importlib.util.module_from_spec(spec)
        sys.modules[pkg_name] = pkg
        spec.loader.exec_module(pkg)
    return importlib.import_module(f"{pkg_name}.service")


svc_mod = _load_backend_service()


def _make_fake_steam(root: Path, appid: int, installdir: str, name: str, buildid: str = "100") -> Path:
    steamapps = root / "steamapps"
    game_dir = steamapps / "common" / installdir
    (game_dir / "data").mkdir(parents=True, exist_ok=True)
    (steamapps / "libraryfolders.vdf").write_text(
        f'"libraryfolders"\n{{\n  "0"\n  {{\n    "path" "{root.as_posix()}"\n  }}\n}}\n',
        encoding="utf-8",
    )
    (steamapps / f"appmanifest_{appid}.acf").write_text(
        f'"AppState"\n{{\n  "appid" "{appid}"\n  "name" "{name}"\n  "installdir" "{installdir}"\n  "buildid" "{buildid}"\n}}\n',
        encoding="utf-8",
    )
    return game_dir


def _put_raw(ip: str, port: int, token: str, kind: str, name: str, data: bytes) -> tuple[int, dict]:
    req = (
        f"PUT /u/{token}/upload?kind={kind}&name={name} HTTP/1.1\r\n"
        f"Host: {ip}:{port}\r\n"
        f"Origin: http://{ip}:{port}\r\n"
        f"Content-Length: {len(data)}\r\n"
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode("ascii") + data
    with socket.create_connection((ip, port), timeout=5) as s:
        s.sendall(req)
        chunks = []
        while True:
            b = s.recv(4096)
            if not b:
                break
            chunks.append(b)
    raw = b"".join(chunks)
    head, _, body = raw.partition(b"\r\n\r\n")
    status = int(head.decode("iso-8859-1").split(" ", 2)[1])
    return status, json.loads(body.decode("utf-8"))


def _make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for k, v in entries.items():
            zf.writestr(k, v)
    return buf.getvalue()


class Phase1BServiceTests(unittest.TestCase):
    def test_end_to_end_upload_match_preview_confirm_rollback_and_prune(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            steam_root = base / "steam"
            game_dir = _make_fake_steam(steam_root, 4243940, "SnowBot", "SnowBot", "21982316")
            old_bytes = b"orig content v1"
            new_bytes = b"zh content v1"
            (game_dir / "data" / "text.txt").write_bytes(old_bytes)

            payload_zip = _make_zip({"patch/text.txt": new_bytes})
            recipe = {
                "schema_version": 1,
                "id": "sd-l10n.snowbot-sim.zh-cn.v1",
                "name": "SnowBot Sim Patch",
                "version": "1.0.0",
                "appid": 4243940,
                "platforms": ["proton"],
                "category": "A",
                "target_builds": [],
                "license": {"translations": "test", "code": "MIT", "notice": "test"},
                "preconditions": [{"type": "dir_exists", "path": "data"}],
                "actions": [{
                    "op": "replace_file",
                    "source": "patch/text.txt",
                    "target": "data/text.txt",
                    "expected_original_sha256": hashlib.sha256(old_bytes).hexdigest(),
                    "sha256": hashlib.sha256(new_bytes).hexdigest(),
                }],
                "notes": "service e2e",
            }
            bundled = base / "bundled"
            bundled.mkdir()
            (bundled / "snowbot.json").write_text(json.dumps(recipe), encoding="utf-8")

            running = ["not_running"]
            svc = svc_mod.DeckBabelService(
                base / "runtime",
                base / "settings",
                bundled_recipes_dir=bundled,
                steam_root=steam_root,
                allow_loopback_for_test=True,
                game_running_checker=lambda _a, _d: running[0],
            )
            try:
                # Start LAN upload & push zip without embedded manifest.
                sess = svc.start_lan_upload("127.0.0.1", ttl_sec=60, single_use=True)
                token = sess["url"].rsplit("/u/", 1)[1]
                st, resp = _put_raw(sess["ip"], sess["port"], token, "patch", "snowbot.zip", payload_zip)
                self.assertEqual(st, 201)
                inbox_id = resp["upload_id"]

                # Inbox auto-matches strict bundled recipe by SHA-256.
                inbox = svc.list_inbox()
                self.assertEqual(len(inbox), 1)
                self.assertEqual(inbox[0]["matched_recipes"][0]["id"], recipe["id"])

                # Preview returns one-shot confirm_token.
                plan = svc.preview_apply(inbox_id, None)
                self.assertEqual(plan["recipe_source"], "bundled")
                ctok = plan["confirm_token"]
                self.assertTrue(ctok)

                # Missing / invalid confirm_token must fail closed.
                with self.assertRaises(PlanError) as cm:
                    svc.confirm_apply(inbox_id, None, "")
                self.assertEqual(cm.exception.code, "CONFIRM_TOKEN_REQUIRED")
                with self.assertRaises(PlanError) as cm2:
                    svc.confirm_apply(inbox_id, None, "bad-token")
                self.assertEqual(cm2.exception.code, "CONFIRM_TOKEN_INVALID")

                # Game running blocks apply; unavailable also fails closed (DSH P0-4).
                running[0] = "running"
                with self.assertRaises(TransactionError) as cm3:
                    svc.confirm_apply(inbox_id, None, ctok)
                self.assertEqual(cm3.exception.code, "GAME_RUNNING")
                self.assertEqual((game_dir / "data" / "text.txt").read_bytes(), old_bytes)

                plan_unavail = svc.preview_apply(inbox_id, None)
                running[0] = "unavailable"
                with self.assertRaises(TransactionError) as cm_u:
                    svc.confirm_apply(inbox_id, None, plan_unavail["confirm_token"])
                self.assertEqual(cm_u.exception.code, "GAME_RUNNING_CHECK_UNAVAILABLE")
                self.assertEqual((game_dir / "data" / "text.txt").read_bytes(), old_bytes)

                # Re-preview & apply succeeds when game is closed.
                running[0] = "not_running"
                plan2 = svc.preview_apply(inbox_id, None)
                res = svc.confirm_apply(inbox_id, None, plan2["confirm_token"])
                self.assertEqual(res["status"], "installed")
                self.assertEqual((game_dir / "data" / "text.txt").read_bytes(), new_bytes)

                # Reusing confirm_token must fail.
                with self.assertRaises(PlanError):
                    svc.confirm_apply(inbox_id, None, plan2["confirm_token"])

                # Rollback blocked while running.
                running[0] = "running"
                with self.assertRaises(TransactionError) as cm4:
                    svc.rollback_game(4243940, purge_backup=True)
                self.assertEqual(cm4.exception.code, "GAME_RUNNING")

                # Rollback & purge backup restores exact bytes and removes empty parent dirs.
                running[0] = "not_running"
                rb = svc.rollback_game(4243940, purge_backup=True)
                self.assertTrue(rb["backup_purged"])
                self.assertEqual((game_dir / "data" / "text.txt").read_bytes(), old_bytes)
                backup_root = steam_root / ".steam-deck-l10n-backups"
                self.assertFalse((backup_root / "4243940").exists())

                # Overview reports cleanly.
                ov = svc.get_overview()
                self.assertEqual(ov["games"][0]["status"], "rolled_back")
                self.assertEqual(ov["pending_transactions"], [])
            finally:
                svc.shutdown()

    def test_decky_main_py_async_rpc_envelope(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            fake_decky = types.ModuleType("decky")
            fake_decky.DECKY_PLUGIN_RUNTIME_DIR = str(base / "rt")
            fake_decky.DECKY_PLUGIN_SETTINGS_DIR = str(base / "st")
            fake_decky.DECKY_PLUGIN_LOG_DIR = str(base / "lg")
            fake_decky.logger = types.SimpleNamespace(
                info=lambda *_a, **_k: None,
                warning=lambda *_a, **_k: None,
                error=lambda *_a, **_k: None,
            )
            old_decky = sys.modules.get("decky")
            sys.modules["decky"] = fake_decky
            try:
                spec = importlib.util.spec_from_file_location(
                    "decky_main_under_test",
                    _ROOT / "decky-plugin" / "main.py",
                )
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                plugin = mod.Plugin()

                async def run():
                    await plugin._main()
                    ov = await plugin.get_overview()
                    self.assertTrue(ov["ok"])
                    self.assertIn("version", ov["data"])
                    bad = await plugin.update_settings({"unknown": 1})
                    self.assertFalse(bad["ok"])
                    self.assertEqual(bad["error"]["code"], "INVALID_ARGUMENT")
                    await plugin._unload()

                asyncio.run(run())
            finally:
                if old_decky is None:
                    sys.modules.pop("decky", None)
                else:
                    sys.modules["decky"] = old_decky

    def test_downloads_import_clear_inbox_and_preferred_port_setting(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            dl = base / "Downloads"
            dl.mkdir()
            good_zip = _make_zip({"patch/a.txt": b"hello"})
            (dl / "good.zip").write_bytes(good_zip)
            (dl / "trojan.zip").write_bytes(_make_zip({"patch/a.txt": b"ok", "evil.dll": b"MZ"}))
            (dl / "notzip.zip").write_bytes(b"garbage")
            (dl / "ignore.txt").write_text("nope", encoding="utf-8")

            svc = svc_mod.DeckBabelService(
                base / "runtime",
                base / "settings",
                downloads_dir=dl,
                allow_loopback_for_test=True,
                game_running_checker=lambda _a, _d: "not_running",
            )
            try:
                # Only .zip / .sd-patch.json listed.
                listed = [x["name"] for x in svc.list_downloads()]
                self.assertEqual(set(listed), {"good.zip", "trojan.zip", "notzip.zip"})

                # Traversal filename rejected.
                with self.assertRaises(PlanError) as cm:
                    svc.import_download("../evil.zip")
                self.assertEqual(cm.exception.code, "INVALID_FILENAME")

                # Corrupt zip rejected.
                with self.assertRaises(PlanError) as cm2:
                    svc.import_download("notzip.zip")
                self.assertEqual(cm2.exception.code, "INVALID_ARCHIVE")

                # Valid zip imported cleanly.
                imp = svc.import_download("good.zip")
                self.assertEqual(imp["kind"], "patch")
                self.assertEqual(len(svc.list_inbox()), 1)

                # Clear inbox removes imported files.
                clr = svc.clear_inbox()
                self.assertEqual(clr["cleared"], 1)
                self.assertEqual(svc.list_inbox(), [])

                # preferred_port validation.
                st = svc.update_settings({"preferred_port": 18421})
                self.assertEqual(st["preferred_port"], 18421)
                with self.assertRaises(ValueError):
                    svc.update_settings({"preferred_port": 80})
            finally:
                svc.shutdown()

    def test_purge_backup_refused_while_installed_and_succeeds_after_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            steam_root = base / "steam"
            game_dir = _make_fake_steam(steam_root, 4243940, "SnowBot", "SnowBot", "21982316")
            old_bytes = b"orig backup bytes" * 16
            new_bytes = b"patched bytes" * 8
            (game_dir / "data" / "text.txt").write_bytes(old_bytes)

            payload_zip = _make_zip({"patch/text.txt": new_bytes})
            recipe = {
                "schema_version": 1,
                "id": "sd-l10n.snowbot-bak.zh-cn.v1",
                "name": "SnowBot Backup Test",
                "version": "1.0.0",
                "appid": 4243940,
                "platforms": ["proton"],
                "category": "A",
                "target_builds": [],
                "license": {"translations": "test", "code": "MIT", "notice": "test"},
                "preconditions": [{"type": "dir_exists", "path": "data"}],
                "actions": [{
                    "op": "replace_file",
                    "source": "patch/text.txt",
                    "target": "data/text.txt",
                    "expected_original_sha256": hashlib.sha256(old_bytes).hexdigest(),
                    "sha256": hashlib.sha256(new_bytes).hexdigest(),
                }],
                "notes": "backup purge test",
            }
            bundled = base / "bundled"
            bundled.mkdir()
            (bundled / "snowbot.json").write_text(json.dumps(recipe), encoding="utf-8")

            svc = svc_mod.DeckBabelService(
                base / "runtime",
                base / "settings",
                bundled_recipes_dir=bundled,
                steam_root=steam_root,
                allow_loopback_for_test=True,
                game_running_checker=lambda _a, _d: "not_running",
            )
            try:
                sess = svc.start_lan_upload("127.0.0.1", ttl_sec=60, single_use=True)
                token = sess["url"].rsplit("/u/", 1)[1]
                st, resp = _put_raw(sess["ip"], sess["port"], token, "patch", "snowbot.zip", payload_zip)
                self.assertEqual(st, 201)
                inbox_id = resp["upload_id"]
                plan = svc.preview_apply(inbox_id, None)
                svc.confirm_apply(inbox_id, None, plan["confirm_token"])

                # Installed game exposes backup info and refuses manual purge.
                ov1 = svc.get_overview()
                g1 = ov1["games"][0]
                self.assertTrue(g1["backup_exists"])
                self.assertEqual(g1["backup_bytes"], len(old_bytes))
                self.assertEqual(g1["backup_file_count"], 1)
                with self.assertRaises(TransactionError) as cm:
                    svc.purge_game_backup(4243940)
                self.assertEqual(cm.exception.code, "BACKUP_IN_USE")

                # Rollback without purging leaves backup intact; simulate an orphaned layer backup too.
                svc.rollback_game(4243940, purge_backup=False)
                orphan_bytes = b"orphan layer backup"
                orphan = steam_root / ".steam-deck-l10n-backups" / "4243940" / "sd-l10n.old.layer" / "20260101T000000Z_ab" / "backups"
                orphan.mkdir(parents=True, exist_ok=True)
                (orphan / "0000.orig").write_bytes(orphan_bytes)

                ov2 = svc.get_overview()
                g2 = ov2["games"][0]
                self.assertEqual(g2["status"], "rolled_back")
                self.assertTrue(g2["backup_exists"])
                self.assertEqual(g2["backup_bytes"], len(old_bytes) + len(orphan_bytes))
                self.assertEqual(g2["backup_file_count"], 2)

                # Purge removes both main and leftover layer backups and empty parent dirs.
                res = svc.purge_game_backup(4243940)
                self.assertTrue(res["backup_purged"])
                self.assertEqual(res["freed_bytes"], len(old_bytes) + len(orphan_bytes))
                self.assertEqual(res["removed_files"], 2)
                self.assertFalse((steam_root / ".steam-deck-l10n-backups" / "4243940").exists())

                ov3 = svc.get_overview()
                g3 = ov3["games"][0]
                self.assertFalse(g3["backup_exists"])
                self.assertTrue(g3["backup_purged"])
                self.assertEqual(g3["backup_bytes"], 0)
            finally:
                svc.shutdown()


if __name__ == "__main__":
    unittest.main()
