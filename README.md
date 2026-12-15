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

Files are drawn as GDI draws them, which ignores EMF+ (GDI+) records. A file that
has both shows its GDI drawing, and one with EMF+ alone raises. To draw a file as
GDI+ would instead, with its EMF+ records:

```python
with Image.open("drawing.emf") as image:
    image.load(playback="gdi+", size=(640, 480))
```

That is the picture GDI+ draws on a bitmap of its own, as programs do that convert
a file. `playback="gdi+window"` gives the one it draws in a window instead.
[docs/emfplus.md](docs/emfplus.md#playback) says what differs and what is still
missing. `image.info["wmf_playback"]` tells which mode was used.

A font the file asks for need not be installed. Text in a missing font is drawn
with the closest installed one, as Windows does, or with a bundled font where
none will do. `image.info["wmf_font_substitutions"]` lists each substitution
after loading, and the `pillow_wmf` logger gives a warning for each. Such text
is not what Windows with the original font would draw.

## License

[Code](LICENSE.md) · [Wingdings fallback](src/pillow_wmf/fonts/OFL.txt) ·
[Wine Symbol](src/pillow_wmf/fonts/symbol/COPYING.LIB) ·
[Liberation Sans](src/pillow_wmf/fonts/liberation/LICENSE)
