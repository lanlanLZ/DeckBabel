import importlib.util
import sys
import unittest
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parents[1] / "decky-plugin" / "backend"


def _load_backend_module(name: str):
    path = _BACKEND_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"decky_backend_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


net = _load_backend_module("net_interfaces")


class NetInterfacesTests(unittest.TestCase):
    def test_filters_tomoon_meta_and_virtual_interfaces(self):
        raw = [
            ("lo", "127.0.0.1", 8),
            ("Meta", "198.18.0.1", 30),
            ("tun0", "198.19.0.1", 24),
            ("docker0", "172.17.0.1", 16),
            ("wg0", "10.8.0.2", 32),
            ("br-abc123", "172.18.0.1", 16),
            ("vethdeadbeef", "172.18.0.2", 16),
            ("wlan0", "192.168.1.42", 24),
            ("eth0", "192.168.1.43", 24),
            ("linklocal", "169.254.12.34", 16),
            ("multicast", "224.0.0.1", 4),
            ("tailscale0", "100.64.0.10", 32),
            ("enp1s0", "100.64.5.12", 10),
        ]
        result = net.filter_interfaces(raw)
        ips = [r.ip for r in result]
        self.assertEqual(ips, ["192.168.1.43", "192.168.1.42", "100.64.5.12"])
        self.assertIsNone(result[0].warning)
        self.assertIsNone(result[1].warning)
        self.assertEqual(result[2].warning, "non_lan_cgnat")

    def test_rejects_fake_ip_even_on_physical_name(self):
        allowed, reason = net.classify_candidate_ip("198.18.0.1", "wlan0")
        self.assertFalse(allowed)
        self.assertEqual(reason, "proxy_fake_ip_range")
        allowed2, reason2 = net.classify_candidate_ip("198.19.255.254", "eth0")
        self.assertFalse(allowed2)
        self.assertEqual(reason2, "proxy_fake_ip_range")

    def test_rejects_ipv6_and_wildcard(self):
        self.assertFalse(net.classify_candidate_ip("::1")[0])
        self.assertFalse(net.classify_candidate_ip("fe80::1")[0])
        self.assertFalse(net.classify_candidate_ip("0.0.0.0")[0])
        with self.assertRaises(ValueError):
            net.validate_bind_ip("0.0.0.0", allow_loopback_for_test=True)

    def test_validate_bind_ip_checks_membership(self):
        cands = net.filter_interfaces([("wlan0", "192.168.1.42", 24)])
        self.assertEqual(net.validate_bind_ip("192.168.1.42", candidates=cands).name, "wlan0")
        with self.assertRaises(ValueError):
            net.validate_bind_ip("192.168.1.99", candidates=cands)
        with self.assertRaises(ValueError):
            net.validate_bind_ip("198.18.0.1", candidates=cands)
        with self.assertRaises(ValueError):
            net.validate_bind_ip("127.0.0.1", candidates=cands)
        self.assertEqual(
            net.validate_bind_ip("127.0.0.1", allow_loopback_for_test=True, candidates=cands).ip,
            "127.0.0.1",
        )


if __name__ == "__main__":
    unittest.main()
