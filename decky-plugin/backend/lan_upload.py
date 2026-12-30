"""Minimal, hardened, single-session LAN upload HTTP server (RFC-0002 §4).

Security invariants:
- Binds strictly to one validated IPv4 interface IP + ephemeral port (never 0.0.0.0).
- 256-bit URL token verified with hmac.compare_digest; token is never logged.
- Strict Host header pinning (exact "{ip}:{port}"), no CORS, Origin/Sec-Fetch-Site checks.
- Bounded concurrent TCP connections (<= 6) and single-writer PUT lock (409 on overlap).
- Custom bounded HTTP header reader (<= 8 KiB total, <= 32 lines, 15s deadline).
- Raw PUT streaming with mandatory unique Content-Length, no chunked encoding, 64 KiB chunks.
- Expect: 100-continue answered only after every auth/limit/space/lock check passes.
- /favicon.ico and /apple-touch-icon*.png return empty 404 without consuming lockout budget;
  other invalid paths/tokens use a cumulative lockout counter (10 -> auto-close).
- Active socket tracking + cancel_event + commit-time lock double-check on stop/suspend/lockout.
- CLOCK_BOOTTIME suspend detection on Linux + wall/monotonic drift fallback on other OSes.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from core.classifier import MAX_MANIFEST_BYTES, inspect_archive
from core.errors import CoreError
from core.fsutil import fsync_dir
from core.manifest_v1 import parse_manifest

from .net_interfaces import LanInterface, validate_bind_ip
from .qr_svg import render_qr_data_uri

DEFAULT_MAX_PATCH_BYTES = 512 * 1024 * 1024  # 512 MiB
HARD_MAX_PATCH_BYTES = 1024 * 1024 * 1024    # 1 GiB
DEFAULT_INBOX_QUOTA_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
MIN_FREE_BYTES_RESERVE = 64 * 1024 * 1024    # 64 MiB

DEFAULT_TTL_SEC = 300
MIN_TTL_SEC = 30
MAX_TTL_SEC = 900

MAX_CONCURRENT_CONNS = 6
MAX_HEADER_BYTES = 8192
MAX_HEADER_LINES = 32
SOCKET_IDLE_TIMEOUT_SEC = 15.0
MIN_UPLOAD_DEADLINE_SEC = 180.0
MAX_UPLOAD_DEADLINE_SEC = 600.0
STREAM_CHUNK_BYTES = 64 * 1024

MAX_INVALID_REQUESTS = 10
MAX_BAD_UPLOADS = 5
MAX_PIN_ATTEMPTS = 5
MAX_PAIR_BODY_BYTES = 128
SUSPEND_DRIFT_BOOTTIME_SEC = 3.0
SUSPEND_DRIFT_WALL_SEC = 5.0

_QUIET_404_PATHS = frozenset({
    "/favicon.ico",
    "/apple-touch-icon.png",
    "/apple-touch-icon-precomposed.png",
})

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f\\/:*?\"<>|]+")
_DECIMAL_RE = re.compile(r"^[0-9]{1,12}$")
_ROUTE_PAGE_RE = re.compile(r"^/u/([A-Za-z0-9_-]{43})$")
_ROUTE_UPLOAD_RE = re.compile(r"^/u/([A-Za-z0-9_-]{43})/upload$")
_PIN_DIGITS_RE = re.compile(r"^[0-9]{6}$")
_DANGEROUS_TRAITS = frozenset({
    "binary_patch_payload",
    "managed_or_runtime_payload",
    "native_executable_payload",
})


def _read_boottime() -> float | None:
    if hasattr(time, "CLOCK_BOOTTIME"):
        try:
            return time.clock_gettime(time.CLOCK_BOOTTIME)
        except OSError:
            return None
    return None


def sanitize_display_name(raw: str | None, *, fallback: str) -> str:
    if not raw:
        return fallback
    cleaned = _CTRL_RE.sub("_", raw).replace("..", "_").strip().strip(".")
    if not cleaned:
        return fallback
    return cleaned[:120]


def _format_pin(pin: str) -> str:
    return f"{pin[:3]} {pin[3:]}"


def _build_pair_html(*, nonce: str) -> bytes:
    """Minimal dark-mode PIN pairing page for direct PC browser access."""
    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer">
<link rel="icon" href="data:,">
<title>DeckBabel 配对上传</title>
<style>
:root{{color-scheme:dark;}}
body{{margin:0;padding:32px 16px;font-family:system-ui,-apple-system,sans-serif;background:#17191c;color:#e8eaed;}}
.card{{max-width:380px;margin:0 auto;padding:24px;border:1px solid #30343b;border-radius:12px;background:#202328;}}
h1{{margin:0 0 8px;font-size:20px;}}
p.note{{margin:0 0 18px;font-size:13px;color:#9aa0a6;line-height:1.5;}}
input{{width:100%;box-sizing:border-box;padding:12px;font-size:24px;letter-spacing:6px;text-align:center;font-family:ui-monospace,monospace;border:1px solid #4a505a;border-radius:8px;background:#17191c;color:#e8eaed;}}
button{{margin-top:14px;width:100%;padding:12px;border:0;border-radius:8px;background:#3186ff;color:#fff;font-size:15px;font-weight:600;cursor:pointer;}}
button:disabled{{opacity:.5;cursor:not-allowed;}}
#status{{margin-top:12px;font-size:13px;color:#f28b82;min-height:18px;}}
</style>
</head>
<body>
<div class="card">
  <h1>DeckBabel 电脑直传配对</h1>
  <p class="note">请输入 Steam Deck 上显示的 6 位一次性配对码（输错 5 次会自动关闭本次上传会话）。</p>
  <input id="pin" type="text" inputmode="numeric" maxlength="7" placeholder="000 000" autocomplete="off" autofocus>
  <button id="goBtn" type="button">进入上传页</button>
  <div id="status"></div>
</div>
<script nonce="{nonce}">
(function(){{
  const pinEl = document.getElementById("pin");
  const btn = document.getElementById("goBtn");
  const statusEl = document.getElementById("status");
  async function submit(){{
    const digits = (pinEl.value || "").replace(/[\\s-]+/g, "");
    if(!/^[0-9]{{6}}$/.test(digits)){{
      statusEl.textContent = "请输入 6 位数字配对码。";
      return;
    }}
    btn.disabled = true;
    statusEl.textContent = "";
    try {{
      const res = await fetch("/pair", {{
        method: "POST",
        headers: {{"Content-Type": "application/json"}},
        body: JSON.stringify({{pin: digits}}),
      }});
      const data = await res.json().catch(function(){{ return {{}}; }});
      if(res.ok && data.ok && data.redirect){{
        window.location.assign(data.redirect);
        return;
      }}
      statusEl.textContent = (data.error && data.error.message) ? data.error.message : ("配对失败 (HTTP " + res.status + ")");
    }} catch(_e) {{
      statusEl.textContent = "连接已断开或会话已关闭。";
    }} finally {{
      btn.disabled = false;
    }}
  }}
  btn.addEventListener("click", submit);
  pinEl.addEventListener("keydown", function(ev){{
    if(ev.key === "Enter") submit();
  }});
}})();
</script>
</body>
</html>
"""
    return html.encode("utf-8")


def _build_uploader_html(token: str, *, nonce: str, expect_manifest: bool, max_patch_mb: int) -> bytes:
    """Minimal XSS-safe single-page uploader (uses textContent only, CSP nonce, XHR progress & cancel)."""
    expect_js = "true" if expect_manifest else "false"
    token_json = json.dumps(token)
    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer">
<link rel="icon" href="data:,">
<title>DeckBabel 局域网传包</title>
<style>
:root{{color-scheme:dark;}}
body{{margin:0;padding:24px;font-family:system-ui,-apple-system,sans-serif;background:#17191c;color:#e8eaed;}}
.card{{max-width:460px;margin:0 auto;padding:20px;border:1px solid #30343b;border-radius:12px;background:#202328;}}
h1{{margin:0 0 8px;font-size:20px;}}
p.note{{margin:0 0 16px;font-size:13px;color:#9aa0a6;line-height:1.5;}}
label{{display:block;font-size:14px;margin:12px 0 6px;}}
input[type=file]{{width:100%;box-sizing:border-box;padding:10px;border:1px dashed #4a505a;border-radius:8px;background:#17191c;color:#e8eaed;}}
button{{margin-top:14px;width:100%;padding:12px;border:0;border-radius:8px;background:#3186ff;color:#fff;font-size:15px;font-weight:600;cursor:pointer;}}
button.sec{{background:#3c4043;margin-top:8px;}}
button:disabled{{opacity:.5;cursor:not-allowed;}}
progress{{width:100%;height:12px;margin-top:12px;}}
#status{{margin-top:12px;font-size:13px;white-space:pre-wrap;line-height:1.5;}}
.ok{{color:#6dd58c;}}
.err{{color:#f28b82;}}
</style>
</head>
<body>
<div class="card">
  <h1>DeckBabel 局域网传包</h1>
  <p class="note">文件仅写入待检收件箱，不会自动安装到游戏目录。请确认仅在受信任的局域网使用。</p>
  <label for="patchFile">补丁压缩包（.zip，最大 {max_patch_mb} MiB）</label>
  <input id="patchFile" type="file" accept=".zip,application/zip">
  <div id="manifestBox" style="display:{'block' if expect_manifest else 'none'}">
    <label for="manifestFile">外部配方（.sd-patch.json，最大 2 MiB，可选）</label>
    <input id="manifestFile" type="file" accept=".json,application/json">
  </div>
  <button id="sendBtn" type="button">上传到 Steam Deck</button>
  <button id="cancelBtn" class="sec" type="button" style="display:none">取消上传</button>
  <progress id="bar" value="0" max="100" style="display:none"></progress>
  <div id="status"></div>
</div>
<script nonce="{nonce}">
(function(){{
  const TOKEN = {token_json};
  const EXPECT_MANIFEST = {expect_js};
  const patchEl = document.getElementById("patchFile");
  const manifestEl = document.getElementById("manifestFile");
  const sendBtn = document.getElementById("sendBtn");
  const cancelBtn = document.getElementById("cancelBtn");
  const bar = document.getElementById("bar");
  const statusEl = document.getElementById("status");
  let currentXhr = null;
  function setStatus(msg, cls){{
    statusEl.className = cls || "";
    statusEl.textContent = msg;
  }}
  function uploadOne(kind, file){{
    return new Promise(function(resolve, reject){{
      const url = "/u/" + encodeURIComponent(TOKEN) + "/upload?kind=" + encodeURIComponent(kind) + "&name=" + encodeURIComponent(file.name || kind);
      const xhr = new XMLHttpRequest();
      currentXhr = xhr;
      xhr.open("PUT", url, true);
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.upload.onprogress = function(ev){{
        if(ev.lengthComputable){{
          bar.value = Math.round((ev.loaded / ev.total) * 100);
        }}
      }};
      xhr.onload = function(){{
        currentXhr = null;
        let data = null;
        try {{ data = JSON.parse(xhr.responseText || "{{}}"); }} catch(_e) {{}}
        if(xhr.status >= 200 && xhr.status < 300 && data && data.ok){{
          resolve(data);
        }} else {{
          const msg = (data && data.error && data.error.message) ? data.error.message : ("HTTP " + xhr.status);
          reject(new Error(msg));
        }}
      }};
      xhr.onerror = function(){{ currentXhr = null; reject(new Error("网络中断或会话已关闭")); }};
      xhr.onabort = function(){{ currentXhr = null; reject(new Error("已取消上传")); }};
      xhr.send(file);
    }});
  }}
  cancelBtn.addEventListener("click", function(){{
    if(currentXhr) currentXhr.abort();
  }});
  sendBtn.addEventListener("click", async function(){{
    const patchFile = patchEl.files && patchEl.files[0];
    const manifestFile = manifestEl.files && manifestEl.files[0];
    if(!patchFile && !manifestFile){{
      setStatus("请至少选择一个文件。", "err");
      return;
    }}
    sendBtn.disabled = true;
    cancelBtn.style.display = "block";
    bar.style.display = "block";
    bar.value = 0;
    try {{
      const notes = [];
      if(manifestFile){{
        setStatus("正在上传配方: " + manifestFile.name);
        await uploadOne("manifest", manifestFile);
        notes.push("配方已接收并通过校验");
      }}
      if(patchFile){{
        setStatus("正在上传补丁包: " + patchFile.name);
        const res = await uploadOne("patch", patchFile);
        const cls = res.classification || "unknown";
        notes.push("补丁包已接收（分类: " + cls + "）");
      }}
      if(EXPECT_MANIFEST && !manifestFile){{
        notes.push("当前仍等待外部配方文件上传");
      }}
      setStatus(notes.join("\\n") + "\\n请在 Steam Deck 上查看预览并确认。", "ok");
    }} catch(err) {{
      setStatus("上传失败: " + (err && err.message ? err.message : String(err)), "err");
    }} finally {{
      sendBtn.disabled = false;
      cancelBtn.style.display = "none";
    }}
  }});
}})();
</script>
</body>
</html>
"""
    return html.encode("utf-8")


class _BoundedHeaderError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class _HeaderReader:
    """Reads HTTP/1.x request line + headers with strict byte, line, and timeout caps."""

    def __init__(self, conn: socket.socket, *, deadline: float, max_bytes: int = MAX_HEADER_BYTES, max_lines: int = MAX_HEADER_LINES):
        self.conn = conn
        self.deadline = deadline
        self.max_bytes = max_bytes
        self.max_lines = max_lines
        self._buf = bytearray()
        self._total_read = 0

    def _read_more(self) -> bool:
        rem = self.deadline - time.monotonic()
        if rem <= 0:
            raise _BoundedHeaderError(408, "HEADER_TIMEOUT", "header read timeout")
        self.conn.settimeout(min(rem, SOCKET_IDLE_TIMEOUT_SEC))
        try:
            chunk = self.conn.recv(4096)
        except socket.timeout as exc:
            raise _BoundedHeaderError(408, "HEADER_TIMEOUT", "header read timeout") from exc
        if not chunk:
            return False
        self._total_read += len(chunk)
        if self._total_read > self.max_bytes + 4096:
            raise _BoundedHeaderError(431, "HEADERS_TOO_LARGE", "headers exceed limit")
        self._buf.extend(chunk)
        return True

    def read_request(self) -> tuple[str, str, str, list[tuple[str, str]], bytes]:
        """Return (method, target, version, raw_headers_list, leftover_body_bytes)."""
        marker = b"\r\n\r\n"
        while True:
            idx = self._buf.find(marker)
            if idx != -1:
                header_bytes = bytes(self._buf[:idx])
                leftover = bytes(self._buf[idx + 4:])
                break
            if len(self._buf) > self.max_bytes:
                raise _BoundedHeaderError(431, "HEADERS_TOO_LARGE", "headers exceed 8 KiB limit")
            if not self._read_more():
                raise _BoundedHeaderError(400, "INCOMPLETE_REQUEST", "incomplete HTTP request")

        if len(header_bytes) > self.max_bytes:
            raise _BoundedHeaderError(431, "HEADERS_TOO_LARGE", "headers exceed 8 KiB limit")
        try:
            text = header_bytes.decode("iso-8859-1")
        except UnicodeDecodeError as exc:
            raise _BoundedHeaderError(400, "BAD_ENCODING", "invalid header encoding") from exc
        lines = text.split("\r\n")
        if not lines or len(lines) - 1 > self.max_lines:
            raise _BoundedHeaderError(431, "TOO_MANY_HEADERS", "too many header lines")
        parts = lines[0].split(" ")
        if len(parts) != 3:
            raise _BoundedHeaderError(400, "BAD_REQUEST_LINE", "malformed request line")
        method, target, version = parts
        if not version.startswith("HTTP/1."):
            raise _BoundedHeaderError(505, "HTTP_VERSION", "unsupported HTTP version")
        headers: list[tuple[str, str]] = []
        for raw_line in lines[1:]:
            if not raw_line or ":" not in raw_line or raw_line[0] in " \t":
                raise _BoundedHeaderError(400, "BAD_HEADER", "malformed header line")
            key, val = raw_line.split(":", 1)
            key = key.strip()
            if not key or any(c <= " " or c >= "\x7f" for c in key):
                raise _BoundedHeaderError(400, "BAD_HEADER", "invalid header name")
            headers.append((key.lower(), val.strip()))
        return method, target, version, headers, leftover


@dataclass
class UploadedFileRecord:
    upload_id: str
    session_id: str
    kind: str  # "patch" | "manifest"
    display_name: str
    stored_path: Path
    size: int
    sha256: str
    inspect_report: dict | None = None
    manifest_summary: dict | None = None


@dataclass
class UploadSessionState:
    session_id: str
    ip: str
    interface_name: str
    port: int
    ttl_sec: int
    single_use: bool
    expect_manifest: bool
    warning: str | None
    started_wall: float
    started_mono: float
    started_boottime: float | None
    last_wall: float
    last_mono: float
    last_boottime: float | None
    _token: str = field(repr=False)
    _pin: str = field(repr=False)
    active: bool = True
    closed_reason: str | None = None
    invalid_count: int = 0
    bad_upload_count: int = 0
    pin_fail_count: int = 0
    patch_received: bool = False
    manifest_received: bool = False
    active_upload: bool = False
    received_files: list[str] = field(default_factory=list)


class LanUploadServer:
    """Single-session, hardened LAN upload HTTP server with zero external deps."""

    def __init__(
        self,
        inbox_dir: str | os.PathLike[str],
        *,
        on_file_received: Callable[[UploadedFileRecord], None],
        get_inbox_bytes: Callable[[], int] = lambda: 0,
        max_patch_bytes: int = DEFAULT_MAX_PATCH_BYTES,
        inbox_quota_bytes: int = DEFAULT_INBOX_QUOTA_BYTES,
        allow_loopback_for_test: bool = False,
        clock_wall: Callable[[], float] = time.time,
        clock_mono: Callable[[], float] = time.monotonic,
        clock_boottime: Callable[[], float | None] = _read_boottime,
        on_event: Callable[[str], None] | None = None,
    ):
        self.inbox_dir = Path(inbox_dir)
        self.tmp_dir = self.inbox_dir / ".tmp"
        self.on_file_received = on_file_received
        self.get_inbox_bytes = get_inbox_bytes
        self.max_patch_bytes = min(max(int(max_patch_bytes), 1024), HARD_MAX_PATCH_BYTES)
        self.inbox_quota_bytes = int(inbox_quota_bytes)
        self.allow_loopback_for_test = bool(allow_loopback_for_test)
        self._clock_wall = clock_wall
        self._clock_mono = clock_mono
        self._clock_boottime = clock_boottime
        self._on_event = on_event or (lambda _msg: None)

        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._conn_sem = threading.BoundedSemaphore(MAX_CONCURRENT_CONNS)
        self._session: UploadSessionState | None = None
        self._server_sock: socket.socket | None = None
        self._cancel_event = threading.Event()
        self._active_sockets: set[socket.socket] = set()
        self._accept_thread: threading.Thread | None = None
        self._watchdog_thread: threading.Thread | None = None
        self._bound_host_port: str = ""

    def _ensure_dirs(self) -> None:
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        if self.tmp_dir.is_symlink():
            raise RuntimeError("inbox .tmp directory must not be a symlink")
        self.tmp_dir.mkdir(parents=True, exist_ok=True)

    def cleanup_stale_tmp(self) -> int:
        if not self.tmp_dir.is_dir() or self.tmp_dir.is_symlink():
            return 0
        removed = 0
        for p in self.tmp_dir.iterdir():
            if p.is_symlink() or p.is_file():
                try:
                    p.unlink()
                    removed += 1
                except OSError:
                    pass
        return removed

    def start(
        self,
        ip: str,
        *,
        ttl_sec: int = DEFAULT_TTL_SEC,
        single_use: bool = True,
        expect_manifest: bool = False,
        preferred_port: int = 0,
        candidates: list[LanInterface] | None = None,
    ) -> dict:
        if ttl_sec < MIN_TTL_SEC or ttl_sec > MAX_TTL_SEC:
            raise ValueError(f"ttl_sec must be between {MIN_TTL_SEC} and {MAX_TTL_SEC}")
        if isinstance(preferred_port, bool) or not isinstance(preferred_port, int) or (preferred_port != 0 and not (1024 <= preferred_port <= 65535)):
            raise ValueError("preferred_port must be 0 or an integer between 1024 and 65535")
        iface = validate_bind_ip(
            ip,
            allow_loopback_for_test=self.allow_loopback_for_test,
            candidates=candidates,
        )
        self.stop(reason="replaced_by_new_session")
        self._ensure_dirs()
        self.cleanup_stale_tmp()

        token = secrets.token_urlsafe(32)
        pin = f"{secrets.randbelow(1_000_000):06d}"
        session_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "_" + secrets.token_hex(4)

        port_fallback = False
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if preferred_port:
                try:
                    srv.bind((iface.ip, preferred_port))
                except OSError:
                    port_fallback = True
                    srv.bind((iface.ip, 0))
            else:
                srv.bind((iface.ip, 0))
            srv.listen(MAX_CONCURRENT_CONNS)
            srv.settimeout(0.5)
            port = srv.getsockname()[1]
        except OSError:
            srv.close()
            raise

        now_wall = self._clock_wall()
        now_mono = self._clock_mono()
        now_boot = self._clock_boottime()
        state = UploadSessionState(
            session_id=session_id,
            ip=iface.ip,
            interface_name=iface.name,
            port=port,
            ttl_sec=ttl_sec,
            single_use=bool(single_use),
            expect_manifest=bool(expect_manifest),
            warning=iface.warning,
            started_wall=now_wall,
            started_mono=now_mono,
            started_boottime=now_boot,
            last_wall=now_wall,
            last_mono=now_mono,
            last_boottime=now_boot,
            _token=token,
            _pin=pin,
        )
        cancel_ev = threading.Event()
        with self._lock:
            self._session = state
            self._server_sock = srv
            self._cancel_event = cancel_ev
            self._bound_host_port = f"{iface.ip}:{port}"
            self._active_sockets.clear()

        accept_t = threading.Thread(target=self._accept_loop, args=(srv, state, cancel_ev), daemon=True, name="lan-accept")
        watch_t = threading.Thread(target=self._watchdog_loop, args=(state, cancel_ev), daemon=True, name="lan-watchdog")
        self._accept_thread = accept_t
        self._watchdog_thread = watch_t
        accept_t.start()
        watch_t.start()

        # Intentionally never log token, PIN, or full URL.
        self._on_event(f"LAN upload session started: id={session_id} iface={iface.name} ttl={ttl_sec}s single_use={single_use}")
        url = f"http://{iface.ip}:{port}/u/{token}"
        short_url = f"http://{iface.ip}:{port}"
        return {
            "session_id": session_id,
            "url": url,
            "short_url": short_url,
            "pin": _format_pin(pin),
            "qr_data_uri": render_qr_data_uri(url),
            "ip": iface.ip,
            "interface_name": iface.name,
            "port": port,
            "port_fallback": port_fallback,
            "ttl_sec": ttl_sec,
            "single_use": bool(single_use),
            "expect_manifest": bool(expect_manifest),
            "warning": iface.warning,
            "expires_at": now_wall + ttl_sec,
            "shared_wifi_warning": True,
        }

    def stop(self, *, reason: str = "stopped_by_user", abort_active: bool = True) -> None:
        with self._lock:
            state = self._session
            srv = self._server_sock
            cancel_ev = self._cancel_event
            if state is not None and state.active:
                state.active = False
                state.closed_reason = reason
            if abort_active:
                cancel_ev.set()
            self._server_sock = None
            socks = list(self._active_sockets) if abort_active else []
            if abort_active:
                self._active_sockets.clear()
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass
        for s in socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass
        # Wait briefly for accept thread to exit.
        t = self._accept_thread
        if t is not None and t is not threading.current_thread() and t.is_alive():
            t.join(timeout=1.5)
        if state is not None and reason != "replaced_by_new_session":
            self._on_event(f"LAN upload session closed: id={state.session_id} reason={reason}")

    def _stop_accepting_only(self, state: UploadSessionState, *, reason: str) -> None:
        with self._lock:
            if self._session is not state:
                return
            srv = self._server_sock
            self._server_sock = None
            if not state.active_upload and state.active:
                state.active = False
                state.closed_reason = reason
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass
        self._on_event(f"LAN upload stopped accepting new connections: id={state.session_id} reason={reason}")

    def get_status(self) -> dict:
        self._check_suspend_or_ttl()
        with self._lock:
            state = self._session
            if state is None:
                return {"active": False, "closed_reason": None}
            remaining = self._remaining_sec_locked(state)
            return {
                "active": state.active,
                "session_id": state.session_id,
                "ip": state.ip,
                "interface_name": state.interface_name,
                "port": state.port,
                "remaining_sec": max(0, int(remaining)),
                "single_use": state.single_use,
                "expect_manifest": state.expect_manifest,
                "patch_received": state.patch_received,
                "manifest_received": state.manifest_received,
                "active_upload": state.active_upload,
                "received_count": len(state.received_files),
                "closed_reason": state.closed_reason,
                "warning": state.warning,
            }

    def _remaining_sec_locked(self, state: UploadSessionState) -> float:
        now_mono = self._clock_mono()
        now_boot = self._clock_boottime()
        if now_boot is not None and state.started_boottime is not None:
            elapsed = now_boot - state.started_boottime
        else:
            elapsed = max(now_mono - state.started_mono, self._clock_wall() - state.started_wall)
        return state.ttl_sec - elapsed

    def _check_suspend_or_ttl(self) -> str | None:
        """Detect suspend/resume clock jumps and TTL expiry. Returns action taken or None."""
        suspend_detected = False
        ttl_expired = False
        target_state: UploadSessionState | None = None
        with self._lock:
            state = self._session
            if state is None or not state.active:
                return None
            target_state = state
            now_wall = self._clock_wall()
            now_mono = self._clock_mono()
            now_boot = self._clock_boottime()

            # Primary Linux suspend signal: CLOCK_BOOTTIME advances during suspend while CLOCK_MONOTONIC pauses.
            if now_boot is not None and state.started_boottime is not None:
                boot_elapsed = now_boot - state.started_boottime
                mono_elapsed = now_mono - state.started_mono
                if boot_elapsed - mono_elapsed > SUSPEND_DRIFT_BOOTTIME_SEC:
                    suspend_detected = True
                if boot_elapsed >= state.ttl_sec:
                    ttl_expired = True
            else:
                wall_delta = now_wall - state.last_wall
                mono_delta = now_mono - state.last_mono
                if abs(wall_delta - mono_delta) > SUSPEND_DRIFT_WALL_SEC or wall_delta < -1.0:
                    suspend_detected = True
                if max(now_mono - state.started_mono, now_wall - state.started_wall) >= state.ttl_sec:
                    ttl_expired = True

            state.last_wall = now_wall
            state.last_mono = now_mono
            state.last_boottime = now_boot

        if suspend_detected:
            self.stop(reason="system_suspend", abort_active=True)
            return "system_suspend"
        if ttl_expired and target_state is not None:
            if target_state.active_upload:
                # Allow an already-authenticated active PUT to finish up to its bounded upload deadline.
                self._stop_accepting_only(target_state, reason="ttl_expired")
            else:
                self.stop(reason="ttl_expired", abort_active=True)
            return "ttl_expired"
        return None

    def _watchdog_loop(self, state: UploadSessionState, cancel_ev: threading.Event) -> None:
        while not cancel_ev.is_set():
            with self._lock:
                if self._session is not state or not state.active:
                    return
            self._check_suspend_or_ttl()
            cancel_ev.wait(timeout=0.5)

    def _accept_loop(self, srv: socket.socket, state: UploadSessionState, cancel_ev: threading.Event) -> None:
        while not cancel_ev.is_set():
            with self._lock:
                if self._server_sock is not srv or not state.active:
                    return
            try:
                conn, _addr = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            if cancel_ev.is_set() or not self._conn_sem.acquire(blocking=False):
                try:
                    conn.close()
                except OSError:
                    pass
                continue
            with self._lock:
                if self._session is not state or not state.active or cancel_ev.is_set():
                    self._conn_sem.release()
                    try:
                        conn.close()
                    except OSError:
                        pass
                    return
                self._active_sockets.add(conn)
            t = threading.Thread(
                target=self._handle_conn,
                args=(conn, state, cancel_ev),
                daemon=True,
                name="lan-conn",
            )
            t.start()

    def _send_response(
        self,
        conn: socket.socket,
        status: int,
        reason: str,
        *,
        body: bytes = b"",
        content_type: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        lines = [
            f"HTTP/1.1 {status} {reason}",
            "Connection: close",
            "X-Content-Type-Options: nosniff",
            "Cache-Control: no-store",
            "Referrer-Policy: no-referrer",
            "Cross-Origin-Resource-Policy: same-origin",
        ]
        if content_type:
            lines.append(f"Content-Type: {content_type}")
        lines.append(f"Content-Length: {len(body)}")
        if extra_headers:
            for k, v in extra_headers.items():
                lines.append(f"{k}: {v}")
        raw = ("\r\n".join(lines) + "\r\n\r\n").encode("ascii") + body
        try:
            conn.settimeout(5.0)
            conn.sendall(raw)
        except OSError:
            pass

    def _send_json_error(self, conn: socket.socket, status: int, reason: str, code: str, message: str) -> None:
        body = json.dumps({"ok": False, "error": {"code": code, "message": message}}, ensure_ascii=False).encode("utf-8")
        self._send_response(conn, status, reason, body=body, content_type="application/json; charset=utf-8")

    def _record_invalid(self, state: UploadSessionState) -> bool:
        with self._lock:
            if self._session is state and state.active:
                state.invalid_count += 1
                return state.invalid_count >= MAX_INVALID_REQUESTS
        return False

    def _record_bad_upload(self, state: UploadSessionState) -> bool:
        with self._lock:
            if self._session is state and state.active:
                state.bad_upload_count += 1
                return state.bad_upload_count >= MAX_BAD_UPLOADS
        return False

    def _record_pin_failure(self, state: UploadSessionState) -> tuple[bool, int]:
        with self._lock:
            if self._session is state and state.active:
                state.pin_fail_count += 1
                remaining = max(0, MAX_PIN_ATTEMPTS - state.pin_fail_count)
                return state.pin_fail_count >= MAX_PIN_ATTEMPTS, remaining
        return False, 0

    def _verify_host_and_origin(self, headers: list[tuple[str, str]], method: str) -> tuple[bool, int, str]:
        with self._lock:
            expected_host = self._bound_host_port
        expected_origin = f"http://{expected_host}"

        hosts = [v for k, v in headers if k == "host"]
        if len(hosts) != 1 or hosts[0].casefold() != expected_host.casefold():
            return False, 404, "Not Found"

        # Require Origin strictly matching http://{ip}:{port} on PUT and POST.
        origins = [v for k, v in headers if k == "origin"]
        if method in {"PUT", "POST"}:
            if len(origins) != 1 or origins[0].casefold() != expected_origin.casefold():
                return False, 403, "Forbidden"
        elif origins:
            if len(origins) != 1 or origins[0].casefold() != expected_origin.casefold():
                return False, 403, "Forbidden"
        sec_fetch = [v for k, v in headers if k == "sec-fetch-site"]
        if sec_fetch:
            if method in {"PUT", "POST"} and (len(sec_fetch) != 1 or sec_fetch[0].casefold() != "same-origin"):
                return False, 403, "Forbidden"
        return True, 200, "OK"

    def _handle_conn(self, conn: socket.socket, state: UploadSessionState, cancel_ev: threading.Event) -> None:
        try:
            if self._check_suspend_or_ttl() in {"system_suspend"}:
                return
            conn.settimeout(SOCKET_IDLE_TIMEOUT_SEC)
            reader = _HeaderReader(conn, deadline=time.monotonic() + SOCKET_IDLE_TIMEOUT_SEC)
            try:
                method, target, _version, headers, leftover = reader.read_request()
            except _BoundedHeaderError as exc:
                trip = self._record_invalid(state)
                self._send_response(conn, exc.status, "Error", body=b"")
                if trip:
                    self.stop(reason="rate_limited", abort_active=True)
                return

            # Only allow origin-form targets; reject absolute URIs, encoded slashes, dot segments in path.
            if not target.startswith("/") or target.startswith("//"):
                trip = self._record_invalid(state)
                self._send_response(conn, 400, "Bad Request", body=b"")
                if trip:
                    self.stop(reason="rate_limited", abort_active=True)
                return
            raw_path = target.split("?", 1)[0]
            low_path = raw_path.casefold()
            if "%2f" in low_path or "%5c" in low_path or "%2e" in low_path or ".." in raw_path or "//" in raw_path:
                trip = self._record_invalid(state)
                self._send_response(conn, 400, "Bad Request", body=b"")
                if trip:
                    self.stop(reason="rate_limited", abort_active=True)
                return

            parsed = urllib.parse.urlsplit(target)
            path = parsed.path

            # Never emit CORS headers; reject OPTIONS/HEAD/POST cleanly.
            if method == "OPTIONS":
                self._send_response(conn, 405, "Method Not Allowed", body=b"")
                return

            # Strict Host pinning (+ mandatory Origin for PUT).
            ok_host, status_code, reason_text = self._verify_host_and_origin(headers, method)
            if not ok_host:
                trip = self._record_invalid(state) if status_code == 404 else False
                self._send_response(conn, status_code, reason_text, body=b"")
                if trip:
                    self.stop(reason="rate_limited", abort_active=True)
                return

            # Quietly reject browser favicon probes without consuming brute-force lockout budget.
            if method == "GET" and path in _QUIET_404_PATHS:
                self._send_response(conn, 404, "Not Found", body=b"")
                return

            # Short-URL PC pairing landing page (GET /) & PIN exchange (POST /pair).
            if method == "GET" and path == "/":
                nonce = secrets.token_urlsafe(16)
                html = _build_pair_html(nonce=nonce)
                self._send_response(
                    conn,
                    200,
                    "OK",
                    body=html,
                    content_type="text/html; charset=utf-8",
                    extra_headers={
                        "Content-Security-Policy": (
                            f"default-src 'none'; script-src 'nonce-{nonce}'; "
                            "style-src 'unsafe-inline'; img-src data:; connect-src 'self'; "
                            "form-action 'none'; object-src 'none'; worker-src 'none'; "
                            "manifest-src 'none'; base-uri 'none'; frame-ancestors 'none'"
                        ),
                    },
                )
                return

            if method == "POST" and path == "/pair":
                self._handle_pair_post(conn, state, headers, leftover)
                return

            # Exact regex route match + constant-time token compare (DSH P0-2).
            m_page = _ROUTE_PAGE_RE.match(path) if method == "GET" else None
            m_upload = _ROUTE_UPLOAD_RE.match(path) if method == "PUT" else None
            matched = m_page or m_upload
            if matched is None or not hmac.compare_digest(matched.group(1), state._token):
                trip = self._record_invalid(state)
                self._send_response(conn, 404, "Not Found", body=b"")
                if trip:
                    self.stop(reason="rate_limited", abort_active=True)
                return

            if m_page is not None:
                nonce = secrets.token_urlsafe(16)
                html = _build_uploader_html(
                    state._token,
                    nonce=nonce,
                    expect_manifest=state.expect_manifest,
                    max_patch_mb=self.max_patch_bytes // (1024 * 1024),
                )
                self._send_response(
                    conn,
                    200,
                    "OK",
                    body=html,
                    content_type="text/html; charset=utf-8",
                    extra_headers={
                        "Content-Security-Policy": (
                            f"default-src 'none'; script-src 'nonce-{nonce}'; "
                            "style-src 'unsafe-inline'; img-src data:; connect-src 'self'; "
                            "form-action 'none'; object-src 'none'; worker-src 'none'; "
                            "manifest-src 'none'; base-uri 'none'; frame-ancestors 'none'"
                        ),
                    },
                )
                return

            if m_upload is not None:
                self._handle_put_upload(conn, state, cancel_ev, parsed.query, headers, leftover)
                return

            trip = self._record_invalid(state)
            self._send_response(conn, 404, "Not Found", body=b"")
            if trip:
                self.stop(reason="rate_limited", abort_active=True)
        except OSError:
            pass
        finally:
            with self._lock:
                self._active_sockets.discard(conn)
            try:
                conn.close()
            except OSError:
                pass
            self._conn_sem.release()

    def _handle_pair_post(
        self,
        conn: socket.socket,
        state: UploadSessionState,
        headers: list[tuple[str, str]],
        leftover: bytes,
    ) -> None:
        if any(k == "transfer-encoding" for k, _ in headers):
            self._send_json_error(conn, 411, "Length Required", "TRANSFER_ENCODING_REJECTED", "chunked encoding is not allowed")
            return
        cls = [v for k, v in headers if k == "content-length"]
        if len(cls) != 1 or not _DECIMAL_RE.match(cls[0]):
            self._send_json_error(conn, 411, "Length Required", "INVALID_CONTENT_LENGTH", "a single decimal Content-Length header is required")
            return
        cl = int(cls[0])
        if cl <= 0 or cl > MAX_PAIR_BODY_BYTES:
            self._send_json_error(conn, 413 if cl > MAX_PAIR_BODY_BYTES else 400, "Error", "INVALID_BODY_SIZE", "invalid pairing body size")
            return
        buf = bytearray(leftover)
        while len(buf) < cl:
            try:
                conn.settimeout(5.0)
                chunk = conn.recv(min(128, cl - len(buf)))
            except OSError:
                self._send_json_error(conn, 400, "Bad Request", "INCOMPLETE_BODY", "incomplete pairing request")
                return
            if not chunk:
                self._send_json_error(conn, 400, "Bad Request", "INCOMPLETE_BODY", "incomplete pairing request")
                return
            buf.extend(chunk)
        try:
            obj = json.loads(bytes(buf[:cl]).decode("utf-8"))
            raw_pin = obj.get("pin", "") if isinstance(obj, dict) else ""
            if not isinstance(raw_pin, str):
                raise ValueError("pin must be string")
            digits = re.sub(r"[\s-]+", "", raw_pin)
            if not _PIN_DIGITS_RE.match(digits):
                raise ValueError("pin must be 6 digits")
        except (UnicodeDecodeError, ValueError):
            trip, rem = self._record_pin_failure(state)
            self._send_json_error(conn, 400, "Bad Request", "INVALID_PIN", f"配对码格式错误或无效（剩余 {rem} 次）")
            if trip:
                self.stop(reason="pin_locked_out", abort_active=True)
            return

        if not hmac.compare_digest(digits, state._pin):
            trip, rem = self._record_pin_failure(state)
            msg = "配对码错误次数过多，会话已关闭" if trip else f"配对码不正确（剩余 {rem} 次）"
            self._send_json_error(conn, 403, "Forbidden", "PIN_MISMATCH", msg)
            if trip:
                self.stop(reason="pin_locked_out", abort_active=True)
            return

        body = json.dumps(
            {"ok": True, "redirect": f"/u/{state._token}"},
            ensure_ascii=False,
        ).encode("utf-8")
        self._send_response(conn, 200, "OK", body=body, content_type="application/json; charset=utf-8")

    def _handle_put_upload(
        self,
        conn: socket.socket,
        state: UploadSessionState,
        cancel_ev: threading.Event,
        query: str,
        headers: list[tuple[str, str]],
        leftover: bytes,
    ) -> None:
        qs = urllib.parse.parse_qs(query, keep_blank_values=True)
        kind_vals = qs.get("kind") or []
        name_vals = qs.get("name") or []
        if len(kind_vals) != 1 or len(name_vals) > 1 or kind_vals[0] not in {"patch", "manifest"}:
            trip = self._record_bad_upload(state)
            self._send_json_error(conn, 400, "Bad Request", "INVALID_KIND", "kind must be patch or manifest")
            if trip:
                self.stop(reason="too_many_bad_uploads", abort_active=True)
            return
        kind = kind_vals[0]
        raw_name = name_vals[0] if name_vals else kind
        display_name = sanitize_display_name(raw_name, fallback="upload.zip" if kind == "patch" else "recipe.json")

        # Reject Transfer-Encoding (chunked, etc.) and require exactly one decimal Content-Length.
        if any(k == "transfer-encoding" for k, _ in headers):
            self._send_json_error(conn, 411, "Length Required", "TRANSFER_ENCODING_REJECTED", "chunked encoding is not allowed")
            return
        cls = [v for k, v in headers if k == "content-length"]
        if len(cls) != 1 or not _DECIMAL_RE.match(cls[0]):
            self._send_json_error(conn, 411, "Length Required", "INVALID_CONTENT_LENGTH", "a single decimal Content-Length header is required")
            return
        content_length = int(cls[0])
        if content_length <= 0:
            self._send_json_error(conn, 400, "Bad Request", "EMPTY_UPLOAD", "upload body must not be empty")
            return

        limit = self.max_patch_bytes if kind == "patch" else MAX_MANIFEST_BYTES
        if content_length > limit:
            self._send_json_error(conn, 413, "Payload Too Large", "FILE_TOO_LARGE", f"{kind} exceeds {limit} byte limit")
            return

        # Acquire single-writer upload slot.
        if not self._write_lock.acquire(blocking=False):
            self._send_json_error(conn, 409, "Conflict", "UPLOAD_IN_PROGRESS", "another upload is currently running")
            return

        tmp_path: Path | None = None
        should_close_after = False
        try:
            with self._lock:
                if self._session is not state or not state.active or cancel_ev.is_set():
                    self._send_json_error(conn, 404, "Not Found", "SESSION_CLOSED", "upload session closed")
                    return
                # Per-session slot cap applies even when single_use=False (DSH P1-3).
                if kind == "patch" and state.patch_received:
                    self._send_json_error(conn, 409, "Conflict", "SLOT_FULL", "patch already uploaded for this session")
                    return
                if kind == "manifest" and state.manifest_received:
                    self._send_json_error(conn, 409, "Conflict", "SLOT_FULL", "manifest already uploaded for this session")
                    return
                state.active_upload = True

            # Check inbox quota and free disk space BEFORE accepting body (and before 100 Continue).
            if self.get_inbox_bytes() + content_length > self.inbox_quota_bytes:
                self._send_json_error(conn, 507, "Insufficient Storage", "INBOX_QUOTA_EXCEEDED", "inbox quota exceeded; delete old items first")
                return
            free_bytes = shutil.disk_usage(self.inbox_dir).free
            required_free = max(int(content_length * 2.5), MIN_FREE_BYTES_RESERVE)
            if free_bytes < required_free:
                self._send_json_error(conn, 507, "Insufficient Storage", "DISK_FULL", "insufficient disk space for safe upload")
                return

            # Answer Expect: 100-continue strictly AFTER all checks pass.
            expects = [v for k, v in headers if k == "expect"]
            if any(v.casefold() == "100-continue" for v in expects):
                try:
                    conn.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")
                except OSError:
                    return

            upload_id = f"{state.session_id}-{kind}-{secrets.token_hex(4)}"
            tmp_path = self.tmp_dir / f"{upload_id}.part"
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)

            deadline_budget = min(
                MAX_UPLOAD_DEADLINE_SEC,
                max(MIN_UPLOAD_DEADLINE_SEC, content_length / (512 * 1024)),
            )
            upload_deadline = time.monotonic() + deadline_budget
            hasher = hashlib.sha256()
            received = 0
            try:
                with os.fdopen(fd, "wb") as out:
                    if leftover:
                        if len(leftover) > content_length:
                            raise ValueError("body exceeds Content-Length")
                        out.write(leftover)
                        hasher.update(leftover)
                        received += len(leftover)
                    while received < content_length:
                        if cancel_ev.is_set():
                            raise InterruptedError("upload cancelled")
                        if time.monotonic() > upload_deadline:
                            raise TimeoutError("upload deadline exceeded")
                        conn.settimeout(SOCKET_IDLE_TIMEOUT_SEC)
                        to_read = min(STREAM_CHUNK_BYTES, content_length - received)
                        chunk = conn.recv(to_read)
                        if not chunk:
                            raise EOFError("client disconnected before Content-Length reached")
                        out.write(chunk)
                        hasher.update(chunk)
                        received += len(chunk)
                    out.flush()
                    os.fsync(out.fileno())
            except TimeoutError:
                self._unlink_quiet(tmp_path)
                tmp_path = None
                self._send_json_error(conn, 408, "Request Timeout", "UPLOAD_TIMEOUT", "upload timed out")
                return
            except (EOFError, OSError, InterruptedError, ValueError) as exc:
                self._unlink_quiet(tmp_path)
                tmp_path = None
                self._send_json_error(conn, 400, "Bad Request", "UPLOAD_ABORTED", str(exc))
                return

            digest = hasher.hexdigest()

            # Validate payload BEFORE committing to inbox.
            inspect_report: dict | None = None
            manifest_summary: dict | None = None
            if kind == "manifest":
                try:
                    raw_manifest = tmp_path.read_bytes()
                    manifest = parse_manifest(raw_manifest)
                    manifest_summary = {
                        "id": manifest.id,
                        "name": manifest.name,
                        "version": manifest.version,
                        "appid": manifest.appid,
                        "manifest_sha256": manifest.sha256,
                        "action_count": len(manifest.actions),
                    }
                except (OSError, CoreError) as exc:
                    self._unlink_quiet(tmp_path)
                    tmp_path = None
                    trip = self._record_bad_upload(state)
                    self._send_json_error(conn, 400, "Bad Request", "INVALID_MANIFEST", str(exc))
                    if trip:
                        self.stop(reason="too_many_bad_uploads", abort_active=True)
                    return
                final_name = f"{upload_id}.sd-patch.json"
            else:
                report = inspect_archive(tmp_path)
                # Strip server filesystem path before storing/returning (DSH P1-1).
                report.pop("archive", None)
                if report.get("classification") == "invalid_archive":
                    self._unlink_quiet(tmp_path)
                    tmp_path = None
                    trip = self._record_bad_upload(state)
                    self._send_json_error(conn, 400, "Bad Request", "INVALID_ARCHIVE", "uploaded file is not a valid safe zip archive")
                    if trip:
                        self.stop(reason="too_many_bad_uploads", abort_active=True)
                    return
                # Fail-closed on dangerous executable/binary/runtime payloads even when a manifest exists (DSH P1-1).
                traits = set(report.get("detected_traits") or [])
                dangerous = sorted(traits & _DANGEROUS_TRAITS)
                if dangerous and report.get("classification") == "A":
                    report["ok"] = False
                    report["supported"] = False
                    report["classification"] = "B" if "binary_patch_payload" in dangerous else "C"
                    report["reason"] = "archive contains forbidden executable/runtime/binary payload"
                    report["error"] = {"code": "UNSUPPORTED_PATCH", "message": report["reason"]}
                inspect_report = report
                final_name = f"{upload_id}.zip"

            final_path = self.inbox_dir / final_name

            # Commit-time double-check under lock: never commit if session was cancelled/closed mid-flight.
            with self._lock:
                if self._session is not state or not state.active or cancel_ev.is_set():
                    self._unlink_quiet(tmp_path)
                    tmp_path = None
                    self._send_json_error(conn, 404, "Not Found", "SESSION_CLOSED", "upload session closed before commit")
                    return
                os.replace(tmp_path, final_path)
                tmp_path = None
                fsync_dir(self.inbox_dir)
                try:
                    os.chmod(final_path, 0o600)
                except OSError:
                    pass
                record = UploadedFileRecord(
                    upload_id=upload_id,
                    session_id=state.session_id,
                    kind=kind,
                    display_name=display_name,
                    stored_path=final_path,
                    size=received,
                    sha256=digest,
                    inspect_report=inspect_report,
                    manifest_summary=manifest_summary,
                )
                self.on_file_received(record)
                state.received_files.append(upload_id)
                if kind == "patch":
                    state.patch_received = True
                else:
                    state.manifest_received = True
                if state.single_use:
                    if state.expect_manifest:
                        should_close_after = state.patch_received and state.manifest_received
                    else:
                        should_close_after = state.patch_received

            resp_body = {
                "ok": True,
                "upload_id": upload_id,
                "kind": kind,
                "size": received,
                "sha256": digest,
                "classification": inspect_report.get("classification") if inspect_report else "manifest",
                "supported": inspect_report.get("supported") if inspect_report else True,
                "manifest": manifest_summary,
                "session_closing": should_close_after,
            }
            self._send_response(
                conn,
                201,
                "Created",
                body=json.dumps(resp_body, ensure_ascii=False).encode("utf-8"),
                content_type="application/json; charset=utf-8",
            )
            self._on_event(f"LAN upload received: id={upload_id} kind={kind} size={received}")
        finally:
            if tmp_path is not None:
                self._unlink_quiet(tmp_path)
            with self._lock:
                if self._session is state:
                    state.active_upload = False
            self._write_lock.release()
            if should_close_after:
                # Close listener cleanly without aborting the response we just wrote.
                self.stop(reason="single_use_complete", abort_active=False)

    @staticmethod
    def _unlink_quiet(path: Path) -> None:
        try:
            path.unlink()
        except OSError:
            pass
