"""Free fonts with TrueType instructions, pinned, and what the probe truetype-faces draws in them in ClearType.

Their instructions come from different tools: by hand, from a graphic editor, or made automatically.
"""

import hashlib
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
GITHUB = "https://raw.githubusercontent.com/"
GOOGLE = "google/fonts/d50d12f162efc7bde4ce60f64b03949c56c9f317/"
NOTO = "notofonts/noto-fonts/ffebf8c1ee449e544955a7e813c54f9b73848eac/hinted/ttf/"
# Where a font is and its SHA-256, by its full name. The programs of some glyphs of the last one fail at some sizes.
FACES = {
    "Tinos": (GOOGLE + "ofl/tinos/Tinos-Regular", "60a0e8ef0c04dd5dd69ffe91025fa2ae5836cbd35600a82ba031977557e2cb61"),
    "Cousine": (GOOGLE + "ofl/cousine/Cousine-Regular", "1da22250675fc4c42fcf3a9736c44bc0570516105331443b663fd5cfbd1412fe"),
    "Ubuntu": (GOOGLE + "ufl/ubuntu/Ubuntu-Regular", "3128df86a31805618436d0ae5651ba4285d0c9de0a39057d025f64ee33bceb64"),
    "PT Sans": (GOOGLE + "ofl/ptsans/PT_Sans-Web-Regular", "9cc831490532009bae2b3ce0d39c62adfc889060beb421593bfd9d2396d0f10a"),
    "Lato": (GOOGLE + "ofl/lato/Lato-Regular", "d636e4683231f931eda222d588e944d082bfd3bdba02f928bee461c0f185b251"),
    "Carlito": (GOOGLE + "ofl/carlito/Carlito-Regular", "f6418f708baede9789daef5d458c0f53d2a888af9820e8062934e504fedc6595"),
    "Tinos Italic": (GOOGLE + "ofl/tinos/Tinos-Italic", "5942266ed398b155d7dc23e36833e7ec6be988f2439bdbeb8ef1bede808eaa91"),
    "Cousine Italic": (GOOGLE + "ofl/cousine/Cousine-Italic", "ea2a76ae3d0ece9cd59f0d30fdc08dd70e8f5f457beee5b0852a7b50c2286c7c"),
    "Ubuntu Italic": (GOOGLE + "ufl/ubuntu/Ubuntu-Italic", "4ab857e72f781a8967a6e4a9ac8858fbd6b3a9f9782db349d4b62b78ed02860b"),
    "PT Sans Italic": (GOOGLE + "ofl/ptsans/PT_Sans-Web-Italic", "5a90fe2d0cd798700935240580bdcc12c0ffc9102c0c7163b3418e13bc21debd"),
    "Lato Italic": (GOOGLE + "ofl/lato/Lato-Italic", "e399c44efe1387100531d26c7e4800c5d12251b890d6654a3098c7c679cb1786"),
    "Carlito Italic": (GOOGLE + "ofl/carlito/Carlito-Italic", "0b019225e58d702bfedcbd35c21696769f8ee115cb6343f84c2f240312450d1c"),
    "Noto Serif Georgian": (NOTO + "NotoSerifGeorgian/NotoSerifGeorgian-Regular", "8a5614430701ffaa134cf7745468c75cfe6b3c849c5a526cbb92312ec07fc26e"),
}  # fmt: skip
LIBERATION = "Liberation Sans"
LETTERS = {"plain": "".join(map(chr, range(33, 127))), "accents": "".join(map(chr, range(0xA1, 0xFF)))}
LINE = "Hamburgefonstiv 0123 Bold & quick"
SIZE = 640, 300
CLEARTYPE = 5


def fetch(directory):
    """The bytes of each of ``FACES``, kept in a directory, and of Liberation Sans as the package has it."""
    result = {LIBERATION: next(ROOT.glob("src/**/LiberationSans-Regular.ttf")).read_bytes()}
    for name, (file, digest) in FACES.items():
        path = Path(directory) / f"{Path(file).name}.ttf"
        if not path.exists():
            with urlopen(f"{GITHUB}{file}.ttf", timeout=60) as response:
                path.write_bytes(response.read())
        result[name] = path.read_bytes()
        if hashlib.sha256(result[name]).hexdigest() != digest:
            raise ValueError(f"{path.name} is not the pinned file")
    return result


fonts = fetch


def asked(name):
    """The name, weight and italic to ask GDI for. By its family's name Windows gave Tinos made italic, not its italic."""
    return name, 400, int(name.endswith("Italic"))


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
