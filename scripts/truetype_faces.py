"""Free fonts with TrueType instructions, pinned, and what the probe truetype-faces draws in them in ClearType.

Their instructions come from different tools: by hand, from a graphic editor, or made automatically.
"""

import hashlib
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
GOOGLE = "https://raw.githubusercontent.com/google/fonts/d50d12f162efc7bde4ce60f64b03949c56c9f317/"
# Where a font is, the name of its family, whether it is italic, and its SHA-256.
FACES = {
    "Tinos": ("ofl/tinos/Tinos-Regular", "Tinos", 0, "60a0e8ef0c04dd5dd69ffe91025fa2ae5836cbd35600a82ba031977557e2cb61"),
    "Tinos Italic": ("ofl/tinos/Tinos-Italic", "Tinos", 1, "5942266ed398b155d7dc23e36833e7ec6be988f2439bdbeb8ef1bede808eaa91"),
    "Cousine": ("ofl/cousine/Cousine-Regular", "Cousine", 0, "1da22250675fc4c42fcf3a9736c44bc0570516105331443b663fd5cfbd1412fe"),
    "Ubuntu": ("ufl/ubuntu/Ubuntu-Regular", "Ubuntu", 0, "3128df86a31805618436d0ae5651ba4285d0c9de0a39057d025f64ee33bceb64"),
    "PT Sans": ("ofl/ptsans/PT_Sans-Web-Regular", "PT Sans", 0, "9cc831490532009bae2b3ce0d39c62adfc889060beb421593bfd9d2396d0f10a"),
    "Lato": ("ofl/lato/Lato-Regular", "Lato", 0, "d636e4683231f931eda222d588e944d082bfd3bdba02f928bee461c0f185b251"),
    "Carlito": ("ofl/carlito/Carlito-Regular", "Carlito", 0, "f6418f708baede9789daef5d458c0f53d2a888af9820e8062934e504fedc6595"),
}  # fmt: skip
LIBERATION = "Liberation Sans"
LETTERS = {"plain": "".join(map(chr, range(33, 127))), "accents": "".join(map(chr, range(0xA1, 0xFF)))}
LINE = "Hamburgefonstiv 0123 Bold & quick"
SIZE = 640, 300
CLEARTYPE = 5


def fetch(directory):
    """The bytes of each of ``FACES``, kept in a directory, and of Liberation Sans as the package has it."""
    result = {LIBERATION: next(ROOT.glob("src/**/LiberationSans-Regular.ttf")).read_bytes()}
    for name, (file, *_, digest) in FACES.items():
        path = Path(directory) / f"{Path(file).name}.ttf"
        if not path.exists():
            with urlopen(f"{GOOGLE}{file}.ttf", timeout=60) as response:
                path.write_bytes(response.read())
        result[name] = path.read_bytes()
        if hashlib.sha256(result[name]).hexdigest() != digest:
            raise ValueError(f"{path.name} is not the pinned file")
    return result


fonts = fetch


def asked(name):
    """The family, weight and italic to ask GDI for."""
    _, family, italic, _ = FACES.get(name, (None, name, 0, None))
    return family, 400, italic


def cells():
    """The font, em, quality and kind of letters of each picture, which has them one by one, and ``LINE``."""
    accented = LIBERATION, "Tinos", "Ubuntu", "PT Sans"
    return [(name, em, CLEARTYPE, "plain") for name in (LIBERATION, *FACES) for em in range(8, 31)] + [
        (name, em, CLEARTYPE, "accents") for name in accented for em in range(8, 31)
    ]


def places(em, letters):
    """Where each string is drawn, by its baseline."""
    return [(6 + 39 * (i % 16), 32 + 40 * (i // 16), letter) for i, letter in enumerate(LETTERS[letters])] + [
        (6, 285, LINE)
    ]
