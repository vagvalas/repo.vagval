#!/usr/bin/env python3
"""Draws the images of the wizard's checklist dialog into
matrix/plugin.program.vagval/resources/skins/default/media/, with the standard library alone:

- vagval-white.png: a small solid white square; the dialog tints it (colordiffuse) for its panel, header bar, focus
  bar and buttons;
- vagval-radio-off.png: a white ring on transparent, 64x64: a row's round button when the row is not ticked;
- vagval-radio-on.png: the same ring with a filled dot in its centre: the button when the row is ticked.

Edges are anti-aliased by supersampling (SUPERSAMPLE x SUPERSAMPLE samples a pixel). The pixels are white
everywhere, only their alpha changes, so a tinted edge never darkens.

The PNGs hold their pixels in stored (uncompressed) deflate blocks, so their bytes depend on this script alone and not
on the zlib it runs with; tests/test_checklist_media.py checks that it reproduces the committed files byte for byte.
The addon zip compresses them anyway. Run it from anywhere:

    python3 tools/make_checklist_media.py

Python 3.8 or newer.
"""

import os
import struct
import zlib
from typing import Callable, Dict, List

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MEDIA = os.path.join(REPO, "matrix", "plugin.program.vagval", "resources", "skins", "default", "media")

WHITE_SIZE = 16
RADIO_SIZE = 64
SUPERSAMPLE = 8
RING_OUTER = 30.0  # radii in pixels, from the centre of the 64x64 image
RING_INNER = 24.5
DOT = 14.0

_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_STORED_BLOCK = 65535  # the most a stored deflate block holds


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def _zlib_stored(data: bytes) -> bytes:
    """data as a zlib stream of stored deflate blocks (no compression)."""
    blocks = [data[start:start + _STORED_BLOCK] for start in range(0, len(data), _STORED_BLOCK)] or [b""]
    out = [b"\x78\x01"]  # deflate, 32 KB window, no preset dictionary; the header checksum holds
    for number, block in enumerate(blocks):
        final = 1 if number == len(blocks) - 1 else 0
        out.append(struct.pack("<BHH", final, len(block), len(block) ^ 0xFFFF) + block)
    out.append(struct.pack(">I", zlib.adler32(data) & 0xFFFFFFFF))
    return b"".join(out)


def png(size: int, alphas: List[List[int]]) -> bytes:
    """A size x size 8-bit RGBA PNG of white pixels with the given alpha (rows of columns)."""
    raw = b"".join(b"\x00" + b"".join(bytes((255, 255, 255, a)) for a in row) for row in alphas)
    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # 8 bits, RGBA, deflate, no filter, no interlace
    return _SIGNATURE + _chunk(b"IHDR", header) + _chunk(b"IDAT", _zlib_stored(raw)) + _chunk(b"IEND", b"")


def coverage(size: int, inside: Callable[[float], bool]) -> List[List[int]]:
    """The alpha of each pixel: 255 times the share of its samples whose squared distance from the image's centre
    inside() accepts, rounded."""
    centre = size / 2.0
    samples = SUPERSAMPLE * SUPERSAMPLE
    offsets = [(n + 0.5) / SUPERSAMPLE for n in range(SUPERSAMPLE)]
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            hits = 0
            for oy in offsets:
                dy = y + oy - centre
                for ox in offsets:
                    dx = x + ox - centre
                    if inside(dx * dx + dy * dy):
                        hits += 1
            row.append((hits * 255 + samples // 2) // samples)
        rows.append(row)
    return rows


def _ring(d2: float) -> bool:
    return RING_INNER * RING_INNER <= d2 <= RING_OUTER * RING_OUTER


def _ring_and_dot(d2: float) -> bool:
    return _ring(d2) or d2 <= DOT * DOT


def make_media() -> Dict[str, bytes]:
    """file name -> PNG bytes of each image."""
    return {
        "vagval-white.png": png(WHITE_SIZE, [[255] * WHITE_SIZE for _ in range(WHITE_SIZE)]),
        "vagval-radio-off.png": png(RADIO_SIZE, coverage(RADIO_SIZE, _ring)),
        "vagval-radio-on.png": png(RADIO_SIZE, coverage(RADIO_SIZE, _ring_and_dot)),
    }


def main() -> None:
    os.makedirs(MEDIA, exist_ok=True)
    for name, data in sorted(make_media().items()):
        path = os.path.join(MEDIA, name)
        with open(path, "wb") as fh:
            fh.write(data)
        print("%s (%d bytes)" % (os.path.relpath(path, REPO), len(data)))


if __name__ == "__main__":
    main()
