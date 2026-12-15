# EMF+ support

EMF+ is the GDI+ layer of an EMF: its drawing travels in comment records,
usually beside a GDI version of the same picture. `pillow_wmf.emfplus` plays it
as GDI+ does.

## Playback modes

| `playback` | Draws what | Default for |
| --- | --- | --- |
| `"gdi"` | `PlayEnhMetaFile` draws, ignoring EMF+ | WMF and EMF without EMF+ |
| `"gdi+"` | GDI+ draws on a bitmap of its own, as programs that convert a file do | EMF with an EMF+ header |
| `"gdi+window"` | GDI+ draws in a window, where GDI records draw on the picture itself | |

The GDI+ modes match GDI+ started as version 1, the default of
`GdiplusStartup`, .NET Framework and .NET Core 3. .NET 5 and later start
version 2, which smooths image edges and guesses WMF frames differently.

## When something can't be drawn

`render` raises `UnsupportedOperation` rather than draw a partial picture. With
Pillow, a dual file falls back to its GDI drawing and says why in
`info["wmf_fallback"]`. `emfplus.play(..., strict=False)` draws what it can and
returns the omissions.

Text positions and widths are meant to match GDI+ exactly; the edges of
smoothed glyphs only approximately.

What is still missing or unchecked is tracked in the issues of
[#43](https://github.com/bitplane/pillow-wmf/issues/43), not here.

## References

The `emfplus-*` fixtures in `test/compatibility/emf` are compared with what
GDI+ draws on Windows: on a 32-bit ARGB bitmap at 96 DPI, through
`render_emf_plus` in `scripts/windows_wmf_render.py`. Fixtures named
`emfplus-window-*` are drawn in a window instead. Text in them uses only the
fonts in [`test/fonts`](../test/fonts/README.md).

[emfplus-corpus.md](emfplus-corpus.md) describes the real EMF+ files used to
decide what matters.
