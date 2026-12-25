# Symbol fallback

`PillowWMFSymbol.ttf` is Wine's Symbol font, copyright Jon Parshall for
CodeWeavers (2009), distributed under LGPL-2.1-or-later. Its notices are also
embedded in the font. The complete licence is in `COPYING.LIB`.

It was changed for this project on 2026-12-25: its glyphs are scaled and moved
to the advances and boxes of Windows' Symbol, so that formulas stand as they
were laid out. Those are plain numbers, measured through GDI and listed in
`symbol-metrics.txt`; no outline of that font is used.

The editable `symbol.sfd` source, the upstream `genttf.ff` build script and
`fit_symbol.py` accompany the font in both wheels and source distributions. The
first two come from
[Wine's font distribution](https://github.com/wine-mirror/wine/tree/wine-11.0/fonts).
They are separately licensed font resources, not WTFPL code.

`fit_symbol.py` makes the changes. From this directory, with FontForge and fontTools:

```sh
fontforge -script genttf.ff symbol.sfd symbol.ttf
python fit_symbol.py symbol.ttf
```

In a repository checkout, `make font` makes the packaged font from Wine's
unmodified binary, `src/fonts/symbol.ttf`.

The packaged font's Microsoft symbol cmap preserves byte positions, including Greek letters,
mathematical signs and extensible equation pieces. It is not a Unicode font
alias and does not implement MT Extra, Wingdings or Zapf Dingbats.
At runtime, `FontFace.bundled_symbol()` limits cmap use to the Windows Symbol
repertoire, excluding Wine's PostScript Apple glyph at byte 0xF0.
