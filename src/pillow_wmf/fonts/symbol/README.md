# Symbol fallback

`PillowWMFSymbol.ttf` is Wine's Symbol font, copyright Jon Parshall for
CodeWeavers (2009), distributed under LGPL-2.1-or-later. Its notices are also
embedded in the font. The complete licence is in `COPYING.LIB`.

It was changed for this project on 2026-12-25: its glyphs are scaled and moved
to the advances and boxes of Windows' Symbol, so that formulas stand as they
were laid out. Those are plain numbers, measured through GDI and listed in
`symbol-metrics.txt`; no outline of that font is used.

The editable `symbol.sfd` source and upstream `genttf.ff` build script accompany
the font in both wheels and source distributions. These files come from
[Wine's font distribution](https://github.com/wine-mirror/wine/tree/wine-11.0/fonts).
They are separately licensed font resources, not WTFPL code.

From a repository checkout, `make font` rebuilds the packaged font with
[scripts/build-font.py](https://github.com/bitplane/pillow-wmf/blob/master/scripts/build-font.py)
from Wine's unmodified binary, `src/fonts/symbol.ttf`. To make that one with
FontForge, run from this directory:

```sh
fontforge -script genttf.ff symbol.sfd symbol.ttf
```

The packaged font's Microsoft symbol cmap preserves byte positions, including Greek letters,
mathematical signs and extensible equation pieces. It is not a Unicode font
alias and does not implement MT Extra, Wingdings or Zapf Dingbats.
At runtime, `FontFace.bundled_symbol()` limits cmap use to the Windows Symbol
repertoire, excluding Wine's PostScript Apple glyph at byte 0xF0.
