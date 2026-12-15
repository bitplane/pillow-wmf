# pillow-wmf

Open Windows Metafiles (WMF) and Enhanced Metafiles (EMF) with Pillow.

```sh
pip install pillow-wmf
```

```python
from PIL import Image
import pillow_wmf  # registers the WMF and EMF loader

with Image.open("drawing.wmf") as image:
    image.load(size=(640, 480))
    image.save("drawing.png")
```

Omit the `load()` call to use the default size. An EMF is fitted to the
requested size through its picture frame, as `PlayEnhMetaFile` does, and by
default is drawn at the frame's size in its reference-device pixels.
A WMF that carries an intact embedded EMF, as `GetWinMetaFileBits` writes
it, renders that EMF instead of its records, as `SetWinMetaFileBits` would.
What cannot be drawn exactly raises rather than produce partial art.

An EMF with EMF+ (GDI+) records is drawn as GDI+ draws it on a bitmap of its own,
as programs do that convert a file. If something in it cannot be drawn yet and the
file also has the GDI drawing that it may carry beside them, that is drawn instead,
and `image.info["wmf_fallback"]` says what was missing. A file that says it has
that GDI drawing but has none is drawn blank by GDI, and `image.info["wmf_warning"]`
then says so. All other files are drawn as GDI draws them. Another mode can be asked for:

```python
with Image.open("drawing.emf") as image:
    image.load(playback="gdi", size=(640, 480))
```

`"gdi"` ignores EMF+ records, as `PlayEnhMetaFile` does, `"gdi+"` draws every file as
GDI+ does on a bitmap, and `"gdi+window"` as it does in a window.
[docs/emfplus.md](docs/emfplus.md#playback) says what differs and what is still
missing. `image.info["wmf_playback"]` tells which mode was used.

The GDI+ modes match GDI+ started as version 1, as .NET Framework, .NET Core 3
and most other programs start it. .NET 5 and later start version 2, which
smooths the edges of images and guesses the frames of WMFs, so their pictures
can differ. A WMF without placeable bounds is converted for GDI+ as on a display of
1024 x 768 pixels; Windows on another display can convert it differently.

A font the file asks for need not be installed. Text in a missing font is drawn
with the closest installed one, as Windows does, or with a bundled font where
none will do. `image.info["wmf_font_substitutions"]` lists each substitution
after loading, and the `pillow_wmf` logger gives a warning for each. Such text
is not what Windows with the original font would draw.

The keys that the plugin adds to `image.info` start with `wmf_`, the prefix of
`pillow_wmf`, for EMF files as well as WMF files.

## License

[Code](LICENSE.md) · [Wingdings fallback](src/pillow_wmf/fonts/OFL.txt) ·
[Wine Symbol](src/pillow_wmf/fonts/symbol/COPYING.LIB) ·
[Liberation Sans](src/pillow_wmf/fonts/liberation/LICENSE)
