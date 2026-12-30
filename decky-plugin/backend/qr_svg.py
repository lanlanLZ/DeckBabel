"""Zero-dependency pure Python ISO/IEC 18004 QR Code SVG generator (Byte mode, ECC-M, V1-V10)."""

from __future__ import annotations

import base64
from dataclasses import dataclass

# Galois Field GF(256) with primitive polynomial 0x11D.
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree: int) -> list[int]:
    g = [1]
    for i in range(degree):
        # Multiply g(x) by (x - alpha^i) == (x + alpha^i) in GF(2^8).
        nxt = [0] * (len(g) + 1)
        root = _GF_EXP[i]
        for j, coeff in enumerate(g):
            nxt[j] ^= coeff
            nxt[j + 1] ^= _gf_mul(coeff, root)
        g = nxt
    return g


def _rs_remainder(data: bytes, ec_len: int) -> list[int]:
    gen = _rs_generator_poly(ec_len)
    buf = list(data) + [0] * ec_len
    for i in range(len(data)):
        factor = buf[i]
        if factor == 0:
            continue
        for j in range(1, len(gen)):
            buf[i + j] ^= _gf_mul(gen[j], factor)
    return buf[len(data):]


@dataclass(frozen=True)
class _VersionSpec:
    version: int
    size: int
    ec_per_block: int
    blocks: tuple[tuple[int, int], ...]  # (num_blocks, data_cw_per_block)
    alignment: tuple[int, ...]

    @property
    def total_data_cw(self) -> int:
        return sum(n * d for n, d in self.blocks)

    @property
    def count_bits(self) -> int:
        return 8 if self.version <= 9 else 16

    @property
    def max_bytes(self) -> int:
        return (self.total_data_cw * 8 - 4 - self.count_bits) // 8


# ISO/IEC 18004 Table 9 (ECC Level M, format bits 00) & Table E.1 (alignment centers).
_VERSION_SPECS: tuple[_VersionSpec, ...] = (
    _VersionSpec(1, 21, 10, ((1, 16),), ()),
    _VersionSpec(2, 25, 16, ((1, 28),), (6, 18)),
    _VersionSpec(3, 29, 26, ((1, 44),), (6, 22)),
    _VersionSpec(4, 33, 18, ((2, 32),), (6, 26)),
    _VersionSpec(5, 37, 24, ((2, 43),), (6, 30)),
    _VersionSpec(6, 41, 16, ((4, 27),), (6, 34)),
    _VersionSpec(7, 45, 18, ((4, 31),), (6, 22, 38)),
    _VersionSpec(8, 49, 22, ((2, 38), (2, 39)), (6, 24, 42)),
    _VersionSpec(9, 53, 22, ((3, 36), (2, 37)), (6, 26, 46)),
    _VersionSpec(10, 57, 26, ((4, 43), (1, 44)), (6, 28, 50)),
)

_ECC_M_FORMAT_BITS = 0b00


def _choose_version(byte_len: int) -> _VersionSpec:
    for spec in _VERSION_SPECS:
        if byte_len <= spec.max_bytes:
            return spec
    raise ValueError(f"QR payload too long ({byte_len} bytes; max {_VERSION_SPECS[-1].max_bytes} bytes for V10-M)")


def _bch_remainder(val: int, poly: int, poly_bits: int) -> int:
    deg = poly_bits - 1
    v = val << deg
    while v.bit_length() >= poly_bits:
        v ^= poly << (v.bit_length() - poly_bits)
    return v


def compute_format_bits(mask: int) -> int:
    """Return the 15-bit masked BCH format info for ECC-M and mask 0..7."""
    data = (_ECC_M_FORMAT_BITS << 3) | (mask & 0b111)
    rem = _bch_remainder(data, 0x537, 11)
    return ((data << 10) | rem) ^ 0x5412


def compute_version_bits(version: int) -> int:
    """Return the 18-bit BCH version info for version >= 7."""
    rem = _bch_remainder(version, 0x1F25, 13)
    return (version << 12) | rem


def _encode_data_codewords(payload: bytes, spec: _VersionSpec) -> bytes:
    bits: list[int] = []

    def push(value: int, length: int) -> None:
        for shift in range(length - 1, -1, -1):
            bits.append((value >> shift) & 1)

    push(0b0100, 4)  # Byte mode indicator.
    push(len(payload), spec.count_bits)
    for b in payload:
        push(b, 8)
    capacity_bits = spec.total_data_cw * 8
    terminator = min(4, capacity_bits - len(bits))
    push(0, terminator)
    while len(bits) % 8 != 0:
        bits.append(0)
    out = bytearray()
    for i in range(0, len(bits), 8):
        byte = 0
        for bit in bits[i:i + 8]:
            byte = (byte << 1) | bit
        out.append(byte)
    pad_bytes = (0xEC, 0x11)
    pidx = 0
    while len(out) < spec.total_data_cw:
        out.append(pad_bytes[pidx & 1])
        pidx += 1
    return bytes(out)


def _interleave_codewords(data_cw: bytes, spec: _VersionSpec) -> bytes:
    data_blocks: list[bytes] = []
    ec_blocks: list[list[int]] = []
    offset = 0
    for count, size in spec.blocks:
        for _ in range(count):
            blk = data_cw[offset:offset + size]
            offset += size
            data_blocks.append(blk)
            ec_blocks.append(_rs_remainder(blk, spec.ec_per_block))
    out = bytearray()
    max_data = max(len(b) for b in data_blocks)
    for i in range(max_data):
        for b in data_blocks:
            if i < len(b):
                out.append(b[i])
    for i in range(spec.ec_per_block):
        for ec in ec_blocks:
            out.append(ec[i])
    return bytes(out)


def _mask_predicate(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    if mask == 7:
        return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0
    raise ValueError(f"invalid mask: {mask}")


def _build_base_matrix(spec: _VersionSpec) -> tuple[list[list[bool]], list[list[bool]]]:
    n = spec.size
    modules = [[False] * n for _ in range(n)]
    reserved = [[False] * n for _ in range(n)]

    def set_fn(r: int, c: int, dark: bool) -> None:
        if 0 <= r < n and 0 <= c < n:
            modules[r][c] = dark
            reserved[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if not (0 <= r < n and 0 <= c < n):
                    continue
                if 0 <= dr <= 6 and 0 <= dc <= 6:
                    dark = (
                        dr in (0, 6)
                        or dc in (0, 6)
                        or (2 <= dr <= 4 and 2 <= dc <= 4)
                    )
                else:
                    dark = False
                set_fn(r, c, dark)

    place_finder(0, 0)
    place_finder(0, n - 7)
    place_finder(n - 7, 0)

    # Alignment patterns (skip corners overlapping finder patterns).
    centers = spec.alignment
    for cr in centers:
        for cc in centers:
            if (cr == 6 and cc == 6) or (cr == 6 and cc == centers[-1]) or (cr == centers[-1] and cc == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) in (0, 2)
                    set_fn(cr + dr, cc + dc, dark)

    # Timing patterns.
    for i in range(8, n - 8):
        if not reserved[6][i]:
            set_fn(6, i, i % 2 == 0)
        if not reserved[i][6]:
            set_fn(i, 6, i % 2 == 0)

    # Dark module.
    set_fn(4 * spec.version + 9, 8, True)

    # Reserve format info areas.
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][n - 1 - i] = True
        reserved[n - 1 - i][8] = True

    # Reserve version info areas (version >= 7).
    if spec.version >= 7:
        for i in range(6):
            for j in range(3):
                reserved[i][n - 11 + j] = True
                reserved[n - 11 + j][i] = True

    return modules, reserved


def _place_format_and_version(modules: list[list[bool]], version: int, mask: int) -> None:
    n = len(modules)
    fmt = compute_format_bits(mask)
    # Bit 14 (MSB) .. Bit 0 (LSB).
    for i in range(15):
        dark = bool((fmt >> i) & 1)
        # Copy 1: around top-left finder.
        if i < 6:
            modules[i][8] = dark
        elif i == 6:
            modules[7][8] = dark
        elif i == 7:
            modules[8][8] = dark
        elif i == 8:
            modules[8][7] = dark
        else:
            modules[8][14 - i] = dark

        # Copy 2: bottom-left column & top-right row.
        if i < 8:
            modules[8][n - 1 - i] = dark
        else:
            modules[n - 15 + i][8] = dark

    if version >= 7:
        ver_bits = compute_version_bits(version)
        for i in range(18):
            dark = bool((ver_bits >> i) & 1)
            a = n - 11 + (i % 3)
            b = i // 3
            modules[b][a] = dark
            modules[a][b] = dark


def _data_coords(reserved: list[list[bool]]) -> list[tuple[int, int]]:
    n = len(reserved)
    coords: list[tuple[int, int]] = []
    col = n - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(n - 1, -1, -1) if upward else range(n)
        for r in rows:
            for c in (col, col - 1):
                if not reserved[r][c]:
                    coords.append((r, c))
        upward = not upward
        col -= 2
    return coords


def _penalty_score(modules: list[list[bool]]) -> int:
    n = len(modules)
    score = 0

    # Rule 1: runs of >= 5 identical modules in rows/cols.
    for is_row in (True, False):
        for i in range(n):
            run_val = modules[i][0] if is_row else modules[0][i]
            run_len = 1
            for j in range(1, n):
                val = modules[i][j] if is_row else modules[j][i]
                if val == run_val:
                    run_len += 1
                else:
                    if run_len >= 5:
                        score += 3 + (run_len - 5)
                    run_val = val
                    run_len = 1
            if run_len >= 5:
                score += 3 + (run_len - 5)

    # Rule 2: 2x2 solid blocks.
    for r in range(n - 1):
        for c in range(n - 1):
            v = modules[r][c]
            if v == modules[r][c + 1] == modules[r + 1][c] == modules[r + 1][c + 1]:
                score += 3

    # Rule 3: finder-like patterns in rows/cols.
    pat_a = (True, False, True, True, True, False, True, False, False, False, False)
    pat_b = (False, False, False, False, True, False, True, True, True, False, True)
    for r in range(n):
        row = modules[r]
        for c in range(n - 10):
            seg = tuple(row[c:c + 11])
            if seg == pat_a or seg == pat_b:
                score += 40
    for c in range(n):
        for r in range(n - 10):
            seg = tuple(modules[r + k][c] for k in range(11))
            if seg == pat_a or seg == pat_b:
                score += 40

    # Rule 4: dark module balance.
    dark_count = sum(1 for row in modules for cell in row if cell)
    pct = (dark_count * 100) / (n * n)
    prev5 = abs(int(pct // 5) * 5 - 50) // 5
    next5 = abs(int(pct // 5) * 5 + 5 - 50) // 5
    score += min(prev5, next5) * 10
    return score


def encode_qr_matrix(text: str) -> tuple[int, list[list[bool]]]:
    """Encode UTF-8 text into a QR code matrix (version, bool grid)."""
    payload = text.encode("utf-8")
    spec = _choose_version(len(payload))
    data_cw = _encode_data_codewords(payload, spec)
    full_cw = _interleave_codewords(data_cw, spec)

    base, reserved = _build_base_matrix(spec)
    coords = _data_coords(reserved)
    bits = []
    for byte in full_cw:
        for shift in range(7, -1, -1):
            bits.append(bool((byte >> shift) & 1))

    best_score: int | None = None
    best_matrix: list[list[bool]] | None = None
    for mask in range(8):
        mat = [row[:] for row in base]
        for idx, (r, c) in enumerate(coords):
            bit = bits[idx] if idx < len(bits) else False
            mat[r][c] = bit ^ _mask_predicate(mask, r, c)
        _place_format_and_version(mat, spec.version, mask)
        sc = _penalty_score(mat)
        if best_score is None or sc < best_score:
            best_score = sc
            best_matrix = mat

    assert best_matrix is not None
    return spec.version, best_matrix


def render_qr_svg(text: str, *, scale: int = 6, border: int = 4) -> str:
    """Render text as a compact, crisp SVG QR code."""
    if scale <= 0 or border < 0:
        raise ValueError("scale must be > 0 and border must be >= 0")
    _, matrix = encode_qr_matrix(text)
    n = len(matrix)
    total = (n + border * 2) * scale
    paths: list[str] = []
    for r, row in enumerate(matrix):
        for c, dark in enumerate(row):
            if dark:
                x = (c + border) * scale
                y = (r + border) * scale
                paths.append(f"M{x},{y}h{scale}v{scale}h-{scale}z")
    d = "".join(paths)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="{total}" height="{total}" shape-rendering="crispEdges">'
        f'<rect width="100%" height="100%" fill="#FFFFFF"/>'
        f'<path d="{d}" fill="#111111"/>'
        f"</svg>"
    )


def render_qr_data_uri(text: str, *, scale: int = 6, border: int = 4) -> str:
    """Return a base64 SVG data URI suitable for `<img src=...>` in Decky UI."""
    svg = render_qr_svg(text, scale=scale, border=border)
    b64 = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"
