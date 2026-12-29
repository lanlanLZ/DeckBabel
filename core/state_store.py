"""Atomic state snapshots and append-only fsynced WAL journals."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .errors import InvalidStateError
from .fsutil import atomic_write_json, fsync_dir, write_all

_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,160}$")
TERMINAL_EVENTS = {"TX_COMMIT", "ROLLBACK_DONE"}


def _validated_appid(appid: object) -> int:
    if isinstance(appid, bool):
        raise InvalidStateError(f"invalid appid: {appid!r}")
    if isinstance(appid, int):
        value = appid
    elif isinstance(appid, str) and appid.isascii() and appid.isdigit():
        value = int(appid)
    else:
        raise InvalidStateError(f"invalid appid: {appid!r}")
    if value <= 0:
        raise InvalidStateError(f"invalid appid: {appid!r}")
    return value


class StateStore:
    def __init__(self, root: str | os.PathLike[str]):
        self.root = Path(root).expanduser()
        self.states_dir = self.root / "states"
        self.journal_dir = self.root / "journal"

    def _ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.states_dir.mkdir(parents=True, exist_ok=True)
        self.journal_dir.mkdir(parents=True, exist_ok=True)

    def state_path(self, appid: int) -> Path:
        return self.states_dir / f"{_validated_appid(appid)}.json"

    def journal_path(self, tx_id: str) -> Path:
        if not _SAFE_ID.fullmatch(tx_id):
            raise InvalidStateError(f"unsafe transaction id: {tx_id!r}")
        return self.journal_dir / f"{tx_id}.jsonl"

    def load_state(self, appid: int) -> dict | None:
        path = self.state_path(appid)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise InvalidStateError(f"cannot read state {path}: {exc}") from exc

    def save_state(self, appid: int, state: dict) -> None:
        self._ensure()
        atomic_write_json(self.state_path(appid), state)

    def append(self, tx_id: str, event: dict) -> None:
        self._ensure()
        path = self.journal_path(tx_id)
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
        fd = os.open(path, flags, 0o600)
        try:
            write_all(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        fsync_dir(self.journal_dir)

    def read_journal(self, tx_id: str) -> list[dict]:
        path = self.journal_path(tx_id)
        if not path.is_file():
            raise InvalidStateError(f"journal not found: {path}")
        return read_journal_file(path)

    def journal_ids(self) -> list[str]:
        if not self.journal_dir.is_dir():
            return []
        return sorted(p.stem for p in self.journal_dir.glob("*.jsonl") if p.is_file())

    def pending_journals(self) -> list[tuple[str, list[dict]]]:
        out = []
        for tx_id in self.journal_ids():
            try:
                events = self.read_journal(tx_id)
            except InvalidStateError:
                raise
            if not events:
                continue
            kinds = {e.get("event") for e in events}
            if kinds & TERMINAL_EVENTS:
                continue
            out.append((tx_id, events))
        return out

    def pending_for_app(self, appid: int) -> list[tuple[str, list[dict]]]:
        wanted = _validated_appid(appid)
        return [
            (tx_id, events)
            for tx_id, events in self.pending_journals()
            if _validated_appid(events[0].get("appid")) == wanted
        ]


def read_journal_file(path: Path) -> list[dict]:
    """Read line-delimited events; ignore only an incomplete trailing line."""

    try:
        raw_data = path.read_bytes()
    except OSError as exc:
        raise InvalidStateError(f"cannot read journal {path}: {exc}") from exc
    # Only LF is a record terminator. Everything after the last LF (or the
    # whole file when it has none) is the one allowed incomplete/torn record.
    raw_lines = raw_data.split(b"\n")[:-1]
    events: list[dict] = []
    for idx, raw in enumerate(raw_lines):
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise InvalidStateError(f"corrupt journal line {idx + 1} in {path}: {exc}") from exc
        if not isinstance(obj, dict) or not isinstance(obj.get("event"), str):
            raise InvalidStateError(f"invalid journal record at line {idx + 1} in {path}")
        events.append(obj)
    return events
