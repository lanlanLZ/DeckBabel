"""Steam Deck 汉化补丁工具 Phase 1A offline CLI."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from core import __version__
from core.archive_zip import ArchiveReader
from core.classifier import inspect_archive, load_recipe_for_archive
from core.errors import CoreError, ManifestError, PlanError, SteamLibraryError
from core.manifest_v1 import Manifest
from core.state_store import StateStore
from core.steam_library import SteamGame, discover_steam_root, find_game
from core.tx_engine import TransactionEngine


def default_state_dir() -> Path:
    env = os.environ.get("DSH_STEAM_DECK_L10N_STATE_DIR") or os.environ.get("STEAM_DECK_L10N_STATE_DIR")
    if env:
        return Path(env).expanduser()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_STATE_HOME")
        if base:
            return Path(base) / "steam-deck-l10n"
        return Path.home() / ".local" / "state" / "steam-deck-l10n"
    return Path.home() / ".local" / "state" / "steam-deck-l10n"


def _add_common_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    p.add_argument("--state-dir", default=None, help="state/journal directory (default: user state dir)")
    p.add_argument("--backup-root", default=None, help="override backup root directory")


def _add_game_options(p: argparse.ArgumentParser, *, manifest_required: bool = True) -> None:
    p.add_argument("archive", help="patch .zip archive")
    p.add_argument("--manifest", default=None, help="external sd-patch.json (default: archive root sd-patch.json)")
    p.add_argument("--game-dir", default=None, help="explicit resolved game root directory")
    p.add_argument("--appid", type=int, default=None, help="Steam AppID (otherwise taken from manifest)")
    p.add_argument("--steam-root", default=None, help="Steam root; auto-detected if omitted")
    p.add_argument("--buildid", default=None, help="explicit game buildid for verification/status")
    p.add_argument("--allow-unknown-original", action="store_true", help="explicitly allow allow_unknown_original entries")


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="steam-deck-l10n", description="Steam Deck 汉化补丁 Phase 1A 离线文件事务工具")
    ap.add_argument("--version", action="version", version=f"steam-deck-l10n {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("inspect", help="安全只读检查 ZIP 与可选 recipe")
    p.add_argument("archive")
    p.add_argument("--manifest", default=None)
    p.add_argument("--json", action="store_true")
    p.add_argument("--max-files", type=int, default=None, help="override file-count limit (diagnostics/tests)")
    p.add_argument("--max-unpacked-bytes", type=int, default=None, help="override total uncompressed limit")

    p = sub.add_parser("dry-run", help="校验前置条件与哈希并输出计划，不写磁盘")
    _add_game_options(p)
    _add_common_options(p)

    p = sub.add_parser("apply", help="在确认后事务性应用 A 类补丁")
    _add_game_options(p)
    _add_common_options(p)
    p.add_argument("--stack", action="store_true", help="allow stacking a non-overlapping patch layer (e.g. FixPack on top of main pack)")
    p.add_argument("--yes", action="store_true", help="confirm apply non-interactively")

    p = sub.add_parser("status", help="显示安装状态、外部改动/更新检测或未完成事务")
    p.add_argument("--appid", type=int, default=None)
    p.add_argument("--game-dir", default=None)
    p.add_argument("--steam-root", default=None)
    p.add_argument("--buildid", default=None)
    _add_common_options(p)

    p = sub.add_parser("rollback", help="回滚唯一受管补丁并恢复原哈希")
    p.add_argument("--appid", type=int, required=True)
    _add_common_options(p)
    p.add_argument("--purge-backup", action="store_true", help="verified rollback 后删除本次事务备份")
    p.add_argument("--yes", action="store_true", help="confirm rollback non-interactively")

    p = sub.add_parser("recover", help="幂等恢复未完成事务（未提交回滚；已提交不动）")
    p.add_argument("--appid", type=int, default=None)
    _add_common_options(p)
    return ap


def _print_json(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _print_error(exc: Exception, as_json: bool) -> None:
    if as_json:
        code = getattr(exc, "code", "ERROR")
        _print_json({"ok": False, "error": {"code": code, "message": str(exc)}})
    else:
        print(f"ERROR [{getattr(exc, 'code', 'ERROR')}]: {exc}", file=sys.stderr)


def _resolve_game(args, manifest: Manifest | None) -> tuple[Path, str | None, SteamGame | None]:
    manifest_appid = manifest.appid if manifest is not None else None
    if getattr(args, "appid", None) is not None and manifest_appid is not None and args.appid != manifest_appid:
        raise PlanError(f"--appid {args.appid} differs from manifest appid {manifest_appid}")
    if args.game_dir:
        gd = Path(args.game_dir).expanduser()
        if not gd.is_dir():
            raise PlanError(f"--game-dir does not exist or is not a directory: {gd}")
        return gd.resolve(), args.buildid, None
    appid = args.appid if getattr(args, "appid", None) is not None else manifest_appid
    if appid is None:
        raise PlanError("provide --game-dir or --appid")
    root = discover_steam_root(args.steam_root)
    game = find_game(appid, root)
    return game.game_dir, args.buildid if args.buildid is not None else (game.buildid or None), game


def _backup_candidate(args, game: SteamGame | None, state_dir: Path) -> Path:
    if args.backup_root:
        return Path(args.backup_root).expanduser().resolve(strict=False)
    if game is not None:
        return (game.library_path / ".steam-deck-l10n-backups").resolve(strict=False)
    return (state_dir / "backups").resolve(strict=False)


def _choose_writable_backup_root(explicit: str | None, candidate: Path, state_dir: Path) -> Path:
    if explicit:
        p = Path(explicit).expanduser().resolve(strict=False)
        p.mkdir(parents=True, exist_ok=True)
        return p
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        if os.access(candidate, os.W_OK):
            return candidate
        raise PermissionError(f"no write access: {candidate}")
    except OSError:
        fallback = (state_dir / "backups").resolve(strict=False)
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def _confirm(args, prompt_text: str) -> bool:
    if getattr(args, "yes", False):
        return True
    # In --json mode stdout must stay machine-readable; automation must opt in
    # with --yes.  Never print an interactive prompt into the JSON stream.
    if not getattr(args, "json", False) and sys.stdin.isatty():
        try:
            ans = input(prompt_text + " [y/N] ").strip().lower()
        except EOFError:
            return False
        return ans in {"y", "yes", "是", "确认"}
    return False


def _print_plan(plan: dict) -> None:
    p = plan.get("patch", {})
    print(f"Recipe: {p.get('id')} {p.get('version')} / AppID {plan.get('appid')} / category {plan.get('category')}")
    print(f"Game dir: {plan.get('game_dir')}  buildid: {plan.get('game_buildid') or 'unknown'}")
    for a in plan["actions"]:
        print(f"  [{a['index']}] {a['mode']:<12} {a['op']:<16} {a['target']}  source={a.get('source')}")
        if a.get("original_sha256"):
            print(f"       original {a['original_sha256']}")
        if a.get("new_sha256"):
            print(f"       expected {a['new_sha256']}")
    sp = plan.get("space", {})
    print(f"Space check estimate: target_bytes={sp.get('target_bytes', 0)} backup_bytes={sp.get('backup_bytes', 0)} (x1.2 safety factor checked by apply)")
    for w in plan.get("warnings", []):
        print(f"WARNING: {w}")


def _cmd_inspect(args) -> int:
    opts = {}
    if getattr(args, "max_files", None) is not None:
        opts["max_files"] = args.max_files
    if getattr(args, "max_unpacked_bytes", None) is not None:
        opts["max_unpacked_bytes"] = args.max_unpacked_bytes
    report = inspect_archive(args.archive, args.manifest, reader_options=opts)
    if args.json:
        _print_json(report)
    else:
        print(f"Classification: {report.get('classification')}  supported={report.get('supported')}  ok={report.get('ok')}")
        if report.get("ok"):
            print(f"Archive: {report.get('archive')}")
            print(f"Entries: {report.get('entry_count')}  uncompressed: {report.get('total_uncompressed_bytes')} bytes")
            if report.get("raw_backslash_entries_normalized"):
                print(f"Note: normalized {report['raw_backslash_entries_normalized']} raw backslash entry name(s)")
            if report.get("detected_traits"):
                print("Detected traits: " + ", ".join(report["detected_traits"]))
            if report.get("reason"):
                print("Reason: " + report["reason"])
            if report.get("recipe"):
                print("Recipe: " + json.dumps(report["recipe"], ensure_ascii=False))
        else:
            err = report.get("error", {})
            print(f"Error [{err.get('code')}]: {err.get('message')}", file=sys.stderr)
    return 0 if report.get("ok") else 2


def _cmd_dry_run(args) -> int:
    state_dir = Path(args.state_dir).expanduser() if args.state_dir else default_state_dir()
    try:
        with ArchiveReader(args.archive) as reader:
            manifest, _ = load_recipe_for_archive(reader, args.manifest)
        game_dir, buildid, game = _resolve_game(args, manifest)
        engine = TransactionEngine(StateStore(state_dir))
        plan = engine.dry_run(manifest, args.archive, game_dir, buildid=buildid, allow_unknown_original=args.allow_unknown_original)
        plan["backup_root_candidate"] = str(_backup_candidate(args, game, state_dir))
        if args.json:
            _print_json(plan)
        else:
            _print_plan(plan)
            print("Dry-run only: no files were written.")
        return 0
    except CoreError as exc:
        _print_error(exc, args.json)
        return 2


def _cmd_apply(args) -> int:
    state_dir = Path(args.state_dir).expanduser() if args.state_dir else default_state_dir()
    try:
        with ArchiveReader(args.archive) as reader:
            manifest, _ = load_recipe_for_archive(reader, args.manifest)
        game_dir, buildid, game = _resolve_game(args, manifest)
        store = StateStore(state_dir)
        engine = TransactionEngine(store)
        plan = engine.dry_run(manifest, args.archive, game_dir, buildid=buildid, allow_unknown_original=args.allow_unknown_original)
        if not args.json:
            _print_plan(plan)
        if not _confirm(args, f"Apply {manifest.id} {manifest.version} to {game_dir}?"):
            raise PlanError("apply requires --yes (or interactive confirmation)", code="CONFIRMATION_REQUIRED")
        candidate = _backup_candidate(args, game, state_dir)
        backup_root = _choose_writable_backup_root(args.backup_root, candidate, state_dir)
        engine = TransactionEngine(StateStore(state_dir))
        result = engine.apply(
            manifest, args.archive, game_dir, backup_root, buildid=buildid,
            allow_unknown_original=args.allow_unknown_original,
            allow_stack=bool(getattr(args, "stack", False)),
        )
        if args.json:
            _print_json(result)
        else:
            print(f"Installed: AppID {result['appid']} patch {result['patch_id']} tx={result['tx_id']}")
            print(f"Backup dir: {result['backup_tx_dir']}")
        return 0
    except CoreError as exc:
        _print_error(exc, args.json)
        return 2
    except OSError as exc:
        if args.json:
            _print_json({"ok": False, "error": {"code": "OS_ERROR", "message": str(exc)},
                         "hint": "If a transaction was interrupted, run: recover"})
        else:
            print(f"OS_ERROR: {exc}. If a transaction was interrupted, run `recover`.", file=sys.stderr)
        return 1


def _cmd_status(args) -> int:
    state_dir = Path(args.state_dir).expanduser() if args.state_dir else default_state_dir()
    engine = TransactionEngine(StateStore(state_dir))
    try:
        if args.appid is None:
            states = []
            if state_dir.is_dir():
                store = StateStore(state_dir)
                for appid in sorted(int(p.stem) for p in store.states_dir.glob("*.json") if p.stem.isdigit()):
                    states.append(engine.status(appid, current_buildid=args.buildid))
                pending = store.pending_journals()
                result = {"ok": True, "states": states, "pending_transactions": [{"tx_id": t, "appid": e[0].get("appid")} for t, e in pending]}
            else:
                result = {"ok": True, "states": [], "pending_transactions": []}
            if args.json:
                _print_json(result)
            else:
                if not states and not result["pending_transactions"]:
                    print("No managed patches.")
                for st in states:
                    print(f"AppID {st['appid']}: {st['status']} patch={st.get('patch_id')} tx={st.get('tx_id')}")
                for p in result["pending_transactions"]:
                    print(f"Pending transaction: {p['tx_id']} AppID {p['appid']} (run recover)")
            return 0
        buildid = args.buildid
        if buildid is None and args.steam_root and not args.game_dir:
            try:
                buildid = find_game(args.appid, discover_steam_root(args.steam_root)).buildid
            except CoreError:
                buildid = None
        result = engine.status(args.appid, current_buildid=buildid)
        result["ok"] = True
        if args.json:
            _print_json(result)
        else:
            print(f"AppID {result['appid']}: {result['status']}")
            for k in ("patch_id", "patch_version", "game_dir", "original_buildid", "tx_id", "backup_tx_dir", "rolled_back_at"):
                if result.get(k) is not None:
                    print(f"  {k}: {result[k]}")
            if result.get("pending_transactions"):
                print("  pending: " + ", ".join(result["pending_transactions"]))
            if result.get("modified_targets"):
                print("  modified targets: " + ", ".join(result["modified_targets"]))
        return 0
    except CoreError as exc:
        _print_error(exc, args.json)
        return 2


def _cmd_rollback(args) -> int:
    state_dir = Path(args.state_dir).expanduser() if args.state_dir else default_state_dir()
    try:
        if not _confirm(args, f"Rollback AppID {args.appid}? This restores backed-up originals."):
            raise PlanError("rollback requires --yes (or interactive confirmation)", code="CONFIRMATION_REQUIRED")
        engine = TransactionEngine(StateStore(state_dir))
        result = engine.rollback(args.appid, purge_backup=args.purge_backup)
        if args.json:
            _print_json(result)
        else:
            print(f"Rolled back AppID {result['appid']} tx={result['tx_id']}" + (" (backup purged)" if result.get("backup_purged") else ""))
        return 0
    except CoreError as exc:
        _print_error(exc, args.json)
        return 2
    except OSError as exc:
        _print_error(exc, args.json)
        return 1


def _cmd_recover(args) -> int:
    state_dir = Path(args.state_dir).expanduser() if args.state_dir else default_state_dir()
    try:
        engine = TransactionEngine(StateStore(state_dir))
        results = engine.recover(appid=args.appid)
        out = {"ok": True, "recovered": results}
        if args.json:
            _print_json(out)
        elif not results:
            print("No pending transactions to recover.")
        else:
            for r in results:
                print(f"Recovered AppID {r['appid']} tx={r['tx_id']} -> {r['status']}")
        return 0
    except CoreError as exc:
        _print_error(exc, args.json)
        return 2


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    args = _build_parser().parse_args(argv)
    handlers = {
        "inspect": _cmd_inspect,
        "dry-run": _cmd_dry_run,
        "apply": _cmd_apply,
        "status": _cmd_status,
        "rollback": _cmd_rollback,
        "recover": _cmd_recover,
    }
    try:
        return handlers[args.command](args)
    except CoreError as exc:
        _print_error(exc, getattr(args, "json", False))
        return 2
    except OSError as exc:
        _print_error(exc, getattr(args, "json", False))
        return 1
