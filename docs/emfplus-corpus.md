# Real EMF+ files

What applications write decides which parts of EMF+ matter. Three scripts
answer that from files of other projects, which stay outside this repository:

| Script | Does |
| --- | --- |
| `scripts/fetch-emfplus-corpus.py` | Fetches the files that `scripts/emfplus-corpus.json` lists, and verifies their checksums |
| `scripts/survey-emfplus.py` | Reports the features they use, the issues they wait for, and whether the [record layer](emfplus.md) round-trips them |
| `scripts/probe-windows-emfplus-recording.py` | Records drawings with GDI+ itself, as the native probe `emfplus-recording` |

Run the first two with `python -I`, since they read untrusted files; they find
the package of their own checkout.

## Fetching

```sh
python -I scripts/fetch-emfplus-corpus.py ~/tmp/emfplus-corpus
python -I scripts/fetch-emfplus-corpus.py ~/tmp/emfplus-corpus --check
```

Files go to `PURPOSE/SOURCE/PATH`, so that each purpose can be surveyed alone:

- `document`: made by an application for its own use. Only these say what
  real files need.
- `test`: made or cut down to test another renderer. They cover rare features.
- `damaged`: corrupted by accident, by hand or by a fuzzer.

`--purpose` fetches only one of them. Files that are there with the right
checksum are not fetched again.

## Manifest

Each source has its project, a revision, the address of its files, its licence
and a note about what that licence covers. A source without revisions is one
archive, pinned by its checksum. `without_emf_plus` lists projects that were
searched in vain. Each file has its source, path, checksum, size, purpose and
licence.

The licence of a file is `unclear` unless its own history shows that someone
who could license it did so. A project's licence does not show that: most test
documents are attachments that users gave to a bug tracker. No file of the
corpus is in this repository, and a file whose licence is unclear must not be
added to it.

To move a source to another revision, or to add one, change its entry, check it
out, and let the script list the files again. It keeps the purpose and licence
of the files it knows, and leaves out files whose EMF+ metafiles all occur in
an earlier one:

```sh
python -I scripts/fetch-emfplus-corpus.py --scan libreoffice=CHECKOUT poi=CHECKOUT \
    libemf2svg=CHECKOUT libreoffice-fuzzer=ARCHIVE.zip
```

Give every source, since copies are found only among those scanned together,
and review the purposes of new files.

## Survey

```sh
python -I scripts/survey-emfplus.py ~/tmp/emfplus-corpus/document --done 47,48,49
```

It reads any files or directories. Besides EMFs it finds those inside WMFs
(`GetWinMetaFileBits`), ZIP-based and binary Office documents, OLE objects in
them, RTF, flat ODF and gzip files (`scripts/embedded_metafiles.py`). Equal
metafiles count once. Every number is given for documents, which are files on
disk, as well as for metafiles and uses: one document may hold dozens of
similar pictures, and one picture thousands of equal records.

The script follows the object table, the state stack and the checks of
`emfplus.validation`, and looks at what is drawn. A mode, clip or pen counts
where something is drawn with it, and a record that GDI+ ignores needs nothing.
Nested metafiles are followed too, and add their needs to the outer one.

**Needs.** Each drawing needs the issues of the EMF+ epic that its record,
objects and state call for:

| Issue | Needed by |
| --- | --- |
| #47 playback | Every file. GDI records after `GetDC` and nested metafiles are listed apart |
| #48 coordinates | Every drawing. Scales, rotations, page units, containers and pixel offsets are listed apart |
| #49 fills and strokes | Every shape and `Clear`, anti-aliased or not |
| #50 clipping | A drawing under a clip, and `FillRegion` |
| #51 anti-aliasing | A shape in a smoothing mode that anti-aliases |
| #52 brushes | Any brush but a solid one, also in a pen |
| #53 images | `DrawImage`, `DrawImagePoints` and texture brushes |
| #54 compositing | Translucent colours, images with transparency, source copy and gamma-corrected blending |
| #55 text | `DrawString` and `DrawDriverString` |
| #56 the rest | Custom line caps, effects, multi-format and terminal-server records |

A metafile is complete once all the issues it needs are done, and a document
once all its EMF+ metafiles are. The best order is the one that completes the
most documents over all its steps. It knows nothing of the work an issue takes
or of one that builds on another. `--done` shows the same for an order of your
choice, and what the remaining files wait for.

The needs are lower bounds. The survey does not see drawing that a clip or the
picture's edge hides, nor whether text has its font: no file with text can be
exact without the fonts it names.

**Round trip.** Every comment must encode to its own bytes, record by record,
and every object too. The script names each metafile where that fails, and
then exits with status 1. It also names those with records or objects that
stay opaque, with split objects that never end, and with record sizes at which
GDI+ stops. `Flags without a known meaning` and `Bytes after the known fields`
point to gaps in the record layer's reading.

`--files` lists the needs of every metafile, and `--json` writes the whole
report for other programs. The output depends on the files alone.

## GDI+'s own recordings

The probe `emfplus-recording` draws a varied set of scenes on a `Graphics` of a
recording metafile, each as a dual and as an EMF+-only file, and saves the
files as its artifact. They cover every type of object and nearly every record
that GDI+ writes, including values that applications rarely use. Survey the
artifact as above: whatever it lists as opaque, without a known meaning or
after the known fields is a difference between the recorder and the record
layer. The files are our own: the EMF+-only ones are in
`test/unit/emfplus/recordings`, except for the large split image, and the tests
require that each of their records and objects decodes.

## Tests

`test/unit/emfplus/test_emfplus_survey.py`, `test/unit/test_embedded_metafiles.py`,
`test/unit/test_emfplus_corpus.py` and `test/unit/test_emfplus_recording_probe.py`
need neither the corpus nor the network nor Windows.
