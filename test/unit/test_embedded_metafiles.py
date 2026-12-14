"""Finding EMFs inside the containers that documents use."""

import gzip
import io
import struct
import zlib
from base64 import b64encode
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from pillow_wmf import emf

PICTURE = emf.Metafile.build([emf.fixed.Rectangle(0, 0, 9, 9)]).to_bytes()
SECTOR, MINI = 512, 64
FREE, END = 0xFFFFFFFF, 0xFFFFFFFE


@pytest.fixture
def module(load_script):
    return SimpleNamespace(**load_script("embedded_metafiles.py"))


def archive(**members):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as target:
        for name, data in members.items():
            target.writestr(name, data)
    return stream.getvalue()


def blip(data, *, compressed=True, identifiers=1, kind=0xF01A):
    instance = {0xF01A: 0x3D4, 0xF01B: 0x216}[kind] + identifiers - 1
    body = zlib.compress(data) if compressed else data
    header = struct.pack("<I4i2iIBB", len(data), *(0,) * 6, len(body), 0 if compressed else 0xFE, 0xFE)
    content = bytes(16 * identifiers) + header + body
    return struct.pack("<HHI", instance << 4, kind, len(content)) + content


def compound(**streams):
    """A small compound file: FAT, directory, mini FAT, the mini stream and the larger streams."""
    mini_links, mini_stream, large, entries = [], b"", b"", []
    links = [0xFFFFFFFD, END, END]
    for name, data in streams.items():
        small = len(data) < 4096
        unit = MINI if small else SECTOR
        chain = mini_links if small else links
        start, count = len(chain), -(-len(data) // unit)
        chain.extend([*range(start + 1, start + count), END])
        padded = data.ljust(count * unit, b"\0")
        if small:
            mini_stream += padded
        else:
            large += padded
        entries.append((name, 2, start, len(data)))
    start, count = len(links), -(-len(mini_stream) // SECTOR)
    links += [*range(start + 1, start + count), END] if count else []
    large += mini_stream.ljust(count * SECTOR, b"\0")
    entries.insert(0, ("Root Entry", 5, start, len(mini_stream)))

    directory = b""
    for name, kind, start, size in entries:
        encoded = name.encode("utf-16-le") + b"\0\0"
        directory += (
            struct.pack("<64sHBB", encoded, len(encoded), kind, 1) + bytes(48) + struct.pack("<IQ", start, size)
        )
    header = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(16) + struct.pack("<5H", 0x3E, 3, 0xFFFE, 9, 6)
    header += bytes(10) + struct.pack("<7I", 1, 1, 0, 4096, 2, 1, END) + struct.pack("<I", 0)
    header += struct.pack("<109I", 0, *(FREE,) * 108)
    assert len(directory) <= SECTOR and len(header) == SECTOR
    fat = struct.pack("<128I", *links, *(FREE,) * (128 - len(links)))
    mini_fat = struct.pack("<128I", *mini_links, *(FREE,) * (128 - len(mini_links)))
    return header + fat + directory.ljust(SECTOR, b"\0") + mini_fat + large


def test_bare_and_compressed_files(module):
    assert list(module.find(PICTURE)) == [("", PICTURE)]
    assert list(module.find(gzip.compress(PICTURE))) == [("gzip", PICTURE)]
    assert list(module.find(gzip.compress(PICTURE)[:20])) == []
    for data in (b"", b"text", PICTURE[:40]):
        assert list(module.find(data)) == []


def test_archives_within_archives(module):
    inner = archive(**{"xl/media/image1.emf": PICTURE, "xl/workbook.xml": b"<xml/>"})
    found = list(module.find(archive(**{"word/embeddings/a.xlsx": inner, "word/media/b.emf": PICTURE})))
    assert [name for name, _ in found] == ["word/embeddings/a.xlsx/xl/media/image1.emf", "word/media/b.emf"]
    deep = PICTURE
    for _ in range(module.MAX_DEPTH + 1):
        deep = archive(a=deep)
    assert list(module.find(deep)) == []


def test_damaged_archives_give_what_they_still_hold(module):
    data = bytearray(archive(**{"a.emf": PICTURE, "b.emf": PICTURE}))
    data[data.index(PICTURE) + 100] ^= 0xFF  # A wrong checksum.
    assert [name for name, _ in module.find(bytes(data))] == ["b.emf"]
    assert list(module.find(bytes(data[:60]))) == []


def test_pictures_of_binary_office_documents(module):
    pictures = blip(PICTURE) + blip(PICTURE, identifiers=2) + blip(PICTURE, compressed=False) + b"\x40\x3d\x1a\xf0"
    found = list(module.find(compound(Pictures=pictures, Data=blip(PICTURE) + bytes(5000))))
    assert [name for name, _ in found] == ["Pictures/blip0", "Pictures/blip1", "Pictures/blip2", "Data/blip0"]
    assert {data for _, data in found} == {PICTURE}


def test_uncompressed_streams_and_whole_documents(module):
    preview = bytes(6) + PICTURE + b"after"
    found = list(module.find(compound(OlePres000=preview, Package=archive(**{"a.emf": PICTURE}))))
    assert found == [("OlePres000/emf0", PICTURE), ("Package/a.emf", PICTURE)]


def test_excel_splits_its_drawing_group(module):
    drawing = blip(PICTURE)
    parts = (0x00EB, drawing[:50]), (0x003C, drawing[50:]), (0x000A, b""), (0x003C, b"other")
    workbook = b"".join(struct.pack("<HH", kind, len(data)) + data for kind, data in parts)
    assert list(module.find(compound(Workbook=workbook))) == [("Workbook/blip0", PICTURE)]


def test_text_documents(module):
    digits = PICTURE.hex().encode()
    lines = b"\r\n".join(digits[start : start + 78] for start in range(0, len(digits), 78))
    rtf = rb"{\rtf1 {\pict{\*\picprop x}\emfblip\picw100 " + lines + b"}}"
    assert list(module.find(rtf)) == [("rtf0", PICTURE)]
    flat = b'<?xml version="1.0"?><office:document><office:binary-data>%s</office:binary-data></office:document>'
    assert list(module.find(flat % b64encode(PICTURE))) == [("binary0", PICTURE)]


def test_wmfs_that_carry_an_emf(module, load_script):
    cases = {
        name: (recorder.to_bytes(), data) for name, recorder, data in load_script("embedded_emf_cases.py")["cases"]()
    }
    wmf, expected = cases["native"]
    assert list(module.find(wmf)) == [("enhanced-metafile", expected)]
    assert list(module.find(bytes.fromhex("d7cdc69a") + bytes(18) + wmf)) == [("enhanced-metafile", expected)]
    # In a stream, the first piece of a split EMF must not pass for a whole one.
    wmf, expected = cases["multiple-chunks"]
    found = list(module.find(compound(OlePres000=bytes(40) + wmf)))
    assert found == [("OlePres000/wmf0/enhanced-metafile", expected)]


def test_damaged_compound_files_end(module):
    whole = compound(Data=blip(PICTURE) + bytes(5000), Small=b"x" * 100)
    for size in range(0, len(whole), 97):
        list(module.find(whole[:size]))
    for offset in range(8, 2048, 3):
        damaged = bytearray(whole)
        damaged[offset] ^= 0x55
        list(module.find(bytes(damaged)))


def test_emf_plus_comments(module):
    with_comment = emf.Metafile.build([emf.variable.Comment(b"EMF+")]).to_bytes()
    assert module.has_emf_plus(with_comment)
    assert module.has_emf_plus(with_comment[:-20])
    assert not module.has_emf_plus(PICTURE)
    assert not module.has_emf_plus(PICTURE + b"EMF+")
    assert not module.has_emf_plus(b"EMF+")
