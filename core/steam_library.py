"""Read-only Steam library discovery (libraryfolders.vdf + appmanifest_<appid>.acf)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .errors import PathSecurityError, SteamLibraryError
from .path_guard import validate_relpath


@dataclass(frozen=True)
class SteamGame:
    appid: int
    name: str
    buildid: str
    installdir: str
    game_dir: Path
    library_path: Path
    manifest_path: Path


def _tokenize_vdf(text: str):
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n\ufeff":
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i + 2)
            i = n if j < 0 else j + 1
            continue
        if c in "{}":
            tokens.append(c)
            i += 1
            continue
        if c == '"':
            i += 1
            buf = []
            closed = False
            while i < n:
                ch = text[i]
                if ch == '"':
                    i += 1
                    closed = True
                    break
                if ch == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    mapping = {"n": "\n", "t": "\t", "\\": "\\", '"': '"'}
                    if nxt in mapping:
                        buf.append(mapping[nxt])
                        i += 2
                        continue
                buf.append(ch)
                i += 1
            if not closed:
                raise SteamLibraryError("unterminated quoted string in VDF")
            tokens.append("".join(buf))
            continue
        j = i
        while j < n and text[j] not in " \t\r\n{}\"" and not (text[j] == "/" and j + 1 < n and text[j + 1] == "/"):
            j += 1
        if j == i:
            raise SteamLibraryError(f"unexpected VDF character at offset {i}")
        tokens.append(text[i:j])
        i = j
    return tokens


def parse_vdf(text: str) -> dict:
    tokens = _tokenize_vdf(text)
    pos = 0

    def parse_object(stop_on_brace: bool) -> dict:
        nonlocal pos
        out: dict = {}
        while pos < len(tokens):
            tok = tokens[pos]
            if tok == "}":
                if not stop_on_brace:
                    raise SteamLibraryError("unexpected '}' in VDF")
                pos += 1
                return out
            if tok == "{":
                raise SteamLibraryError("unexpected '{' where key expected in VDF")
            key = tok
            pos += 1
            if pos >= len(tokens):
                raise SteamLibraryError("missing VDF value")
            if tokens[pos] == "{":
                pos += 1
                value = parse_object(True)
            elif tokens[pos] == "}":
                raise SteamLibraryError("missing VDF value before '}'")
            else:
                value = tokens[pos]
                pos += 1
            if key in out:
                # Steam sometimes repeats numeric keys in odd files; last value wins for leaf values.
                if not isinstance(out[key], dict) or not isinstance(value, dict):
                    out[key] = value
                else:
                    out[key].update(value)
            else:
                out[key] = value
        if stop_on_brace:
            raise SteamLibraryError("unterminated VDF object")
        return out

    result = parse_object(False)
    return result


def discover_steam_root(explicit: str | os.PathLike[str] | None = None) -> Path:
    if explicit:
        p = Path(explicit).expanduser()
        if p.is_dir():
            return p.resolve()
        raise SteamLibraryError(f"Steam root does not exist: {p}")
    env = os.environ.get("STEAM_ROOT")
    if env and Path(env).expanduser().is_dir():
        return Path(env).expanduser().resolve()
    candidates: list[Path] = []
    if os.name == "nt":
        try:
            import winreg  # type: ignore

            for hive, key in (
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
            ):
                try:
                    with winreg.OpenKey(hive, key) as k:
                        value, _ = winreg.QueryValueEx(k, "SteamPath")
                        candidates.append(Path(value))
                except OSError:
                    pass
        except ImportError:
            pass
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
            if base:
                candidates.append(Path(base) / "Steam")
    else:
        home = Path.home()
        candidates.extend([
            home / ".steam" / "steam",
            home / ".local" / "share" / "Steam",
            home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
        ])
    for p in candidates:
        try:
            if p.is_dir():
                return p.resolve()
        except OSError:
            continue
    raise SteamLibraryError("cannot locate Steam root; pass --steam-root or set STEAM_ROOT")


def read_library_folders(steam_root: str | os.PathLike[str]) -> list[Path]:
    root = Path(steam_root).expanduser().resolve()
    vdf_path = root / "steamapps" / "libraryfolders.vdf"
    paths: list[Path] = [root]
    if vdf_path.is_file():
        try:
            text = vdf_path.read_text(encoding="utf-8-sig", errors="replace")
            data = parse_vdf(text)
        except OSError as exc:
            raise SteamLibraryError(f"cannot read {vdf_path}: {exc}") from exc
        # Key casing varies between Steam versions/tools ("libraryfolders" vs
        # "LibraryFolders"); VDF keys are otherwise case-sensitive here.
        lf = next((v for k, v in data.items() if k.casefold() == "libraryfolders"), data)
        if not isinstance(lf, dict):
            raise SteamLibraryError("invalid libraryfolders.vdf structure")
        for key, value in lf.items():
            if isinstance(value, dict):
                raw_path = value.get("path")
                if isinstance(raw_path, str) and raw_path.strip():
                    paths.append(Path(raw_path))
            elif isinstance(value, str) and value.strip() and key.isdigit():
                paths.append(Path(value))
    # Deduplicate while preserving order; don't require every folder to currently exist.
    out: list[Path] = []
    seen: set[str] = set()
    for p in paths:
        try:
            rp = p.expanduser().resolve()
        except OSError:
            rp = p.expanduser()
        key = os.path.normcase(str(rp))
        if key not in seen:
            seen.add(key)
            out.append(rp)
    return out


def find_game(appid: int, steam_root: str | os.PathLike[str]) -> SteamGame:
    if isinstance(appid, bool) or not isinstance(appid, int) or appid <= 0:
        raise SteamLibraryError("appid must be a positive integer")
    checked = []
    for lib in read_library_folders(steam_root):
        acf = lib / "steamapps" / f"appmanifest_{appid}.acf"
        checked.append(str(acf))
        if not acf.is_file():
            continue
        try:
            data = parse_vdf(acf.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError as exc:
            raise SteamLibraryError(f"cannot read {acf}: {exc}") from exc
        state = data.get("AppState")
        if not isinstance(state, dict):
            raise SteamLibraryError(f"invalid AppState in {acf}")
        if str(state.get("appid", "")) != str(appid):
            raise SteamLibraryError(f"AppID mismatch in {acf}")
        installdir = state.get("installdir")
        try:
            installdir = validate_relpath(installdir, field="installdir")
        except PathSecurityError as exc:
            raise SteamLibraryError(f"unsafe installdir in {acf}: {exc}") from exc
        if "/" in installdir:
            raise SteamLibraryError(f"installdir must be one directory name: {installdir!r}")
        game_dir = lib / "steamapps" / "common" / installdir
        if not game_dir.is_dir():
            raise SteamLibraryError(f"game install directory does not exist: {game_dir}")
        return SteamGame(
            appid=appid,
            name=str(state.get("name", "")),
            buildid=str(state.get("buildid", "")),
            installdir=installdir,
            game_dir=game_dir,
            library_path=lib,
            manifest_path=acf,
        )
    raise SteamLibraryError(f"AppID {appid} was not found in Steam libraries (checked {len(checked)} manifests)")
