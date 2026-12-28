"""Print spool files of Windows 95 and 98, which name an EMF file for each page.

They are made here, in the bytes that Windows 95 and 98 were seen to write.
"""

import os
import random
import re
import zipfile
from contextlib import nullcontext
from io import BytesIO
from struct import pack

import pytest
from PIL import Image, ImageSequence, UnidentifiedImageError

from pillow_wmf import FormatError, Limits, Metafile, RasterContext, Recorder, play, render
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.emf import spool_list
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.plugin import EmfImageFile, WmfImageFile
from pillow_wmf.signatures import SPOOL_LIST_KINDS, is_spool_list, is_wrapper

HEADER = b"\x1a\x1b\x1bSpool"
TEMP = "C:\\WINDOWS\\TEMP\\"
NAMES = "~EMF0A31.TMP", "~EMF0A32.TMP", "~EMF1105.TMP"


def record(kind, data=b"", reserved=2):
    return pack("<3sBI", kind, reserved, 8 + len(data)) + data


def page(number, *paths):
    files = [record(b"FTM", path if isinstance(path, bytes) else path.encode("cp1252") + b"\0") for path in paths]
    return record(b"STP", pack("<HHI", number, 2, 0)) + b"".join(files) + record(b"ENP")


LAST = record(b"END")


def listed(*pages, header=HEADER, end=LAST):
    # Of the document, two offsets from the start of the record: of its name and of what follows that, here the end.
    title = b"A document\0"
    start = record(b"\5\0\0", bytes(212)) + record(b"STD", pack("<II", 16, 16 + len(title)) + title)
    return header + start + b"".join(pages) + end


def drawing(size=(50, 40), color=0x3060C0):
    recorder = Recorder("emf")
    recorder.select_object(recorder.create_brush(0, color, 0))
    recorder.rectangle(0, 0, *size)
    recorder.rectangle(5, 4, 20, 15)
    return recorder.to_bytes()


PAGES = drawing(), drawing((90, 30), 0x00FF00), drawing((20, 70), 0xFF0000)
FILE = listed(*(page(number, TEMP + name) for number, name in enumerate(NAMES)))
ONE = listed(page(0, TEMP + NAMES[0]))


def shown(image):
    return image.size, image.convert("RGB").tobytes()


def alone(data):
    with Image.open(BytesIO(data)) as image:
        return shown(image)


@pytest.fixture
def folder(tmp_path):
    """A directory with the files of the pages, and other files outside of it."""
    folder = tmp_path / "spool"
    folder.mkdir()
    for name, data in zip(NAMES, PAGES, strict=True):
        (folder / name).write_bytes(data)
    (tmp_path / "OUTSIDE.TMP").write_bytes(drawing())
    return folder


@pytest.fixture
def written(folder):
    def write(data, name="D0001.SPL"):
        (folder / name).write_bytes(data)
        return folder / name

    return write


def test_each_page_is_a_frame(written):
    with Image.open(written(FILE)) as image:
        assert (image.format, image.n_frames, image.is_animated, image.tell()) == ("EMF", 3, True, 0)
        assert [shown(frame) for frame in ImageSequence.Iterator(image)] == [alone(data) for data in PAGES]
        for number in (0, 2, 1):
            image.seek(number)
            with Image.open(BytesIO(PAGES[number])) as expected:
                assert (image.size, image.info) == (expected.size, expected.info)
            assert shown(image) == alone(PAGES[number])
        with pytest.raises(EOFError, match="outside sequence"):
            image.seek(3)


def test_render_and_play_take_a_page(written):
    path = written(FILE)
    for number, data in enumerate(PAGES):
        assert render(path, (60, 50), page=number) == render(data, (60, 50))
        contexts = [RasterContext(60, 50) for _ in range(2)]
        play(path, contexts[0], page=number)
        play(data, contexts[1])
        assert contexts[0].image == contexts[1].image
    for number in (3, -1):
        with pytest.raises(EOFError, match="outside sequence"):
            render(path, (9, 9), page=number)


@pytest.mark.parametrize("name", NAMES)
def test_the_file_of_a_page_opens_by_itself(folder, name):
    with Image.open(folder / name) as image:
        assert (image.format, shown(image)) == ("EMF", alone(PAGES[NAMES.index(name)]))


def test_one_page_closes_the_file(written):
    with Image.open(written(ONE)) as image:
        file = image.fp
        assert (image.n_frames, shown(image)) == (1, alone(PAGES[0]))
        assert file.closed


@pytest.mark.parametrize(
    "way", [lambda path: path, str, os.fsencode, lambda path: path.open("rb")], ids=["path", "str", "bytes", "file"]
)
def test_ways_to_give_a_file(written, monkeypatch, way):
    path = written(FILE)
    monkeypatch.chdir(path.parent)
    for given in (path, type(path)(path.name)):
        source = way(given)
        with source if hasattr(source, "read") else nullcontext(), Image.open(source) as image:
            # Going elsewhere afterwards changes nothing.
            monkeypatch.chdir("/")
            image.seek(1)
            assert shown(image) == alone(PAGES[1])
        monkeypatch.chdir(path.parent)


def test_the_order_is_that_of_the_records(written):
    """The numbers of the pages don't count. A page has as many frames as it names files."""
    file = listed(page(2, NAMES[0]), page(1), page(0, NAMES[2], NAMES[1]))
    with Image.open(written(file)) as image:
        assert [shown(frame) for frame in ImageSequence.Iterator(image)] == [alone(PAGES[at]) for at in (0, 2, 1)]


@pytest.mark.parametrize(
    "path",
    [
        TEMP + NAMES[0],
        NAMES[0],
        "C:" + NAMES[0],
        "\\\\SERVER\\SHARE\\" + NAMES[0],
        "C:/WINDOWS/TEMP/" + NAMES[0],
        TEMP + NAMES[0].lower(),
        "C:\\Dokumente für Gäste\\" + NAMES[0],
        "..\\..\\" + NAMES[0],
        (TEMP + NAMES[0]).encode(),
        (TEMP + NAMES[0]).encode() + b"\0what was there before\\X",
        # In the code page of Japan, the second byte of a character may be that of a backslash.
        "C:\\表\\".encode("cp932") + NAMES[0].encode(),
    ],
)
def test_only_the_name_at_the_end_of_a_path_counts(written, path):
    assert render(written(listed(page(0, path))), (60, 50)) == render(PAGES[0], (60, 50))


def test_a_name_in_other_letters(folder, written):
    path = written(ONE)
    (folder / NAMES[0]).rename(folder / NAMES[0].lower())
    assert render(path, (60, 50)) == render(PAGES[0], (60, 50))
    # Where names are told apart, the one that is the same comes first.
    (folder / NAMES[0]).write_bytes(PAGES[1])
    assert render(path, (60, 50)) == render(PAGES[1], (60, 50))


@pytest.mark.parametrize("header", [bytes(8), b"\xff" * 8, pack("<2I", 0x10000, 16), b"\1\0\0\0\x6c\0\0\0"])
def test_the_header_may_have_any_bytes(written, header):
    names = [page(number, name) for number, name in enumerate(NAMES)]
    with Image.open(written(listed(*names, header=header))) as image:
        assert (image.format, image.n_frames) == ("EMF", 3)


def test_what_is_not_known_is_passed_over(written):
    other = record(b"NEW", b"something", reserved=4) + record(b"\5\0\0", b"another paper")
    file = listed(other, page(0, NAMES[0]), other, end=record(b"END", b"more", reserved=0))
    with Image.open(written(file)) as image:
        assert (image.n_frames, shown(image)) == (1, alone(PAGES[0]))


# Files of pages that cannot be used.


def refused(path, message, page=0):
    """A page that has no picture is so for every reader."""
    with pytest.raises(FormatError, match=message):
        render(path, (9, 9), page=page)
    with pytest.raises(FormatError, match=message):
        play(path, RasterContext(9, 9), page=page)
    with pytest.raises(OSError, match=f"Cannot open page {page + 1}: {message}"), Image.open(path) as image:
        image.seek(page)


def test_a_file_that_is_not_there(folder, written):
    path = written(FILE)
    (folder / NAMES[1]).unlink()
    message = re.escape(f"The page is in another file, '{NAMES[1]}', which is not beside this one")
    refused(path, message, page=1)
    with Image.open(path) as image:
        with pytest.raises(OSError, match=message):
            image.seek(1)
        assert (image.tell(), shown(image)) == (0, alone(PAGES[0]))
        image.seek(2)
        assert shown(image) == alone(PAGES[2])
    (folder / NAMES[0]).unlink()
    refused(path, "The page is in another file, '~EMF0A31.TMP', which is not beside")
    assert render(path, (60, 50), page=2) == render(PAGES[2], (60, 50))


@pytest.mark.parametrize("path", ["", "C:\\", ".", "..", "C:\\TEMP\\..", "a/", "a:", b"", b"\0" + NAMES[0].encode()])
def test_a_path_without_a_name(written, path):
    refused(written(listed(page(0, path))), "The page is in another file, for which there is no name")


@pytest.mark.parametrize(
    "path",
    [
        "..\\OUTSIDE.TMP",
        "../OUTSIDE.TMP",
        "/etc/passwd",
        "\\\\.\\PIPE\\OUTSIDE.TMP",
        "inner\\DEEP.TMP",
        "CON",
        "NUL",
        "COM1",
        "/dev/zero",
        "*",
        "?",
        "~",
        "%2e%2e%2fOUTSIDE.TMP",
        "a\nb\x1b[2J",
        "x" * 5000,
        b"\xff" * 300,
    ],
)
def test_nothing_elsewhere_is_opened(folder, written, monkeypatch, path):
    (folder / "inner").mkdir()
    (folder / "inner" / "DEEP.TMP").write_bytes(PAGES[0])
    path = written(listed(page(0, path)))
    opened = []
    monkeypatch.setattr(spool_list.os, "open", lambda *arguments: opened.append(arguments))
    refused(path, r"The page is in another file, '[ -~\xa0-\uffff]*', which is not beside")
    assert not opened


def test_an_absolute_path_is_not_followed(folder, written):
    outside = folder.parent / "OUTSIDE.TMP"
    refused(written(listed(page(0, os.fsencode(outside)))), "The page is in another file, 'OUTSIDE.TMP'")


def test_only_plain_files_are_opened(folder, written):
    path = written(ONE)
    file = folder / NAMES[0]
    message = f"The file of the page, '{NAMES[0]}', is a link or no plain file"
    file.unlink()
    file.mkdir()
    refused(path, message)
    file.rmdir()
    try:
        file.symlink_to(folder.parent / "OUTSIDE.TMP")
    except OSError:
        pytest.skip("Links need a permission here")
    refused(path, message)
    file.unlink()
    if hasattr(os, "mkfifo"):
        # This would wait for ever for somebody to write.
        os.mkfifo(file)
        refused(path, message)


def test_what_becomes_a_pipe_or_a_link_meanwhile(folder, written, monkeypatch):
    path, file = written(ONE), folder / NAMES[0]
    if not hasattr(os, "mkfifo"):
        pytest.skip("There are no pipes here")
    before = os.lstat(file)
    monkeypatch.setattr(spool_list.os, "lstat", lambda path: before)
    file.unlink()
    os.mkfifo(file)
    refused(path, "The file of the page")
    file.unlink()
    file.symlink_to(folder.parent / "OUTSIDE.TMP")
    with pytest.raises(OSError, match="symbolic links"):
        render(path, (9, 9))


@pytest.mark.parametrize("data", [b"", b"root:x:0:0", bytes(200), FILE])
def test_a_file_that_is_no_emf(folder, written, data):
    (folder / NAMES[0]).write_bytes(data)
    refused(written(ONE), f"The file of the page, '{NAMES[0]}', is no EMF")


def test_a_file_that_is_cut_is_as_a_cut_emf(folder, written):
    path = written(ONE)
    for end in (60, 100, len(PAGES[0]) - 30):
        (folder / NAMES[0]).write_bytes(PAGES[0][:end])
        errors = []
        for source in (path, folder / NAMES[0]):
            with pytest.raises((FormatError, UnsupportedOperation)) as error:
                render(source, (9, 9))
            errors.append(str(error.value))
        assert errors[0] == errors[1]


def test_a_list_that_names_itself(written):
    refused(written(listed(page(0, "D0001.SPL"))), "The file of the page, 'D0001.SPL', is no EMF")


def test_the_limits_hold_for_the_file_of_a_page(written):
    path = written(FILE)
    limits = Limits(max_bytes=len(PAGES[1]) - 1)
    for source in (path, PAGES[1]):
        with pytest.raises(ResourceLimitError, match="File byte limit exceeded"):
            render(source, (9, 9), page=int(source is path), limits=limits)
    with Image.open(path) as image:
        image.seek(1)
        with pytest.raises(OSError, match="File byte limit exceeded"):
            image.load(limits=limits)
        image.load(limits=Limits(max_bytes=len(PAGES[1])))
        assert shown(image) == alone(PAGES[1])


# Where there is no directory to look in.


class Named(BytesIO):
    """What has a name as uploads and members of archives have one."""

    def __init__(self, data, name):
        super().__init__(data)
        self.name = name


def test_a_stream_that_is_no_file_has_no_directory(folder, written, monkeypatch):
    path = written(FILE)
    monkeypatch.chdir(folder)
    message = f"The page is in another file, '{NAMES[0]}', which only a file on disk has beside it"
    archive = folder / "all.zip"
    with zipfile.ZipFile(archive, "w") as file:
        file.write(path, path.name)
    with zipfile.ZipFile(archive) as file, file.open(path.name) as member:
        for stream in (BytesIO(FILE), Named(FILE, path.name), Named(FILE, str(path)), Named(FILE, 0), member):
            with pytest.raises(OSError, match=f"Cannot open page 1: {message}"):
                Image.open(stream)
            with pytest.raises(FormatError, match=message):
                render(stream, (9, 9))
    for reader in (Metafile.from_bytes, lambda data: render(data, (9, 9))):
        with pytest.raises(FormatError, match=message):
            reader(FILE)


# Other files.


def is_unknown(data):
    for plugin in (WmfImageFile, EmfImageFile):
        with pytest.raises(SyntaxError):
            plugin(BytesIO(data))
    with pytest.raises(UnidentifiedImageError):
        Image.open(BytesIO(data))
    with pytest.raises(FormatError):
        render(data, (9, 9))
    return True


def test_a_list_is_whole():
    ends = [len(HEADER)]
    while ends[-1] < len(ONE):
        ends.append(ends[-1] + int.from_bytes(ONE[ends[-1] + 4 : ends[-1] + 8], "little"))
    for end in {*ends[:-1], *range(0, len(ONE), 7), len(ONE) - 1}:
        assert is_unknown(ONE[:end])
    assert is_unknown(ONE + b"\0")
    assert is_unknown(ONE + record(b"END"))
    for size in (0, 7, 9, 0x7FFFFFFF, 0xFFFFFFFF):
        for start in ends[:-1]:
            assert is_unknown(ONE[: start + 4] + pack("<I", size) + ONE[start + 8 :])
    assert is_unknown(listed())
    assert is_unknown(listed(page(0)))


def test_a_prefix_alone_never_decides():
    assert is_wrapper(ONE[:16])
    assert not is_spool_list(ONE[:15])
    noise = random.Random(571)
    assert not any(is_spool_list(noise.randbytes(16)) for _ in range(1000))
    for kind in SPOOL_LIST_KINDS:
        assert is_spool_list(HEADER + record(kind))
        assert not is_spool_list(HEADER + kind + b"\2" + pack("<I", 7))
        assert is_unknown(HEADER + record(kind) + noise.randbytes(500))


def test_records_without_end():
    """A page has a number of 16 bits, so there is a most that a list can have."""

    class Counted(BytesIO):
        reads = 0

        def read(self, size=-1):
            self.reads += 1
            return super().read(size)

    stream = Counted(HEADER + record(b"ENP") * (2 * spool_list.MOST_RECORDS))
    assert spool_list.SpoolList.opened(stream) is None
    assert stream.reads < spool_list.MOST_RECORDS + 10
    pages = b"".join(page(number, NAMES[0]) for number in range(1 << 16))
    assert len(spool_list.SpoolList.opened(BytesIO(listed(pages)))) == 1 << 16
