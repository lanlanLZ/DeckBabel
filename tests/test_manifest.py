import json
import unittest

from core.errors import ManifestError, PathSecurityError, UnsupportedPatchError
from core.manifest_v1 import parse_manifest
from core.path_guard import is_forbidden_payload_path, validate_relpath
from tests.support import action_add, action_remove, action_replace, base_manifest, sha


def raw(m: dict) -> bytes:
    return json.dumps(m, ensure_ascii=False).encode("utf-8")


class ManifestValidationTests(unittest.TestCase):
    def parse(self, m):
        return parse_manifest(raw(m))

    def test_valid_all_a_ops(self):
        old = b"old"
        a = action_add("payload/new.rpy", "game/new.rpy", b"new=rpy")
        b = action_replace("payload/new.dat", "game/data.bin", old, b"fresh")
        c = action_remove("game/obsolete.dat", b"gone")
        d = {"op": "remove_if_exists", "target": "game/new.rpyc", "cache_of_source": True}
        m = base_manifest([a, b, c, d], preconditions=[
            {"type": "dir_exists", "path": "game"},
            {"type": "file_exists", "path": "game/exe.dat", "sha256": sha(b"exe").upper()},
            {"type": "file_absent", "path": "game/new.rpy"},
            {"type": "file_contains", "path": "game/config.rpy", "substring": "0.7-beta", "encoding": "utf-8-sig"},
        ])
        p = self.parse(m)
        self.assertEqual(p.schema_version, 1)
        self.assertEqual(p.category, "A")
        self.assertEqual(p.actions[0].op, "add_file")
        self.assertEqual(p.actions[1].expected_original_sha256, sha(old))
        self.assertEqual(p.preconditions[1].sha256, sha(b"exe"))
        self.assertTrue(p.actions[3].cache_of_source)
        self.assertEqual(p.sha256, sha(raw(m)))

    def test_malformed_json_and_duplicate_key(self):
        with self.assertRaises(ManifestError):
            parse_manifest(b"{not json")
        dup = b'{"schema_version":1,"schema_version":1}'
        with self.assertRaises(ManifestError):
            parse_manifest(dup)

    def test_unknown_root_and_action_fields(self):
        m = base_manifest([action_add("payload/x", "game/x", b"x")])
        m["surprise"] = 1
        with self.assertRaises(ManifestError):
            self.parse(m)
        m = base_manifest([action_add("payload/x", "game/x", b"x", extra="no")])
        with self.assertRaises(ManifestError):
            self.parse(m)

    def test_non_a_category_unsupported(self):
        for cat in ("B", "C", "D", "T1", "tier1"):
            with self.subTest(cat=cat):
                m = base_manifest([action_add("payload/x", "game/x", b"x")], category=cat)
                with self.assertRaises(UnsupportedPatchError):
                    self.parse(m)

    def test_schema_version_platform_target_builds_and_types(self):
        good = base_manifest([action_add("payload/x", "game/x", b"x")])
        for bad in (2, "1", True):
            m = dict(good, schema_version=bad)
            with self.assertRaises(ManifestError):
                self.parse(m)
        for platforms in (["native"], [], ["linux"], ["windows-native"]):
            m = dict(good, platforms=platforms)
            with self.assertRaises((ManifestError, UnsupportedPatchError, PathSecurityError)):
                self.parse(m)
        m = dict(good, platforms=["proton", "linux-native"])
        self.assertEqual(self.parse(m).platforms, ("proton", "linux-native"))
        m = dict(good, platforms=["linux-native"])
        self.assertEqual(self.parse(m).platforms, ("linux-native",))
        m = dict(good, target_builds=["a", "a"])
        with self.assertRaises(ManifestError):
            self.parse(m)
        for bad_appid in (0, -1, True, "4243940"):
            m = dict(good, appid=bad_appid)
            with self.assertRaises(ManifestError):
                self.parse(m)

    def test_id_name_version_limits(self):
        good = base_manifest([action_add("payload/x", "game/x", b"x")])
        for bad in ("../evil", "", "bad id", ".hidden", "a" * 129, "a/b"):
            m = dict(good, id=bad)
            with self.assertRaises(ManifestError):
                self.parse(m)
        for key in ("name", "version"):
            for bad in ("", "x" * 1000, 123):
                m = dict(good)
                m[key] = bad
                with self.assertRaises(ManifestError):
                    self.parse(m)

    def test_actions_required_nonempty(self):
        for bad in ([], None, "x"):
            m = base_manifest([])
            m["actions"] = bad
            with self.assertRaises(ManifestError):
                self.parse(m)

    def test_add_hashes_required_and_nondeterministic_fields_rejected(self):
        m = base_manifest([action_add("payload/x", "game/x", b"x")])
        del m["actions"][0]["sha256"]
        with self.assertRaises(ManifestError):
            self.parse(m)
        m = base_manifest([action_add("payload/x", "game/x", b"x")])
        m["actions"][0]["sha256"] = "abc"
        with self.assertRaises(ManifestError):
            self.parse(m)
        m = base_manifest([action_add("payload/x", "game/x", b"x", expected_original_sha256=sha(b"y"))])
        with self.assertRaises(ManifestError):
            self.parse(m)

    def test_replace_requires_hash_or_explicit_allow_unknown(self):
        m = base_manifest([{"op": "replace_file", "source": "payload/x", "target": "game/x", "sha256": sha(b"x")}])
        with self.assertRaises(ManifestError):
            self.parse(m)
        m["actions"][0]["allow_unknown_original"] = True
        self.assertTrue(self.parse(m).actions[0].allow_unknown_original)
        m["actions"][0]["allow_unknown_original"] = "yes"
        with self.assertRaises(ManifestError):
            self.parse(m)

    def test_remove_requires_hash_cache_or_explicit_unknown(self):
        base = {"op": "remove_if_exists", "target": "game/old.dat"}
        with self.assertRaises(ManifestError):
            self.parse(base_manifest([base]))
        self.assertEqual(self.parse(base_manifest([dict(base, allow_unknown_original=True)])).actions[0].allow_unknown_original, True)
        self.assertEqual(self.parse(base_manifest([dict(base, expected_original_sha256=sha(b"x"))])).actions[0].expected_original_sha256, sha(b"x"))

    def test_cache_of_source_restrictions(self):
        # no earlier recipe writes the .rpy source
        m = base_manifest([{"op": "remove_if_exists", "target": "game/new.rpyc", "cache_of_source": True}])
        with self.assertRaises(ManifestError):
            self.parse(m)
        # only .rpyc allowed and explicit hash cannot be combined
        m = base_manifest([action_add("payload/new.rpy", "game/new.rpy", b"new"), {"op": "remove_if_exists", "target": "game/new.txt", "cache_of_source": True}])
        with self.assertRaises(ManifestError):
            self.parse(m)
        m = base_manifest([action_add("payload/new.rpy", "game/new.rpy", b"new"), {"op": "remove_if_exists", "target": "game/new.rpyc", "cache_of_source": True, "expected_original_sha256": sha(b"a")}])
        with self.assertRaises(ManifestError):
            self.parse(m)
        # earlier write must be the exact .rpy path, not casefold
        m = base_manifest([action_add("payload/new.rpy", "game/New.rpy", b"new"), {"op": "remove_if_exists", "target": "game/new.rpyc", "cache_of_source": True}])
        with self.assertRaises(ManifestError):
            self.parse(m)

    def test_duplicate_targets_and_parent_conflicts(self):
        m = base_manifest([action_add("p/a", "Game/x.dat", b"a"), action_add("p/b", "game/X.DAT", b"b")])
        with self.assertRaises(ManifestError):
            self.parse(m)
        m = base_manifest([action_add("p/a", "game/a", b"a"), action_add("p/b", "game/a/b", b"b")])
        with self.assertRaises(ManifestError):
            self.parse(m)

    def test_forbidden_relative_paths_manifest(self):
        bad = [
            "", "/abs", "\\abs", "C:/evil", "a\\b", "a//b", "a/../b", "..", ".", "a/./b",
            "dir/name.", "dir/name ", "dir/", "dir//", "a:b", "a\x00b", "a\nb",
            "CON", "nul.txt", "dir/COM1.dat", "a/\u202eevil.txt",
        ]
        for p in bad:
            with self.subTest(path=p):
                with self.assertRaises((PathSecurityError, ManifestError)):
                    validate_relpath(p)
                with self.assertRaises((PathSecurityError, ManifestError)):
                    self.parse(base_manifest([action_add("payload/x", p, b"x")]))

    def test_unicode_and_long_relative_paths_allowed(self):
        self.assertEqual(validate_relpath("游戏/汉化/文本.rpy"), "游戏/汉化/文本.rpy")
        self.assertEqual(validate_relpath("a b/c-d_e.f.dat"), "a b/c-d_e.f.dat")
        with self.assertRaises(PathSecurityError):
            validate_relpath("a/" + "x" * 1024)

    def test_forbidden_payload_and_target_paths(self):
        for p in ("a.dll", "a.EXE", "BepInEx/x.cfg", "bepinex/core/coreclr.dll", "winhttp.dll", "x/.doorstop_version", "dir/Doorstop/config", "doorstop/app/data.rpy", "rules.reg", "install.ps1", "run.bat", "script.py", "lib/x.so", "lib/x.so.1", "native/hook.asi", "native/ext.pyd", "cache/old.pyc", "cache/old.pyo", "ui/hook.ocx", "drivers/x.sys", "drivers/x.drv", "ui/launch.hta", "doorstop_config.ini", "x/deck.patch.dpk"):
            self.assertTrue(is_forbidden_payload_path(p), p)
        for p in ("winhttp/readme.txt", "doorstop_notes/data.rpy", "resources.assets", "data.win", "SnowBot_zh_P.pak", "文本.rpy"):
            self.assertFalse(is_forbidden_payload_path(p), p)
        for forbidden in ("payload/x.dll", "payload/BepInEx/config.ini", "payload/winhttp.dll"):
            m = base_manifest([action_add(forbidden, "game/ok.dat", b"x")])
            with self.assertRaises(ManifestError) as cm:
                self.parse(m)
            self.assertEqual(cm.exception.code, "UNSUPPORTED_PAYLOAD")
        m = base_manifest([action_add("payload/x", "game/Managed/Assembly-CSharp.dll", b"x")])
        with self.assertRaises(ManifestError):
            self.parse(m)

    def test_precondition_validation(self):
        good = []
        for pre in [
            {"type": "dir_exists", "path": "game", "extra": 1},
            {"type": "file_exists", "path": "game/x", "sha256": "bad"},
            {"type": "file_absent", "path": "game/x", "sha256": sha(b"x")},
            {"type": "file_contains", "path": "game/x", "substring": ""},
            {"type": "file_contains", "path": "game/x", "substring": "abc", "encoding": "utf-16"},
            {"type": "file_contains", "path": "game/x", "substring": "abc", "extra": 1},
            {"type": "run_command", "path": "game/x"},
        ]:
            with self.subTest(pre=pre):
                m = base_manifest([action_add("p/x", "game/x", b"x")], preconditions=[pre])
                with self.assertRaises(ManifestError):
                    self.parse(m)

    def test_license_validation(self):
        good = base_manifest([action_add("p/x", "game/x", b"x")])
        for license_obj in ("MIT", {"unknown_field": "x"}, {"code": "x" * 2049}, {"code": 1}):
            m = dict(good, license=license_obj)
            with self.assertRaises(ManifestError):
                self.parse(m)
        m = dict(good, license={"translations": "CC-BY", "code": "MIT", "unknown": "x"})
        with self.assertRaises(ManifestError):
            self.parse(m)


if __name__ == "__main__":
    unittest.main()
