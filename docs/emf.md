# EMF support

EMF files are decoded by `pillow_wmf.emf`, played into the shared GDI call
vocabulary by `pillow_wmf.emf.play`, and drawn by the raster backend. The goal
is native parity for every record and playback behaviour; this page states
what each currently does.

## Playback model

This is `playback="gdi"`, in which files without an EMF+ header play by default
(see [Playback](emfplus.md#playback) for the others). Playback follows
`PlayEnhMetaFile` on the reference oracle:

- The target DC is put in `GM_ADVANCED` and stays in `MM_TEXT`. The metafile's
  mapping records do not reach it. Playback keeps the metafile's own page state
  and world transform, and sets the DC world transform to *world, then page,
  then frame fit* as one float32 matrix (`emf/transform.py`).
- Before the first record, the DC's clip becomes its meta region (so a
  metafile's `SelectClipRgn(NULL)` returns to it), the white brush, black
  pen and default palette are selected, and the attributes are reset: white
  background, black text, no character extra, `OPAQUE`, `ALTERNATE`,
  `R2_COPYPEN`, `BLACKONWHITE`, text alignment 0, mapper flags 0, brush
  origin (0, 0), miter limit 10, no justification, counter-clockwise arcs
  and the current position at (0, 0). Text before any font is selected
  draws with the System stock font, as natively. Colour adjustment is not
  reset.
- Native playback reads the clip box, in the metafile's logical units, once
  before the first record. GetClipBox maps the device box's corners back as
  DPtoLP does, through GDI's float32 inverse of the world-to-device matrix
  (a reflection leaves left beyond right); playback orders the box and
  widens it on each axis by one unit, or by one
  more than the whole number of reference-display pixels per metafile
  device pixel when the header's device is denser than the 1024x768,
  271x203 mm reference display. Transfers (`BitBlt`, `StretchBlt`,
  `StretchDIBits`, `SetDIBitsToDevice`, `MaskBlt`, `PlgBlt`, `AlphaBlend`,
  `TransparentBlt`) and region painting (`FillRgn`, `FrameRgn`,
  `InvertRgn`, `PaintRgn`) whose record bounds lie wholly outside that box
  are skipped; reversed (empty) bounds never are. Nothing plays when the
  clip is empty.
- The frame fit maps the header frame (0.01 mm) onto the target rectangle using
  the header's device pixels and millimetres, in binary32. A reversed frame
  does not play.
- The page state lives in a hidden DC. After a mapping record it reads that
  DC's world-to-device transform, multiplies it by the frame fit and sets the
  product on the target DC; a left-multiplying `ModifyWorldTransform` is
  applied to the target's transform directly instead. Products follow GDI's
  binary32 order (`multiply` in `emf/transform.py`): each offset is the
  second matrix's off-diagonal term on the first's other offset, plus the
  second's offset, plus the diagonal product. A product whose offset reaches
  2^32, or a transform that is singular in binary32, leaves the target's
  transform unchanged. `ScaleWindowExtEx` and `ScaleViewportExtEx` multiply
  in wrapping 32-bit integers and divide truncating toward zero, and only
  play in the isotropic and anisotropic modes.
- The frame fit is composed with the target DC's own transform before its
  scales snap to exactly 1 when both lie within [0.999, 1.001] and neither
  matrix has off-diagonal terms.
- Physical mapping modes take their extents from the header millimetres.
  Singular world transforms, unknown `ModifyWorldTransform` modes and isotropic
  adjustments that would collapse an axis leave the state unchanged.
- `GM_ADVANCED` drawing keeps 28.4 path vertices, includes the lower-right edges
  of boxes, builds curves from the transformed box in world orientation and
  scales width-1 pens. Device-space clip regions are fitted like points.
  `SetDIBitsToDevice` with every scan line plays as a `SRCCOPY` stretch.
  A partial band carries only its own scan lines. They form a bitmap whose
  top row is a bottom-up band's last line or a top-down band's first, and
  the source rectangle's top is row `start + count - ySrc - cySrc` of it,
  a bottom-up count being limited to the lines the DIB has. The whole
  rectangle stretches; its rows outside the band draw nothing. A compressed
  band is its stream from the start, decoded into the band's lines and
  ended there; like any compressed source, it skips unwritten pixels only
  when copied directly from the DIB origin, and otherwise realizes them as
  index 0.
- `AngleArc` builds its arc from the start and end angles directly
  ([`angle_arc`](../src/pillow_wmf/gdi_math.py)), with the arc constructions
  of `Arc`. Each end lies in the quadrant of its sine and cosine; a sweep of
  less than 90 degrees is one Bezier, even across an axis. A sweep of a turn
  or more draws the remainder (the sweep less its whole turns) and then, for
  each turn, the arc from the remainder's end round to the start followed by
  the remainder again; a zero remainder is one zero-length Bezier. The
  current position ends at the final angle.
- After `ArcTo` and `AngleArc` the DC keeps the arc's exact 28.4 end, and
  the next `LineTo`, `PolylineTo` or `PolyBezierTo` starts from it, so a
  path figure continues across the arc. Drawing starts from it as it is in
  GM_ADVANCED under a page or world transform, and otherwise from it floored
  to a whole device pixel.
- Otherwise `ArcTo` starts from the DC's cached device position, which a
  world transform change does not update: the device origin on a fresh DC,
  the device end point after `LineTo`, `PolylineTo`, `PolyBezierTo` or
  `PolyDraw`, and the logical position mapped afresh after `MoveTo` or any
  other drawing. Other calls start from the logical position
  ([`test_current_position.py`](../test/unit/test_current_position.py)).
- `PolyDraw` with an invalid point type fails. Inside a path bracket the
  points before the invalid one stay in the path, and the current position
  is left where it was, so the next call opens a new figure there; outside
  one nothing is drawn.
- In GM_COMPATIBLE (direct drawing; EMF playback is always GM_ADVANCED),
  `ArcTo` draws the figure `Arc` would, and `AngleArc` maps its circle's box
  to whole device pixels and builds the arc about that box's centre in
  device space. `AD_CLOCKWISE` reverses GM_COMPATIBLE arcs, chords and pies
  in device space
  ([`test_compatible_arcs.py`](../test/unit/test_compatible_arcs.py)).
- Device coordinates are 28.4 values in 32 bits, which wrap. A figure whose
  28.4 extent overflows 32 bits is not drawn, and `LineTo` fails once its end
  point's next 28.4 pixel overflows. Cosmetic `Polyline` and `PolyPolyline`
  through a unit transform take GDI's integer path: the stroke is clipped to
  the points' whole-pixel bounds, one past the far edges unless either far
  edge is the largest 32-bit value (then neither is extended), the 28.4
  points wrap, and a segment whose 28.4 span overflows is dropped. A
  rectangle's outline runs through the wrapped box (GM_COMPATIBLE:
  inclusive far edges): it is drawn where it wraps to, or, when it
  overflows or turns over, dropped, leaving the interior inside it filled
  from the true box under a unit transform (which keeps integer
  coordinates) and nothing drawn under any other. Curved GM_COMPATIBLE
  shapes are built from the wrapped inclusive box, mirrored when the wrap
  reverses it. `PatBlt`'s far edges are 32-bit sums. A unit page scale maps
  integers exactly
  ([`test_coordinate_limits.py`](../test/unit/test_coordinate_limits.py)).
- In GM_ADVANCED, an arc, chord, pie or `ArcTo` whose logical box has no
  width or height sweeps its whole degenerate ellipse, from and back to its
  zero-angle point, and a `RoundRect` of such a box draws as the box; in
  GM_COMPATIBLE such shapes draw nothing
  ([`test_degenerate_shapes.py`](../test/unit/test_degenerate_shapes.py)).
- Transfers with a source bitmap (`BitBlt`, `StretchBlt`, `MaskBlt`,
  `PlgBlt`, `AlphaBlend`, `TransparentBlt`) map their logical source
  rectangle through the recorded source transform, rounding each edge half
  up to a bitmap pixel. A scaled or mirrored source becomes a stretch of that
  rectangle onto the destination (in the DC's stretch mode); a `MaskBlt` mask
  covers the mapped rectangle and stretches with it. A rotated or sheared
  source draws nothing, as GDI rejects such a source DC. A `DIB_PAL_COLORS`
  colour table indexes the default palette, whatever palette the metafile
  selected, with indexes wrapping modulo its 20 entries.

A record size below 8, not a multiple of 4 or past the end of the data
ends playback: native playback draws the records before it, then stops and
reports failure, and the player does the same with an omission.
`emf.loader.read` reads such a file up to that record (`Metafile.stopped_at`
names its offset, and the result cannot be encoded); `Metafile.from_bytes`
rejects it unless asked to stop there.

Calls and records that fail natively (invalid modes, unrealizable objects,
malformed bitmaps, masks that are not 1-bpp) fail without effect here too, and
a created object that fails leaves its slot empty; record types playback does
not know are ignored, as natively; [malformed records](#malformed-emf-records)
of known types end playback or have no effect. The player reports EMF+ drawing
without a GDI fallback, which only the [GDI+ modes](emfplus.md#playback) play,
and text in a face a strict `FontCollection` is not supplied with
(font-limited), as omissions. `render()` and the Pillow plugin raise on these
rather than return partial art; a font missing from the host is not among them
([Missing fonts](#missing-fonts)).

Defective bitmaps, in WMF and EMF alike, are drawn or rejected as GDI does:

- A DIB header is 12 bytes or 40 to 248 bytes. A colour count past the
  depth's maximum is clamped, and the bits follow the full table. Indexes
  past a short table are black. Compression 0 allows 1, 4, 8, 16, 24 and 32
  bits; bit fields need 16 or 32, RLE8 needs 8 and RLE4 needs 4. Bit-field
  masks follow a 40-byte header or lie within one of 52 bytes or more. Any
  other combination, a zero width, height or plane count, a negative width, a
  zero channel mask, or a truncated header, table or pixel array fails the
  call.
- Planes multiply the row size that a record must hold. EMF `StretchDIBits`
  instead copies short bits into a zero-filled buffer of the full size, so
  truncated or multi-plane DIBs still draw there.
- Bit-field channels take the lowest run of set bits in each mask. Fields
  narrower than 8 bits are replicated upwards; wider ones keep their top 8
  bits. The channels are combined without clamping, so a mask with a gap
  carries into the next channel. `HALFTONE` copies reject masks that overlap
  or have gaps.
- RLE runs and deltas past the right edge are dropped. The stream ends at
  end-of-bitmap, at the row past the top, at a truncated command or at the
  end of the data. `StretchDIBits` (and a WMF `DIBSTRETCHBLT` copy) decodes
  a top-down or unsized RLE stream bottom-up from `biSizeImage` bytes, so an
  unsized stream draws index 0. EMF `SetDIBitsToDevice` sizes an unsized
  stream from its bits and rejects a top-down one. The other transfers reject
  both, and EMF `BitBlt` and `StretchBlt` reject RLE sources entirely.
- EMF `StretchDIBits`, `StretchBlt` and DIB brushes convert a core header
  to an info header, widening an RGB table's triples. Other records reject
  core headers.
- A WMF Bitmap16 is sized from its width and its planes times bits per pixel,
  with WORD-aligned rows. Transfers with too few bits, or no bits, do
  nothing. `CreateBitmap` rounds planes times depth up to 1, 4, 8, 16, 24 or
  32 bits, and fails above 32. A legacy pattern brush needs one plane and an
  even stored pitch that holds a row. Its packed rows are copied as one block
  into rows of the device depth. A zero width or height gives the stock 1x1
  monochrome bitmap.
- A WMF `DibCreatePatternBrush` of style `BS_PATTERN` turns its bitmap into a
  monochrome one, which takes the text and background colours current when it
  paints. Pixels with a colour of their own get the background colour if they
  are exactly white. Of a colour table, only one entry gets it: the first
  white one, or else the first of those nearest to white by the sum of the
  squares, where entries missing from a short table count as black.

## Text

Text records play through the font collection's faces:

- `EMR_EXTTEXTOUTA/W` always read the fixed layout, rectangle included,
  whatever `ETO_NO_RECT` says; a record native validation rejects ends
  playback. Unicode text has one advance per UTF-16 code unit.
- `EMR_POLYTEXTOUTA/W` play each entry as ExtTextOut, always with its
  rectangle and advances (a zero advance offset addresses the record's own
  header); an entry with options GDI rejects ends the record's output.
- `EMR_SMALLTEXTOUT` widens 8-bit characters to code units without a code
  page and draws without advances.
- A GM_COMPATIBLE record plays with GM_COMPATIBLE text rules and its font
  transform scales, which size the font in place of the page scale.
- Under rotating or shearing transforms glyphs are scan-converted from the
  outline through the full notional-to-device matrix, in the font driver's
  fixed-point arithmetic ([`font_scaler.py`](../src/pillow_wmf/font_scaler.py)):
  each axis scaled by its column's larger component, then the remaining
  matrix. Where the y column's larger component, with any italic shear, is
  32 pixels per em or less, dropout control fills the pixel to the left or
  below, or the other neighbour when that falls outside the glyph bitmap (the pixels whose centres lie within the outline's
  extent), unless either of them is already covered. Glyph bitmaps are cut
  off at the font-wide box: the bounds below, through the matrix and rounded
  out to pixels, without room for simulated bold. The cell spans the head
  table's bounds widened by 1/64 em, rounded out to pixels along the ascender; opaque cells,
  underline and strikeout are parallelograms along the baseline. A logical
  unit along the baseline spans `1 / |W⁻¹d|` device units, for the world
  transform `W` and the font's unit device baseline `d`. Without explicit
  spacing, glyphs are placed by their logical extents: the glyphs' 28.4
  device advances (fxD) accumulated, converted back to logical units and
  rounded half up; a recorded EXTTEXTOUT stores the same extents. Escaped GM_COMPATIBLE text under a world
  transform kept from GM_ADVANCED rotates in device space the same way.
  When a GM_ADVANCED escapement differs from the orientation, each glyph's
  centre (origin plus half its advance) sits on the escapement at its back
  extent past the running sum of the earlier glyphs' extents, with that sum
  rounded to whole logical units. A glyph's extents are the distances from
  its centre, along the escapement, to an ellipse through the half advance
  and the whole-pixel ink top or bottom widened by a sixteenth of the font's
  ascent.
- The outline font driver realizes no em shorter than 2 pixels, in any mode.
  Where the vertical pixels per em (along the matrix's y column) round below
  that, it enlarges the whole matrix to it, so squashed text grows wider in
  proportion, advances included. Glyphs whose em is then at most half a
  pixel wide are blank. See `driver_matrix` in
  [`font.py`](../src/pillow_wmf/font.py).
- GM_COMPATIBLE text in an outline face ignores its requested width, and
  follows its height, when the average character at that height rounds to no
  device pixels or is 256 times narrower than requested, or more.
- A font's rotation takes its sine and cosine from a table of 32 steps a
  quadrant, interpolated, which leaves turned glyphs up to 0.03% small; the
  baseline is a unit vector.
- A record's font transform holds its page scales, and their signs reflect the
  glyphs about their origins: text recorded in a mapping mode whose y axis
  points up stays upright when that mapping is played. Where the signs do not
  cancel the mapping's, the run keeps its direction. Those signs, and not the
  world transform's, also decide which way an escapement turns the run:
  opposite ones turn it the other way.
- GDI draws text within a box: the bounds of the run's opaque cell, taking in
  the glyphs along the baseline, and two pixels more all round where the run
  follows neither device axis. Only reflected glyphs and ones past the font
  driver's em are cut off there.
- A zero font height takes the device's default 16 pixel em, converted to a
  whole number of logical units along the world y axis, on every text path.
- Glyphs placed without explicit advances round from the precise reference
  point. Under a non-uniform positive GM_ADVANCED scale TA_CENTER halves the device advance and TA_RIGHT
  subtracts the run's logical width converted back to whole device pixels.
- Current-position text continues from the 28.4 device point the previous run
  left. An opaque cell widens over ink protruding past the advances and to the
  left of the origin; a metafile's recorded bounds widen to the left only with
  explicit advances. Under rotation or shear the
  drawn cell also reaches each glyph's ink end rounded up to a whole pixel;
  a metafile's recorded bounds keep the unrounded cell, and without explicit
  advances span the run's notional width through the x column of the
  glyph matrix (each component rounded to 28.4), measured and rounded to
  whole logical units.
- A character the face lacks draws the face's glyph 0 (`.notdef`), as
  natively; `FontCollection(missing_glyph="error")` refuses such text.
- A missing weight or slant is simulated from the family's nearest face. A
  face gets simulated bold if it is not bold itself and more than 150 below the
  requested weight, which counts as 120 nearer to it: regular and bold faces
  serve a request for 600 with the regular one, emboldened.
  Italic shears the outline by 0x5700/65536. Bold adds a device pixel to each
  advance (and its logical equivalent to each logical extent); under rotating
  or shearing transforms the outline is emboldened as the TrueType scaler
  does it ([`embolden.py`](../src/pillow_wmf/embolden.py)): between the two
  steps of its scaling. The strengths are 20 per mille of the pixels per em
  along the y column, plus one pixel horizontally; a one-pixel strength moves
  right-facing edges right. Above 50 pixels per em each entry of the matrix
  first loses a fiftieth of its whole pixels per em, in whole pixels.
  Horizontal monochrome text of an unhinted face takes the same
  TrueType scan rules. Along the device axes (a scale or a quarter turn)
  monochrome bold spreads the finished bitmap instead of the outline, by the
  same strengths: forward along the baseline and up. An advance that rounds
  to no pixels there gains none.
- Top and bottom alignment take the Windows cell along the device axes, and
  elsewhere the box of all outlines. A matrix entry that vanishes in 16.16
  pixels per font unit does not turn a font.
- A monochrome outline with an axis at 45 degrees moves by 1/64 pixel to the
  right, as the TrueType rasterizer keeps its edges off pixel centres.
- Stock fonts select their logical fonts. Those of stock objects 10 to 16
  name raster faces (Terminal, Courier, MS Sans Serif, System, Fixedsys) at
  PROOF_QUALITY and are realized at their height in device pixels whatever
  the mapping or scaling world transform; a quarter turn still turns them.
  DEFAULT_GUI_FONT is an ordinary logical font. The faces are Windows'
  own, so their text is font-limited unless they are supplied. Charset 254
  decodes UTF-8 with any face (a symbol face maps the Latin-1 range to its
  F0xx glyphs).
- A run holding Arabic, in WMF and EMF alike, is laid out as Uniscribe does it
  ([`arabic_text.py`](../src/pillow_wmf/arabic_text.py)), after the
  bidirectional analysis described below: shaped by the
  face's OpenType layout, placed by its GPOS table if that covers Arabic,
  and stretched with kashidas to explicit advances. It follows every
  transform other text does, and is recorded with the advances Uniscribe
  measures. Text the selected face cannot shape comes from Microsoft Sans
  Serif, as natively; supply that face, or an alias for it, to a
  `FontCollection`; a `SystemFontCollection` takes another installed Arabic
  face, or with none draws the selected face's nominal glyphs. Uniscribe
  shares a font's glyph widths between the world transforms its text metrics
  agree under, in the order a process meets them, which can move kashidas
  and letters a logical unit; here each transform has its own widths. Syriac
  takes the Arabic script's features rather than its own, and Thaana its
  nominal glyphs.
  `ETO_NUMERICSLOCAL` draws digits as they are, as a system
  whose locale uses European digits does.
- Windows raster faces (`.fon` modules, NE or PE, `BitmapFontFace`) follow the
  rules documented in [`bitmap_font.py`](../src/pillow_wmf/bitmap_font.py):
  strikes chosen and scaled by the native mapper's costs, text decoded through
  the font's own charset, and control characters as the language pack shapes
  them. A request no strike suits takes an outline face, as an outline-only
  precision does. `test_font_edges.py` compares whole native surfaces drawn
  with the controlled fonts of
  [`font_edge_cases.py`](../scripts/font_edge_cases.py).
- `FontCollection(fallbacks=...)` links faces as GDI does: outline, symbol
  (answering to U+F000 to U+F0FF) and vector faces fill the characters a face
  lacks, the latter two with cells as high as its em; raster faces link
  nothing. Where the language pack would turn to a system face, a raster or
  vector face without links draws its default character.
- Windows vector faces (stroke fonts in `.fon` modules, such as Modern,
  Roman and Script; `VectorFontFace`) follow the rules documented in
  [`vector_font.py`](../src/pillow_wmf/vector_font.py): text under any
  mapping in GM_COMPATIBLE or GM_ADVANCED, turned by an escapement equal to
  its orientation, with simulated bold, italic, underline and strikeout,
  and runs whose glyphs turn by an orientation apart from the escapement:
  spaced, with paired advances, bold, italic, underlined or struck out,
  opaque, updating the current position, on anisotropic pages or under
  world transforms, drawn or recorded into a metafile.
  Outline-only precisions give way to the same substitutes as for raster
  faces.
  `test_vector_font_layout.py` compares whole native surfaces drawn with
  the controlled faces of [`vector_font.py`](../scripts/vector_font.py).
- Runs GDI hands the language pack (complex characters, or neutrals read
  against the DC's mirroring) are analysed as Uniscribe does
  ([`bidi.py`](../src/pillow_wmf/bidi.py)): control and formatting
  characters, brackets, embeddings, marks and joiners included. A symbol, OEM
  or double-byte raster or vector face is read left to right whatever it
  holds. Uniscribe gives
  - a character read right to left its mirrored partner's glyph in every kind
    of face, or its own where it has no partner;
  - a formatting character (the marks, joiners, embeddings and other
    zero-width characters, but not the word joiner) no glyph and no width, but
    its explicit advance: a joiner passes that on to the next character of its
    run;
  - a combining mark its own width, with explicit advances taken from the
    advance it shares with the character before it;
  - double-byte characters the sum of their bytes' explicit advances.

  The run is drawn in parts placed by their share of its measured length, also
  under a transform: each run of one level is a part, but runs side by side in
  logical order join where Uniscribe passes them to GDI as glyphs (read right
  to left, or western text in a face with a `latn` OpenType script). Glyphs
  with explicit advances lie at the far ends of their cells in a part whose
  logically first run reads right to left, else at the near ends.

  Directional OpenType substitutions (`rtlm`), composed accents and Hebrew
  point placement are not modelled. Nor, in a run without Arabic, are
  Uniscribe's fallback faces: the characters a face lacks come from the faces
  the collection links, if any. Besides those, Uniscribe draws from a fallback
  face, in any run, a character before a joiner the face lacks, European
  digits in a face with OpenType tables but not all ten digits, and
  mathematical symbols in a face without a `b`; here they keep their own.
- A face whose OS/2 code pages lack the requested charset gives way, as in
  Windows' mapper, to Wingdings (SYMBOL_CHARSET), MS PGothic (128), Gulim
  (129), Nirmala UI Semilight (130), SimSun (134), PMingLiU (136), Leelawadee
  UI (222) or otherwise the default face the request's pitch and family hints
  name: Courier New for fixed pitch, or for FF_MODERN with the pitch left open
  (with any pitch outside the ANSI and DEFAULT charsets), Times New Roman for
  FF_ROMAN and Arial for the rest. Fixed pitch takes MS Gothic, GulimChe,
  NSimSun and MingLiU in the East Asian charsets. For other hints Windows may
  weigh every installed face instead, which is not modelled. A symbol face gives way
  for any charset but DEFAULT, SYMBOL and UTF-8. For SYMBOL_CHARSET the hints
  can name Symbol or Webdings instead of Wingdings. A raster or vector face
  ruled out by the transform or an outline-only precision gives way by the same
  rule: its own family plays no part. A `FontCollection`
  uses the substitute when it is supplied and refuses the text otherwise,
  naming it
  ([`probe-windows-charset-mapping.py`](../scripts/probe-windows-charset-mapping.py)).
- ANSI text decodes in the code page of the charset the selected face
  realizes. A charset the face covers realizes itself. DEFAULT_CHARSET takes
  the ANSI environment's where the face covers it, else the first charset of
  the face's own list, in the TrueType driver's order (0, 128, 129, 130, 134,
  136, 177, 178, 161, 162, 186, 238, 204, 222, 163). An OS/2 table of version
  0 lists ANSI and the charsets whose marker letters the face maps. Charset
  values Windows does not define, MAC_CHARSET among them, keep no supplied
  text face: they take Arial, or the default face of the family the hints
  name, and its first charset. The last mapper pass sees installed faces, so
  `SystemFontCollection` and the bundled Wingdings keep a family whose pitch
  and family agree with the hints. Families whose name starts with Symbol
  keep their face in every charset.
- No byte is refused. A byte, pair or lone lead byte the code page leaves
  undefined takes Windows' mapping: the same-valued or a private-use
  character, or the page's replacement character. A character without a glyph
  draws glyph 0. A symbol face takes bytes as the codes U+F000-U+F0FF of its
  symbol cmap. There, tab, line feed, carriage return and 0x1C-0x1F take no
  room, and any other control byte without a glyph leaves one em blank.
- The bundled Wingdings draws Unicode outlines. Bytes 0x7F and 0xFF (the
  Windows logo) have none and draw its missing glyph, whose shape and advance
  are not Windows' own.

### Missing fonts

`render()` and the Pillow plugin use a `SystemFontCollection` unless given
other `fonts`, and never refuse a file over a missing font. A plain
`FontCollection`, also `RasterContext`'s default, is strict: it draws with the
faces it was given and refuses text in any other. `SystemFontCollection`
substitutes:

- A missing face takes, as in Windows' mapper, the default face its charset
  and its pitch and family hints name. Where that is not installed either, an
  equivalent stands in: Liberation's or DejaVu's sans, serif or monospaced
  face, then the installed face nearest in kind, slant and weight. Only a face
  with letters stands in for text, and a raster face for no other.
- A host without a usable text face draws with the bundled
  [Liberation Sans](../src/pillow_wmf/fonts/liberation/README.md), simulating
  bold and italic.
- Missing symbol families take Wingdings, Symbol or Webdings by their hints.
  The first two are bundled. Without Webdings its text draws the same codes in
  Symbol for an FF_ROMAN hint and in Wingdings otherwise, so the pictures differ.
- Characters the chosen face lacks come from other installed faces.

`SystemFontCollection.substitutions` records each distinct substitution as
`FontSubstitution(requested, selected, reason)`, and
`image.info["wmf_font_substitutions"]` holds them after rendering. The reason
also covers simulated styles and glyphs taken from another face. Each record
logs one `WARNING` from the `pillow_wmf` logger, once per collection however
often the file uses the font; the library configures no handlers, and Python's
`warnings` filters do not affect it.

Text drawn with a substitute follows native layout rules but is not evidence
of an exact rendering, even where every pixel matches. Exact comparisons use
the controlled fonts in `test/fonts` through a strict `FontCollection`, and the
comparison and corpus tools in `scripts` count a file with substitutions as
`substituted`, apart from `exact` and `different` ones.

TrueType, CFF (PostScript-outline OpenType) and variable faces are accepted;
a variable face draws its default instance, and FreeType rasterizes CFF
glyphs, with no attempt to match the native OpenType driver. Glyph-index text
draws the indices in whichever face was realized, as natively, even when
that face substitutes for the requested one (the substitution is reported).

Smoothed text is as wide as text that is not. GDI keeps the pixels to a font unit in
1/65536, and whatever the quality a character advances by whole pixels:

- If they are equal across and down, by those of the `hdmx` table if it has the size.
  Else by what the font's instructions make without smoothing, unless `LTSH` or the
  flags in `head` say that they do not matter.
- Otherwise by the scaled width of the design. They mostly differ once a picture's
  frame is fitted to a size.
- A font with a `VDMX` table gets a whole number of pixels per em down, and the same
  across if that makes less than half a pixel to its average character.

Only CLEARTYPE_NATURAL_QUALITY always has the widths that the instructions make with
smoothing. FreeType then ignores all that moves points across, where Windows does so only
in some functions that it knows; a glyph that moves its own advance so has another
width. ANTIALIASED_QUALITY does not smooth
at sizes where the font's `gasp` table does not ask for it, nor at 9 to 17 pixels
per em without that table. The opaque cell of ClearType text is a pixel wider on the
left and on the right, also where the text is turned. The `emf-text-widths-` fixtures
show widths by the cells of text in the colour of its background, which has no
smoothed pixels to compare.

The shapes of glyphs are always those that the instructions make. If the pixels to a
font unit differ across and down, instructions can learn that the glyph is stretched,
and many fonts then turn theirs off. They can also ask for the version of the
rasterizer. FreeType has other answers to both, so fonts that ask are drawn from a
copy that gets those of Windows
([`font_queries.py`](../src/pillow_wmf/font_queries.py)).

Layout, metrics and face selection follow native GDI, but antialiased glyph
coverage is FreeType's (gray for ANTIALIASED_QUALITY, LCD filtering for the
ClearType qualities), so smoothed glyphs differ slightly from Windows. They are
reviewed by eye: [`text_samples.py`](../scripts/text_samples.py) defines EMF
sheets of common Windows faces across sizes, qualities, styles, rotations and
character sets; the `text-samples` probe plays them natively, and
`python scripts/text-samples-side-by-side.py NATIVE_DIR OUTPUT_DIR` renders the
same files with the host's fonts beside the native images.

## Records

*Codec*: `typed` records decode into fields; `opaque` ones round-trip as bytes.
*Playback*: `full`, `partial` (see notes) or `no`. *References*: whether the
EMF compatibility fixtures exercise the record. `test_emf_coverage.py` checks
the codec and reference columns against the code and fixtures.

| Record | Codec | Playback | References | Notes |
| --- | --- | --- | --- | --- |
| `HEADER` | typed | full | yes | Frame fit, reference device and handle-table size. |
| `POLYBEZIER` | typed | full | yes |  |
| `POLYGON` | typed | full | yes |  |
| `POLYLINE` | typed | full | yes |  |
| `POLYBEZIERTO` | typed | full | yes |  |
| `POLYLINETO` | typed | full | yes |  |
| `POLYPOLYLINE` | typed | full | yes | Each figure is stroked separately. |
| `POLYPOLYGON` | typed | full | yes |  |
| `SETWINDOWEXTEX` | typed | full | yes | Folded into the playback world transform. |
| `SETWINDOWORGEX` | typed | full | yes | Folded into the playback world transform. |
| `SETVIEWPORTEXTEX` | typed | full | yes | Folded into the playback world transform. |
| `SETVIEWPORTORGEX` | typed | full | yes | Folded into the playback world transform. |
| `SETBRUSHORGEX` | typed | full | yes | Device-space origin for patterns and hatches. |
| `EOF` | typed | full | yes | Its palette is not applied. |
| `SETPIXELV` | typed | full | yes |  |
| `SETMAPPERFLAGS` | typed | full | yes | Font mapping; text is font-limited. |
| `SETMAPMODE` | typed | full | yes | Physical extents from the header millimetres. |
| `SETBKMODE` | typed | full | yes | Values other than OPAQUE are transparent; hatched `PatBlt` always paints its background, and `ExtCreatePen` pens never do. |
| `SETPOLYFILLMODE` | typed | full | yes | Values other than WINDING fill as ALTERNATE. |
| `SETROP2` | typed | full | yes | The low byte b selects mix ((b - 1) & 15) + 1, so 0 is R2_WHITE. |
| `SETSTRETCHBLTMODE` | typed | full | yes | Values outside 1-4 stretch as WHITEONBLACK. |
| `SETTEXTALIGN` | typed | full | yes |  |
| `SETCOLORADJUSTMENT` | typed | full | yes | Scaled HALFTONE copies; transfers under rotating transforms sample without it. |
| `SETTEXTCOLOR` | typed | full | yes |  |
| `SETBKCOLOR` | typed | full | yes |  |
| `OFFSETCLIPRGN` | typed | full | yes | Offsets scale through the world transform, ties rounding away from zero. |
| `MOVETOEX` | typed | full | yes |  |
| `SETMETARGN` | typed | full | yes |  |
| `EXCLUDECLIPRECT` | typed | full | yes |  |
| `INTERSECTCLIPRECT` | typed | full | yes |  |
| `SCALEVIEWPORTEXTEX` | typed | full | yes | 32-bit products and truncating division, as natively. |
| `SCALEWINDOWEXTEX` | typed | full | yes | As SCALEVIEWPORTEXTEX. |
| `SAVEDC` | typed | full | yes |  |
| `RESTOREDC` | typed | full | yes | Absolute levels are ignored natively. |
| `SETWORLDTRANSFORM` | typed | partial | yes | Rotations and shears cover all drawing, text included; see below. |
| `MODIFYWORLDTRANSFORM` | typed | partial | yes | As SETWORLDTRANSFORM. |
| `SELECTOBJECT` | typed | full | yes | Stock brushes, pens, palette and fonts. |
| `CREATEPEN` | typed | full | yes |  |
| `CREATEBRUSHINDIRECT` | typed | full | yes | Solid, null and hatched brushes. Hatches 6 and 7 are solid in the brush colour, 8 and 9 in the text colour, 10 and 11 in the background colour. |
| `DELETEOBJECT` | typed | full | yes |  |
| `ANGLEARC` | typed | full | yes | Sweeps of a full turn or more repeat the circle, eight times at most. |
| `ELLIPSE` | typed | full | yes |  |
| `RECTANGLE` | typed | full | yes |  |
| `ROUNDRECT` | typed | full | yes |  |
| `ARC` | typed | full | yes |  |
| `CHORD` | typed | full | yes |  |
| `PIE` | typed | full | yes |  |
| `SELECTPALETTE` | typed | full | yes | Including the stock default palette. |
| `CREATEPALETTE` | typed | full | yes |  |
| `SETPALETTEENTRIES` | typed | full | yes | Edits the named palette; other objects fail natively. |
| `RESIZEPALETTE` | typed | full | yes | As SETPALETTEENTRIES. |
| `REALIZEPALETTE` | typed | full | yes |  |
| `EXTFLOODFILL` | typed | full | yes |  |
| `LINETO` | typed | full | yes |  |
| `ARCTO` | typed | full | yes |  |
| `POLYDRAW` | typed | full | yes |  |
| `SETARCDIRECTION` | typed | full | yes | Clockwise figures are the y-mirror of counterclockwise ones; other values fail. |
| `SETMITERLIMIT` | typed | full | yes | Recorded as an integer; limits geometric miter joins. |
| `BEGINPATH` | typed | full | yes |  |
| `ENDPATH` | typed | full | yes |  |
| `CLOSEFIGURE` | typed | full | yes |  |
| `FILLPATH` | typed | full | yes |  |
| `STROKEANDFILLPATH` | typed | full | yes |  |
| `STROKEPATH` | typed | full | yes |  |
| `FLATTENPATH` | typed | full | yes |  |
| `WIDENPATH` | typed | full | yes | `CreatePen` styles widen as solid; cosmetic `ExtCreatePen` pens fail, keeping the path. |
| `SELECTCLIPPATH` | typed | full | yes | The path interior becomes a region by its fill coverage. |
| `ABORTPATH` | typed | full | yes |  |
| `COMMENT` | typed | partial | yes | GDIC multi-format comments play their embedded EMF; EMF+ plays only [as GDI+ draws it](emfplus.md#playback). |
| `FILLRGN` | typed | full | yes | Region corners take the ceiling of their 28.4 position. |
| `FRAMERGN` | typed | full | yes | As FILLRGN. |
| `INVERTRGN` | typed | full | yes | As FILLRGN. |
| `PAINTRGN` | typed | full | yes | As FILLRGN. |
| `EXTSELECTCLIPRGN` | typed | full | yes | Device-space regions fitted like points, with the fit's offset rounded to whole pixels; under a turning fit, each corner of the outline goes to a whole pixel and the result is filled. A missing clip combines with the whole surface. |
| `BITBLT` | typed | full | yes | Scaled and mirrored source transforms stretch; `DIB_PAL_COLORS` sources use the default palette. |
| `STRETCHBLT` | typed | full | yes | As BITBLT. |
| `MASKBLT` | typed | full | yes | Per-pixel ROP3 from the mask; scaled transfers pad as their foreground ROP decides. |
| `PLGBLT` | typed | full | yes | A masked transfer keeps an identity source transform. |
| `SETDIBITSTODEVICE` | typed | full | yes | Scaled with the playback transform, partial and compressed bands included. |
| `STRETCHDIBITS` | typed | full | yes |  |
| `EXTCREATEFONTINDIRECTW` | typed | full | yes | Faces outside the supplied fonts are font-limited. |
| `EXTTEXTOUTA` | typed | partial | yes | The rectangle field is always read, as natively, whatever `ETO_NO_RECT` says. |
| `EXTTEXTOUTW` | typed | partial | yes | Unicode text or glyph indices; the rectangle field is always read. |
| `POLYBEZIER16` | typed | full | yes |  |
| `POLYGON16` | typed | full | yes |  |
| `POLYLINE16` | typed | full | yes |  |
| `POLYBEZIERTO16` | typed | full | yes |  |
| `POLYLINETO16` | typed | full | yes |  |
| `POLYPOLYLINE16` | typed | full | yes | As POLYPOLYLINE. |
| `POLYPOLYGON16` | typed | full | yes |  |
| `POLYDRAW16` | typed | full | yes |  |
| `CREATEMONOBRUSH` | typed | full | yes | Colours come from the text and background colours. |
| `CREATEDIBPATTERNBRUSHPT` | typed | full | yes |  |
| `EXTCREATEPEN` | typed | full | yes | Cosmetic, alternate and user-styled pens; geometric pens with any cap, join, dash, hatch or DIB pattern. Only a solid geometric pen may have zero width. |
| `POLYTEXTOUTA` | typed | partial | yes | Each entry plays as ExtTextOut, always with its rectangle and advances. |
| `POLYTEXTOUTW` | typed | partial | yes | Each entry plays as ExtTextOut, always with its rectangle and advances. |
| `SETICMMODE` | typed | full | yes | No effect on a bitmap DC. |
| `CREATECOLORSPACE` | typed | full | yes | No effect on a bitmap DC. |
| `SETCOLORSPACE` | typed | full | yes | No effect on a bitmap DC. |
| `DELETECOLORSPACE` | typed | full | yes | No effect on a bitmap DC. |
| `GLSRECORD` | typed | full | yes | No effect on a bitmap DC. |
| `GLSBOUNDEDRECORD` | typed | full | yes | No effect on a bitmap DC. |
| `PIXELFORMAT` | typed | full | yes | No effect on a bitmap DC. |
| `DRAWESCAPE` | typed | full | yes | No effect on a bitmap DC. |
| `EXTESCAPE` | typed | full | yes | No effect on a bitmap DC. |
| `SMALLTEXTOUT` | typed | partial | yes | 8-bit characters widen to UTF-16 code units without a code page. |
| `FORCEUFIMAPPING` | typed | full | yes | No effect on shapes; font-limited. |
| `NAMEDESCAPE` | typed | full | yes | No effect on a bitmap DC. |
| `COLORCORRECTPALETTE` | typed | full | yes | No effect on a bitmap DC. |
| `SETICMPROFILEA` | typed | full | yes | No effect on a bitmap DC. |
| `SETICMPROFILEW` | typed | full | yes | No effect on a bitmap DC. |
| `ALPHABLEND` | typed | full | yes | Constant and per-pixel alpha with nearest sampling, using GDI's blend arithmetic: an opaque sample under a partial constant mixes with one rounding, and the per-pixel sum carries between packed channels. BlendFlags bits other than bit 0 (applications write `0x80`) are ignored. Bit 0 sends a stretched source through the HALFTONE engine; see [AlphaBlend with bit 0](#alphablend-with-bit-0). |
| `SETLAYOUT` | typed | full | yes | Mirrors the playback transform about the reference device width; the DC layout is unchanged. |
| `TRANSPARENTBLT` | typed | full | yes | Stretches without combining samples, skipping the key colour. |
| `GRADIENTFILL` | typed | full | yes | Rectangle records reserve twelve bytes per mesh; without it native playback stops. |
| `SETLINKEDUFIS` | typed | full | yes | No effect on shapes; font-limited. |
| `SETTEXTJUSTIFICATION` | typed | full | yes | Spreads break extra over the run's break characters. |
| `COLORMATCHTOTARGETW` | typed | full | yes | `CS_ENABLE` without a profile name stops playback; otherwise no effect on a bitmap DC. |
| `CREATECOLORSPACEW` | typed | full | yes | No effect on a bitmap DC. |

## Recording

[`emf.Recorder`](../src/pillow_wmf/emf/recorder.py) accepts the same GDI calls
as the renderer and writes the records a native enhanced-metafile DC writes,
emulating the recording DC on the reference device (MM_TEXT, GM_COMPATIBLE):

- Pens, brushes, fonts and palettes are written when first selected, into
  the lowest free 1-based slot; objects never selected never appear, nor do
  their deletions. Stock objects are selected as `0x80000000 | index`;
  `CreatePen(PS_NULL)` and a `BS_NULL` brush are the stock null objects.
  Palette edits name the selected palette's slot, `AnimatePalette` is not
  recorded, palette entry flags are cleared, and every colour written to a
  palette is collected, once each, into the EOF palette.
- In GM_COMPATIBLE, box shapes are rewritten lower-right inclusive: the edge
  moves in by the logical size of one device pixel (window over viewport
  extent), rounded half to even. GM_ADVANCED boxes are written as given;
  there is no record for the graphics mode. `SetWorldTransform` is followed
  by `ModifyWorldTransform(MWT_SET)` with the same matrix;
  `ModifyWorldTransform` is written as given. Once the DC has held a
  non-identity world transform, whatever follows, GM_COMPATIBLE ellipses,
  rounded rectangles, arcs, chords and pies keep their far edges in their
  bounds; rectangles do not. A GM_COMPATIBLE ellipse, rounded rectangle,
  arc, chord, pie or `ArcTo` whose inclusive edges turn its box over is not
  recorded at all.
- `OffsetViewportOrgEx` is written as `SetViewportOrgEx` of the result.
  Escapes (`MFCOMMENT` included) and `SetMapperFlags` leave no record;
  `gdi_comment` writes `EMR_GDICOMMENT`.
- `SetArcDirection` is written just before the next arc that uses it.
- Point records use their 16-bit forms when every coordinate fits.
- Bounds are inclusive device pixels. A stroke reaches the miter limit times
  half the device width plus one for mitred strokes (`CreatePen` `Rectangle`
  frames and geometric miter joins), and half the width rounded up plus one
  otherwise; one-pixel pens add nothing. Arcs, chords and pies count their drawn sweep,
  `*To` records include the current position (unless `PolyDraw` opens with a
  move; after an arc, a one-pixel pen counts the floored logical point and
  the device pixel the exact point rounds up to), arcs, chords and pies span
  their figure's floored and rounded-up extremes, and a flood fill claims
  the whole device. Under rotation or shear, points count the pixels their
  exact 28.4 positions lie across, and a box its four corners, its far edges
  exclusive except for a rectangle's; ellipses, rounded rectangles, arcs,
  chords and pies (with a visible, non-inside-frame pen) instead span their
  drawn figure's floored and rounded-up 28.4 points, Bézier control points
  included. Record and header bounds
  are clipped to the clip region's bounding box; a figure with neither pen
  nor brush adds nothing.
- Transfer sources are written as `GetDIBits` returns a source DC's bitmap:
  bottom-up, zero-padded, with their image size. Indexed sources carry a full
  zero-padded colour table and declare none used; 4-bpp sources are re-matched
  by colour, so indices past a short table become the first black entry.
  16- and 32-bpp sources are `BI_BITFIELDS` (5-5-5 and 8-8-8 by default). The
  record's background is the DC background colour, or for indexed sources the
  nearest table colour to it. Masks and monochrome pattern brushes are 1-bpp
  without a colour table (`DIB_PAL_INDICES`); a 32-bpp device bitmap brush
  becomes a bit-field DIB pattern brush. Packed DIB pattern brushes and pens
  are re-encoded the same way; `SetDIBitsToDevice` and `StretchDIBits` keep
  the DIB as given. A legacy (Bitmap16) source is selected into a memory DC
  compatible with the recording DC: a monochrome or reference-depth bitmap
  selects and the transfer leaves no record, while any other depth fails to
  select and the transfer records the memory DC's default 1x1 monochrome
  bitmap.
- Bitmap brushes carry a `0x20000000` DWORD before their BitmapInfo. A DIB
  pattern pen carries it in place of the header size; the player reads such
  a header as a 40-byte one.
- Fonts are written as `LOGFONTEXDV`: the LOGFONT, empty full name, style and
  script, and a design vector with no axes.
- `AngleArc` leaves the current position at the exact end point, floored.
  `ArcTo` leaves it at the arc's 28.4 end, floored to a logical point; in
  `GM_COMPATIBLE` its ellipse fills the recorded, inclusive box while its
  radials are measured against the box as given.
- Header bounds count what reaches the device: drawing inside a path bracket
  only measures the path, which `StrokePath` and `FillPath` then add, and a
  point-list record inside the bracket has empty bounds of its own. An
  excluded clip rectangle shrinks the clip box to what it leaves, and
  `SelectClipPath` clips to the bounding box of the path's fill coverage under
  the DC's polygon fill mode. A widened path is its widened outlines, so
  overlapping caps can cancel. Shapes and arcs take the playback figures; in
  `GM_COMPATIBLE`, `AngleArc` builds them as in `GM_ADVANCED`, and `ArcTo` as
  described above. A path without figures makes no region: `SelectClipPath`
  then keeps the clip. A failed `PolyDraw` is still recorded and leaves the
  path as playback describes. The region's box also reaches, for each
  figure without area (an open line closed onto itself), the scan row each
  non-horizontal edge ends at: the first row whose pixel centre it does not
  reach, above the coverage, or the row before it below. A recording DC's
  cached device position follows playback's, except that its drawing calls
  refresh a valid cached position under the current transform instead of
  dropping it; after an arc under rotation or shear, a one-pixel pen's
  bounds count only the exact end point's pixel.
- A wide stroke reaches past its figure's 28.4 bounds by, on each axis, the
  larger device magnitude of the pen width's (w, w) and (w, -w) vectors,
  halved, plus one pixel; square caps add half of that again, and mitred
  strokes (`CreatePen` `Rectangle` frames, and geometric pens with miter
  joins) take it times the miter limit. The low edges round down and the high edges up. A
  call following an arc starts from the exact 28.4 point the arc left. A
  zero-width geometric pen is not a one-pixel pen here: it reaches the one
  pixel of a zero width.
- Without an explicit frame, the frame is the bounds in 0.01 mm of the
  reference device; the header's micrometre extension is the reference
  display's size at 96 DPI.

Recordings of the covered calls are byte-identical to native ones
([`test_emf_recorder.py`](../test/unit/emf/test_emf_recorder.py)). Text records
as `EMR_EXTTEXTOUTW`: ANSI text through the font's code page, advances from
GetTextExtentExPoint-style logical extents unless given (character extra and
justification included; neither has a record), GM_COMPATIBLE font scales of
0.01 mm per logical unit from the page transform, and bounds from the text
cell, opaque and clip rectangles (a rotated cell does not widen over leading
ink, even with explicit advances;
[`test_recorded_text_bounds.py`](../test/unit/emf/test_recorded_text_bounds.py)). GDI leaves an odd-length string's padding
uninitialized; the recorder writes zeros. Recording text needs the selected
face, from the recorder's `fonts`. Null object and palette selections fail
without a record, as natively; so do pattern brushes from device bitmaps other
than 1- and 32-bpp, DIB pattern brushes and pens from RLE DIBs, transfers with
masks that are not 1-bpp, and source-less `MaskBlt`. Compressed or truncated
transfer sources record their decoded bitmap.

## Geometric pens

Wide pens are widened as native GDI widens a path
([`widener.py`](../src/pillow_wmf/widener.py)), point for point: `WidenPath`
replaces each figure with the outlines, and a wide stroke fills them with the
winding rule. `Rectangle` overrides the round joins of a wide `CreatePen` pen
with miters, the exception described under transforms; a geometric pen keeps
its own joins there. The box is walked from its right-top corner through the
left-top one, or under `AD_CLOCKWISE` from the right-bottom corner through the
left-bottom one, which decides how round corners rasterize. In `GM_ADVANCED`
those are the corners of the logical box, so a mirroring transform turns the
walk with it.

A geometric pen has the device shape of a `CreatePen` pen of its width, but is never
a hairline: under a scale that leaves it less than 1.5 pixels across, it is still an
ellipse, such as 1.25 by 2.25 pixels for a width of 3 at 0.42 across and 0.75 down.

`ExtCreatePen` accepts a zero width only for a solid geometric pen, which
draws like a geometric pen of width one with its caps and joins; a styled
geometric pen of zero width fails to create. The background mode does not
affect these pens: only the gaps in the style of a `CreatePen` pen get the
background colour.

- Each figure is walked line by line. A Bézier is flattened as it is walked:
  its first piece takes the start tangent and its last piece the end tangent
  (or the piece's chord where that tangent is zero) as the direction that
  chooses pen vectors, and the joints between its pieces are always round.
  Every other joint, including those at the ends of a Bézier, uses the pen's
  join. Zero-length lines are skipped.
- The pen is held as its first half, from a vertex to the opposite one, after
  the vertex preceding that half around the pen, so its first edge is the
  reverse of its last. A binary search over the edges' cross products with
  the line direction finds the draw vertex where their sign changes, negated
  when the first edge's cross product is negative. The draw vector is that
  vertex rounded to the half-pixel grid, ties away from zero. The
  perpendicular runs from half the adjacent edge before the draw vertex along
  the edge with the smaller cross product, by the share of the other, divided
  with rounding at the half; each component snaps to the half-pixel grid, x
  ties toward zero and y ties away from it.
- A pen with round joins and round or square caps (every `CreatePen` pen)
  uses draw vectors for its round joins and round caps; other pens use
  perpendiculars there. Joints inside a curve always use draw vectors.
- Each line contributes its vector on both sides of the figure. A round join
  walks the pen's vertices between the two lines' draw vertices on the outer
  side, each moved one unit toward the joint when the joint lies on a whole
  pixel; the walk's ends are included according to which neighbouring edge
  each draw vertex lies nearer. Without draw vectors throughout, the inner
  side passes through the vertex, walks back and passes through it again; with
  them it passes through the vertex once. A bevel passes through the vertex
  on the inner side. A miter adds its tip on the outer side: the lines
  through the two offsets along the lines' chords intersect in single
  precision, rounded half away from zero, and the tip is kept when its vector
  from the joint, taken back through the world transform to whole world
  units, is no longer than half the pen width times the miter limit
  (compared squared, in single precision).
- Round caps walk half the pen from the line's draw vertex. Square caps extend
  along the line by the direction scaled, in single precision, by half the
  pen's world width over the direction's length in whole world units, each
  component rounded half away from zero; flat caps join the two offsets.
- A closed figure becomes its left side and its reversed right side. An open
  figure becomes one outline: the start cap, the left side, the end cap and
  the reversed right side. A figure of one point is a round-capped dot, and
  nothing for other caps.
- Vectors are taken to whole world units through the inverse world transform,
  rounding half away from zero; an identity transform converts the 28.4
  components directly, rounding down.
- Predefined geometric styles are multiples of the width (dash 3:1, dot 1:1,
  and so on); user styles are logical lengths. On predefined styles, round
  and square caps pull each dash end back by one width, so dots become
  zero-length dashes; user styles are not pulled back. Each line is measured
  in whole world units, its length in single precision, and style lengths are
  consumed along it in single precision: a dash ends where its length runs
  out, at the line's end included, and a gap only strictly inside the line.
  Dash ends lie on the line by its single-precision unit vector, rounded half
  away from zero. A dash keeps the direction, chord and joint kinds of the
  lines it covers, and a zero-length dash still has caps.
- On a closed figure a dash still drawing at the closing vertex runs on into
  the first dash as one figure, whose outline starts with the right side up
  to the closing joint, reversed. A closed figure drawn as one dash stays
  closed.
- Cosmetic alternate and user styles step through device pixels, user style
  entries in units of three pixels like the predefined styles. Cosmetic pens
  are always one pixel wide and solid.
- A `CreatePen` style is ignored by `WidenPath`: the pen widens as the solid
  pen of its width. A cosmetic `ExtCreatePen` pen cannot be widened; the call
  fails and keeps the path.
- Hatched and DIB pattern pens fill the widened footprint with the brush,
  tiled from the brush origin like any brush; a DIB pattern pen's LOGBRUSH
  colour is its colour usage.

## Gradient fills

`GradientFill` maps each vertex to a whole device pixel and writes inside the
clip region; ROP2 does not apply:

- Rectangles shade from the corner nearer the leading edge, whichever index
  holds it. Each 16-bit channel advances by a floored step of 40 fractional
  bits per pixel and keeps its top 8 bits. The far column or row is not drawn.
- Triangles ([`gradient.py`](../src/pillow_wmf/gradient.py)) clamp their
  vertex channels to 0xff00 and cover rows from the top vertex to the row
  before the bottom vertex; each row runs from the ceiling of its left edge
  crossing to before the ceiling of its right one. Each channel's plane is
  stepped in 48-bit fixed point: floored per-pixel and per-row slopes over
  the doubled area, and a half-unit bias at the top vertex. A row starts
  with the colour its leftmost edge reaches, or a horizontal edge's exact
  vertex colour without the bias, and pixels keep each channel's top 8
  bits.
- A mesh whose vertices span 0x4000 pixels or more either way is drawn as a
  stack, last triangle first: triangles outside the clip bounds are dropped
  and any edge longer than 0x4000 splits its triangle at the single-precision
  midpoint of its longest edge, the far half first, with fixed capacity for
  the added triangles and vertices. Drawing clamps shared vertex colours in
  place, so later midpoints see the clamped values.

## Colour adjustment

`SetColorAdjustment` changes only scaled `HALFTONE` copies, whether filtered
or replicated. Each channel maps through its own table
([`color_adjustment.py`](../src/pillow_wmf/color_adjustment.py)), built as the
native table builder does in six-digit fixed point (10^6 is one), in this
order:

1. the level becomes level / 255, rounded half up;
2. the channel's gamma (hundredths of a percent) raises it to a power,
   through GDI's fixed-point logarithm;
3. reference black and white stretch it;
4. contrast multiplies it by 1.015^contrast;
5. brightness adds 0.375 * brightness / 100;
6. `CA_LOG_FILTER` replaces it with log8(1 + 7v);
7. it is clamped to 0..1, and `CA_NEGATIVE` inverts it;

then it is rounded to the nearest 8-bit level.

Colourfulness, red-green tint and illuminants other than the default (D65)
mix channels. Native GDI then maps colours through a colour engine
([`color_engine.py`](../src/pillow_wmf/color_engine.py)), and the channel
tables above apply to the engine's output:

1. Pixels are ordered-dithered to 5 bits per channel: a channel byte `v`
   becomes `(256 + round(v * 7935 / 255) - d) >> 8`, with one threshold `d`
   per pixel shared by the three channels from a 66 x 65 table (64
   thresholds per row and a wrap that repeats the first).
2. The three 5-bit indexes select one of 32**3 precomputed colours. Each is
   its node `(r, g, b) / 31` taken to CIE XYZ with the sRGB primaries and
   the adjustment's illuminant as white, then to CIE L\*u\*v\*, where
   colourfulness multiplies the chroma by `1 + colourfulness / 100` and
   tint rotates its hue 0.6 degrees per step, and back to XYZ and sRGB under
   the D65 device white. Results outside the gamut are rescaled into it.
   All arithmetic is fixed point with six decimal places, rounded half
   up; cube roots go through six-digit base-10 logarithms.

Enlargements map source pixels as their scans are read, before the stretch
replicates or filters them; each scan read advances the dither one row.
Reductions map the reduced destination pixels, dithered at their
destination positions. Dithering starts at the first visible destination
column modulo 65 and at the first visible row, or the last one for a
vertically flipped transfer, whose dither rows count down. Scans start at
the first source column and row that a visible pixel samples, by the
stretch's centre-phase step, and:

- replication reads from there;
- the enlargement filter for up to five times the source size first reads
  two more scans, re-reading the bitmap's top row where it has none above
  (when mirrored, two scans whatever is above);
- larger enlargements, and mirrored ones up to five times, first read up to
  two real columns before; larger ones also read up to two real scans
  before and re-read the bitmap's last scan below it;
- scans repeated beyond the bitmap's edges are each dithered afresh.

The source's storage orientation does not matter.

## AlphaBlend with bit 0

Bit 0 of BlendFlags, documented as reserved, makes GDI blend a stretched
source through its HALFTONE engine
([`halftone_alpha.py`](../src/pillow_wmf/halftone_alpha.py)). Unstretched
blends are unchanged, and so are those under a mirroring or rotating
transform. The DC's stretch mode and colour adjustment never apply.

A mirroring transform, with or without bit 0, samples the source onto the
device pixels first: pixel `i` of `length` reads source pixel
`floor(i * source / length)` on both axes, counted from the far side on a
mirrored one. Other blends sample at pixel centres.

Colours stretch as in a neutral `HALFTONE` copy: replicated, filtered or
reduced by the same rules. A blend that stretches draws nothing when its
source rectangle leaves the bitmap or an extent is negative.

- A constant below 255 ignores per-pixel alpha. With `k = (65280 * constant +
  127) // 255`, a channel is the sum of `(source * k + 127) // 255` and
  `(destination * (65280 - k) + 127) // 255`, shifted right by 8.
- A constant of 255 without per-pixel alpha is a plain copy.
- With per-pixel alpha, each source pixel is first divided by its alpha
  `a`: a channel becomes `(channel * r + 2^23) >> 24` in wrapping 32-bit
  arithmetic, where `r` is 255 * 2^24 / a rounded up. A transparent pixel
  becomes black. The stretched colour then mixes with the destination by
  `d + (((s - d) * 257 * a + 2^15) >> 16)`.

Alpha itself is never filtered. Enlarged axes replicate it and reduced ones
average it: along a row, each sample of a run is averaged with the result so
far, rounding up. Reduced rows average likewise only while columns are
reduced too, and otherwise keep the run's last row. When only columns are
reduced, each source row read is averaged with the output row before it,
starting from zero.

A clip moves alpha against the colours of a filtered blend. The colour filter
starts reading before the first visible output's source pixel, and alpha is
read from that same start as if it were the first visible one:

- the fast enlargement filter starts up to two pixels early, and its first
  column of alpha lasts a whole run however much of it is clipped;
- the general enlargement filter starts one pixel before the first it weighs;
- reduction starts with the pixels of the output before the first.

The first visible output is the low corner of the clip's extent within the
destination, or of the whole clip's extent cut to the destination when more
than nine of its rectangles meet the destination.

## Right-to-left layout

Playback never sets the DC's layout. A `SETLAYOUT` with `LAYOUT_RTL`
mirrors the page as a DC's `MirrorWindowOrg` does: the header's reference
device width less one is converted to logical units, truncated, and added to
the window origin, and the viewport's x extent and origin change sign. At a
scale of 3/2 this reflects about 126 rather than 127; at 2:1 a logical x
lands at 1022 - 2x. The frame fit follows.
`LAYOUT_BITMAPORIENTATIONPRESERVED` changes nothing more, and other bits
leave the layout unchanged. The mirror is saved and restored with the DC.
Mirrored pictures usually land entirely outside the target, so they draw
nothing.

## Embedded metafiles

A GDIC multi-format comment (`GDICOMMENT_MULTIFORMATS`) plays the first of
its formats with the enhanced-metafile signature, as `PlayEnhMetaFile` does:
the embedded frame is fitted to the comment's output rectangle in the outer
metafile's logical units, then mapped by the outer world transform. The
embedded picture is not clipped to that rectangle. It plays inside a saved
DC with its own object table and the same start as a top-level playback,
so the outer clip becomes its meta region and the outer attributes and
objects do not reach it; the outer transform is set again after.
Nesting stops after eight levels.

### Malformed EMF records

Playback checks each record of a known type against the size that its counts
and fields imply ([`validation.py`](../src/pillow_wmf/emf/validation.py))
before playing it. A record that fails ends that metafile's playback: what was
drawn before it stays, and nothing after it plays. An embedded metafile that
ends this way does not end the one around it.

- Most checks need the exact size. Records with a single value, CreatePen,
  CreatePalette, StretchDIBits, ExtTextOut, PolyTextOut, escapes and comments
  may be longer.
- Poly-polygon figures may use fewer points than the record's total, but not
  more.
- `SCALEVIEWPORTEXTEX` and `SCALEWINDOWEXTEX` are checked only in the isotropic
  and anisotropic map modes; OpenGL, pixel format and DeleteColorSpace records
  are never checked.

A record that passes but that GDI cannot carry out has no effect, and playback
continues, even in strict mode: a bitmap or brush whose data lies outside the
record, an invalid region mode, miter limit or colour adjustment, a pen that
cannot be created. An object that fails leaves its slot empty. A region's
header must declare exactly 32 bytes, except that `FILLRGN`, `FRAMERGN`,
`INVERTRGN` and `PAINTRGN` with a single rectangle ignore the size; its type is
never checked.

The codec keeps a record whose fields do not fit its size as `UnknownRecord`,
byte for byte. Configured resource limits still raise. The cases are in
[`scripts/malformed_emf_cases.py`](../scripts/malformed_emf_cases.py).

### Extreme values

A record of the right size can hold any value. Each draws as GDI draws it, has
no effect where GDI's call fails, or raises a documented error.

- GDI accepts a world transform holding NaN or infinity, because such a matrix
  does not test as singular; only a product whose offsets do not convert
  leaves the old transform. Single-precision results convert to integers only
  below 2^32. A coordinate whose 28.4 product is larger, infinite or NaN keeps
  the last one converted on its axis in the same call, zero at first, and only
  the translation is added. In a polyline drawn with a solid cosmetic pen it is
  zero instead. A source transform that leaves a bitmap no width or height
  makes `ALPHABLEND` blend black, and other transfers draw nothing.
- A page scale is the viewport extent's 28.4 value, in 32 bits that wrap, over
  the window extent; equal extents give a unit scale.
- Text draws nothing, not even its opaque rectangle, in a font that cannot be
  realized: one of the device pixels per font design unit, held in 16.16,
  reaches 32768 or is not finite, all of them along an axis round to zero, or
  a bitmap of the font's bounding box would take 4 GB. A text record's NaN or
  infinite font scales do the same. The font driver's em wraps at 32768
  pixels: a larger font is realized, so an opaque background shows, but its
  glyphs take the wrapped em, turned half round where that is negative, and
  show only within the cell of the em asked for.
- A font whose bounding box is taller than 800 pixels or wider than 1600 (half
  that when smoothed) draws its glyphs as filled outlines, unsmoothed, instead
  of through bitmaps. Their points come from the font driver's fixed-point
  scaler ([`font_scaler.py`](../src/pillow_wmf/font_scaler.py)), each
  coordinate then losing its two lowest bits to 28.4.
- `ANGLEARC` draws at most eight whole turns, and none where the sweep's
  quadrants do not convert to an integer. An angle that is not finite, or too
  large for the sine table, counts as zero, and one beyond ten turns is taken
  back from its sine and cosine. A cosmetic user-style pen needs entries of 1
  to 0x3FFF whose sum is below 0x4000; a geometric one needs a positive sum
  and no negative entry.
- GDI makes a region from a path in less than 2 GB, 24 bytes a row for one
  convex outline and at least 32 for others, and region coordinates are
  27-bit. Past either limit `FILLRGN` and its kin draw nothing, unless the
  region needs no mapping, and `INTERSECTCLIPRECT` and `EXCLUDECLIPRECT`
  under rotation or shear leave the clip as it was. `FRAMERGN` doubles its
  sizes in 32 bits, where they wrap.

Work follows the pixels that show, not the size of a figure, glyph or source
rectangle. What GDI would generate regardless of the surface counts against the
limits in [`limits.py`](../src/pillow_wmf/limits.py): curve, pen and dash
points (`max_geometry_points`), traced region outlines, and the pixels read
from source bitmaps, which a few compressed or omitted bytes can declare by the
million (a multiple of `max_bitmap_pixels`). `max_painted_pixels` bounds the
pixels visited in all, since every record can cover the surface and a header
can ask for a large one. A `HALFTONE` reduction of an RGB source filters, row by
row, only the part of the result that shows and the cells beside it, which
sharpening reads, so it reads each source pixel it needs about once
([`halftone_rows.py`](../src/pillow_wmf/halftone_rows.py)). Every pixel is a
function of its place alone, so the part shown does not change it. Passing a
limit raises `ResourceLimitError`. A drawing
effect that fails for any other reason raises `DrawingError`, a
`PlaybackError`; `Image.load()` turns both into `OSError`. A clip made from a
turned rectangle is kept for 4096 pixels around the surface, for later offsets
to bring into view. The cases are in
[`scripts/extreme_emf_cases.py`](../scripts/extreme_emf_cases.py) and
[`test_extreme_values.py`](../test/unit/test_extreme_values.py).

`EXTFLOODFILL` fills no further than the metafile's picture frame.

### EMFs embedded in WMFs

`GetWinMetaFileBits` writes the source EMF into `META_ESCAPE_ENHANCED_METAFILE`
comments (`WMFC` identifier, comment type 1, at most 8,192 data bytes each)
ahead of the converted WMF records. `SetWinMetaFileBits` returns that EMF
unchanged only when the wrapper is intact: the comments are the first records
and directly consecutive; each repeats the record count and total size and
has a remaining byte count matching the bytes still to come; the chunks add
up to the total; the bytes read as an EMF; and the 16-bit sum of every WORD of
the WMF, after any placeable header, is zero. The first comment's checksum
field is chosen to make that sum zero, so it detects records changed after
conversion (MS-WMF describes the checksum differently). Otherwise it converts
the WMF records. `PlayMetaFile` always plays the records and ignores the
comments.

`render()` and Pillow loading choose a WMF's picture the same way before
drawing: an intact wrapper renders the embedded EMF once, fitted to the whole
canvas as an EMF file is; anything else plays the WMF records with the usual
WMF mapping. Unsupported drawing in a chosen EMF raises; it does not fall back
to the records. `pillow_wmf.play()` keeps literal WMF record semantics, so
tracing and re-recording see the original records. The WMF reference renderer
(`scripts/windows_wmf_render.py`) asks `SetWinMetaFileBits` which picture it
chooses. The cases and native observations are in
[`scripts/embedded_emf_cases.py`](../scripts/embedded_emf_cases.py) and
[`test/unit/wmf/test_embedded_emf.py`](../test/unit/wmf/test_embedded_emf.py).

### Unknown and malformed WMF records

`PlayMetaFile` dispatches on the low byte of a record's function word and
discards each record's result. A function it does not know, or a record whose
counts or fixed fields do not fit its size, has no effect and playback
continues, even in strict mode. The codec keeps such records as
`UnknownRecord`, byte for byte. Configured resource limits still raise, as do
broken framing and a missing EOF record, which GDI also refuses to load.

The high byte of the function word, nominally the parameter count, matters
for these records:

- Only the full word `0x0000` ends playback, and polygons and polylines draw
  only for exactly `0x0324` and `0x0325`.
- `0x0922` and `0x0940` read the BitBlt layout; any other word with the same
  low byte reads the stretching one. Any word with low byte `0x37` except
  `0x0037` animates the palette instead of setting its entries.
- A transfer has no source bitmap when its high byte equals its payload size
  in words.

Some irregular records do draw:

- TextOut takes its position from the record's last two words, wherever the
  text ends; the text may even run into them.
- ExtTextOut uses one advance per byte (two for `ETO_PDY`). Further words are
  ignored; with too few, none are used, and `ETO_PDY` output then fails.
- CreateRegion ignores the object type, an unpaired scan endpoint and the
  repeated endpoint count, but requires room for one scan and a declared size
  at least 12 bytes more than its scans take. No scans make an empty region.
- SetLayout needs only its first word.
- CreateBrushIndirect makes a solid black brush for any style above
  `BS_HATCHED`.

A creation that fails takes no object slot. An index outside the table, an
empty slot or an object of the wrong type leaves the DC unchanged, except that
selecting an empty slot as a clip region clears the clip.

The cases are in
[`scripts/malformed_record_cases.py`](../scripts/malformed_record_cases.py),
with references in
[`test/compatibility/wmf/malformed-records`](../test/compatibility/wmf/malformed-records).

One case is not modelled: a source-less `0x0A22` or `0x0A40` record of exactly
ten payload words, whose stretching layout GDI completes with the first word
of the next record. It has no effect here.

## Rotated and sheared transforms

A world transform that mixes the axes needs an identity page mapping, as EMF
playback provides. Points map to 28.4 as the float32 sum of the two float32
products plus the 28.4 translation.

- Box shapes map their left-top, right-top and left-bottom corners and
  reflect the fourth through them. Ellipses, arcs, chords, pies and rounded
  rectangles are built on those corners with the axis-aligned GM_ADVANCED
  constructions as their special case: edge midpoints take floored halves,
  the circle-constant insets round per device component, and the lower half
  reflects the upper through the right-top and left-bottom corners.
  With a null pen each edge of such a box moves out by a quarter pixel if its
  corners are whole pixels, so that the fill reaches the edges.
- Under a uniform rotation (the images of the pen's two diameters, rounded to
  28.4, are equal and at right angles) a pen within the small-pen table keeps
  its device-aligned shape. Each device axis
  rounds the logical width vector along it to 28.4 and truncates its length,
  so a pen narrows slightly at oblique angles.
- Wider pens, and every pen under a transform that does not keep circles
  round, are cubic ellipses on the transformed logical radius vectors: each
  component's full diameter is rounded to 28.4 and halved outward, the
  second vector is the image of the negative logical y radius, or of the
  positive one under a mirroring transform, and both
  quarters of the semicircle are flattened outward from the first vector's
  axis. The axis-aligned wide pens are the special case.
- Under a non-uniform transform a `CreatePen` pen is a hairline when its
  transformed x diameter is below 1.5 pixels; a geometric pen never is.
- `Rectangle` frames of `CreatePen` pens are mitred: each body lies on the
  pen perpendicular used by geometric pens, one per box axis, taken from the two edges that
  leave the left-top corner and shared by both parallel edges. Other figures
  are widened as described under geometric pens.
- A wide `PS_INSIDEFRAME` pen insets the box at its transformed corners: the
  vectors (-width, width) and (width, width) are mapped through the
  world-to-device transform to 28.4 and halved, rounding up; the right-top
  corner moves by the first, the left-top by the second and the left-bottom
  back by the first. The corners are those of the box as given, in
  `GM_COMPATIBLE` too, where other boxes lose a pixel at the right and bottom.
  Shapes built into a path are inset the same way, and so is `ArcTo`, whose
  current position follows the inset arc. A box narrower than the pen on
  either axis is filled with the pen instead; in a path it keeps its full
  size. Arcs, chords and pies in such a box draw nothing, and `ArcTo` does
  nothing at all, leaving the current position.
- Geometric pens use the caps, joins and styles above with the realized pen.
- `PatBlt` and the DIB transfers (`BitBlt`, `StretchBlt`, `StretchDIBits`
  and `MaskBlt` records, any ROP3) cover the polygon fill of their
  destination rectangle's three 28.4 corners and the reflected fourth. Each
  covered pixel inverts its integer point against that parallelogram and
  takes the source sample at the floor, breaking exact ties as if the point
  were nudged right along device x; samples clamp into the source
  rectangle. The ROP then combines source, brush and destination as usual,
  and a `MaskBlt` mask chooses the ROP per source pixel. The stretch mode
  and colour adjustment do not apply.
- `AlphaBlend` and `TransparentBlt` sample the same way and then blend or
  skip the key colour exactly as unrotated.
- A legacy `BitBlt` or `StretchBlt` that reads the destination DC draws
  nothing: native GDI rejects a source DC under a rotating transform.
  Source-less pattern operations fill the parallelogram as `PatBlt` does.
- A direct `SetDIBitsToDevice` maps only its origin, rounded to a device
  pixel, and copies the scan lines unscaled and unrotated.
- `GradientFill` maps its vertices to whole device pixels. A rectangle is
  shaded as a mesh of two triangles, each of one vertex and the two corners
  the rectangle does not name, which take the colour of the edge they lie on.
- `AngleArc` and `ArcTo` strokes follow the curve constructions above.
- Clip rectangles become filled parallelograms: `IntersectClipRect` rounds
  the transformed corners to device pixels first, `ExcludeClipRect` keeps
  them in 28.4. `OffsetClipRgn` moves the clip by the offset mapped through
  the transform and rounded; `SelectClipRgn` regions are device pixels as
  always.
- `FillRgn`, `PaintRgn` and `InvertRgn` trace the region's outline (corner
  vertices only), map it to 28.4 and fill it as a polygon.
- `FrameRgn` widens that outline with a geometric pen twice the larger frame
  size wide, with mitred joins and the DC's miter limit, whose world
  transform squeezes the smaller axis by the sizes' ratio (an ellipse of
  twice the frame sizes in logical units), and paints the widened outline's
  winding fill within the region.

PlgBlt onto a parallelogram that is a whole-pixel device rectangle (its
corners on pixel boundaries, its edges along the axes) is a stretch: a copy
at equal extents outside `HALFTONE`, otherwise a stretch in the DC's stretch
mode, a negative extent mirroring the source. Its mask lies over the
destination, so a mirrored axis reads the mask mirrored within the source
rectangle. Any other parallelogram inverts the mapping at each pixel's
integer point nudged right along device x: a source column or row on an
exact boundary is the one just right of the point. Its mask is read at the
source pixel. A mask bit of 1 copies the source pixel.

## Playback behaviours not yet modelled

- EMF `SetDIBitsToDevice` with a zero-height DIB draws whatever native
  playback's uninitialised conversion buffer holds; the player draws nothing.
