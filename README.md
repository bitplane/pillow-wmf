# pillow-wmf

Open Windows Metafiles (WMF) and Enhanced Metafiles (EMF/EMF+) with Pillow.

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

Compressed files, `.wmz` and `.emz`, open in the same way. So do clipboard files,
`.clp`, metafiles that still have their clipboard or OLE header, and the pictures of
Windows Help, `.shg` and `.mrb`, that are metafiles.
Any of these may also be packed with gzip or with the `COMPRESS.EXE` of MS-DOS and
Windows 3, as the `.wm_` files of setup disks are.

A document may hold many metafiles. `metafiles` finds them in documents of Office, old
and new, in RTF, OpenDocument, Windows Write and Help files, in mails, and in whatever
these have inside:

```python
for number, metafile in enumerate(pillow_wmf.metafiles("report.doc")):
    print(metafile.place, len(metafile.data))
    metafile.open().save(f"picture{number}.png")
```

The pages of a print spool file, `.spl`, are the frames of its image, as in a
TIFF: `image.seek(1)` goes to the second. They are drawn with the TrueType and
OpenType fonts that the file carries. Those of Windows 95 and 98 only name the
EMF file of each page: keep these in the same directory.

Omit `load()` to draw at the file's own size. A WMF without a placeable header
has none, so it takes the shape of the window it sets, 1024 pixels on the longer
side, or is 128 pixels square if it sets none. `image.info["dpi"]` is the
resolution, where the file says how big the picture really is.

A picture too large for Pillow's `Image.MAX_IMAGE_PIXELS` opens smaller instead,
in the same shape, and `image.info["wmf_full_size"]` is the size it would have
been. `load` still draws any size that Pillow allows.

An EMF's picture frame is fitted to the requested size, as `PlayEnhMetaFile`
does. A WMF that carries an embedded EMF draws that EMF. Anything that can't be
drawn exactly raises, rather than giving a partial picture.

An EMF with EMF+ records is drawn as GDI+ draws it. If something in it can't be
drawn yet and the file also carries a GDI version of the picture, that is drawn
instead, and `image.info["wmf_fallback"]` says why. Another mode can be asked
for:

```python
with Image.open("drawing.emf") as image:
    image.load(playback="gdi", size=(640, 480))
```

`"gdi"` draws what `PlayEnhMetaFile` draws, ignoring EMF+. `"gdi+"` draws what
GDI+ draws on a bitmap, and `"gdi+window"` what it draws in a window.
`image.info["wmf_playback"]` says which was used. The GDI+ modes match GDI+
started as version 1, as .NET Framework does. `gdiplus_version=2` matches .NET 5
and later, where the edges of images can be smoother, and some WMFs are placed
otherwise.

The page is white, or the colour given as `background`. `transparent=True` leaves
it out, for a picture to put on something else:

```python
with Image.open("drawing.emf") as image:
    image.load(size=(640, 480), transparent=True)
    image.save("drawing.png")  # RGBA
```

Drawings that need the page, such as those that invert it, look as they do on
white, and are listed in `image.info["wmf_approximations"]`.

Fonts the file names needn't be installed. Missing ones are replaced with the
closest installed font, or a bundled one, and listed in
`image.info["wmf_font_substitutions"]`. Such text isn't exactly what Windows
would draw with the original font.

Other things drawn only close to what Windows draws, such as the colours of CMYK
and CIELab images (which need Pillow's `ImageCms`) and lines that wrap inside
Thai or Lao words by ICU's dictionaries, are listed in
`image.info["wmf_approximations"]`.

A file may be up to 64 MiB once it is unpacked, with as many records as fit in
it. `limits` raises that, for `load` and `render`:

```python
from pillow_wmf import Limits

with Image.open("survey.emf") as image:
    image.load(limits=Limits(max_bytes=1 << 30))
```

Its records are read as they are drawn, so the largest of them says how much
memory it takes: a plain line of a million points takes about 40 MB, and a smooth,
wide or curved one of GDI+ up to about 400 MB.

A file that is cut off raises an `OSError`. As for Pillow's own formats, set
`PIL.ImageFile.LOAD_TRUNCATED_IMAGES = True` to get what comes before the cut.

A file over a limit raises `ResourceLimitError` in `render`, and an `OSError` with
that as its cause in `load`. The limits are wide, so that ordinary files don't run
into them, and one made to be slow can keep a process busy: for seconds with
16 KB, and for minutes with a megabyte. If you open files from strangers, lower
them:

```python
with Image.open("survey.emf") as image:
    image.load(limits=Limits(max_bytes=8 << 20, max_painted_pixels=1 << 24))
```

A thousand ordinary files all open with these, at up to 1024 by 1024 pixels. But
they don't bound the time, and one record may still take 1 GB of memory. So also
draw in a process of its own, with a time-out and a memory limit.

Images can be saved in either format, as one bitmap:

```python
with Image.open("photo.jpg") as image:
    image.save("photo.emf", dpi=300)  # or "photo.wmf"
```

`dpi` is a number or a pair, 72 if not given. To write to a stream, say
`format="WMF"` or `format="EMF"`. These are also what `image.format` says of an
opened file. A WMF opens at 72 DPI: `load(dpi=300)` draws one saved at 300 with
its own pixels. An EMF keeps transparency, which `load(transparent=True)` gives
back. A WMF can't, so an image that has any is refused. So are modes other than
1, L, P, RGB and those with transparency, and more than one frame.

An EMF also has room for `description=`, a title or a pair of an application and
a title, and for `icc_profile=`, by default that of the image, if it is one for
RGB. Both are in `info` when it is opened, the profile once it is loaded.
Saving an opened metafile saves the picture as it was drawn, not its records.
A file named `.wmz` or `.emz` is compressed, and so is a stream with
`compressed=True`.

The records are there to read, play and write too, in either format:

```python
from pillow_wmf import Metafile, RasterContext, Recorder, play

recorder = Recorder("emf")  # or "wmf"
recorder.rectangle(0, 0, 90, 60)

metafile = Metafile.from_bytes(recorder.to_bytes())
canvas = RasterContext(100, 100)
play(metafile, canvas, rect=(5, 5, 95, 65))  # or on all of it, without rect
canvas.image.save("drawing.png")
```

A WMF can be converted to an EMF, and an EMF to a WMF:

```python
from pillow_wmf import emf, wmf

windows = wmf.from_emf(recorder.metafile())
enhanced = emf.from_wmf(windows)

with open("converted.wmf", "wb") as file:
    file.write(windows.to_bytes())
```

The picture stays the same as far as the other format can hold it. What it can't
is an error, or goes into a list given as `omissions=`. The WMF also keeps the
EMF in its comments, from where `from_wmf` takes it back, unless `embed=False`.
With `as_windows=True` the files are those that Windows makes with
`GetWinMetaFileBits` and `SetWinMetaFileBits`.

`emfplus.Recorder` writes the records of EMF+, with the calls of a `Graphics` of
GDI+. A brush can be a colour with its alpha:

```python
from pillow_wmf import emfplus

recorder = emfplus.Recorder()
recorder.set_smoothing_mode(4)
recorder.fill_ellipse(0x8000_66CC, (10, 10, 80, 50))

with open("smooth.emf", "wb") as file:
    file.write(recorder.to_bytes())
```

Programs that don't know EMF+ need GDI records of the same drawing. A dual file
has both. `Recorder(dual=True)` writes one, and `emfplus.dual` makes one of a file
that has only EMF+ records:

```python
dual = emfplus.dual(recorder.metafile())
```

With `as_windows=True` the GDI records are those of Windows, which leave some of
the drawing out.

What isn't supported yet is tracked in the
[issues](https://github.com/bitplane/pillow-wmf/issues).

## License

[Code](LICENSE.md) · [Wingdings fallback](src/pillow_wmf/fonts/OFL.txt) ·
[Wine Symbol](src/pillow_wmf/fonts/symbol/COPYING.LIB) ·
[Liberation Sans](src/pillow_wmf/fonts/liberation/LICENSE) ·
[FOGRA39L profile](src/pillow_wmf/profiles/README.md) ·
[Thai and Lao word lists and the table of similar characters](src/pillow_wmf/emfplus/dictionaries/LICENSE)
