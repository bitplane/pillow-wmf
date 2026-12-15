# Real EMF+ files

Real files from other projects show which parts of EMF+ applications use. They
stay outside this repository.

| Script | Does |
| --- | --- |
| `scripts/fetch-emfplus-corpus.py` | Fetches the files listed in `scripts/emfplus-corpus.json` and checks their checksums |
| `scripts/survey-emfplus.py` | Reports which EMF+ records, objects and states the files use, and whether the record layer reads and writes them back unchanged |
| `scripts/probe-windows-emfplus-recording.py` | The native probe `emfplus-recording`: files that GDI+ itself records |

Run the first two with `python -I`, since they read untrusted files:

```sh
python -I scripts/fetch-emfplus-corpus.py ~/tmp/emfplus-corpus
python -I scripts/survey-emfplus.py ~/tmp/emfplus-corpus/document
```

Files are fetched to `PURPOSE/SOURCE/PATH`. `document` files were made by an
application for its own use, and only they say what real files need. `test`
files were made to test another renderer, and `damaged` ones are corrupt.

## Licences

The licence of a file is `unclear` unless its own history shows that someone
who could license it did so; most test documents are attachments that users
gave to a bug tracker. **No corpus file may be added to this repository.** The
EMF+-only files that GDI+ recorded for the probe are our own, and are in
`test/unit/emfplus/recordings`.

## Changing the manifest

To move a source to another revision, or add one, change its entry, check it
out, and let the script list the files again. Give every source, since copies
are found only among those scanned together:

```sh
python -I scripts/fetch-emfplus-corpus.py --scan libreoffice=CHECKOUT poi=CHECKOUT \
    libemf2svg=CHECKOUT libreoffice-fuzzer=ARCHIVE.zip
```
