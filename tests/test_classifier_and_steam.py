import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from core.archive_zip import ArchiveReader
from core.classifier import detect_traits, inspect_archive, load_recipe_for_archive
from core.errors import ArchiveError, ManifestError, SteamLibraryError, UnsupportedPatchError
from core.steam_library import discover_steam_root, find_game, parse_vdf, read_library_folders
from tests.support import Sandbox, action_add, action_replace, base_manifest, sha


def vdf_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


class ClassifierTests(unittest.TestCase):
    def test_detect_traits(self):
        sb = Sandbox(self)
        p = sb.make_zip({"payload/patch.dpk": b"x", "Game/Managed/Assembly-CSharp.dll": b"x", "BepInEx/plugins/a.cfg": b"x", "install.ps1": b"x", "steamapps/workshop/item.mod": b"x", "winhttp.dll": b"x", "tool.exe": b"x"})
        with ArchiveReader(p) as r:
            traits = detect_traits(r)
        for t in ("binary_patch_payload", "managed_or_runtime_payload", "native_executable_payload", "windows_installer_script_present", "workshop_related_name_present"):
            self.assertIn(t, traits)

    def test_valid_recipe_supported(self):
        sb = Sandbox(self)
        content = b"new add payload"
        m = base_manifest([action_add("payload/a.dat", "content/a.dat", content)])
        p = sb.make_zip({"payload/a.dat": content}, add_manifest=m)
        rep = inspect_archive(p)
        self.assertTrue(rep["ok"])
        self.assertTrue(rep["supported"])
        self.assertEqual(rep["classification"], "A")
        self.assertEqual(rep["manifest_source"], "archive-root")
        self.assertEqual(rep["recipe"]["id"], m["id"])
        self.assertEqual(rep["recipe"]["actions"], 1)

    def test_external_manifest_supported(self):
        sb = Sandbox(self)
        content = b"payload"
        m = base_manifest([action_add("payload/x.dat", "game/x.dat", content)])
        mp = sb.work / "recipe.json"
        import json
        mp.write_text(json.dumps(m), encoding="utf-8")
        p = sb.make_zip({"payload/x.dat": content})
        rep = inspect_archive(p, mp)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["manifest_source"], "external")
        self.assertEqual(rep["recipe"]["manifest_sha256"], sha(mp.read_bytes()))

    def test_no_manifest_needs_manifest(self):
        sb = Sandbox(self)
        rep = inspect_archive(sb.make_zip({"payload/a.dat": b"a"}))
        self.assertFalse(rep["ok"])
        self.assertFalse(rep["supported"])
        self.assertEqual(rep["classification"], "NEEDS_MANIFEST")
        self.assertEqual(rep["error"]["code"], "MANIFEST_REQUIRED")

    def test_binary_payload_classified_b_not_supported(self):
        for name in ("payload/a.dpk", "payload/patch.bin"):
            with self.subTest(name=name):
                sb = Sandbox(self)
                rep = inspect_archive(sb.make_zip({name: b"binary"}))
                self.assertFalse(rep["ok"])
                self.assertFalse(rep["supported"])
                self.assertEqual(rep["classification"], "B")
                self.assertEqual(rep["error"]["code"], "UNSUPPORTED_PATCH")

    def test_managed_runtime_payload_classified_c(self):
        for name in ("Game/Managed/Assembly-CSharp.dll", "BepInEx/core/BepInEx.Core.dll", "winhttp.dll"):
            with self.subTest(name=name):
                sb = Sandbox(self)
                rep = inspect_archive(sb.make_zip({name: b"pe"}))
                self.assertFalse(rep["ok"])
                self.assertFalse(rep["supported"])
                self.assertEqual(rep["classification"], "C")
                self.assertEqual(rep["error"]["code"], "UNSUPPORTED_PATCH")

    def test_declared_non_a_manifest_unsupported(self):
        sb = Sandbox(self)
        content = b"x"
        m = base_manifest([action_add("payload/x", "game/x", content)], category="B")
        p = sb.make_zip({"payload/x": content}, add_manifest=m)
        rep = inspect_archive(p)
        self.assertFalse(rep["ok"])
        self.assertFalse(rep["supported"])
        self.assertEqual(rep["classification"], "B")
        self.assertEqual(rep["error"]["code"], "UNSUPPORTED_PATCH")

    def test_manifest_invalid_or_missing_source(self):
        sb = Sandbox(self)
        m = base_manifest([action_add("payload/missing", "game/x", b"abc")])
        p = sb.make_zip({"payload/other": b"abc"}, add_manifest=m)
        rep = inspect_archive(p)
        self.assertFalse(rep["ok"])
        self.assertFalse(rep["supported"])
        self.assertEqual(rep["classification"], "invalid_manifest")
        self.assertEqual(rep["error"]["code"], "SOURCE_MEMBER_INVALID")

    def test_source_hash_mismatch(self):
        sb = Sandbox(self)
        m = base_manifest([action_add("payload/x", "game/x", b"expected")])
        p = sb.make_zip({"payload/x": b"tampered"}, add_manifest=m)
        rep = inspect_archive(p)
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["classification"], "invalid_manifest")
        self.assertEqual(rep["error"]["code"], "SOURCE_HASH_MISMATCH")
        with ArchiveReader(p) as r:
            with self.assertRaises(ManifestError) as cm:
                load_recipe_for_archive(r)
            self.assertEqual(cm.exception.code, "SOURCE_HASH_MISMATCH")

    def test_invalid_archive_reports_not_ok(self):
        sb = Sandbox(self)
        bad = sb.work / "bad.zip"
        bad.write_bytes(b"broken")
        rep = inspect_archive(bad)
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["classification"], "invalid_archive")
        self.assertEqual(rep["error"]["code"], "INVALID_ARCHIVE")

    def test_reader_options_small_limits_surface_as_invalid_archive(self):
        sb = Sandbox(self)
        p = sb.make_zip({"a": b"1", "b": b"2"})
        rep = inspect_archive(p, reader_options={"max_files": 1})
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["error"]["code"], "ARCHIVE_TOO_MANY_FILES")


class SteamLibraryTests(unittest.TestCase):
    def _vdf(self, entries: dict[str, str]) -> str:
        return '"libraryfolders"\n{\n' + "".join(f'\t"{k}"\n\t{{\n\t\t"path"\t\t"{vdf_escape(v)}"\n\t}}\n' for k, v in entries.items()) + "}\n"

    def _acf(self, appid: int, name: str, buildid: str, installdir: str) -> str:
        return '"AppState"\n{\n' + f'\t"appid"\t\t"{appid}"\n\t"name"\t\t"{name}"\n\t"buildid"\t\t"{buildid}"\n\t"installdir"\t\t"{vdf_escape(installdir)}"\n' + '}\n'

    def test_parse_vdf_nested_escapes_comments_and_bom(self):
        text = '\ufeff// comment\n"root"\n{\n "a" "x\\"y\\\\z\\n"\n "nested" { "k" "v" }\n}\n'
        d = parse_vdf(text)
        self.assertEqual(d["root"]["a"], 'x"y\\z\n')
        self.assertEqual(d["root"]["nested"], {"k": "v"})
        for bad in ('"a" {', '"a"', '"unterminated', '}', '{ "a" "b" }'):
            with self.subTest(bad=bad):
                with self.assertRaises(SteamLibraryError):
                    parse_vdf(bad)

    def test_libraryfolders_and_find_game_second_library(self):
        sb = Sandbox(self)
        # sb.root acts as Steam root; second library under sb.root / "extra"
        root = sb.root / "steamroot"
        lib2 = sb.root / "extra_lib"
        (root / "steamapps").mkdir(parents=True)
        (lib2 / "steamapps" / "common" / "Cool Game").mkdir(parents=True)
        (lib2 / "steamapps" / "appmanifest_12345.acf").write_text(self._acf(12345, "Cool Game", "99999", "Cool Game"), encoding="utf-8")
        (root / "steamapps" / "libraryfolders.vdf").write_text(self._vdf({"0": str(root), "1": str(lib2)}), encoding="utf-8")
        libs = read_library_folders(root)
        self.assertEqual(libs[0], root.resolve())
        self.assertEqual(libs[1], lib2.resolve())
        game = find_game(12345, root)
        self.assertEqual(game.name, "Cool Game")
        self.assertEqual(game.buildid, "99999")
        self.assertEqual(game.game_dir, (lib2 / "steamapps" / "common" / "Cool Game").resolve())
        self.assertEqual(game.library_path, lib2.resolve())
        with self.assertRaises(SteamLibraryError):
            find_game(55555, root)

    def test_appid_mismatch_missing_dir_and_unsafe_installdir(self):
        sb = Sandbox(self)
        (sb.root / "steamapps" / "common").mkdir(parents=True, exist_ok=True)
        acf = sb.root / "steamapps" / "appmanifest_111.acf"
        acf.write_text(self._acf(222, "Bad", "1", "Game"), encoding="utf-8")
        (sb.root / "steamapps" / "common" / "Game").mkdir()
        with self.assertRaises(SteamLibraryError):
            find_game(111, sb.root)
        acf.write_text(self._acf(111, "Bad", "1", "Missing"), encoding="utf-8")
        with self.assertRaises(SteamLibraryError):
            find_game(111, sb.root)
        for bad in ("../outside", "a/b", "a\\b", "Game.", "A:Game"):
            acf.write_text(self._acf(111, "Bad", "1", bad), encoding="utf-8")
            with self.subTest(bad=bad), self.assertRaises(SteamLibraryError):
                find_game(111, sb.root)

    def test_legacy_libraryfolders_and_missing_root(self):
        sb = Sandbox(self)
        root = sb.root / "oldroot"
        legacy = sb.root / "legacy_lib"
        (root / "steamapps").mkdir(parents=True)
        legacy_text = str(legacy).replace("\\", "/")
        (root / "steamapps" / "libraryfolders.vdf").write_text(
            f'"LibraryFolders"\n{{\n "TimeNextStatsReport" "123"\n "contentstatsid" "456"\n "1" "{legacy_text}"\n}}\n', encoding="utf-8"
        )
        libs = read_library_folders(root)
        self.assertIn(legacy.resolve(), libs)
        self.assertEqual(len(libs), 2)

    def test_discover_explicit_env_and_invalid(self):
        sb = Sandbox(self)
        self.assertEqual(discover_steam_root(sb.root), sb.root.resolve())
        with self.assertRaises(SteamLibraryError):
            discover_steam_root(sb.root / "missing")
        with mock.patch.dict(os.environ, {"STEAM_ROOT": str(sb.root)}):
            self.assertEqual(discover_steam_root(None), sb.root.resolve())
        with mock.patch.object(Path, "is_dir", return_value=False):
            with mock.patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(SteamLibraryError):
                    discover_steam_root(None)
        with self.assertRaises(SteamLibraryError):
            find_game(True, sb.root)
        with self.assertRaises(SteamLibraryError):
            find_game(0, sb.root)


if __name__ == "__main__":
    unittest.main()
