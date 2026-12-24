"""The records of a file are read when they are used, not all at once."""

import copy
import pickle
import tracemalloc
from array import array
from dataclasses import replace
from itertools import accumulate

import pytest

from pillow_wmf import FormatError, Metafile, TraceContext, emf, play, wmf
from pillow_wmf.emfplus import fixed as plus
from pillow_wmf.emfplus.stream import Payload
from pillow_wmf.stored_records import BATCH_BYTES, StoredRecords

FORMATS = {"wmf": wmf, "emf": emf}
BOX = {"emf": {"bounds": (0, 0, 9, 9), "frame": (0, 0, 999, 999)}}
RECORDS = {
    "wmf": [wmf.fixed.SaveDC(), wmf.fixed.SetTextColor(5), wmf.fixed.RestoreDC(-1), wmf.fixed.Eof()],
    "emf": [emf.fixed.SaveDC(), emf.fixed.SetTextColor(5), emf.fixed.RestoreDC(-1), emf.variable.Eof()],
    "emf+": [plus.Save(stack_index=1), plus.SetRenderingOrigin(x=3, y=4), plus.Restore(stack_index=1)],
}

RECORDS["wmf"] = [replace(record, wire_function=int(record.kind)) for record in RECORDS["wmf"]]


def read(name, records):
    if name == "emf+":
        return Payload.from_bytes(Payload(tuple(records)).to_bytes()).records
    return Metafile.from_bytes(Metafile.build(records).to_bytes()).records


@pytest.mark.parametrize("name", RECORDS)
def test_records_that_were_read_serve_as_a_tuple(name):
    expected = tuple(RECORDS[name])
    records = read(name, expected)
    assert records == expected and expected == records
    assert records != expected[:-1] and records != expected[::-1] and records != list(expected)
    assert records == read(name, expected) and len({records, expected}) == 1
    assert (len(records), records[0], records[-1]) == (len(expected), expected[0], expected[-1])
    assert records[1:] == expected[1:] and records[::-1] == expected[::-1]
    assert list(reversed(records)) == list(reversed(expected))
    assert records + expected == expected + records == records + records == expected * 2
    assert expected[1] in records and records.index(expected[1]) == 1 and records.count(expected[0]) == 1
    assert repr(records) == repr(expected)
    assert copy.deepcopy(records) == pickle.loads(pickle.dumps(records)) == expected
    with pytest.raises(IndexError):
        records[len(records)]


@pytest.mark.parametrize("name", RECORDS)
def test_many_records_take_little_more_memory_than_their_bytes(name):
    data = [RECORDS[name][1]] * 100_000
    if name == "emf+":
        data = Payload(tuple(data)).to_bytes()
    else:
        data = FORMATS[name].Metafile.build(data, **BOX.get(name, {})).to_bytes()
    tracemalloc.start()
    try:
        if name == "emf+":
            kept = Payload.from_bytes(data)
        else:
            kept = Metafile.from_bytes(data)
            play(kept, TraceContext(trace_calls=False))
        assert len(kept.records) >= 100_000
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 3 * len(data)


def test_a_batch_of_records_ends_after_so_many_bytes():
    sizes = [10, BATCH_BYTES, 30, 40, 2 * BATCH_BYTES, 50]
    data = b"".join(bytes([n]) * size for n, size in enumerate(sizes))
    reads = []

    def read(data, offset):
        reads.append(data[offset])
        return data[offset]

    seen = []
    for record in StoredRecords(data, array("Q", accumulate(sizes[:-1], initial=0)), read):
        seen.append((record, len(reads)))
    assert seen == [(0, 2), (1, 2), (2, 5), (3, 5), (4, 5), (5, 6)]


def test_records_of_types_that_nothing_reads_are_passed_over():
    built = emf.Metafile.build(RECORDS["emf"], **BOX["emf"])
    for metafile in (built, Metafile.from_bytes(built.to_bytes())):
        unwanted = {emf.RecordType.SAVEDC}
        records = metafile.records_unless(unwanted.__contains__)
        assert [next(records), next(records)] == [None, RECORDS["emf"][1]]
        # What is passed over may change on the way.
        unwanted.add(emf.RecordType.EOF)
        assert list(records) == [RECORDS["emf"][2], None]


@pytest.mark.parametrize("name", ("wmf", "emf"))
def test_a_damaged_end_is_found_before_anything_is_drawn(name):
    data = Metafile.build(RECORDS[name]).to_bytes()
    end = 6 if name == "wmf" else 20
    for damaged in (data[:-end], data[:-1], data[:-end] + bytes(end)):
        with pytest.raises(FormatError):
            Metafile.from_bytes(damaged)
