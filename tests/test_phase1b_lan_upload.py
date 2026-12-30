import http.client
import importlib.util
import io
import json
import socket
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_BACKEND_DIR = _ROOT / "decky-plugin" / "backend"


def _load_backend_pkg():
    pkg_name = "decky_plugin_backend"
    if pkg_name not in sys.modules:
        init_path = _BACKEND_DIR / "__init__.py"
        spec = importlib.util.spec_from_file_location(
            pkg_name,
            init_path,
            submodule_search_locations=[str(_BACKEND_DIR)],
        )
        pkg = importlib.util.module_from_spec(spec)
        sys.modules[pkg_name] = pkg
        spec.loader.exec_module(pkg)
    return importlib.import_module(f"{pkg_name}.lan_upload")


lan = _load_backend_pkg()


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _sample_manifest_bytes(payload: bytes) -> bytes:
    import hashlib

    sha = hashlib.sha256(payload).hexdigest()
    return json.dumps({
        "schema_version": 1,
        "id": "sd-l10n.test.zh-cn.v1",
        "name": "Test Patch",
        "version": "1.0.0",
        "appid": 4243940,
        "platforms": ["proton"],
        "category": "A",
        "target_builds": [],
        "license": {"translations": "test", "code": "MIT", "notice": "test"},
        "preconditions": [{"type": "dir_exists", "path": "data"}],
        "actions": [{
            "op": "add_file",
            "source": "patch/hello.txt",
            "target": "data/hello.txt",
            "sha256": sha,
        }],
        "notes": "unit test",
    }).encode("utf-8")


def _raw_http(ip: str, port: int, request_bytes: bytes) -> tuple[int, dict[str, str], bytes]:
    with socket.create_connection((ip, port), timeout=5) as s:
        s.sendall(request_bytes)
        chunks = []
        while True:
            data = s.recv(4096)
            if not data:
                break
            chunks.append(data)
    raw = b"".join(chunks)
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.decode("iso-8859-1").split("\r\n")
    status = int(lines[0].split(" ")[1])
    headers = {}
    for line in lines[1:]:
        k, v = line.split(":", 1)
        headers[k.strip().lower()] = v.strip()
    return status, headers, body


class LanUploadSecurityTests(unittest.TestCase):
    def _make_server(self, tmpdir: Path, **kwargs):
        received = []
        events = []

        def on_recv(rec):
            received.append(rec)

        srv = lan.LanUploadServer(
            tmpdir / "inbox",
            on_file_received=on_recv,
            allow_loopback_for_test=True,
            on_event=events.append,
            **kwargs,
        )
        return srv, received, events

    def test_valid_patch_upload_single_use_and_no_token_in_logs(self):
        with tempfile.TemporaryDirectory() as td:
            srv, received, events = self._make_server(Path(td))
            info = srv.start("127.0.0.1", ttl_sec=60, single_use=True)
            try:
                url = info["url"]
                token = url.rsplit("/u/", 1)[1]
                ip, port = info["ip"], info["port"]

                # GET HTML page has strict security headers & empty favicon link.
                st, hdrs, body = _raw_http(
                    ip,
                    port,
                    f"GET /u/{token} HTTP/1.1\r\nHost: {ip}:{port}\r\n\r\n".encode("ascii"),
                )
                self.assertEqual(st, 200)
                self.assertIn("default-src 'none'", hdrs["content-security-policy"])
                self.assertIn("script-src 'nonce-", hdrs["content-security-policy"])
                self.assertIn("form-action 'none'", hdrs["content-security-policy"])
                self.assertIn("img-src data:", hdrs["content-security-policy"])
                self.assertEqual(hdrs["cross-origin-resource-policy"], "same-origin")
                self.assertNotIn("server", hdrs)
                self.assertEqual(hdrs["x-content-type-options"], "nosniff")
                self.assertEqual(hdrs["cache-control"], "no-store")
                self.assertEqual(hdrs["referrer-policy"], "no-referrer")
                self.assertIn(b'<link rel="icon" href="data:,">', body)

                payload = b"hello world"
                zbytes = _make_zip_bytes({
                    "sd-patch.json": _sample_manifest_bytes(payload),
                    "patch/hello.txt": payload,
                })
                req = (
                    f"PUT /u/{token}/upload?kind=patch&name=../../evil.zip HTTP/1.1\r\n"
                    f"Host: {ip}:{port}\r\n"
                    f"Origin: http://{ip}:{port}\r\n"
                    f"Sec-Fetch-Site: same-origin\r\n"
                    f"Content-Length: {len(zbytes)}\r\n"
                    f"Content-Type: application/octet-stream\r\n\r\n"
                ).encode("ascii") + zbytes
                st2, _, body2 = _raw_http(ip, port, req)
                self.assertEqual(st2, 201)
                data = json.loads(body2.decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertEqual(data["classification"], "A")
                self.assertTrue(data["session_closing"])
                self.assertEqual(len(received), 1)
                # Filename sanitized & stored path isolated inside inbox.
                self.assertNotIn("..", received[0].display_name)
                self.assertNotIn("/", received[0].display_name)
                self.assertTrue(received[0].stored_path.parent == Path(td) / "inbox")
                # Session closed automatically after single-use upload.
                self.assertFalse(srv.get_status()["active"])
                self.assertEqual(srv.get_status()["closed_reason"], "single_use_complete")
                # Token never appears in event logs.
                for ev in events:
                    self.assertNotIn(token, ev)
            finally:
                srv.stop()

    def test_host_origin_cors_and_header_limits(self):
        with tempfile.TemporaryDirectory() as td:
            srv, _, _ = self._make_server(Path(td))
            info = srv.start("127.0.0.1", ttl_sec=60, single_use=False)
            try:
                token = info["url"].rsplit("/u/", 1)[1]
                ip, port = info["ip"], info["port"]

                # DNS rebinding Host rejected with 404.
                st, _, _ = _raw_http(ip, port, f"GET /u/{token} HTTP/1.1\r\nHost: evil.example:{port}\r\n\r\n".encode("ascii"))
                self.assertEqual(st, 404)

                # Missing Host rejected.
                st, _, _ = _raw_http(ip, port, f"GET /u/{token} HTTP/1.1\r\n\r\n".encode("ascii"))
                self.assertEqual(st, 404)

                # OPTIONS rejected with 405 and no CORS header.
                st, hdrs, _ = _raw_http(ip, port, f"OPTIONS /u/{token}/upload HTTP/1.1\r\nHost: {ip}:{port}\r\n\r\n".encode("ascii"))
                self.assertEqual(st, 405)
                self.assertNotIn("access-control-allow-origin", hdrs)

                # Missing Origin on PUT rejected with 403 (DSH P0-2).
                st, _, _ = _raw_http(
                    ip, port,
                    (f"PUT /u/{token}/upload?kind=manifest&name=a.json HTTP/1.1\r\n"
                     f"Host: {ip}:{port}\r\nContent-Length: 2\r\n\r\n{{}}").encode("ascii"),
                )
                self.assertEqual(st, 403)

                # Absolute-form URI and encoded dot/slash rejected with 400.
                st, _, _ = _raw_http(ip, port, f"GET http://{ip}:{port}/u/{token} HTTP/1.1\r\nHost: {ip}:{port}\r\n\r\n".encode("ascii"))
                self.assertEqual(st, 400)
                st, _, _ = _raw_http(ip, port, f"GET /u/{token}%2f..%2fevil HTTP/1.1\r\nHost: {ip}:{port}\r\n\r\n".encode("ascii"))
                self.assertEqual(st, 400)

                # Cross-origin PUT rejected with 403.
                st, _, _ = _raw_http(
                    ip, port,
                    (f"PUT /u/{token}/upload?kind=manifest&name=a.json HTTP/1.1\r\n"
                     f"Host: {ip}:{port}\r\nOrigin: http://attacker.test\r\nContent-Length: 2\r\n\r\n{{}}").encode("ascii"),
                )
                self.assertEqual(st, 403)

                # Cross-site Sec-Fetch-Site rejected with 403.
                st, _, _ = _raw_http(
                    ip, port,
                    (f"PUT /u/{token}/upload?kind=manifest&name=a.json HTTP/1.1\r\n"
                     f"Host: {ip}:{port}\r\nSec-Fetch-Site: cross-site\r\nContent-Length: 2\r\n\r\n{{}}").encode("ascii"),
                )
                self.assertEqual(st, 403)

                # Oversized headers (> 8 KiB) rejected with 431.
                big_hdr = "X-Pad: " + ("A" * 9000) + "\r\n"
                st, _, _ = _raw_http(
                    ip, port,
                    f"GET /u/{token} HTTP/1.1\r\nHost: {ip}:{port}\r\n{big_hdr}\r\n".encode("ascii"),
                )
                self.assertEqual(st, 431)

                # > 32 header lines rejected with 431.
                many_hdrs = "".join(f"X-H{i}: v\r\n" for i in range(35))
                st, _, _ = _raw_http(
                    ip, port,
                    f"GET /u/{token} HTTP/1.1\r\nHost: {ip}:{port}\r\n{many_hdrs}\r\n".encode("ascii"),
                )
                self.assertEqual(st, 431)
            finally:
                srv.stop()

    def test_favicon_does_not_trip_lockout_and_cumulative_invalid_closes(self):
        with tempfile.TemporaryDirectory() as td:
            srv, _, _ = self._make_server(Path(td))
            info = srv.start("127.0.0.1", ttl_sec=60, single_use=False)
            try:
                token = info["url"].rsplit("/u/", 1)[1]
                ip, port = info["ip"], info["port"]

                # 15 favicon probes must NOT trigger lockout.
                for _ in range(15):
                    st, _, _ = _raw_http(ip, port, f"GET /favicon.ico HTTP/1.1\r\nHost: {ip}:{port}\r\n\r\n".encode("ascii"))
                    self.assertEqual(st, 404)
                self.assertTrue(srv.get_status()["active"])

                # Valid requests interleaved with bad tokens must NOT reset cumulative counter.
                for i in range(9):
                    st, _, _ = _raw_http(ip, port, f"GET /u/wrongtoken{i} HTTP/1.1\r\nHost: {ip}:{port}\r\n\r\n".encode("ascii"))
                    self.assertEqual(st, 404)
                    if i == 5:
                        st_ok, _, _ = _raw_http(ip, port, f"GET /u/{token} HTTP/1.1\r\nHost: {ip}:{port}\r\n\r\n".encode("ascii"))
                        self.assertEqual(st_ok, 200)
                self.assertTrue(srv.get_status()["active"])
                # 10th invalid request triggers shutdown!
                st, _, _ = _raw_http(ip, port, f"GET /u/wrongtoken9 HTTP/1.1\r\nHost: {ip}:{port}\r\n\r\n".encode("ascii"))
                self.assertEqual(st, 404)
                self.assertFalse(srv.get_status()["active"])
                self.assertEqual(srv.get_status()["closed_reason"], "rate_limited")
            finally:
                srv.stop()

    def test_content_length_chunked_oversize_and_invalid_archive_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            srv, received, _ = self._make_server(Path(td), max_patch_bytes=4096)
            info = srv.start("127.0.0.1", ttl_sec=60, single_use=False)
            try:
                token = info["url"].rsplit("/u/", 1)[1]
                ip, port = info["ip"], info["port"]

                # Chunked rejected.
                st, _, _ = _raw_http(
                    ip, port,
                    f"PUT /u/{token}/upload?kind=patch HTTP/1.1\r\nHost: {ip}:{port}\r\nOrigin: http://{ip}:{port}\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n".encode("ascii"),
                )
                self.assertEqual(st, 411)

                # Duplicate Content-Length rejected.
                st, _, _ = _raw_http(
                    ip, port,
                    f"PUT /u/{token}/upload?kind=patch HTTP/1.1\r\nHost: {ip}:{port}\r\nOrigin: http://{ip}:{port}\r\nContent-Length: 5\r\nContent-Length: 5\r\n\r\nhello".encode("ascii"),
                )
                self.assertEqual(st, 411)

                # Oversized patch rejected with 413.
                st, _, _ = _raw_http(
                    ip, port,
                    f"PUT /u/{token}/upload?kind=patch HTTP/1.1\r\nHost: {ip}:{port}\r\nOrigin: http://{ip}:{port}\r\nContent-Length: 9999\r\n\r\n".encode("ascii"),
                )
                self.assertEqual(st, 413)

                # Invalid zip rejected with 400 and zero .part residue.
                bad_body = b"not a zip file at all"
                st, _, _ = _raw_http(
                    ip, port,
                    (f"PUT /u/{token}/upload?kind=patch&name=bad.zip HTTP/1.1\r\nHost: {ip}:{port}\r\nOrigin: http://{ip}:{port}\r\nContent-Length: {len(bad_body)}\r\n\r\n").encode("ascii") + bad_body,
                )
                self.assertEqual(st, 400)
                self.assertEqual(received, [])
                self.assertEqual(list((Path(td) / "inbox" / ".tmp").iterdir()), [])

                # Valid A manifest + extra evil.dll must NOT be classified as supported A (DSH P1-1).
                payload = b"ok"
                trojan = _make_zip_bytes({
                    "sd-patch.json": _sample_manifest_bytes(payload),
                    "patch/hello.txt": payload,
                    "evil.dll": b"MZ",
                })
                st_tr, _, body_tr = _raw_http(
                    ip, port,
                    (f"PUT /u/{token}/upload?kind=patch&name=trojan.zip HTTP/1.1\r\nHost: {ip}:{port}\r\nOrigin: http://{ip}:{port}\r\nContent-Length: {len(trojan)}\r\n\r\n").encode("ascii") + trojan,
                )
                self.assertEqual(st_tr, 201)
                data_tr = json.loads(body_tr.decode("utf-8"))
                self.assertFalse(data_tr["supported"])
                self.assertEqual(data_tr["classification"], "C")
            finally:
                srv.stop()

    def test_expect_manifest_slots_and_disconnect_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            srv, received, _ = self._make_server(Path(td))
            info = srv.start("127.0.0.1", ttl_sec=60, single_use=True, expect_manifest=True)
            try:
                token = info["url"].rsplit("/u/", 1)[1]
                ip, port = info["ip"], info["port"]
                payload = b"data123"
                mbytes = _sample_manifest_bytes(payload)
                zbytes = _make_zip_bytes({"patch/hello.txt": payload})

                # Upload patch first; session remains open waiting for manifest.
                req1 = (
                    f"PUT /u/{token}/upload?kind=patch&name=p.zip HTTP/1.1\r\nHost: {ip}:{port}\r\nOrigin: http://{ip}:{port}\r\nContent-Length: {len(zbytes)}\r\n\r\n"
                ).encode("ascii") + zbytes
                st1, _, _ = _raw_http(ip, port, req1)
                self.assertEqual(st1, 201)
                self.assertTrue(srv.get_status()["active"])

                # Duplicate patch returns 409 Conflict.
                st_dup, _, _ = _raw_http(ip, port, req1)
                self.assertEqual(st_dup, 409)

                # Upload manifest; session now closes cleanly.
                req2 = (
                    f"PUT /u/{token}/upload?kind=manifest&name=r.sd-patch.json HTTP/1.1\r\nHost: {ip}:{port}\r\nOrigin: http://{ip}:{port}\r\nContent-Length: {len(mbytes)}\r\n\r\n"
                ).encode("ascii") + mbytes
                st2, _, _ = _raw_http(ip, port, req2)
                self.assertEqual(st2, 201)
                self.assertFalse(srv.get_status()["active"])
                self.assertEqual(srv.get_status()["closed_reason"], "single_use_complete")
                self.assertEqual({r.kind for r in received}, {"patch", "manifest"})
                self.assertEqual(received[0].session_id, received[1].session_id)
            finally:
                srv.stop()

    def test_boottime_suspend_detection_closes_session(self):
        wall = [1000.0]
        mono = [100.0]
        boot = [200.0]
        with tempfile.TemporaryDirectory() as td:
            srv, _, _ = self._make_server(
                Path(td),
                clock_wall=lambda: wall[0],
                clock_mono=lambda: mono[0],
                clock_boottime=lambda: boot[0],
            )
            srv.start("127.0.0.1", ttl_sec=300, single_use=True)
            try:
                self.assertTrue(srv.get_status()["active"])
                # Simulate a 30s Linux suspend: CLOCK_BOOTTIME and wall advance, CLOCK_MONOTONIC pauses.
                wall[0] += 30.0
                boot[0] += 30.0
                st = srv.get_status()
                self.assertFalse(st["active"])
                self.assertEqual(st["closed_reason"], "system_suspend")
            finally:
                srv.stop()

    def test_pc_short_url_pin_pairing_and_lockout(self):
        with tempfile.TemporaryDirectory() as td:
            srv, _, events = self._make_server(Path(td))
            info = srv.start("127.0.0.1", ttl_sec=60, single_use=True)
            try:
                ip, port = info["ip"], info["port"]
                pin_display = info["pin"]
                pin_raw = pin_display.replace(" ", "")
                token = info["url"].rsplit("/u/", 1)[1]
                self.assertEqual(info["short_url"], f"http://{ip}:{port}")
                self.assertEqual(len(pin_raw), 6)
                self.assertTrue(pin_raw.isdigit())

                # GET / serves pairing page without exposing token or PIN.
                st, hdrs, body = _raw_http(ip, port, f"GET / HTTP/1.1\r\nHost: {ip}:{port}\r\n\r\n".encode("ascii"))
                self.assertEqual(st, 200)
                self.assertIn("script-src 'nonce-", hdrs["content-security-policy"])
                self.assertNotIn(token.encode("ascii"), body)
                self.assertNotIn(pin_raw.encode("ascii"), body)

                # Missing Origin & cross-origin POST /pair rejected.
                p_ok = json.dumps({"pin": pin_display}).encode("utf-8")
                st_no_org, _, _ = _raw_http(
                    ip, port,
                    f"POST /pair HTTP/1.1\r\nHost: {ip}:{port}\r\nContent-Length: {len(p_ok)}\r\n\r\n".encode("ascii") + p_ok,
                )
                self.assertEqual(st_no_org, 403)
                st_xorg, _, _ = _raw_http(
                    ip, port,
                    f"POST /pair HTTP/1.1\r\nHost: {ip}:{port}\r\nOrigin: http://evil.test\r\nContent-Length: {len(p_ok)}\r\n\r\n".encode("ascii") + p_ok,
                )
                self.assertEqual(st_xorg, 403)

                # Valid PIN (with space formatting) returns redirect to /u/<token>.
                st_ok, _, body_ok = _raw_http(
                    ip, port,
                    (f"POST /pair HTTP/1.1\r\nHost: {ip}:{port}\r\nOrigin: http://{ip}:{port}\r\n"
                     f"Content-Type: application/json\r\nContent-Length: {len(p_ok)}\r\n\r\n").encode("ascii") + p_ok,
                )
                self.assertEqual(st_ok, 200)
                self.assertEqual(json.loads(body_ok.decode("utf-8"))["redirect"], f"/u/{token}")

                # Logs never leak PIN or token.
                for ev in events:
                    self.assertNotIn(pin_raw, ev)
                    self.assertNotIn(token, ev)

                # 5 wrong PIN guesses immediately shut down the session.
                wrong_pin = "000000" if pin_raw != "000000" else "111111"
                p_bad = json.dumps({"pin": wrong_pin}).encode("utf-8")
                for i in range(5):
                    st_bad, _, _ = _raw_http(
                        ip, port,
                        (f"POST /pair HTTP/1.1\r\nHost: {ip}:{port}\r\nOrigin: http://{ip}:{port}\r\n"
                         f"Content-Type: application/json\r\nContent-Length: {len(p_bad)}\r\n\r\n").encode("ascii") + p_bad,
                    )
                    self.assertEqual(st_bad, 403)
                self.assertFalse(srv.get_status()["active"])
                self.assertEqual(srv.get_status()["closed_reason"], "pin_locked_out")
            finally:
                srv.stop()

    def test_preferred_port_bind_and_occupied_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            # Find a currently free port, then occupy it briefly.
            blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            blocker.bind(("127.0.0.1", 0))
            blocker.listen(1)
            busy_port = blocker.getsockname()[1]
            srv, _, _ = self._make_server(Path(td))
            try:
                info1 = srv.start("127.0.0.1", ttl_sec=60, preferred_port=busy_port)
                self.assertTrue(info1["port_fallback"])
                self.assertNotEqual(info1["port"], busy_port)
                srv.stop()
                blocker.close()
                blocker = None

                info2 = srv.start("127.0.0.1", ttl_sec=60, preferred_port=busy_port)
                self.assertFalse(info2["port_fallback"])
                self.assertEqual(info2["port"], busy_port)
            finally:
                srv.stop()
                if blocker is not None:
                    blocker.close()


if __name__ == "__main__":
    unittest.main()
