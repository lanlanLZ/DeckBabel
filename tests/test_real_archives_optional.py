"""Optional local regression against the real A-class patch archives.

The repository never stores patch ZIPs, translations or game bytes.  These
tests look for the user's local ``游戏汉化/01_发布包`` directory (override with
``STEAM_DECK_L10N_RELEASE_ROOT``) and skip cleanly when it is absent.

All writes happen inside ``tempfile`` sandboxes.  The real ZIPs are only read
and the real Steam directories are never touched.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path

from core.manifest_v1 import load_manifest
from tests.support import Sandbox

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parents[1]
RELEASE_ROOT = Path(
    os.environ.get("STEAM_DECK_L10N_RELEASE_ROOT")
    or (WORKSPACE / "游戏汉化" / "01_发布包")
)
PROJECTS_ROOT = RELEASE_ROOT.parent / "03_项目"
RECIPES_DIR = ROOT / "recipes" / "a-class"
REAL_STEAM_COMMON = (
    Path(os.environ["STEAM_DECK_L10N_REAL_STEAM_COMMON"])
    if os.environ.get("STEAM_DECK_L10N_REAL_STEAM_COMMON")
    else None
)

RECIPE_FILES = {
    "snowbot": "snowbot.zh-cn.v1.0.sd-patch.json",
    "asamu": "asamu.zh-cn.v1.3.1.sd-patch.json",
    "scheherazade": "scheherazade.zh-cn.v1.0.sd-patch.json",
    "scheherazade-fixpack": "scheherazade-fixpack.v1.0.sd-patch.json",
    "tales": "tales-of-maana.zh-cn.v1.2.sd-patch.json",
}

ARCHIVES = {
    "snowbot": "SnowBot/SnowBot汉化补丁_v1.0.zip",
    "asamu": "ASAMU/ASAMU_简体中文完整汉化_v1.3.1.zip",
    "scheherazade": "Scheherazade/Scheherazade_CN_v1.0.zip",
    "scheherazade-fixpack": "Scheherazade/Scheherazade_FixPack_v1.0.zip",
    "tales": "TalesOfMaana/TalesOfMaana-Lucy_CN_TextFix_v1.2.zip",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class RecipeStaticTests(unittest.TestCase):
    """Always-on checks that keep the strict recipes portable and fail-closed."""

    def test_strict_recipe_set_is_complete_and_portable(self):
        files = sorted(RECIPES_DIR.glob("*.sd-patch.json"))
        self.assertEqual(
            [p.name for p in files],
            sorted(RECIPE_FILES.values()),
        )
        expected_actions = {
            RECIPE_FILES["snowbot"]: (4243940, 1),
            RECIPE_FILES["asamu"]: (278360, 11),
            RECIPE_FILES["scheherazade"]: (334850, 156),
            RECIPE_FILES["scheherazade-fixpack"]: (334850, 7),
            RECIPE_FILES["tales"]: (2461990, 118),
        }
        ids: set[str] = set()
        workspace_marker = "/" + "DeepSeek" + "Work"
        for path in files:
            raw = path.read_text(encoding="utf-8")
            self.assertNotIn("D:\\", raw)
            self.assertNotIn(workspace_marker, raw)
            self.assertNotIn("/home/deck", raw)
            manifest = load_manifest(path)
            self.assertEqual(manifest.schema_version, 1)
            self.assertEqual(manifest.category, "A")
            self.assertNotIn(manifest.id, ids)
            ids.add(manifest.id)
            appid, action_count = expected_actions[path.name]
            self.assertEqual(manifest.appid, appid)
            self.assertEqual(len(manifest.actions), action_count)
            for action in manifest.actions:
                self.assertFalse(action.allow_unknown_original)
                if action.op == "replace_file":
                    self.assertIsNotNone(action.expected_original_sha256)
                if action.op == "remove_if_exists":
                    self.assertTrue(
                        action.cache_of_source
                        or action.expected_original_sha256 is not None
                    )

    def test_tales_recipe_is_strict_with_real_original_hashes(self):
        manifest = load_manifest(RECIPES_DIR / RECIPE_FILES["tales"])
        self.assertEqual(manifest.appid, 2461990)
        self.assertEqual(manifest.category, "A")
        self.assertEqual(len(manifest.actions), 118)
        kinds = {(p.kind, p.encoding if p.kind == "file_contains" else None) for p in manifest.preconditions}
        self.assertIn(("file_contains", "utf-8-sig"), kinds)
        replaces = [a for a in manifest.actions if a.op == "replace_file"]
        adds = [a for a in manifest.actions if a.op == "add_file"]
        removes = [a for a in manifest.actions if a.op == "remove_if_exists"]
        self.assertEqual((len(replaces), len(adds), len(removes)), (57, 3, 58))
        self.assertTrue(all(a.expected_original_sha256 and not a.allow_unknown_original for a in replaces))
        self.assertEqual(
            {a.target for a in adds},
            {
                "game/fonts/NotoSansSC-Lucy-Bold.ttf",
                "game/fonts/NotoSansSC-Lucy-Regular.ttf",
                "game/zz_cn_font.rpy",
            },
        )
        self.assertTrue(all(a.cache_of_source and a.expected_original_sha256 is None for a in removes))
        self.assertEqual(
            {a.target for a in removes},
            {a.target + "c" for a in replaces}
            | {"game/zz_cn_font.rpyc"},
        )


@unittest.skipUnless(
    RELEASE_ROOT.is_dir(),
    "optional real-archive suite: local 游戏汉化/01_发布包 not present",
)
class RealArchiveOptionalTests(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox(self)

    def archive(self, key: str) -> Path:
        path = RELEASE_ROOT.joinpath(*ARCHIVES[key].split("/"))
        if not path.is_file():
            self.skipTest(f"real archive not present: {path}")
        return path

    def recipe(self, key: str) -> Path:
        path = RECIPES_DIR / RECIPE_FILES[key]
        self.assertTrue(path.is_file(), path)
        return path

    def cli(self, *args: str, expect: int | None = 0, timeout: int = 180):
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
            timeout=timeout,
        )
        if expect is not None:
            self.assertEqual(
                cp.returncode,
                expect,
                msg=f"args={args}\nstdout={cp.stdout}\nstderr={cp.stderr}",
            )
        try:
            payload = json.loads(cp.stdout) if cp.stdout.strip() else None
        except json.JSONDecodeError:
            payload = None
        return cp.returncode, payload, cp.stdout, cp.stderr

    def _common(self, game: Path) -> list[str]:
        return [
            "--game-dir",
            str(game),
            "--state-dir",
            str(self.sb.state),
        ]

    def _installed_common(self) -> Path | None:
        if REAL_STEAM_COMMON is not None and REAL_STEAM_COMMON.is_dir():
            return REAL_STEAM_COMMON
        return None

    def _seed_asamu_originals(self, game: Path) -> None:
        manifest = load_manifest(self.recipe("asamu"))
        common = self._installed_common()
        if common is not None:
            real_root = common / "A Story About My Uncle"
            for action in manifest.actions:
                backup = real_root.joinpath(*action.target.split("/"))
                self.assertTrue(backup.is_file(), f"installed ASAMU original missing: {action.target}")
                path = game.joinpath(*action.target.split("/"))
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(backup, path)
                self.assertEqual(
                    sha256_file(path),
                    action.expected_original_sha256,
                    action.target,
                )
            return
        project = PROJECTS_ROOT / "ASAMU" / "01_原版备份"
        if not project.is_dir():
            self.skipTest(f"ASAMU original-backup directory not present: {project}")
        for action in manifest.actions:
            if action.target == "ASAMU/Localization/INT/ASAMU.int":
                backup = project / "_backup_INT" / "ASAMU.int"
            else:
                backup = project / "_backup_poc" / Path(action.target).name
            if not backup.is_file():
                self.skipTest(f"ASAMU original backup not present: {backup}")
            data = backup.read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), action.expected_original_sha256)
            path = game.joinpath(*action.target.split("/"))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def _apply(self, key: str, game: Path) -> dict:
        archive = self.archive(key)
        recipe = self.recipe(key)
        _, result, _, _ = self.cli(
            "apply",
            str(archive),
            "--manifest",
            str(recipe),
            *self._common(game),
            "--backup-root",
            str(self.sb.backups),
            "--yes",
            "--json",
            timeout=240,
        )
        return result

    def _assert_installed(self, appid: int) -> None:
        _, status, _, _ = self.cli(
            "status",
            "--appid",
            str(appid),
            "--state-dir",
            str(self.sb.state),
            "--json",
        )
        self.assertTrue(status["ok"])
        self.assertIn("installed", status["status"])
        self.assertEqual(status["modified_targets"], [])

    def _rollback(self, appid: int) -> dict:
        _, result, _, _ = self.cli(
            "rollback",
            "--appid",
            str(appid),
            "--state-dir",
            str(self.sb.state),
            "--purge-backup",
            "--yes",
            "--json",
        )
        self.assertEqual(result["appid"], appid)
        return result

    def test_real_A_archives_inspect_ok_with_strict_recipes(self):
        for key in ("snowbot", "asamu", "scheherazade", "scheherazade-fixpack", "tales"):
            with self.subTest(recipe=key):
                archive = self.archive(key)
                recipe = self.recipe(key)
                _, report, _, _ = self.cli(
                    "inspect", str(archive), "--manifest", str(recipe), "--json"
                )
                self.assertTrue(report["ok"])
                self.assertTrue(report["supported"])
                self.assertEqual(report["classification"], "A")
                self.assertIsNotNone(report["recipe"])

    def test_real_non_A_and_unmanifested_archives_are_rejected_accurately(self):
        cases = [
            ("TalesOfMaana/TalesOfMaana-Lucy_CN_TextFix_v1.2.zip", "NEEDS_MANIFEST", "MANIFEST_REQUIRED"),
            ("35MM/35MM_NS_CN_Patch_v1.2.zip", "B", "UNSUPPORTED_PATCH"),
            ("AfterHours/AfterHours_汉化补丁_v1.0.zip", "B", "UNSUPPORTED_PATCH"),
            ("AlchemistsCastle/AlchemistsCastle_CN_v1.0.zip", "C", "UNSUPPORTED_PATCH"),
            ("BeatTheGame/BeatTheGame_CN_v1.0.zip", "C", "UNSUPPORTED_PATCH"),
            ("KOPP1/KOPP1_CN_Patch_Steam_v2.zip", "C", "UNSUPPORTED_PATCH"),
            ("ShellShockLive/ShellShockLive-zhCN-Mod-v1.0.3-JSGME.zip", "C", "UNSUPPORTED_PATCH"),
            ("Vermintide2/VCNFix-自用版.zip", "NEEDS_MANIFEST", "MANIFEST_REQUIRED"),
            ("BrainBread2/BrainBread2-zh-CN-fix-v3.0.1.zip", "NEEDS_MANIFEST", "MANIFEST_REQUIRED"),
        ]
        for rel, classification, code in cases:
            with self.subTest(archive=rel):
                archive = RELEASE_ROOT.joinpath(*rel.split("/"))
                if not archive.is_file():
                    self.skipTest(f"real archive not present: {archive}")
                _, report, _, _ = self.cli(
                    "inspect", str(archive), "--json", expect=2
                )
                self.assertFalse(report["ok"])
                self.assertFalse(report["supported"])
                self.assertEqual(report["classification"], classification)
                self.assertEqual(report["error"]["code"], code)

    def test_real_snowbot_lifecycle(self):
        game = self.sb.game
        (game / "SnowBot" / "Content" / "Paks").mkdir(parents=True)
        archive = self.archive("snowbot")
        recipe = self.recipe("snowbot")
        _, plan, _, _ = self.cli(
            "dry-run",
            str(archive),
            "--manifest",
            str(recipe),
            *self._common(game),
            "--json",
        )
        self.assertTrue(plan["dry_run"])
        target = game / "SnowBot" / "Content" / "Paks" / "SnowBot_zh_P.pak"
        self.assertFalse(target.exists())
        result = self._apply("snowbot", game)
        self.assertEqual(result["appid"], 4243940)
        self.assertTrue(target.is_file())
        self.assertEqual(sha256_file(target), "980a0ef010291be3e39d3d60b3f00fcb8a81740ecdaf80be6730da3ad038a733")
        self._assert_installed(4243940)
        self._rollback(4243940)
        self.assertFalse(target.exists())

    def test_real_scheherazade_main_lifecycle(self):
        game = self.sb.game
        (game / "game").mkdir()
        (game / "Scheherazade.exe").write_bytes(b"stub executable: never run")
        stale = {
            "game/zz_cn.rpyc": b"stale zz_cn cache",
            "game/zz_cn_patterns.rpyc": b"stale zz_cn_patterns cache",
        }
        for rel, data in stale.items():
            (game / rel).write_bytes(data)
        recipe = self.recipe("scheherazade")
        manifest = load_manifest(recipe)
        self._apply("scheherazade", game)
        for action in manifest.actions:
            path = game.joinpath(*action.target.split("/"))
            if action.op == "add_file":
                self.assertTrue(path.is_file(), action.target)
                self.assertEqual(sha256_file(path), action.sha256, action.target)
            elif action.op == "remove_if_exists":
                self.assertFalse(path.exists(), action.target)
        self.assertEqual((game / "Scheherazade.exe").read_bytes(), b"stub executable: never run")
        self._assert_installed(334850)
        self._rollback(334850)
        for action in manifest.actions:
            path = game.joinpath(*action.target.split("/"))
            if action.op == "add_file":
                self.assertFalse(path.exists(), action.target)
            elif action.op == "remove_if_exists":
                self.assertEqual(path.read_bytes(), stale[action.target])

    def test_real_scheherazade_fixpack_lifecycle(self):
        game = self.sb.game
        archive = self.archive("scheherazade-fixpack")
        recipe = self.recipe("scheherazade-fixpack")
        manifest = load_manifest(recipe)
        (game / "game").mkdir()
        (game / "Scheherazade.exe").write_bytes(b"stub executable: never run")
        # FixPack requires main Chinese pack font to be installed first (prevents missing-glyph boxes).
        (game / "game" / "fonts").mkdir()
        (game / "game" / "fonts" / "cn.ttf").write_bytes(b"stub font: precondition check")
        common = self._installed_common()
        if common is not None:
            real_root = common / "Scheherazade"
            for name in ("end_interview.rpyc", "inspirations.rpyc", "stats.rpyc"):
                shutil.copyfile(real_root / "game" / name, game / "game" / name)
        else:
            with zipfile.ZipFile(archive) as zf:
                prefix = "Scheherazade_FixPack_v1.0/original/game/"
                for name in ("end_interview.rpyc", "inspirations.rpyc", "stats.rpyc"):
                    (game / "game" / name).write_bytes(zf.read(prefix + name))
        stale = {
            "game/zz_fix.rpyc": b"stale fix cache",
            "game/zz_display.rpyc": b"stale display cache",
        }
        for rel, data in stale.items():
            (game / rel).write_bytes(data)
        originals: dict[str, bytes] = {}
        for action in manifest.actions:
            if action.op == "replace_file":
                path = game.joinpath(*action.target.split("/"))
                self.assertEqual(sha256_file(path), action.expected_original_sha256)
                originals[action.target] = path.read_bytes()

        self._apply("scheherazade-fixpack", game)
        for action in manifest.actions:
            path = game.joinpath(*action.target.split("/"))
            if action.op in ("replace_file", "add_file"):
                self.assertTrue(path.is_file(), action.target)
                self.assertEqual(sha256_file(path), action.sha256, action.target)
            elif action.op == "remove_if_exists":
                self.assertFalse(path.exists(), action.target)
        self._assert_installed(334850)

        self._rollback(334850)
        for action in manifest.actions:
            path = game.joinpath(*action.target.split("/"))
            if action.op == "replace_file":
                self.assertEqual(path.read_bytes(), originals[action.target])
                self.assertEqual(sha256_file(path), action.expected_original_sha256)
            elif action.op == "add_file":
                self.assertFalse(path.exists(), action.target)
            elif action.op == "remove_if_exists":
                self.assertEqual(path.read_bytes(), stale[action.target])

    def test_real_asamu_lifecycle(self):
        game = self.sb.game
        manifest = load_manifest(self.recipe("asamu"))
        self._seed_asamu_originals(game)

        self._apply("asamu", game)
        for action in manifest.actions:
            path = game.joinpath(*action.target.split("/"))
            self.assertTrue(path.is_file(), action.target)
            self.assertEqual(sha256_file(path), action.sha256, action.target)
        self._assert_installed(278360)

        self._rollback(278360)
        for action in manifest.actions:
            path = game.joinpath(*action.target.split("/"))
            self.assertEqual(sha256_file(path), action.expected_original_sha256, action.target)

    def test_real_asamu_wrong_original_fails_closed(self):
        game = self.sb.game
        recipe = self.recipe("asamu")
        manifest = load_manifest(recipe)
        self._seed_asamu_originals(game)
        changed = game / "ASAMU" / "CookedPC" / "Startup_LOC_INT.upk"
        changed.write_bytes(changed.read_bytes() + b"different build")
        _, plan, _, _ = self.cli(
            "dry-run",
            str(self.archive("asamu")),
            "--manifest",
            str(recipe),
            *self._common(game),
            "--json",
            expect=2,
        )
        self.assertFalse(plan["ok"])
        self.assertEqual(plan["error"]["code"], "ORIGINAL_HASH_MISMATCH")
        # Dry-run must not replace anything: original ASAMU.int stays 31,296 bytes
        # instead of the 20,990-byte patched payload.
        self.assertEqual(
            (game / "ASAMU" / "Localization" / "INT" / "ASAMU.int").stat().st_size,
            31296,
        )

    def _real_common(self) -> Path:
        if REAL_STEAM_COMMON is None:
            self.skipTest(
                "optional installed-Steam check: set "
                "STEAM_DECK_L10N_REAL_STEAM_COMMON to steamapps/common"
            )
        if not REAL_STEAM_COMMON.is_dir():
            self.skipTest(f"installed Steam common directory not present: {REAL_STEAM_COMMON}")
        return REAL_STEAM_COMMON

    def test_real_installed_originals_match_strict_recipes(self):
        common = self._real_common()

        asamu_root = common / "A Story About My Uncle"
        asamu = load_manifest(self.recipe("asamu"))
        for action in asamu.actions:
            if action.op != "replace_file":
                continue
            path = asamu_root.joinpath(*action.target.split("/"))
            self.assertTrue(path.is_file(), action.target)
            self.assertEqual(sha256_file(path), action.expected_original_sha256, action.target)

        scheherazade_root = common / "Scheherazade"
        fixpack = load_manifest(self.recipe("scheherazade-fixpack"))
        for action in fixpack.actions:
            path = scheherazade_root.joinpath(*action.target.split("/"))
            if action.op == "replace_file":
                self.assertTrue(path.is_file(), action.target)
                self.assertEqual(sha256_file(path), action.expected_original_sha256, action.target)
            else:
                self.assertFalse(path.exists(), action.target)
        main = load_manifest(self.recipe("scheherazade"))
        for action in main.actions:
            path = scheherazade_root.joinpath(*action.target.split("/"))
            if action.op in ("add_file", "remove_if_exists"):
                self.assertFalse(path.exists(), action.target)

        snowbot_root = common / "SnowBot"
        snowbot = load_manifest(self.recipe("snowbot"))
        for action in snowbot.actions:
            path = snowbot_root.joinpath(*action.target.split("/"))
            if action.op == "add_file":
                self.assertFalse(path.exists(), action.target)

        tales_root = common / "TalesOfMaana-Lucy"
        tales = load_manifest(self.recipe("tales"))
        existing_caches: list[str] = []
        for action in tales.actions:
            path = tales_root.joinpath(*action.target.split("/"))
            if action.op == "replace_file":
                self.assertTrue(path.is_file(), action.target)
                self.assertEqual(sha256_file(path), action.expected_original_sha256, action.target)
            elif action.op == "add_file":
                self.assertFalse(path.exists(), action.target)
            elif action.op == "remove_if_exists":
                self.assertFalse(path.is_dir(), action.target)
                if path.exists():
                    existing_caches.append(action.target)
        self.assertEqual(len(existing_caches), 57)
        self.assertNotIn("game/zz_cn_font.rpyc", existing_caches)

    def test_real_tales_lifecycle_from_installed_originals(self):
        common = self._real_common()
        real_game = common / "TalesOfMaana-Lucy"
        real_tl = real_game / "game" / "tl" / "zh"
        real_options = real_game / "game" / "options.rpy"
        if not real_tl.is_dir() or not real_options.is_file():
            self.skipTest(f"installed Tales game tree not present: {real_game}")

        game = self.sb.game
        manifest = load_manifest(self.recipe("tales"))
        # Read pristine originals only; all writes go to the disposable sandbox.
        dst_tl = game / "game" / "tl" / "zh"
        dst_tl.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(real_tl, dst_tl)
        shutil.copy2(real_options, game / "game" / "options.rpy")
        original_caches: dict[str, str] = {}
        for action in manifest.actions:
            path = game.joinpath(*action.target.split("/"))
            if action.op == "remove_if_exists" and path.exists():
                self.assertTrue(path.is_file(), action.target)
                original_caches[action.target] = sha256_file(path)
        self.assertEqual(len(original_caches), 57)

        archive = self.archive("tales")
        recipe = self.recipe("tales")
        _, plan, _, _ = self.cli(
            "dry-run",
            str(archive),
            "--manifest",
            str(recipe),
            *self._common(game),
            "--json",
        )
        self.assertTrue(plan["ok"])
        self.assertTrue(plan["dry_run"])
        self.assertIn("generated_cache_will_be_removed_and_backed_up", plan["warnings"])
        self.assertFalse((game / "game" / "zz_cn_font.rpy").exists())

        self._apply("tales", game)
        for action in manifest.actions:
            path = game.joinpath(*action.target.split("/"))
            if action.op in ("replace_file", "add_file"):
                self.assertTrue(path.is_file(), action.target)
                self.assertEqual(sha256_file(path), action.sha256, action.target)
            elif action.op == "remove_if_exists":
                self.assertFalse(path.exists(), action.target)
        self._assert_installed(2461990)

        self._rollback(2461990)
        for action in manifest.actions:
            path = game.joinpath(*action.target.split("/"))
            if action.op == "replace_file":
                self.assertTrue(path.is_file(), action.target)
                self.assertEqual(sha256_file(path), action.expected_original_sha256, action.target)
            elif action.op == "add_file":
                self.assertFalse(path.exists(), action.target)
            elif action.op == "remove_if_exists":
                if action.target in original_caches:
                    self.assertTrue(path.is_file(), action.target)
                    self.assertEqual(sha256_file(path), original_caches[action.target], action.target)
                else:
                    self.assertFalse(path.exists(), action.target)


if __name__ == "__main__":
    unittest.main()
