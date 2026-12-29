"""Synthetic, redistributable A-class fixture builders modelled on the RFC.

They mirror the real archive layouts and install *mechanics* of the four
Phase 1A projects, but all payload/original bytes are invented.  No real game
files or third-party patch payloads are needed or copied here.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from tests.support import Sandbox, action_add, action_remove, action_replace, base_manifest


@dataclass
class AClassFixture:
    project: str
    appid: int
    sb: Sandbox
    archive: Path
    manifest: dict
    payload: dict[str, bytes]


def _finish_fixture(project: str, appid: int, sb: Sandbox, manifest: dict, payload: dict[str, bytes]) -> AClassFixture:
    archive = sb.make_zip(payload, name=f"{project}-fixture.zip", add_manifest=manifest)
    return AClassFixture(project=project, appid=appid, sb=sb, archive=archive, manifest=manifest, payload=payload)


def _manifest(*, project: str, appid: int, platforms: list[str], actions: list[dict], preconditions: list[dict] | None = None) -> dict:
    manifest = base_manifest(actions, appid=appid, preconditions=preconditions or [], target_builds=[])
    manifest.update(
        id=f"lanlanlz.fixture.{project}",
        name=f"SYNTHETIC Phase 1A fixture — {project}",
        version="1.0-fixture",
        platforms=platforms,
        notes="SYNTHETIC test data only; not a production recipe and contains no real game bytes.",
    )
    return manifest


def build_snowbot(test) -> AClassFixture:
    """SnowBot-style pure additive UE5 _P.pak deployment."""
    sb = Sandbox(test)
    sb.write_game("SnowBot/Content/Paks/SnowBot-Windows.pak", b"SYNTHETIC snowbot base pak\n")
    sb.write_game("SnowBot.exe", b"SYNTHETIC sentinel (not a real executable)\n")
    payload = {
        "SnowBot汉化补丁_v1.0/SnowBot_zh_P.pak": b"SYNTHETIC zh_P.pak bytes \x00\x01\n" * 8,
    }
    source = "SnowBot汉化补丁_v1.0/SnowBot_zh_P.pak"
    target = "SnowBot/Content/Paks/SnowBot_zh_P.pak"
    manifest = _manifest(
        project="snowbot",
        appid=4243940,
        platforms=["proton"],
        preconditions=[{"type": "dir_exists", "path": "SnowBot/Content/Paks"}],
        actions=[action_add(source, target, payload[source])],
    )
    return _finish_fixture("snowbot", 4243940, sb, manifest, payload)


def build_asamu(test) -> AClassFixture:
    """ASAMU-style whole-file overwrite/backup (3 representative of 11 files)."""
    sb = Sandbox(test)
    originals = {
        "ASAMU/CookedPC/ASAMU.int": b"SYNTHETIC ASAMU original int\n",
        "ASAMU/CookedPC/Startup.upk": b"SYNTHETIC ASAMU original startup package\n" * 3,
        "ASAMU/CookedPC/Maps/AG-BeautifulCity_LOC_INT.upk": b"SYNTHETIC ASAMU original map package\n" * 5,
        "ASAMU/CookedPC/Unrelated.pak": b"SYNTHETIC ASAMU untouched file\n",
    }
    for rel, data in originals.items():
        sb.write_game(rel, data)
    top = "ASAMU_简体中文完整汉化_v1.3.1/files/"
    payload = {
        top + "ASAMU.int": b"SYNTHETIC ASAMU translated int\n",
        top + "Startup.upk": b"SYNTHETIC ASAMU translated startup package\n" * 4,
        top + "Maps/AG-BeautifulCity_LOC_INT.upk": b"SYNTHETIC ASAMU translated map package\n" * 6,
    }
    actions = []
    for rel in (
        "ASAMU/CookedPC/ASAMU.int",
        "ASAMU/CookedPC/Startup.upk",
        "ASAMU/CookedPC/Maps/AG-BeautifulCity_LOC_INT.upk",
    ):
        source = top + rel.removeprefix("ASAMU/CookedPC/")
        actions.append(action_replace(source, rel, originals[rel], payload[source]))
    manifest = _manifest(
        project="asamu",
        appid=278360,
        platforms=["proton"],
        preconditions=[{"type": "dir_exists", "path": "ASAMU/CookedPC"}],
        actions=actions,
    )
    return _finish_fixture("asamu", 278360, sb, manifest, payload)


def build_scheherazade(test) -> AClassFixture:
    """Scheherazade-style Ren'Py add/replace files + remove old .rpyc caches."""
    sb = Sandbox(test)
    originals = {
        "game/zz_cn.rpyc": b"SYNTHETIC stale zz_cn bytecode",
        "game/zz_cn_patterns.rpyc": b"SYNTHETIC stale zz_cn_patterns bytecode",
        "game/script.rpyc": b"SYNTHETIC unrelated script cache",
    }
    for rel, data in originals.items():
        sb.write_game(rel, data)
    top = "Scheherazade_CN_v1.0/"
    payload = {
        top + "game/zz_cn.rpy": "SYNTHETIC # zz_cn translated lines\n".encode("utf-8"),
        top + "game/zz_cn_patterns.rpy": "SYNTHETIC # pattern table\n".encode("utf-8"),
        top + "game/tl/chinese/strings.rpy": "SYNTHETIC # translated strings\n".encode("utf-8"),
        top + "game/tl/chinese/common.rpy": "SYNTHETIC # shared parent second file\n".encode("utf-8"),
    }
    actions = [
        action_add(top + "game/zz_cn.rpy", "game/zz_cn.rpy", payload[top + "game/zz_cn.rpy"]),
        action_add(top + "game/zz_cn_patterns.rpy", "game/zz_cn_patterns.rpy", payload[top + "game/zz_cn_patterns.rpy"]),
        action_add(top + "game/tl/chinese/strings.rpy", "game/tl/chinese/strings.rpy", payload[top + "game/tl/chinese/strings.rpy"]),
        action_remove("game/zz_cn.rpyc", None, cache_of_source=True),
        action_remove("game/zz_cn_patterns.rpyc", None, cache_of_source=True),
        # Two added files share a new parent, as real Ren'Py packages do in
        # reverse order of size. This guards against duplicate created_dirs.
        action_add(top + "game/tl/chinese/common.rpy", "game/tl/chinese/common.rpy", payload[top + "game/tl/chinese/common.rpy"]),
    ]
    manifest = _manifest(
        project="scheherazade",
        appid=334850,
        platforms=["proton", "linux-native"],
        preconditions=[{"type": "dir_exists", "path": "game"}],
        actions=actions,
    )
    return _finish_fixture("scheherazade", 334850, sb, manifest, payload)


def build_tales(test) -> AClassFixture:
    """Tales-style version precondition + replace/add + generated cache cleanup."""
    sb = Sandbox(test)
    original_options = 'define config.version = "0.7-beta"\n'
    originals = {
        "game/options.rpy": original_options.encode("utf-8"),
        "game/tl/zh/options.rpy": "SYNTHETIC old zh options\n".encode("utf-8"),
        "game/tl/zh/options.rpyc": b"SYNTHETIC stale zh options bytecode",
        "game/zz_cn_font.rpyc": b"SYNTHETIC stale font patch bytecode",
        "game/script.rpyc": b"SYNTHETIC untouched script bytecode",
    }
    for rel, data in originals.items():
        sb.write_game(rel, data)
    top = "TalesOfMaana-Lucy_CN_TextFix_v1.2/"
    payload = {
        top + "game/zz_cn_font.rpy": "SYNTHETIC # font preference patch\n".encode("utf-8"),
        top + "game/fonts/NotoSansSC-Lucy-Regular.ttf": b"SYNTHETIC FONT BYTES\x00\x01\x02",
        top + "game/fonts/NotoSansSC-Lucy-Bold.ttf": b"SYNTHETIC BOLD FONT BYTES\x00\x01\x02",
        top + "game/tl/zh/options.rpy": "SYNTHETIC new zh options\n".encode("utf-8"),
    }
    actions = [
        action_add(top + "game/zz_cn_font.rpy", "game/zz_cn_font.rpy", payload[top + "game/zz_cn_font.rpy"]),
        action_add(top + "game/fonts/NotoSansSC-Lucy-Regular.ttf", "game/fonts/NotoSansSC-Lucy-Regular.ttf", payload[top + "game/fonts/NotoSansSC-Lucy-Regular.ttf"]),
        action_replace(top + "game/tl/zh/options.rpy", "game/tl/zh/options.rpy", originals["game/tl/zh/options.rpy"], payload[top + "game/tl/zh/options.rpy"]),
        action_remove("game/tl/zh/options.rpyc", None, cache_of_source=True),
        action_remove("game/zz_cn_font.rpyc", None, cache_of_source=True),
        action_add(top + "game/fonts/NotoSansSC-Lucy-Bold.ttf", "game/fonts/NotoSansSC-Lucy-Bold.ttf", payload[top + "game/fonts/NotoSansSC-Lucy-Bold.ttf"]),
    ]
    manifest = _manifest(
        project="tales-of-maana",
        appid=2461990,
        platforms=["proton", "linux-native"],
        preconditions=[
            {"type": "file_contains", "path": "game/options.rpy", "substring": 'define config.version = "0.7-beta"'},
            {"type": "dir_exists", "path": "game/tl/zh"},
        ],
        actions=actions,
    )
    return _finish_fixture("tales-of-maana", 2461990, sb, manifest, payload)


BUILDERS = {
    "snowbot": build_snowbot,
    "asamu": build_asamu,
    "scheherazade": build_scheherazade,
    "tales-of-maana": build_tales,
}


def snapshot_tree(root: Path) -> dict[str, bytes]:
    """Return regular-file relative path → raw bytes; test-only tree snapshot."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def expected_installed(fixture: AClassFixture) -> dict[str, bytes]:
    expected = snapshot_tree(fixture.sb.game)
    for action in fixture.manifest["actions"]:
        op = action["op"]
        target = action["target"]
        if op in {"add_file", "replace_file"}:
            expected[target] = fixture.payload[action["source"]]
        elif op == "remove_if_exists":
            expected.pop(target, None)
        else:  # pragma: no cover - manifest parser guards this already
            raise AssertionError(f"unexpected action op: {op}")
    return expected
