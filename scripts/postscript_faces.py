"""Free fonts with PostScript outlines, pinned, and what the probe postscript-faces draws in them.

``EDITED`` are copies of one of them that state other standard stems, with and without the hints of its letters.
"""

import hashlib
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen

from fontTools.ttLib import TTFont

URW = (
    "https://raw.githubusercontent.com/ArtifexSoftware/urw-base35-fonts/c15105598aa7eb256b1ebfcecd3d078801521e73/fonts/"
)
SOURCE = "https://raw.githubusercontent.com/adobe-fonts/source-sans/6ff242b93a9b863cbe55a27630e0d2d26bcc11de/OTF/"
# Where a font is, the name of its family, its weight, whether it is italic, and its SHA-256.
FACES = {
    "Sans": (URW, "NimbusSans-Regular", "Nimbus Sans", 400, 0, "7c25be4d78155523080ab85b10277150657ff7dabbcad7037bdd536c9b6d0d08"),
    "Sans Bold": (URW, "NimbusSans-Bold", "Nimbus Sans", 700, 0, "7f33328e6b4d4cd21b45fa625791928c9407dc702db6780e56b09ca9a3ecaa67"),
    "Sans Bold Italic": (URW, "NimbusSans-BoldItalic", "Nimbus Sans", 700, 1, "3f47fb34fcb7de09f8cbc9f305191340ddebf7a068419f4bb5f49287dea59b87"),
    "Roman": (URW, "NimbusRoman-Regular", "Nimbus Roman", 400, 0, "fd41669443616a7ae890c42e53a58f47fa24a940fd1e367acaff665cf5b6e9d8"),
    "Roman Bold": (URW, "NimbusRoman-Bold", "Nimbus Roman", 700, 0, "e0ad81923bc6d85d5426f796217c87963ca1ae3c65e22c87a25b6c6353de299e"),
    "Roman Bold Italic": (URW, "NimbusRoman-BoldItalic", "Nimbus Roman", 700, 1, "c84bcb17ab4ee54f16dadad6a3b0b2df37a24f9fc812897c4a59eeca785a5dec"),
    "Source": (SOURCE, "SourceSans3-Regular", "Source Sans 3", 400, 0, "08df266400933d3178d081a45f94a08814c3e55b4b7dd2e0ff69cb1329f13ab6"),
    "Source Bold": (SOURCE, "SourceSans3-Bold", "Source Sans 3", 700, 0, "7776ddb9f3eb58683e59f28d558d8896b768c2d0c80799fb3f1c56c54dfd98c9"),
    "Source Bold Italic": (SOURCE, "SourceSans3-BoldIt", "Source Sans 3", 700, 1, "05e97d9adc01059607e97b167a68afb25680db904db7aba831dc2510f14b6515"),
}  # fmt: skip
# Whether Nimbus Sans Bold keeps its hints, and the StdVW and StdHW that it states instead of 139 and 124.
EDITED = {
    "Pillow WMF V60": (True, 60, 124),
    "Pillow WMF H60": (True, 139, 60),
    "Pillow WMF V200": (True, 200, 124),
    "Pillow WMF None": (True, None, None),
    "Pillow WMF Plain V60": (False, 60, None),
    "Pillow WMF Plain V100": (False, 100, None),
    "Pillow WMF Plain V139": (False, 139, None),
    "Pillow WMF Plain V200": (False, 200, None),
    "Pillow WMF Plain None": (False, None, None),
}
LETTERS = "".join(map(chr, range(33, 127)))
LINE = "Hamburgefonstiv 0123 Bold & quick"
# Letters with curves, for larger sizes of some fonts. From 100 pixels smoothed ones cover all that they touch.
CURVED = "S8a&"
LARGER = 30, 34, 40, 46, 49, 51, 54, 60, 70, 84, 98, 99, 100, 101, 104, 108, 112, 116, 120, 150, 200
SIZE = 640, 300


def fetch(directory):
    """The bytes of each of ``FACES``, kept in a directory."""
    result = {}
    for name, (base, file, *_, digest) in FACES.items():
        path = Path(directory) / f"{file}.otf"
        if not path.exists():
            with urlopen(base + path.name, timeout=60) as response:
                path.write_bytes(response.read())
        result[name] = path.read_bytes()
        if hashlib.sha256(result[name]).hexdigest() != digest:
            raise ValueError(f"{path.name} is not the pinned file")
    return result


def edited(data, family):
    hinted, upright, level = EDITED[family]
    font = TTFont(BytesIO(data), recalcTimestamp=False)
    cff = font["CFF "].cff
    if not hinted:
        cff.remove_hints()
    private = cff.topDictIndex[0].Private
    for name, width in (("StdVW", upright), ("StdHW", level), ("StemSnapV", None), ("StemSnapH", None)):
        private.rawDict.pop(name, None)
        vars(private).pop(name, None)
        if width is not None:
            setattr(private, name, width)
    for record in list(font["name"].names):
        if record.nameID in (1, 3, 4, 6):
            record.string = family.replace(" ", "") if record.nameID == 6 else family
        elif record.nameID in (16, 17, 21, 22):
            font["name"].names.remove(record)
    stream = BytesIO()
    font.save(stream)
    return stream.getvalue()


def fonts(directory):
    faces = fetch(directory)
    return faces | {family: edited(faces["Sans Bold"], family) for family in EDITED}


def asked(name):
    """The family, weight and italic to ask GDI for."""
    return FACES[name][2:5] if name in FACES else (name, 700, 0)


def cells():
    """The font, em and quality of each picture. It has ``LETTERS`` one by one, and ``LINE``, or ``CURVED``."""
    return (
        [(name, em, quality) for name in FACES for em in range(8, 29) for quality in (3, 4)]
        + [(name, em, 3) for name in EDITED for em in range(8, 29)]
        + [
            (name, em, quality)
            for name in ("Sans", "Roman Bold Italic", "Source")
            for em in LARGER
            for quality in (3, 4)
        ]
    )


def places(em):
    """Where each string is drawn at an em, by its baseline."""
    if em in LARGER:
        return [(12 + 158 * i, 200, letter) for i, letter in enumerate(CURVED)]
    return [(6 + 39 * (i % 16), 32 + 40 * (i // 16), letter) for i, letter in enumerate(LETTERS)] + [(6, 275, LINE)]
