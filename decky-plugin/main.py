"""Decky Loader v4 thin async wrapper for DeckBabel (Phase 1B, rootless).

All business logic lives in `backend/` (pure Python 3.10+ stdlib) and `core/`.
This file only binds Decky Loader runtime/settings/log directories, exposes
uniform `{ ok, data, error }` RPC envelopes, and delegates heavy work via
`asyncio.to_thread` so the Decky event loop is never blocked.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

# Ensure bundled `core/` and `backend/` are importable under Decky Loader.
_PLUGIN_DIR = Path(__file__).resolve().parent
_PY_MODULES_DIR = _PLUGIN_DIR / "py_modules"
for _candidate in (_PLUGIN_DIR, _PY_MODULES_DIR):
    _s = str(_candidate)
    if _candidate.is_dir() and _s not in sys.path:
        sys.path.insert(0, _s)

import decky  # type: ignore  # Provided at runtime by Decky Loader v4.

from backend.service import DeckBabelService
from core.errors import CoreError


def _ok(data: Any) -> dict[str, Any]:
    return {"ok": True, "data": data}


def _err(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, CoreError):
        return {"ok": False, "error": {"code": exc.code, "message": str(exc)}}
    if isinstance(exc, ValueError):
        return {"ok": False, "error": {"code": "INVALID_ARGUMENT", "message": str(exc)}}
    if isinstance(exc, OSError):
        return {"ok": False, "error": {"code": "OS_ERROR", "message": str(exc)}}
    return {"ok": False, "error": {"code": "INTERNAL_ERROR", "message": "internal backend error"}}


def _locate_bundled_recipes() -> Path | None:
    for p in (
        _PLUGIN_DIR / "recipes" / "a-class",
        _PLUGIN_DIR.parent / "recipes" / "a-class",
    ):
        if p.is_dir():
            return p
    return None


class Plugin:
    def __init__(self) -> None:
        self._service: DeckBabelService | None = None

    def _svc(self) -> DeckBabelService:
        if self._service is None:
            runtime_dir = Path(decky.DECKY_PLUGIN_RUNTIME_DIR)
            settings_dir = Path(decky.DECKY_PLUGIN_SETTINGS_DIR)
            self._service = DeckBabelService(
                runtime_dir,
                settings_dir,
                bundled_recipes_dir=_locate_bundled_recipes(),
                logger=lambda msg: decky.logger.info(msg),
            )
        return self._service

    async def _main(self) -> None:
        self._svc()
        decky.logger.info("DeckBabel Phase 1B backend initialized (rootless).")

    async def _unload(self) -> None:
        if self._service is not None:
            await asyncio.to_thread(self._service.shutdown)
        decky.logger.info("DeckBabel Phase 1B backend unloaded.")

    async def _uninstall(self) -> None:
        if self._service is not None:
            await asyncio.to_thread(self._service.shutdown)
        decky.logger.info("DeckBabel Phase 1B backend uninstalling.")

    async def _migration(self) -> None:
        return None

    async def _call(self, fn, *args, **kwargs) -> dict[str, Any]:
        try:
            data = await asyncio.to_thread(fn, *args, **kwargs)
            return _ok(data)
        except Exception as exc:
            decky.logger.warning(f"RPC error ({type(exc).__name__}): {exc}")
            return _err(exc)

    # ------------------------------------------------------------ RPC methods
    # Note: `@decky/api` v4 `callable` passes arguments positionally.
    async def get_overview(self) -> dict[str, Any]:
        return await self._call(self._svc().get_overview)

    async def list_lan_interfaces(self) -> dict[str, Any]:
        return await self._call(self._svc().list_lan_interfaces)

    async def start_lan_upload(
        self,
        ip: str,
        ttl_sec: int | None = None,
        single_use: bool | None = None,
        expect_manifest: bool = False,
    ) -> dict[str, Any]:
        return await self._call(
            self._svc().start_lan_upload,
            ip,
            ttl_sec=ttl_sec,
            single_use=single_use,
            expect_manifest=expect_manifest,
        )

    async def stop_lan_upload(self) -> dict[str, Any]:
        return await self._call(self._svc().stop_lan_upload)

    async def get_upload_status(self) -> dict[str, Any]:
        return await self._call(self._svc().get_upload_status)

    async def list_inbox(self) -> dict[str, Any]:
        return await self._call(self._svc().list_inbox)

    async def delete_inbox_item(self, item_id: str) -> dict[str, Any]:
        return await self._call(self._svc().delete_inbox_item, item_id)

    async def clear_inbox(self) -> dict[str, Any]:
        return await self._call(self._svc().clear_inbox)

    async def list_downloads(self) -> dict[str, Any]:
        return await self._call(self._svc().list_downloads)

    async def import_download(self, filename: str) -> dict[str, Any]:
        return await self._call(self._svc().import_download, filename)

    async def preview_apply(self, inbox_id: str, recipe_id: str | None = None) -> dict[str, Any]:
        return await self._call(self._svc().preview_apply, inbox_id, recipe_id)

    async def confirm_apply(
        self,
        inbox_id: str,
        recipe_id: str | None,
        confirm_token: str,
    ) -> dict[str, Any]:
        return await self._call(self._svc().confirm_apply, inbox_id, recipe_id, confirm_token)

    async def rollback_game(self, appid: int, purge_backup: bool = False) -> dict[str, Any]:
        return await self._call(self._svc().rollback_game, int(appid), purge_backup=bool(purge_backup))

    async def purge_game_backup(self, appid: int) -> dict[str, Any]:
        return await self._call(self._svc().purge_game_backup, int(appid))

    async def recover_all(self, appid: int | None = None) -> dict[str, Any]:
        return await self._call(self._svc().recover_all, int(appid) if appid is not None else None)

    async def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        return await self._call(self._svc().update_settings, patch)
