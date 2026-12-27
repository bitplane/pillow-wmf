"""The metafiles that documents have inside, through whatever containers there are around them."""

import base64
import gzip
import tracemalloc
import warnings
import zipfile
import zlib
from contextlib import contextmanager
from io import BytesIO
from struct import pack

import pytest
from PIL import Image
from test_document_pictures import blip, help_picture
from test_wrapped import EMF, METAFILEPICT, PLACEABLE, WMF, clp, embedding, native, ole1, ole2, package, pict16

import pillow_wmf
from pillow_wmf import Limits, ResourceLimitError
from pillow_wmf.constants import MM_ANISOTROPIC

FREE, END, FAT = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD
SIZED = (72, 36)  # What the helpers say, 2540 by 1270 in 0.01 mm.
TEXT = b"Some text of the document. " * 9


def compound(streams, sector=512, mini=64, cutoff=4096, scattered=False):
    """A compound file, MS-CFB, with streams by path. Scattered, no two sectors of one follow each other."""
    storages = sorted({"/".join(path.split("/")[:n]) for path in streams for n in range(1, path.count("/") + 1)})
    paths = ["", *storages, *streams]
    fat, body = [], []

    def put(data):
        """Add data in sectors, and give the first."""
        pieces = [data[at : at + sector].ljust(sector, b"\0") for at in range(0, len(data), sector)]
        places = []
        for piece in pieces:
            if scattered:
                body.append(b"\xee" * sector)
                fat.append(FREE)
            places.append(len(body))
            body.append(piece)
            fat.append(END)
        for place, following in zip(places, places[1:], strict=False):
            fat[place] = following
        return places[0] if places else END

    small, small_fat, first = b"", [], {}
    for path, data in streams.items():
        if len(data) >= cutoff:
            first[path] = put(data)
            continue
        count = -(-len(data) // mini)
        first[path] = len(small_fat) if count else END
        small_fat += [len(small_fat) + 1 + index for index in range(count - 1)] + [END] * bool(count)
        small += data.ljust(count * mini, b"\0")

    def entry(index, path):
        kind = 5 if not path else 2 if path in streams else 1
        inside = [n for n, other in enumerate(paths) if other and other.rpartition("/")[0] == path and n != index]
        beside = [n for n, other in enumerate(paths) if path and other and n > index]
        beside = [n for n in beside if paths[n].rpartition("/")[0] == path.rpartition("/")[0]]
        name = (path.rpartition("/")[2] or "Root Entry").encode("utf-16le") + bytes(2)
        start, size = (first[path], len(streams[path])) if kind == 2 else (0, 0)
        if kind == 5:
            start, size = small_start, len(small)
        links = (FREE, beside[0] if beside else FREE, inside[0] if inside and kind != 2 else FREE)
        return pack("<64sHBB3I36xIQ", name, len(name), kind, 1, *links, start, size)

    small_start = put(small)
    directory = put(b"".join(entry(index, path) for index, path in enumerate(paths)))
    small_table = put(b"".join(pack("<I", number) for number in small_fat).ljust(sector, b"\xff"))
    tables = 1
    while (len(fat) + tables) * 4 > tables * sector:
        tables += 1
    listed = list(range(len(fat), len(fat) + tables))
    table = b"".join(pack("<I", number) for number in fat + [FAT] * tables).ljust(tables * sector, b"\xff")
    header = pack("<8s16x5H6x", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", 62, 3, 0xFFFE, sector.bit_length() - 1, 6)
    header += pack("<9I", 0, tables, directory, 0, cutoff, small_table, 1, END, 0)
    header += pack("<109I", *listed, *[FREE] * (109 - tables))
    return header.ljust(sector, b"\0") + b"".join(body) + table


def zipped(files):
    out = BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return out.getvalue()


def rtf(*groups):
    return rb"{\rtf1\ansi{\fonttbl{\f0 Arial;}}Text " + b" ".join(groups) + rb"\par More}"


def digits(data):
    """Hexadecimal in lines that end in the middle of a byte."""
    text = data.hex().encode()
    return b"\r\n".join(text[at : at + 77] for at in range(0, len(text), 77))


def workbook(data, step=700):
    """An Excel file, in the records of which a picture goes on in others."""
    pieces = [data[at : at + step] for at in range(0, len(data), step)]
    records = [(0x809, bytes(16)), (0xEB, pieces[0]), *((0x3C, piece) for piece in pieces[1:]), (0x0A, b"")]
    return b"".join(pack("<HH", kind, len(body)) + body for kind, body in records)


def mailed(text):
    """The RTF of a mail, MS-OXRTFCP, as literals after a match with what the window has before."""
    start = rb"{\rtf1\ansi"
    assert text.startswith(start)
    codes = [pack(">H", 0 << 4 | len(start) - 2)] + [bytes((byte,)) for byte in text[len(start) :]]
    groups = [codes[at : at + 8] for at in range(0, len(codes), 8)]
    packed = b"".join(bytes((not index,)) + b"".join(group) for index, group in enumerate(groups))
    return pack("<II4sI", len(packed) + 12, len(text), b"LZFu", 0) + packed


def drawing(data, old=False, piece=40):
    """A drawing of Visio with the data twice, in pieces: as streams that pointers in another lead to, and as chunks."""
    body = b"Visio (TM) Drawing\r\n".ljust(26, b"\0") + pack("<HII", 5 if old else 11, 0, 0) + bytes(18)

    def add(content):
        """Pack a stream, as literals alone, and give the start and the size of it."""
        nonlocal body
        content = bytes(4) + content
        start = len(body)
        body += b"".join(b"\xff" + content[at : at + 8] for at in range(0, len(content), 8))
        return start, len(body) - start

    def pointer(kind, start, length, format):
        if old:
            return pack("<HHIII", kind, format, 0, start, length)
        return pack("<IIIIH", kind, 0, start, length, format)

    pieces = [data[at : at + piece] for at in range(0, len(data), piece)]
    heads = [
        pack("<HHII", 0x1F, n, 0, len(part)) if old else pack("<4IHB", 0x1F, n, 0, len(part), 3, 84)
        for n, part in enumerate(pieces)
    ]
    chunks = add(TEXT + b"".join(head + part for head, part in zip(heads, pieces, strict=True)) + TEXT)
    # The first pointer leads to the start of the file, and the last to the first stream again.
    pointers = [pointer(0x15, 0, 99, 0xD0), *(pointer(0x1F, *add(part), 0x46) for part in pieces)]
    pointers += [pointer(0x15, *chunks, 0xD2)] * 2
    count = pack("<H", len(pointers)) if old else pack("<II", len(pointers), 0)
    table = add((bytes(130) if old else pack("<I", 140).ljust(140, b"\0")) + count + b"".join(pointers))
    return body[:36] + pointer(0x14, *table, 0x52).ljust(18, b"\0") + body[54:]


def before(data, size, field, pict):
    """The header of ``size`` bytes that Word and Write put before a WMF, which says its own size at ``field``."""
    header = bytearray(size)
    header[pict : pict + 8] = pack("<4h", MM_ANISOTROPIC, 2540, 1270, 0)
    header[field : field + 2] = pack("<H", size)
    return TEXT + bytes(header) + data


MANY = {f"Storage {n}/Stream {m}": bytes(9 * n * m) for n in range(5) for m in range(9)}
ANY = {
    "nothing": lambda data: (data, [""]),
    "a file of any format": lambda data: (TEXT + data + TEXT, [""]),
    "a compound file": lambda data: (
        compound({"WordDocument": TEXT, "ObjectPool/_1/\3META": data}),
        ["ObjectPool/_1/\3META"],
    ),
    "a scattered compound file": lambda data: (
        compound(MANY | {"Data": TEXT * 200 + data + TEXT}, scattered=True),
        ["Data"],
    ),
    "a compound file of large sectors": lambda data: (compound({"A": data}, sector=4096), ["A"]),
    "a compound file in another": lambda data: (compound({"A/B": compound({"C": data})}), ["A/B/C"]),
    "an Office file": lambda data: (zipped({"a.xml": TEXT, "word/media/image1.emf": data}), ["word/media/image1.emf"]),
    "a packed file in an Office file": lambda data: (zipped({"image1.wmz": gzip.compress(data)}), ["image1.wmz"]),
    "a file within files": lambda data: (
        zipped({"a.docx": zipped({"b.bin": compound({"\1Ole10Native": native(package(data))})})}),
        ["a.docx/b.bin/\1Ole10Native"],
    ),
    "an archive in a file of any format": lambda data: (TEXT + zipped({"a": data}) + TEXT, ["a"]),
    "a workbook": lambda data: (compound({"Workbook": workbook(TEXT * 9 + data)}), ["Workbook"]),
    "an old workbook": lambda data: (workbook(TEXT + data, 50), [""]),
    "an object of a presentation": lambda data: (
        compound({"PowerPoint Document": deflated(compound({"CONTENTS": data}))}),
        ["PowerPoint Document/CONTENTS"],
    ),
    "a mail": lambda data: (b"Subject: A\r\n\r\n" + base64.encodebytes(data) + b"--end--\r\n", [""]),
    "a file as XML": lambda data: (b"<binData>" + base64.b64encode(data) + b"</binData>", [""]),
    "RTF in digits": lambda data: (rtf(rb"{\pict\emfblip " + digits(data) + b"}"), [""]),
    "RTF in binary": lambda data: (rtf(rb"{\pict\emfblip\bin%d " % len(data) + data + b"}"), [""]),
    "an object in RTF": lambda data: (
        rtf(rb"{\object\objemb{\*\objdata " + digits(embedding(b"", data)) + b"}{\\result none}}"),
        [""],
    ),
    "a drawing of Visio": lambda data: (compound({"VisioDocument": drawing(data)}), ["VisioDocument"] * 2),
    "a drawing of Visio 5": lambda data: (compound({"VisioDocument": drawing(data, old=True)}), ["VisioDocument"] * 2),
    "a mail of Outlook": lambda data: (
        compound({"__substg1.0_10090102": mailed(rtf(rb"{\pict\emfblip " + digits(data) + b"}"))}),
        ["__substg1.0_10090102"],
    ),
}


def deflated(data):
    packed = zlib.compress(data)
    return TEXT + pack("<HHII", 0x10, 0x1011, len(packed) + 4, len(data)) + packed + TEXT


@pytest.mark.parametrize("wrap", ANY.values(), ids=ANY)
@pytest.mark.parametrize("data", (WMF, PLACEABLE, EMF), ids=("WMF", "placeable WMF", "EMF"))
def test_a_metafile_is_found_in(data, wrap):
    document, places = wrap(data)
    found = list(pillow_wmf.metafiles(document))
    assert [(one.place, one.data) for one in found] == [(place, data) for place in places]
    with found[0].open() as image, Image.open(BytesIO(data)) as expected:
        assert (image.format, image.size) == (expected.format, expected.size)
        image.load(size=(80, 60))
        expected.load(size=(80, 60))
        assert image.tobytes() == expected.tobytes()


WITH_SIZE = {
    "Word 97": before(WMF, 68, 4, 6),
    "Word 6": before(WMF, 58, 4, 6),
    "Write": before(WMF, 40, 30, 0),
    "an object of Write": TEXT + embedding(ole1(WMF)) + TEXT,
    "a thumbnail": compound({"\5SummaryInformation": TEXT + pack("<IiI", 999, -1, METAFILEPICT) + pict16(WMF)}),
    "a presentation of OLE 2": compound({"\2OlePres000": ole2(WMF)}),
    "a clipboard file": clp(0xC350, (METAFILEPICT, pict16(WMF))),
    "a picture of Office": compound({"Pictures": bytes(8) + blip(WMF)}),
    "a help file": TEXT + help_picture(WMF, 2) + TEXT,
    "RTF": rtf(rb"{\pict{\*\picprop{\sp{\sn a}{\sv 12}}}\wmetafile8\picw2540\pich1270 " + digits(WMF) + b"}"),
}


@pytest.mark.parametrize("document", WITH_SIZE.values(), ids=WITH_SIZE)
def test_the_document_gives_the_size(document):
    (found,) = pillow_wmf.metafiles(document)
    assert found.data == WMF
    with found.open() as image:
        assert (image.size, image.info["dpi"]) == (SIZED, (72, 72))


def test_an_emf_has_its_own_size_whatever_is_before_it():
    (found,) = pillow_wmf.metafiles(TEXT + pict16(EMF))
    assert found.pict is None
    with found.open() as image, Image.open(BytesIO(EMF)) as expected:
        assert image.size == expected.size


def test_all_are_found_in_their_order():
    parts = [WMF, EMF, blip(EMF, "EMF"), PLACEABLE, blip(WMF), help_picture(WMF, 3)]
    found = [one.data for one in pillow_wmf.metafiles(TEXT.join(parts))]
    assert found == [WMF, EMF, EMF, PLACEABLE, WMF, WMF]


def test_what_follows_an_archive_is_looked_through_too():
    document = TEXT + zipped({"a": EMF, "b": TEXT}) + TEXT + zipped({"c": PLACEABLE}) + WMF
    assert [(one.place, one.data) for one in pillow_wmf.metafiles(document)] == [
        ("a", EMF),
        ("c", PLACEABLE),
        ("", WMF),
    ]


def test_a_metafile_within_another_is_not_one_of_the_document():
    recorder = pillow_wmf.Recorder("emf")
    recorder.gdi_comment(EMF)
    outer = recorder.to_bytes()
    assert [one.data for one in pillow_wmf.metafiles(TEXT + outer)] == [outer]


@pytest.mark.parametrize(
    "other", (b"", TEXT, WMF[:-6], EMF[:90], b"lp\1\0" * 99, b"PK\3\4" * 99, b"{\\rtf1 {\\pict zz")
)
def test_nothing_is_found_where_there_is_no_complete_one(other):
    assert list(pillow_wmf.metafiles(TEXT + other)) == []


def test_a_path_and_an_open_file_are_taken(tmp_path):
    path = tmp_path / "a.doc"
    path.write_bytes(TEXT + WMF)
    with path.open("rb") as file:
        assert list(pillow_wmf.metafiles(path)) == list(pillow_wmf.metafiles(file))


def test_what_cannot_be_read_is_said():
    document = bytearray(zipped({"a": TEXT, "b": WMF}))
    document[document.index(b"PK\3\4") + 32] ^= 0xFF
    with pytest.warns(UserWarning, match="Can't look for metafiles in a"):
        assert [one.place for one in pillow_wmf.metafiles(bytes(document))] == ["b"]


BOMBS = (zipped({"a": bytes(1 << 20)}), deflated(compound({"A": bytes(1 << 20)})), gzip.compress(bytes(1 << 20)))


@pytest.mark.parametrize("document", (*BOMBS, blip(EMF + bytes(1 << 20), "EMF")))
def test_parts_that_unpack_to_too_much_are_refused(document, monkeypatch):
    monkeypatch.setattr("pillow_wmf.limits.MAX_MEMORY", 1 << 19)
    with pytest.raises(ResourceLimitError):
        list(pillow_wmf.metafiles(document, limits=Limits(max_bytes=1 << 15)))


def repeated_sector():
    """A compound file whose table of 64 KB sectors is one of them, 4,000 times."""
    sector = 1 << 16
    head = pack("<8s16x5H6x", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", 62, 3, 0xFFFE, 16, 6)
    head += pack("<9I", 0, 0, END, 0, 4096, END, 0, 0, 1) + b"\xff" * 4 * 109
    return head.ljust(sector, b"\0") + pack("<16384I", *[1] * 4000, *[FREE] * 12383, END) + bytes(sector)


def deep_storages():
    return compound({"/".join(["x" * 30] * 300): b""})


@pytest.mark.parametrize("document", (repeated_sector, deep_storages))
def test_a_small_compound_file_takes_little_memory(document):
    data = document()
    with _memory(16 * len(data)):
        assert list(pillow_wmf.metafiles(data)) == []


def streams_of_the_same_sectors():
    document = bytearray(compound({f"{index:02}": bytes(1 << (12 if index else 16)) for index in range(20)}))
    first, *others = (document.index(f"{index:02}".encode("utf-16le") + bytes(60)) for index in range(20))
    for at in others:
        document[at + 116 : at + 128] = document[first + 116 : first + 128]  # The first sector and the size.
    return bytes(document)


def archives_over_each_other():
    """Ends of archives that all begin before the same directory, which no one can read."""
    directory = (b"PK\x01\x02" + bytes(42)) * 300
    starts = b"PK\x03\x04" * 200
    document = starts + directory + b"PK\x05\x06" + b"\xff" * 18
    for start in range(4, len(starts), 4):
        size = len(document) - len(starts)
        document += pack("<4s4x2H2IH", b"PK\x05\x06", 300, 300, size, len(starts) - start, 0)
    return document


def pieces_over_each_other():
    """A drawing of Visio with an object of 50 pieces, each nearly all of the file."""
    body = b"Visio (TM) Drawing\r\n".ljust(26, b"\0") + pack("<H8x", 11)
    pointers = b"".join(pack("<4IH", 0x1F, 0, 64, 60000 - index, 0) for index in range(50))
    body += pack("<4IH", 0x14, 0, 54, 12 + len(pointers), 0x50) + pack("<3I", 4, 50, 0) + pointers
    return body.ljust(1 << 16, b"\0")


@pytest.mark.parametrize("document", (streams_of_the_same_sectors, archives_over_each_other, pieces_over_each_other))
def test_what_names_the_same_bytes_again_counts_again(document, monkeypatch):
    data = document()
    monkeypatch.setattr("pillow_wmf.limits.MAX_MEMORY", 1 << 19)
    with _quiet(), _memory(1 << 21), pytest.raises(ResourceLimitError):
        list(pillow_wmf.metafiles(data, limits=Limits(max_bytes=1 << 15)))


@pytest.mark.parametrize(
    "document",
    (
        # Headers of WMFs, from each of which there are 25,000 records and no end; it took 15 seconds.
        TEXT
        + (pack("<3HIHIH", 1, 9, 0x300, 0x7FFFFFFF, 0, 0x7FFFFFFF, 0) * 8000).ljust(1179668, b"\xff")
        + pack("<IH", 3, 0x107) * 25000,
        pack("<HHII4s", 0x10, 0x1011, 0x7FFFFFFF, 100, b"\xff" * 4) * 100000,
    ),
    ids=("WMF", "PowerPoint"),
)
def test_false_starts_are_soon_done(document):
    assert list(pillow_wmf.metafiles(document)) == []


def test_a_part_may_be_larger_than_a_metafile():
    document = zipped({"video.mp4": bytes(1 << 20), "a.wmf": WMF})
    assert [one.place for one in pillow_wmf.metafiles(document, limits=Limits(max_bytes=1 << 16))] == ["a.wmf"]


def test_a_size_that_lies_does_not_go_back():
    assert list(pillow_wmf.metafiles(TEXT + pack("<II4sI", 0, 0, b"LZFu", 0) + TEXT)) == []
    assert list(pillow_wmf.metafiles(TEXT + pack("<II4sI", 0x80000000, 0, b"LZFu", 0) + WMF)) == []


@contextmanager
def _memory(most):
    tracemalloc.start()
    try:
        yield
        assert tracemalloc.get_traced_memory()[1] < most
    finally:
        tracemalloc.stop()


@contextmanager
def _quiet():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        yield


def test_damaged_documents_end():
    """Whatever is changed in them: with sectors in circles, sizes that lie and archives that are cut."""
    for wrap in ANY.values():
        document = wrap(WMF)[0]
        for at in range(0, len(document), max(1, len(document) // 60)):
            for value in (b"\0\0\0\0", b"\xff\xff\xff\xff", b"\1\0\0\0"):
                with _quiet():
                    list(pillow_wmf.metafiles(document[:at] + value + document[at + 4 :]))
            with _quiet():
                list(pillow_wmf.metafiles(document[:at]))
