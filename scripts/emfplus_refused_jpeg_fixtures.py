"""EMF+ sheets of the JPEG files that GDI+ mode refuses: CMYK, YCCK, colour profiles, and progressive files cut short.

The files show ``photograph`` of emfplus_image_fixtures.py in 24x20 pixels. The
CMYK and progressive ones are fixed, since an encoder's version can change them;
Pillow made them with quality 80 from ``photograph(24, 20)`` in CMYK or grey.
The others are changed from them, or from emfplus_lossy_images.py, byte by byte.
"""

import struct
from base64 import b85decode

from emfplus_image_fixtures import DECODER_FILES, Sheet
from emfplus_lossy_images import FILES as LOSSY_FILES

from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.images import Bitmap

FIXED = {
    "jpeg-cmyk": (
        "|JeWT01iQ9Z(?NtWB>pF0095n07C!<1O)~K1O^5L1_uWQ2nrAi3JD1c6b=sz5Em2}7#9>478)HT9~v7Y92OQJEFdE$Cn+i^86Pb$"
        "EhsQ0C@CoazyK5o02BZi1Va%3O%VWD5dcdO0RO}Q9{>OW1pxs80RaI300000000010s{mE1_uZU3Jd?l0JRVR0s#X90t5pE1q1{D"
        "00Dgg0s{a95d{(<F+m0sQDFxnaTGFvk)a49Lb1UWQqk}vGh%Xr2?`b$7#SKRCMPH<Dl|1VH#j*uLqtVJM@UIZQ&d$}S6EqEV`OD!"
        "XJ~0^b98lfcX)YvgM@{Khlq)al9QB`mY0~BnxdnmrKYE-sj9NGw6(UkxVgH*!^FkL$H>Xb($mz{*4NnC+Tr5k<mKk)=;`Y5^7Hid"
        "_V@Vt`v2Mh4g^C0O#oQ{O8@{r0PtT2{{RJefBYgp^w0FKU9iz@EF%P}j91k)^~Zxe17rUH2<D%7*LNoB;@u`BZ3v~8a2UpT$Q^md"
        "YR8{Wf*ItEqZvjje*<1O;y;Z#zL(;g`x`wsPda_2(?N#bWOYW`PT+6}!6W53$m@<u>ii%46|w&S2#@_U{VQ+8-w+i82;}`}uZKJz"
        "{1x;^{31W}&-A0j-w+i82;}`}ucG`J;*Di==qyG2pJt6bv{I@{ub^yaj@<FaI#y)g4D{Kq&CIqTrY*Rg%mF^@oPM0wi);Fojpm^("
        "(%Q%8$otuWIA--Dr#<-QiuC^g3EtbLuLhX1dDq25ymsnl`#34ReBzl9?p{~SE4%n}TG044r_|F=wv11B${FK?i9C=~dikYtBHX;L"
        "{kywnw`~3$c+*{LR<zR$>va-Nn=WE)sOTL_{Qm&E+@~Nu3GGFEOW^+i;IDB0%(njJad&r9Pa*Rhnk(GAAN&-5W?O%9v~+72W|4fr"
        "Pvb>(-X*>J2f*!D#gp4xY9C^|mK%K<>O5(q7v=_cfj0Tf`147Wz9h>g%;LP?#uo!m_+hR1j!S!c)w8~y7&NPd{{TQ6Z<+>Yg*N%D"
        "*z*aHz9jjVZ%X>FNsw9m9JAF7QCuywDHK*Rulg_oQ5h{7<9RsTOP0fOF-3p>*#"
    ),
    "jpeg-cmyk-progressive": (
        "|JeWT01iQ9Z(?NtWB>pF0095n07C!<1O)~K1O^5L1_uWQ2nrAi3JD1c6b=sz5Em2}7#9>478)HT9~v7Y92OQJEFdE$Cn+i^86Pb$"
        "EhsQ0C@Coa!T=Nq02BZi1Va%3O%VWD5dcdO0RO}Q7ytkR0RaF20000000000000041_uTI+5ip&LjX+xSpZ7_0004khpyE%#N$q@"
        "j~I4{8Y;0xLvNUs#}v63I`ew5|HJ?r5CH%J0s{a5000000000000aO60}}-j6#v=)2mwO?0R;ja7%Ar*92&E0CF`_saX0C~{{a8Q"
        "02~ki0R#g900000000000000100ILO1O*fk|Jncu0Zjk_1p?$oFb^W+M_Czg!}dzrt7^=3de8sF02&Yg0s{d7000000000000002"
        "0|5jD022S&00;qD009L81c*hArmEGQ4zr=pU>gHE>-dUhQV}w#@sIz+02B}b0000000000000000000m|Jncu0ZRY@1p*)c!~i1@"
        "009C80|fv800000000000s#^L0}&xn1Q0<ZF*0$1|Jncu0Yd-=KLUwn;&BakKzg+;2`;rf4cqS@cbltG8H^=Cl1bC^r*3n8WB<ee"
        "A`k!p0tEyE0000000000000310s|2tF;N5(GC>d%asS!?2mwt120sF_B1+23ab;JnqHn;gzT?boL2F;J<OojT&Q|X=?SKEo03Q$l"
        "0R#d90{{R3000000000100ILM5+N}%6JhZG+5iXvSpWt<0#9QjkH*(mwW739b|T7dG2TM^4}#j-WV9WKpu^Xi;eY?c02B}b00000"
        "00000000000000m|Jncu0ZRY|KLQ{B!~h%+00RL500RL400000000000TDp}Au(Zbf&bb72mwO?0Y4#({8W?}dNg4;;Q|~Va0BtO"
        "2{Fx&966&#{UQ{(BAojuE&s#-9S{Hl0R#g800000000000003I03k6!VGvQV|Jncu0Zjk_KOvF1VO-U2UEKK&HXzSR#Tg4U=BcV7"
        "z&ymvkxX`E6#v8k8xR2i0|5a60RR9100000000315g{>Af#Lt!00;qD00BQC=ZSRF-PjuM<Raijz~gmm>kxIw(omLO^m{kRIx;{Z"
        "eFMJj?El076c7Ob000000000000000001!m+5iXvO8@~sAs_$R01gC008Ic{080P>01z{g^;cj2!~h%+00RI50|5X40000000000"
        "0TCepF%UsfVgK3y2mwO?0Y4DM$jFF8AQEwby1L~>Yg9wv5zefOSl56YAlz}V&!d&s-N*>_c)2xd)_?!R03Q$l0s#XB0RR9100000"
        "000015da}!@DMRUae<-#+5iXvO#lHu5WzvvW-koEOcWs)j3@-%m&(985Kti3SZ_K<ui&GIx4@MclGrEz!~h%+0RaF40|5a500000"
        "000000TBQpF+owGf&bb72mx6D0Y4Bdp)u?tYgA!^#Ws}YY!URpN7FS3ShLYM-+JCEJx}LvaY9$DWmhBx{lHUMbpn_zl(^WL|HJ?k"
        "5CH%H00000000000000005JdB00;p~00BP`AOG0"
    ),
    "jpeg-grey-progressive": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV00smF1_cBL1_cHO2L=cV5DE$j2?`Vr4-60&6c`v66c!d59VH(c8zUSR79cDjBPJ&)Dk&Ks"
        "Eif%8FeNA{DF4C$3kU!d02l!Q5di<h02lxO0|5a50000000000000031O);H|Jncu0RaF200HD*e9Y9vA^!mX!~hx)00RL50RaF2"
        "0000000000009F61O*cR+5iXv0RRC70-OajjL6K4!7_a9(-}nYj-7mYKmWu4A`k!p0S5&E00000000000003300R*rF)~pE5E39k"
        "asS!?2mt{A20sGnMhFvD1mX7^z0{PYd=x-*t1pE;%>8fw!~h%+00RI50|5X40000000000009v}VIeV5asS!?2mt{A0Y4#*54LJG"
        "4J!(6>c1AQ87{1+i13^k3%6TYPi9IV|Jncu0RaF201$(J|HJ?s5C8)K0RRI500000000000003IF(E-=agqPp00;pA00BP`L=}sU"
        "G{9gJX?FRaf_JWPp!>A8d`ddddQi2~#+-bWDYW_n|Je"
    ),
}
FILES = {name: b85decode(text) for name, text in FIXED.items()}
SIZE = 24, 20
SOI, EOI = b"\xff\xd8", b"\xff\xd9"


def sheet_of(files, *, columns=5):
    """Files of ``SIZE`` in a grid, each in its own size."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    for index, data in enumerate(files):
        x, y = index % columns * 25 + 1, index // columns * 21 + 1
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, *SIZE), (x, y, *SIZE))
    return sheet.finished()


def segments(data):
    """Marker, start and end of each segment before the first scan."""
    at = 2
    while at + 4 <= len(data) and data[at] == 0xFF and data[at + 1] != 0xDA:
        (length,) = struct.unpack_from(">H", data, at + 2)
        yield data[at + 1], at, at + 2 + length
        at += 2 + length


def without(data, marker):
    """The file without the segments of a marker."""
    for kind, start, end in reversed(list(segments(data))):
        if kind == marker:
            data = data[:start] + data[end:]
    return data


def adobe_transform(data, transform):
    """The file with another colour transform in its Adobe segment."""
    for kind, start, _ in segments(data):
        if kind == 0xEE:
            return data[: start + 15] + bytes((transform,)) + data[start + 16 :]
    raise ValueError("No Adobe segment")


def with_profile(data, profile, *, pieces=1):
    """The file with an ICC profile in APP2 segments after its first segment."""
    size = -(-len(profile) // pieces)
    parts = [profile[at : at + size] for at in range(0, len(profile), size)]
    added = b"".join(
        b"\xff\xe2" + struct.pack(">H", 2 + 12 + 2 + len(part)) + b"ICC_PROFILE\0" + bytes((number, len(parts))) + part
        for number, part in enumerate(parts, 1)
    )
    _, _, end = next(segments(data))
    return data[:end] + added + data[end:]


# ICC profiles of version 2, written field by field.
D50 = (0.9642, 1.0, 0.8249)
SRGB_PRIMARIES = ((0.4361, 0.2225, 0.0139), (0.3851, 0.7169, 0.0971), (0.1431, 0.0606, 0.7141))


def s15(*values):
    return b"".join(struct.pack(">i", round(value * 65536)) for value in values)


def padded(data):
    return data.ljust(-(-len(data) // 4) * 4, b"\0")


def profile(tags, space=b"RGB "):
    """A display profile of ``tags``, a dict of signature to data."""
    table, body, at = [], b"", 128 + 4 + 12 * len(tags)
    for signature, data in tags.items():
        table.append(struct.pack(">4sII", signature, at + len(body), len(data)))
        body += padded(data)
    size = at + len(body)
    header = struct.pack(
        ">I4sI4s4s4s6H4sI4sII8sI",
        size,
        b"",
        0x02100000,
        b"mntr",
        space,
        b"XYZ ",
        2000,
        1,
        1,
        0,
        0,
        0,
        b"acsp",
        0,
        b"",
        0,
        0,
        b"",
        0,
    )
    header += s15(*D50) + bytes(48)
    return header + struct.pack(">I", len(tags)) + b"".join(table) + body


def text(value):
    return b"text" + bytes(4) + value.encode() + b"\0"


def description(value):
    ascii = value.encode() + b"\0"
    return b"desc" + bytes(4) + struct.pack(">I", len(ascii)) + ascii + bytes(4 + 4 + 2 + 1 + 67)


def xyz(*values):
    return b"XYZ " + bytes(4) + s15(*values)


def curve(gamma):
    return b"curv" + bytes(4) + struct.pack(">IH", 1, round(gamma * 256))


def rgb_profile(name, gamma, primaries=SRGB_PRIMARIES):
    red, green, blue = primaries
    return profile(
        {
            b"desc": description(name),
            b"cprt": text("No copyright, use freely"),
            b"wtpt": xyz(*D50),
            b"rXYZ": xyz(*red),
            b"gXYZ": xyz(*green),
            b"bXYZ": xyz(*blue),
            b"rTRC": curve(gamma),
            b"gTRC": curve(gamma),
            b"bTRC": curve(gamma),
        }
    )


def grey_profile(gamma):
    tags = {
        b"desc": description("Grey"),
        b"cprt": text("No copyright, use freely"),
        b"wtpt": xyz(*D50),
        b"kTRC": curve(gamma),
    }
    return profile(tags, b"GRAY")


LINEAR = rgb_profile("Linear", 1.0)
SWAPPED = rgb_profile("Red and blue swapped", 2.2, SRGB_PRIMARIES[::-1])


def scans(data):
    """Where each scan begins."""
    places, at = [], 0
    while (at := data.find(b"\xff\xda", at + 1)) > 0:
        places.append(at)
    return places


def profile_files():
    """Colour profiles, which GDI+ may apply."""
    rgb, grey = LOSSY_FILES["jpeg-444"], LOSSY_FILES["jpeg-grey"]
    yield with_profile(rgb, LINEAR)
    yield with_profile(rgb, SWAPPED)
    yield with_profile(rgb, rgb_profile("Gamma 2.2", 2.2))
    yield with_profile(rgb, SWAPPED, pieces=2)
    yield with_profile(rgb, SWAPPED[:-40])  # A profile that is cut short.
    yield with_profile(grey, grey_profile(1.0))
    yield with_profile(grey, SWAPPED)  # A profile of other colours.
    yield with_profile(DECODER_FILES["jpeg-adobe-rgb"], SWAPPED)  # RGB samples, not YCbCr.
    yield with_profile(FILES["jpeg-cmyk"], SWAPPED)


def cmyk_files():
    """CMYK and YCCK."""
    cmyk = FILES["jpeg-cmyk"]
    yield cmyk  # With an Adobe segment and inverted samples, as Photoshop writes them.
    yield without(cmyk, 0xEE)
    yield adobe_transform(cmyk, 2)  # YCCK.
    yield adobe_transform(cmyk, 1)
    yield FILES["jpeg-cmyk-progressive"]
    yield cmyk[:-300]  # Cut short.


def progressive_files():
    """Progressive files that end early, and complete ones to compare."""
    for data in (LOSSY_FILES["jpeg-progressive"], FILES["jpeg-grey-progressive"], FILES["jpeg-cmyk-progressive"]):
        places = scans(data)
        yield data
        yield data[: places[1]]  # The first scan only: the averages of the blocks.
        yield data[: (places[2] + places[3]) // 2]  # Into the third scan.
        yield data[: places[-1]]  # All but the last scan.
        yield data[: (places[-1] + len(data)) // 2]  # Into the last.
    rgb = LOSSY_FILES["jpeg-progressive"]
    yield rgb[:-2]  # Without the end of the image.
    yield rgb[: scans(rgb)[3]] + EOI  # Ended properly after a few scans.
    yield rgb[: scans(rgb)[3] + 40] + bytes(200)  # Zeros after the end of the data.


def cases():
    yield "emfplus-images-jpeg-profiles", sheet_of(profile_files())
    yield "emfplus-images-jpeg-cmyk", sheet_of(cmyk_files())
    yield "emfplus-images-jpeg-progressive", sheet_of(progressive_files())
