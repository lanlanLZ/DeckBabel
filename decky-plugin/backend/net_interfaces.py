"""Safe LAN IPv4 interface enumeration and proxy/virtual NIC filtering."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from dataclasses import dataclass

# RFC 2544 benchmarking range is widely used by Clash / mihomo / tomoon fake-ip TUN interfaces.
_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")

_VIRTUAL_NAME_PREFIXES = (
    "lo",
    "meta",
    "tun",
    "tap",
    "wg",
    "docker",
    "br-",
    "veth",
    "virbr",
    "flannel",
    "cni",
    "utun",
    "ppp",
    "zt",
    "tailscale",
    "clash",
    "mihomo",
    "kube",
    "dummy",
    "sit",
    "gre",
    "vmnet",
    "vboxnet",
    "waydroid",
    "podman",
)

# Linux kernel interface flags (include/uapi/linux/if.h).
_IFF_UP = 0x1
_IFF_LOOPBACK = 0x8
_IFF_POINTOPOINT = 0x10
_IFF_RUNNING = 0x40
_SIOCGIFFLAGS = 0x8913

_PHYSICAL_NAME_RE = re.compile(r"^(wlan|wlp|wlx|eth|enp|eno|ens|enx)", re.IGNORECASE)


@dataclass(frozen=True)
class LanInterface:
    name: str
    ip: str
    prefixlen: int | None
    is_private: bool
    warning: str | None = None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "ip": self.ip,
            "prefixlen": self.prefixlen,
            "is_private": self.is_private,
            "warning": self.warning,
        }


def is_virtual_interface_name(name: str) -> bool:
    low = name.strip().casefold()
    if not low:
        return True
    return any(low == prefix or low.startswith(prefix) for prefix in _VIRTUAL_NAME_PREFIXES)


def classify_candidate_ip(
    ip_str: str,
    iface_name: str = "",
    *,
    allow_loopback_for_test: bool = False,
) -> tuple[bool, str | None]:
    """Return (allowed, warning_or_reason). Rejects virtual/proxy/non-LAN addresses."""
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False, "invalid_ip"
    if ip.version != 4:
        return False, "ipv6_not_supported"
    if ip.is_loopback:
        if allow_loopback_for_test:
            return True, "test_loopback"
        return False, "loopback"
    if ip.is_unspecified:
        return False, "unspecified"
    if ip.is_link_local:
        return False, "link_local"
    if ip.is_multicast or ip.is_reserved:
        return False, "reserved_or_multicast"
    if ip in _FAKE_IP_NET:
        return False, "proxy_fake_ip_range"
    if iface_name and is_virtual_interface_name(iface_name):
        return False, "virtual_interface"
    if ip in _CGNAT_NET:
        return True, "non_lan_cgnat"
    if not ip.is_private:
        return True, "non_private_subnet"
    return True, None


def _linux_iface_flags(ifname: str) -> int | None:
    """Query Linux interface flags via ioctl(SIOCGIFFLAGS) without subprocesses."""
    if not sys.platform.startswith("linux") or not ifname:
        return None
    import fcntl
    import struct

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        ifreq = struct.pack("256s", ifname[:15].encode("utf-8", "ignore"))
        res = fcntl.ioctl(sock.fileno(), _SIOCGIFFLAGS, ifreq)
        return struct.unpack("H", res[16:18])[0]
    except OSError:
        return None
    finally:
        sock.close()


def _parse_ip_json(output: str) -> list[tuple[str, str, int | None]]:
    items: list[tuple[str, str, int | None]] = []
    data = json.loads(output)
    if not isinstance(data, list):
        return items
    for entry in data:
        if not isinstance(entry, dict):
            continue
        ifname = str(entry.get("ifname", ""))
        oper = str(entry.get("operstate", "")).upper()
        flags = entry.get("flags", []) or []
        flag_set = {str(f).upper() for f in flags}
        if oper == "DOWN" and "UP" not in flag_set:
            continue
        if "LOOPBACK" in flag_set or "POINTOPOINT" in flag_set:
            continue
        kflags = _linux_iface_flags(ifname)
        if kflags is not None:
            if not (kflags & _IFF_UP) or not (kflags & _IFF_RUNNING):
                continue
            if (kflags & _IFF_LOOPBACK) or (kflags & _IFF_POINTOPOINT):
                continue
        for addr in entry.get("addr_info", []) or []:
            if not isinstance(addr, dict):
                continue
            if addr.get("family") != "inet":
                continue
            local = addr.get("local")
            if not isinstance(local, str):
                continue
            plen = addr.get("prefixlen")
            items.append((ifname, local, plen if isinstance(plen, int) else None))
    return items


def _probe_raw_interfaces() -> list[tuple[str, str, int | None]]:
    # On Linux/SteamOS prefer `ip -j -4 addr show up` (read-only, exact interface names).
    ip_bin = shutil.which("ip")
    if ip_bin:
        try:
            proc = subprocess.run(
                [ip_bin, "-j", "-4", "addr", "show", "up"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                parsed = _parse_ip_json(proc.stdout)
                if parsed:
                    return parsed
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    # Fallback: cross-platform UDP route probe (no packet sent) + hostname lookup.
    found: list[tuple[str, str, int | None]] = []
    for target in ("192.168.1.1", "10.0.0.1", "172.16.0.1"):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect((target, 80))
            local_ip = sock.getsockname()[0]
            if local_ip:
                found.append(("", local_ip, None))
        except OSError:
            pass
        finally:
            sock.close()
    try:
        for res in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(("", res[4][0], None))
    except OSError:
        pass
    return found


def filter_interfaces(
    raw_entries: list[tuple[str, str, int | None]],
    *,
    allow_loopback_for_test: bool = False,
) -> list[LanInterface]:
    """Filter, deduplicate, and rank candidate LAN IPv4 interfaces."""
    seen: set[str] = set()
    candidates: list[LanInterface] = []
    for name, ip_str, plen in raw_entries:
        allowed, warn = classify_candidate_ip(
            ip_str, name, allow_loopback_for_test=allow_loopback_for_test
        )
        if not allowed or ip_str in seen:
            continue
        seen.add(ip_str)
        ip = ipaddress.ip_address(ip_str)
        candidates.append(
            LanInterface(
                name=name or "lan",
                ip=ip_str,
                prefixlen=plen,
                is_private=bool(ip.is_private and ip not in _FAKE_IP_NET and ip not in _CGNAT_NET),
                warning=warn,
            )
        )

    def sort_key(item: LanInterface) -> tuple[int, int, int, str]:
        is_priv_rank = 0 if item.is_private and item.warning is None else 1
        phys_rank = 0 if _PHYSICAL_NAME_RE.match(item.name) else 1
        # Prefer Wi-Fi/Ethernet 192.168.x.x / 10.x.x.x before non-standard subnets.
        warn_rank = 0 if item.warning is None else 1
        return (is_priv_rank, warn_rank, phys_rank, item.name)

    candidates.sort(key=sort_key)
    return candidates


def list_lan_interfaces(*, allow_loopback_for_test: bool = False) -> list[LanInterface]:
    """Enumerate safe, bindable LAN IPv4 interfaces on this host."""
    return filter_interfaces(
        _probe_raw_interfaces(),
        allow_loopback_for_test=allow_loopback_for_test,
    )


def validate_bind_ip(
    ip_str: str,
    *,
    allow_loopback_for_test: bool = False,
    candidates: list[LanInterface] | None = None,
) -> LanInterface:
    """Validate that a user-selected IP is safe to bind and actually belongs to this host."""
    if not isinstance(ip_str, str) or not ip_str.strip():
        raise ValueError("bind IP must be a non-empty IPv4 string")
    ip_clean = ip_str.strip()
    if ip_clean == "0.0.0.0":
        raise ValueError("binding to 0.0.0.0 is forbidden")
    if ip_clean == "127.0.0.1" and allow_loopback_for_test:
        return LanInterface(name="lo", ip="127.0.0.1", prefixlen=8, is_private=True, warning="test_loopback")
    avail = candidates if candidates is not None else list_lan_interfaces(allow_loopback_for_test=allow_loopback_for_test)
    for item in avail:
        if item.ip == ip_clean:
            return item
    # Double-check reason for clearer error message.
    allowed, reason = classify_candidate_ip(ip_clean, allow_loopback_for_test=allow_loopback_for_test)
    if not allowed:
        raise ValueError(f"bind IP rejected ({reason}): {ip_clean}")
    raise ValueError(f"bind IP is not an active allowed local interface: {ip_clean}")
