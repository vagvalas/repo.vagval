"""The checklist dialog's images (resources/skins/default/media/ of the wizard) and tools/make_checklist_media.py,
which draws them (pure: no Kodi modules)."""

import os
import struct
import zlib

import hub_fakes  # noqa: F401  (puts tools/ on sys.path)
import make_checklist_media

ADDON = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "matrix", "plugin.program.vagval")
MEDIA = os.path.join(ADDON, "resources", "skins", "default", "media")
SIZES = {"vagval-white.png": 16, "vagval-radio-off.png": 64, "vagval-radio-on.png": 64}
SIGNATURE = b"\x89PNG\r\n\x1a\n"


def read(name):
    with open(os.path.join(MEDIA, name), "rb") as fh:
        return fh.read()


def chunks(data):
    """(type, body) of each chunk of a PNG, its CRC checked."""
    out, pos = [], len(SIGNATURE)
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        kind, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])
        assert crc == zlib.crc32(kind + body) & 0xFFFFFFFF
        out.append((kind, body))
        pos += 12 + length
    return out


def alpha(data, x, y):
    """The alpha of pixel (x, y) of an 8-bit RGBA PNG whose rows are unfiltered."""
    (_, ihdr), = [c for c in chunks(data) if c[0] == b"IHDR"]
    width = struct.unpack(">I", ihdr[:4])[0]
    raw = zlib.decompress(b"".join(body for kind, body in chunks(data) if kind == b"IDAT"))
    row = raw[y * (1 + 4 * width):(y + 1) * (1 + 4 * width)]
    assert row[0] == 0  # filter type None
    return row[1 + 4 * x + 3]


def test_the_three_images_are_rgba_pngs_of_their_size():
    for name, size in SIZES.items():
        data = read(name)
        assert data.startswith(SIGNATURE)
        found = chunks(data)
        assert found[0][0] == b"IHDR" and found[-1] == (b"IEND", b"")
        width, height, depth, colour, _, _, _ = struct.unpack(">IIBBBBB", found[0][1])
        assert (width, height, depth, colour) == (size, size, 8, 6)  # 8-bit RGBA


def test_the_script_reproduces_them_byte_for_byte():
    made = make_checklist_media.make_media()
    assert set(made) == set(SIZES)
    for name, data in made.items():
        assert data == read(name), name


def test_the_white_square_is_opaque():
    data = read("vagval-white.png")
    assert {alpha(data, x, y) for x in range(16) for y in range(16)} == {255}


def test_the_off_button_is_an_empty_ring_and_the_on_button_has_a_dot():
    off, on = read("vagval-radio-off.png"), read("vagval-radio-on.png")
    assert alpha(off, 32, 32) == 0 and alpha(on, 32, 32) == 255  # the centre
    assert alpha(off, 32, 4) == 255 and alpha(on, 32, 4) == 255  # on the ring
    assert alpha(off, 32, 10) == 0 and alpha(on, 32, 10) == 0  # between the ring and the dot
    assert alpha(off, 0, 0) == 0 and alpha(on, 0, 0) == 0  # a corner
    edge = {alpha(off, x, y) for x in range(64) for y in range(64)}
    assert any(0 < a < 255 for a in edge)  # anti-aliased
