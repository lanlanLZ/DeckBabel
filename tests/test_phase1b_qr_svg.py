import base64
import importlib.util
import re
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


qr = _load_backend_module("qr_svg")


def _parse_svg_to_matrix(svg: str, scale: int, border: int) -> list[list[bool]]:
    m_vb = re.search(r'viewBox="0 0 (\d+) (\d+)"', svg)
    assert m_vb is not None
    total = int(m_vb.group(1))
    assert total == int(m_vb.group(2))
    n = total // scale - border * 2
    grid = [[False] * n for _ in range(n)]
    for mx, my in re.findall(r"M(\d+),(\d+)h\d+v\d+h-\d+z", svg):
        c = int(mx) // scale - border
        r = int(my) // scale - border
        assert 0 <= r < n and 0 <= c < n
        grid[r][c] = True
    return grid


def _gf_eval(poly: list[int], x: int) -> int:
    acc = 0
    for coeff in poly:
        acc = qr._gf_mul(acc, x) ^ coeff
    return acc


def _decode_qr_matrix(matrix: list[list[bool]]) -> tuple[int, bytes]:
    n = len(matrix)
    spec = next(s for s in qr._VERSION_SPECS if s.size == n)

    # Read format copy 1 & copy 2.
    fmt1 = 0
    for i in range(15):
        if i < 6:
            bit = matrix[i][8]
        elif i == 6:
            bit = matrix[7][8]
        elif i == 7:
            bit = matrix[8][8]
        elif i == 8:
            bit = matrix[8][7]
        else:
            bit = matrix[8][14 - i]
        if bit:
            fmt1 |= 1 << i

    fmt2 = 0
    for i in range(15):
        bit = matrix[8][n - 1 - i] if i < 8 else matrix[n - 15 + i][8]
        if bit:
            fmt2 |= 1 << i

    assert fmt1 == fmt2, f"format copies disagree: {fmt1:#x} vs {fmt2:#x}"
    unmasked_fmt = fmt1 ^ 0x5412
    assert qr._bch_remainder(unmasked_fmt >> 10, 0x537, 11) == (unmasked_fmt & 0x3FF)
    ecc_bits = (unmasked_fmt >> 13) & 0b11
    mask = (unmasked_fmt >> 10) & 0b111
    assert ecc_bits == qr._ECC_M_FORMAT_BITS

    if spec.version >= 7:
        ver1 = 0
        ver2 = 0
        for i in range(18):
            a = n - 11 + (i % 3)
            b = i // 3
            if matrix[b][a]:
                ver1 |= 1 << i
            if matrix[a][b]:
                ver2 |= 1 << i
        assert ver1 == ver2
        assert ver1 == qr.compute_version_bits(spec.version)

    # Verify finder & timing patterns.
    for top, left in ((0, 0), (0, n - 7), (n - 7, 0)):
        for dr in range(7):
            for dc in range(7):
                expected = dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4)
                assert matrix[top + dr][left + dc] == expected
    for i in range(8, n - 8):
        assert matrix[6][i] == (i % 2 == 0)
        assert matrix[i][6] == (i % 2 == 0)
    assert matrix[4 * spec.version + 9][8] is True

    _, reserved = qr._build_base_matrix(spec)
    coords = qr._data_coords(reserved)
    bits = [matrix[r][c] ^ qr._mask_predicate(mask, r, c) for r, c in coords]
    total_cw = spec.total_data_cw + sum(cnt for cnt, _ in spec.blocks) * spec.ec_per_block
    raw_cw = bytearray()
    for i in range(total_cw):
        val = 0
        for b in bits[i * 8:(i + 1) * 8]:
            val = (val << 1) | (1 if b else 0)
        raw_cw.append(val)

    # De-interleave blocks and verify Reed-Solomon syndromes are all zero.
    block_sizes = [sz for cnt, sz in spec.blocks for _ in range(cnt)]
    data_blocks = [bytearray() for _ in block_sizes]
    ec_blocks = [bytearray() for _ in block_sizes]
    pos = 0
    max_data = max(block_sizes)
    for col in range(max_data):
        for bi, sz in enumerate(block_sizes):
            if col < sz:
                data_blocks[bi].append(raw_cw[pos])
                pos += 1
    for col in range(spec.ec_per_block):
        for bi in range(len(block_sizes)):
            ec_blocks[bi].append(raw_cw[pos])
            pos += 1
    assert pos == len(raw_cw)

    for bi, (dblk, eblk) in enumerate(zip(data_blocks, ec_blocks)):
        full = list(dblk) + list(eblk)
        for root_i in range(spec.ec_per_block):
            syndrome = _gf_eval(full, qr._GF_EXP[root_i])
            assert syndrome == 0, f"RS syndrome non-zero for block {bi}, root {root_i}: {syndrome}"

    joined = b"".join(bytes(b) for b in data_blocks)
    stream = []
    for byte in joined:
        for shift in range(7, -1, -1):
            stream.append((byte >> shift) & 1)

    def read_int(offset: int, width: int) -> int:
        v = 0
        for k in range(width):
            v = (v << 1) | stream[offset + k]
        return v

    mode = read_int(0, 4)
    assert mode == 0b0100
    length = read_int(4, spec.count_bits)
    off = 4 + spec.count_bits
    payload = bytes(read_int(off + i * 8, 8) for i in range(length))
    return spec.version, payload


class QrSvgTests(unittest.TestCase):
    def test_roundtrip_decode_across_versions_1_to_10(self):
        samples = [
            "hi",                                                         # V1
            "http://192.168.1.42:49152/u/test",                           # V3
            "http://192.168.1.42:49152/u/" + "A" * 43,                    # V5 (typical token URL)
            "http://192.168.100.200:54321/u/" + "B" * 43 + "?expect=1",   # V6
            "http://192.168.1.42:54321/u/" + "C" * 85,                    # V7 (115 bytes, version info BCH)
            "http://192.168.1.42:54321/u/" + "D" * 130,                   # V8 (mixed block sizes)
            "http://192.168.1.42:54321/u/" + "E" * 165,                   # V9
            "http://192.168.1.42:54321/u/" + "F" * 180,                   # V10 (16-bit count)
        ]
        versions = set()
        for text in samples:
            with self.subTest(length=len(text)):
                svg = qr.render_qr_svg(text, scale=4, border=4)
                matrix = _parse_svg_to_matrix(svg, scale=4, border=4)
                ver, decoded = _decode_qr_matrix(matrix)
                self.assertEqual(decoded.decode("utf-8"), text)
                versions.add(ver)
        self.assertIn(7, versions)
        self.assertIn(10, versions)

    def test_data_uri_roundtrip(self):
        url = "http://192.168.1.42:49152/u/" + "xYz_09-" * 6 + "a"
        uri = qr.render_qr_data_uri(url)
        prefix = "data:image/svg+xml;base64,"
        self.assertTrue(uri.startswith(prefix))
        svg = base64.b64decode(uri[len(prefix):]).decode("utf-8")
        ver, decoded = _decode_qr_matrix(_parse_svg_to_matrix(svg, scale=6, border=4))
        self.assertEqual(decoded.decode("utf-8"), url)
        self.assertGreaterEqual(ver, 4)

    def test_overflow_raises(self):
        with self.assertRaises(ValueError):
            qr.render_qr_svg("A" * 214)


if __name__ == "__main__":
    unittest.main()
