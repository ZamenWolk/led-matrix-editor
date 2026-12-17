"""Wire format for the HUB75 playlist firmware (hass-free, pure Python).

One MQTT message per frame. 20-byte big-endian header:

    0  u8   format    1
    1  u8   encoding  0 = raw RGB565, 1 = RLE
    2  u16  flags     0 (reserved)
    4  u32  version   playlist id (never 0)
    8  u16  index     0-based position in the playlist
    10 u16  count     number of frames
    12 u32  ms        display time
    16 u16  width
    18 u16  height

then the pixels, row by row from the top-left corner:

    raw: width*height RGB565 pixels, 2 bytes each, big-endian
    RLE: PackBits on 16-bit pixels. Control byte c:
         0x00..0x7F  c+1 literal pixels follow
         0x80..0xFF  one pixel follows, repeated (c & 0x7F) + 2 times
"""

from __future__ import annotations

import struct
import zlib

FORMAT_VERSION = 1
ENC_RAW = 0
ENC_RLE = 1
HEADER = struct.Struct(">BBHIHHIHH")
HEADER_BYTES = HEADER.size  # 20
MAX_FRAMES = 1024  # firmware limit
MIN_DURATION_MS = 50  # firmware clamps anything lower

assert HEADER_BYTES == 20


def rgb_to_rgb565_be(rgb: bytes) -> bytes:
    """Pack packed-RGB24 bytes into big-endian RGB565 (truncating, like the usual 565 packers)."""
    r, g, b = rgb[0::3], rgb[1::3], rgb[2::3]
    out = bytearray(len(r) * 2)
    out[0::2] = bytes((rr & 0xF8) | (gg >> 5) for rr, gg in zip(r, g))
    out[1::2] = bytes(((gg & 0x1C) << 3) | (bb >> 3) for gg, bb in zip(g, b))
    return bytes(out)


def rgb565_be_to_rgb(raw: bytes) -> bytes:
    """Expand big-endian RGB565 to RGB24 exactly as the firmware does (bit replication)."""
    hi, lo = raw[0::2], raw[1::2]
    out = bytearray(len(hi) * 3)
    r5 = [h >> 3 for h in hi]
    g6 = [((h & 7) << 3) | (l >> 5) for h, l in zip(hi, lo)]
    b5 = [l & 0x1F for l in lo]
    out[0::3] = bytes((v << 3) | (v >> 2) for v in r5)
    out[1::3] = bytes((v << 2) | (v >> 4) for v in g6)
    out[2::3] = bytes((v << 3) | (v >> 2) for v in b5)
    return bytes(out)


def rle_encode(raw: bytes) -> bytes:
    """PackBits over 16-bit pixels. Runs of >=3 become repeats, the rest literals."""
    px = [raw[i : i + 2] for i in range(0, len(raw), 2)]
    n = len(px)
    out = bytearray()
    lit: list[bytes] = []

    def flush() -> None:
        while lit:
            chunk = lit[:128]
            del lit[:128]
            out.append(len(chunk) - 1)
            out.extend(b"".join(chunk))

    i = 0
    while i < n:
        j = i + 1
        while j < n and j - i < 129 and px[j] == px[i]:
            j += 1
        if j - i >= 3:
            flush()
            out.append(0x80 | (j - i - 2))
            out.extend(px[i])
        else:
            lit.extend(px[i:j])
        i = j
    flush()
    return bytes(out)


def rle_decode(data: bytes, pixels: int) -> bytes:
    """Inverse of rle_encode; raises ValueError on malformed input (mirrors the firmware check)."""
    out = bytearray()
    i, total, n_bytes = 0, 0, len(data)
    while i < n_bytes:
        c = data[i]
        i += 1
        if c & 0x80:
            n = (c & 0x7F) + 2
            if i + 2 > n_bytes or total + n > pixels:
                raise ValueError("bad RLE repeat")
            out.extend(data[i : i + 2] * n)
            i += 2
        else:
            n = c + 1
            if i + 2 * n > n_bytes or total + n > pixels:
                raise ValueError("bad RLE literal")
            out.extend(data[i : i + 2 * n])
            i += 2 * n
        total += n
    if total != pixels:
        raise ValueError(f"RLE covers {total} pixels, expected {pixels}")
    return bytes(out)


def encode_pixels(raw565: bytes) -> tuple[int, bytes]:
    """Return (encoding, payload): whichever of raw / RLE is smaller."""
    rle = rle_encode(raw565)
    if len(rle) < len(raw565):
        return ENC_RLE, rle
    return ENC_RAW, raw565


def compute_version(
    frames: list[tuple[bytes, int]], width: int, height: int, salt: int = 0
) -> int:
    """Content-derived playlist id: identical content gives an identical (non-zero) version,
    so the firmware ignores a redundant resend. `salt` forces a new id for the same content."""
    crc = zlib.crc32(struct.pack(">HHHI", width, height, len(frames), salt & 0xFFFFFFFF))
    for raw, ms in frames:
        crc = zlib.crc32(struct.pack(">I", ms), crc)
        crc = zlib.crc32(raw, crc)
    return crc or 1


def build_message(
    *,
    encoding: int,
    payload: bytes,
    version: int,
    index: int,
    count: int,
    duration_ms: int,
    width: int,
    height: int,
) -> bytes:
    return (
        HEADER.pack(
            FORMAT_VERSION, encoding, 0, version, index, count, duration_ms, width, height
        )
        + payload
    )


def parse_message(msg: bytes) -> dict:
    """Decode a frame message the way the firmware does (used by tests and the dev tools)."""
    if len(msg) < HEADER_BYTES:
        raise ValueError("frame too short")
    fmt, enc, flags, version, index, count, ms, w, h = HEADER.unpack_from(msg)
    body = msg[HEADER_BYTES:]
    pixels = w * h
    if enc == ENC_RAW:
        if len(body) != pixels * 2:
            raise ValueError("raw payload size mismatch")
        raw = body
    elif enc == ENC_RLE:
        raw = rle_decode(body, pixels)
    else:
        raise ValueError(f"unknown encoding {enc}")
    return {
        "format": fmt,
        "encoding": enc,
        "flags": flags,
        "version": version,
        "index": index,
        "count": count,
        "duration_ms": ms,
        "width": w,
        "height": h,
        "raw565": raw,
    }
