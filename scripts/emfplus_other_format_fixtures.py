"""An EMF+ sheet of image files in formats that Windows might have a codec for, each of them whole.

A black bar follows each image, to show that the rest of the picture is drawn.
Files are written byte by byte. Those of JPEG 2000, AVIF and JPEG XR hold our
own pixels, but an encoder made them, so they are kept here as they came out.
"""

import struct
import zlib
from base64 import b85decode
from dataclasses import replace

from emfplus_image_fixtures import (
    COLORS,
    HEIGHT,
    WIDTH,
    Sheet,
    icon,
    icon_dib,
    placeable_wmf,
    plain_emf,
    plus_emf,
    png,
    sample,
    stored,
)
from emfplus_refused_bmp_fixtures import bmp
from emfplus_refused_tiff_fixtures import FORMS, LONG, RGB, STRIP_COUNTS, STRIP_OFFSETS, page

from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.constants import MetafileType
from pillow_wmf.emfplus.drawing import FillRects
from pillow_wmf.emfplus.images import Bitmap, MetafileImage

BLACK = 0xFF000000
NESTED = 48, 40  # The pixels of ``plain_emf`` and the others.

JP2 = b85decode(
    "0000CYEU2`4GM<}0000KW^{RQYH%_j00000YH%_j0000jYH%`W0000MX=r3}000080000B00RdH0000001sntY;pkr000005C8xHTWWAJWB*V8"
    "Q2;Lh000003jhEB2mk;800000000003jhEB2mk;8000000009A0RaaA0S5sA|55-900001000C800IA800cll|6~9q00BdCWnpw>WFTUBAWv{*"
    "Zc0!^M<8}(a&u{KZXhx)H7+#&kN^q*00000;{XBwliz|65o*~nih}LKS5=K0NAJ|Vp<1KmXAGB~TF23V#_xhZi!rRHZfBH1O6CY|96_mvIb3<i"
    "R3<~S+g8a)I_(PEv@73&2ojEt(H86a9i487sbn^b0tP$2yKAI&ma(ac_e_I4|9gpJmAyuXwLky>8+S(AXg=UQM#u_sx2ViXB<DHKbHCq$ND+Wa"
    "4`g|a8Q$WluMzG2AzRh6ewkzZmZ_?$s-<e0s;a71sj8}~rD~e0s;XA0s;a7`YMQF5s#dA0s;Z@GnyRX*R;jA0s;B?i"
)
J2K = b85decode(
    "|4;u>051Rl0000B0000800000000000000B00008000000000000RdB0S5sA2LS>9QUDA90003100aa80smY81VBLlWB?@q0Yh?SVRU6=AYyqS"
    "PjF>!N>D{dAa-SPb7^mGATlmBE;Rp;015yA0002v00IA#-+~YkYS}T0g6+dsRgD`*@6^4aTBGG>440l-$I*bs?}9&zF|4O<XOuxo<_K;aL8*s1"
    "TzSV-CPTB^R>?>@?F!qpE8l_$5{{117VG*Qoo<M!WHyTe20OmHYovCTv8jpoOoKfCdx>L}y+((%KmY(6cShT2KHxn@$O>||sLV+u=Q+-Ezu$sL"
    "5r9e$WO<Ak-r}jR5$*jUTh+6EnPdExsj8}~rD~e0s;XA0s;a7`YMQF5s#dA0s;Z@GnyRX*R;jA0s-<e0s;a71sj8}~r~la"
)
AVIF = b85decode(
    "0000WW^{RQVRmU|00000VRmU|ZE0pPZE0a<O+hh20002%ZDn*}000000000XXk=`10000000000aA{+7000000000000000000004sdC7Z2$lO"
    "000310016oY;R)#0000)000310RR910RR926951JN&o-=C~0YKW&i*H00031000_kZf0cy000000RRADb}%tRZ)|UJ00000YH4tCZ~y=ROKEUp"
    "ZvX%Q6lrsCWdHyG000003jhEB2mk;85O8UDX#fBK00RgJ2mk;83}JRLLxBJc000006Ju{|a&BX6cmM$a4FCp!0000NX>e^}0000000001009I6"
    "0)qqq002^LWMOm?015~g46C$2LqVZ3JQs(Dh9QKKNhVML007IVe8q|AmAbb1CBZ8K--qN$+yWzpT3`2;I0A-@R^)7_A9~hk*gzVGHlDfTCI"
)
JXR = b85decode(
    "NlCl`AOHXWB*Wcr15W-+v4uT%c8$pl00000000002mk@R0RRvH000O80008K1ONd500000004lz1ONd5000mG004o!1ONd5000mG004r#3jhHC"
    "001Qhz(Rw(3jhHC001Qhz(T;h1ONd5004#n006<f1ONd5000dE000000037_P)JWyPXG}`z;OT%01q$#!$X7YG&nxPV}sxT0RR912ml=a{{R31"
    "0f1nTZ~y=S0{#kNFaQ7$0zd-vNGo9A000011Nx0JN5&9=v|RLGnW`=}Q4a);qvK%n7(#(jCHf!*5SFO$+XOrsItz`gXqY@Ogb0*e^ja8)-w*<b"
    "3hH4Bf^{&3L1GtRfD~aWXxcD@2!qsov|2hX69hbiMN#pz#6HmgD8N@{5U4F5h<YYbBA~d~_)Rc`L_wqUe6(Mk<R&Cg;gXh(T*F3)gTqhBi7C9|"
    "Mu>t%hDoD`Y2+Fv4isgJ6B_rUMW~?|nNLu37ox%xY&S5aMWqp}p7zlYXweu*k>4T"
)


def pixel_rows(channels="rgb", width=WIDTH, height=HEIGHT):
    """Rows of ``sample``, with the bytes of each pixel in the order of ``channels``; wider ones repeat the last."""
    rows = []
    for y in range(height):
        pixels = (dict(zip("bgra", sample(min(x, WIDTH - 1), y, WIDTH, HEIGHT), strict=True)) for x in range(width))
        rows.append(b"".join(bytes(pixel[channel] for channel in channels) for pixel in pixels))
    return rows


def index_rows():
    return [bytes((x + y * 3) % 256 for x in range(WIDTH)) for y in range(HEIGHT)]


def bit_rows(rows):
    """One bit for each byte of ``rows``, padded to two bytes."""
    return [int("".join(str(value & 1) for value in row).ljust(16, "0"), 2).to_bytes(2, "big") for row in rows]


# Windows and OS/2.
def cursor(entries):
    """A CUR file: an ICO file of type 2, whose entries have a hot spot instead of planes and bits."""
    data = bytearray(icon(entries))
    struct.pack_into("<H", data, 2, 2)
    for index in range(len(entries)):
        struct.pack_into("<HH", data, 6 + 16 * index + 4, 3, 2)
    return bytes(data)


def os2_header(kind, height, bits, offset, size):
    return struct.pack("<2sIhhI", kind, size, 3, 2, offset) + struct.pack("<IHHHH", 12, WIDTH, height, 1, bits)


def os2_masks():
    """The AND mask of a pointer or an icon, and the XOR mask over it."""
    rows = [bytes((x + y) % 5 == 0 for x in range(WIDTH)) for y in range(HEIGHT)] + index_rows()
    return b"".join(row.ljust(4, b"\0") for row in bit_rows(rows)[::-1])


def os2_picture(kind, *, start=0):
    """An icon (IC) or a pointer (PT) of one bit, at ``start`` in the file."""
    offset, bits = start + 32, os2_masks()
    return os2_header(kind, 2 * HEIGHT, 1, offset, 32 + len(bits)) + b"\0\0\0\xff\xff\xff" + bits


def os2_colour_picture(kind):
    """A colour icon (CI) or pointer (CP): masks of one bit, and a picture of 24 bits."""
    masks = os2_masks()
    pixels = b"".join(row.ljust(36, b"\0") for row in pixel_rows("bgr")[::-1])
    start = 32 + 26
    size = start + len(masks) + len(pixels)
    mask = os2_header(kind, 2 * HEIGHT, 1, start, size) + b"\0\0\0\xff\xff\xff"
    return mask + os2_header(kind, HEIGHT, 24, start + len(masks), size) + masks + pixels


def os2_array(picture):
    """A bitmap array (BA) of one picture, whose offset counts from the start of the file."""
    (offset,) = struct.unpack_from("<I", picture, 10)
    moved = picture[:10] + struct.pack("<I", offset + 14) + picture[14:]
    return struct.pack("<2sIIHH", b"BA", 14 + len(picture), 0, 0, 0) + moved


# TIFF with offsets of eight bytes.
def big_tiff(order):
    fields, strips = page(3, 8, RGB)
    entries = dict(fields)
    data = struct.pack(f"{order}2sHHHQ", b"II" if order == "<" else b"MM", 43, 8, 0, 16)
    entries |= {STRIP_OFFSETS: (LONG, [0]), STRIP_COUNTS: (LONG, [len(strips[0])])}
    later = 16 + 8 + 20 * len(entries) + 8
    entries[STRIP_OFFSETS] = LONG, [later]
    data += struct.pack(f"{order}Q", len(entries))
    for tag, (kind, values) in sorted(entries.items()):
        value = struct.pack(f"{order}{len(values)}{FORMS[kind]}", *values)
        data += struct.pack(f"{order}HHQ", tag, kind, len(values)) + value.ljust(8, b"\0")
    return data + bytes(8) + strips[0]


# Paint programs and games.
def pcx_runs(row):
    """Each byte by itself, as a run of one where it would be read as a run."""
    return b"".join(bytes((0xC1, value)) if value >= 0xC0 else bytes((value,)) for value in row)


def pcx(bits, planes):
    if bits == 1:
        lines, stride = bit_rows(index_rows()), 2
    else:
        stride = WIDTH + 1
        source = index_rows() if planes == 1 else pixel_rows()
        lines = [row[plane::planes].ljust(stride, b"\0") for row in source for plane in range(planes)]
    head = struct.pack("<4B6H", 10, 5, 1, bits, 0, 0, WIDTH - 1, HEIGHT - 1, 96, 96)
    head += b"\0\0\0\xff\xff\xff".ljust(48, b"\0") + struct.pack("<BBHH", 0, planes, stride, 1)
    palette = b"\x0c" + bytes(sum(COLORS, ())) if (bits, planes) == (8, 1) else b""
    return head.ljust(128, b"\0") + b"".join(pcx_runs(line) for line in lines) + palette


def tga(kind, bits, *, footer=False):
    """Kinds 2 and 3 are colours and greys, and 10 has the colours in runs of up to 128 pixels."""
    rows = [bytes(x * 20 + y * 5 for x in range(WIDTH)) for y in range(HEIGHT)]
    if bits > 8:
        rows = pixel_rows("bgr" if bits == 24 else "bgra")
    if kind == 10:
        rows = [bytes((WIDTH - 1,)) + row for row in rows]
    head = struct.pack("<BBB5x4HBB", 0, 0, kind, 0, 0, WIDTH, HEIGHT, bits, 0x20 | 8 * (bits == 32))
    return head + b"".join(rows) + (bytes(8) + b"TRUEVISION-XFILE.\0") * footer


def photoshop(*, packed=False):
    lines = [row[channel::3] for channel in range(3) for row in pixel_rows()]
    if packed:
        lines = [bytes((WIDTH - 1,)) + line for line in lines]  # One literal run each.
    counts = b"".join(struct.pack(">H", len(line)) for line in lines) * packed
    head = b"8BPS" + struct.pack(">H6xHIIHH", 1, 3, HEIGHT, WIDTH, 8, 3) + bytes(12)
    return head + struct.pack(">H", packed) + counts + b"".join(lines)


def direct_draw(form, blocks, size=(12, 8), *, bits=0, extra=b""):
    """A DDS file of a pixel format, given by its flags and code or masks."""
    flags, code, masks = form
    width, height = size
    head = struct.pack("<7I44x", 124, 0x1007 | (0x80000 if code else 8), height, width, len(blocks), 0, 0)
    head += struct.pack("<II4s5I", 32, flags, code, bits, *masks) + struct.pack("<5I", 0x1000, 0, 0, 0, 0)
    return b"DDS " + head + extra + blocks


def blocks_of(alpha=b""):
    """Blocks of four by four pixels, each of two colours and two between them."""
    data = b""
    for index in range(6):
        # The larger number first, for four colours without a transparent one.
        colors = struct.pack("<HH", 0xF800 - index * 0x1000 | index * 0x40, 0x001F + index * 0x80)
        data += alpha + colors + bytes((0b11100100, 0b00011011, 0b01010101 * (index % 4), 0b10110001))
    return data


FOURCC, OPAQUE, WITH_ALPHA = 4, 0x40, 0x41
NO_MASKS = (0, 0, 0, 0)
ALPHA_LEVELS = bytes((255, 40)) + 0o7654321076543210.to_bytes(6, "little")


def dds_files():
    whole = pixel_rows("bgra", 12), pixel_rows("bgr", 12)
    masks = 0xFF0000, 0xFF00, 0xFF
    yield direct_draw((WITH_ALPHA, b"", (*masks, 0xFF000000)), b"".join(whole[0]), bits=32)
    yield direct_draw((OPAQUE, b"", (*masks, 0)), b"".join(whole[1]), bits=24)
    yield direct_draw((FOURCC, b"DXT1", NO_MASKS), blocks_of())
    yield direct_draw((FOURCC, b"DXT3", NO_MASKS), blocks_of(bytes(range(0x1F, 0xFF, 0x1C))))
    yield direct_draw((FOURCC, b"DXT5", NO_MASKS), blocks_of(ALPHA_LEVELS))
    for form, blocks in ((71, blocks_of()), (77, blocks_of(ALPHA_LEVELS))):  # The first and the third block format.
        yield direct_draw((FOURCC, b"DX10", NO_MASKS), blocks, extra=struct.pack("<5I", form, 3, 0, 1, 0))


# Compressed metafiles.
def zipped(data):
    """A gzip file of stored blocks."""
    end = struct.pack("<II", zlib.crc32(data), len(data))
    return b"\x1f\x8b\x08\0\0\0\0\0\0\xff" + stored(data)[2:-4] + end


def files():
    yield png(6, 8)  # One that Windows draws.
    yield cursor([(WIDTH, HEIGHT, icon_dib(WIDTH, HEIGHT, 32))])
    yield cursor([(WIDTH, HEIGHT, icon_dib(WIDTH, HEIGHT, 8))])
    yield cursor([(WIDTH, HEIGHT, icon_dib(WIDTH, HEIGHT, 1))])
    yield cursor([(WIDTH, HEIGHT, png(6, 8))])
    yield os2_array(bmp(24, size=12))
    yield os2_array(os2_picture(b"IC"))
    for kind in (b"IC", b"PT"):
        yield os2_picture(kind)
    for kind in (b"CI", b"CP"):
        yield os2_colour_picture(kind)
    for whole in (bmp(24), bmp(8), bmp(24, size=12)):
        yield whole[14:]  # A DIB without the header of a file.
    yield big_tiff("<")
    yield big_tiff(">")
    yield pcx(8, 3)
    yield pcx(8, 1)
    yield pcx(1, 1)
    yield tga(2, 24)
    yield tga(2, 32, footer=True)
    yield tga(10, 24, footer=True)
    yield tga(3, 8)
    yield photoshop()
    yield photoshop(packed=True)
    yield JP2
    yield J2K
    yield from dds_files()
    yield JXR
    yield AVIF
    yield zipped(plain_emf().to_bytes())
    yield zipped(placeable_wmf((0, 0, 48, 40)))


def metafiles():
    """Compressed metafiles as images of metafiles, after one that is not compressed."""
    emf, wmf = plain_emf().to_bytes(), placeable_wmf((0, 0, 48, 40))
    yield MetafileImage(MetafileType.EMF, emf)
    yield MetafileImage(MetafileType.EMF, zipped(emf))
    yield MetafileImage(MetafileType.EMF_PLUS_ONLY, zipped(plus_emf().to_bytes()))
    yield MetafileImage(MetafileType.EMF_PLUS_DUAL, zipped(plus_emf(dual=True).to_bytes()))
    placeable = MetafileImage.from_placeable(wmf)
    yield replace(placeable, data=zipped(placeable.data))
    yield replace(placeable, data=zipped(wmf))  # With its own placeable header too.
    yield MetafileImage(MetafileType.WMF, zipped(placeable.data))


def cases():
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)

    def show(image, source, x, y, width, height):
        sheet.image(sheet.define(image), (0, 0, *source), (x, y, width, height))
        sheet.writer.add(FillRects(BLACK, [(x + width, y, 2, height)], compressed=True, color_brush=True))

    for index, data in enumerate(files()):
        show(Bitmap.from_file(data), (WIDTH, HEIGHT), 1 + index % 8 * 16, 1 + index // 8 * 12, WIDTH, HEIGHT)
    for index, image in enumerate(metafiles()):
        show(image, NESTED, 1 + index % 4 * 32, 78 + index // 4 * 25, 24, 20)
    yield "emfplus-images-other-formats", sheet.finished()
