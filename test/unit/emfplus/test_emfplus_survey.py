"""The census of EMF+ features counts what drawing needs, not what files mention."""

import io
import json
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from PIL import Image

from pillow_wmf import emf
from pillow_wmf.emfplus import Payload, Points, drawing, fixed, system
from pillow_wmf.emfplus import constants as c
from pillow_wmf.emfplus.brushes import HatchBrush, LinearGradientBrush, SolidBrush, TextureBrush
from pillow_wmf.emfplus.images import Bitmap, MetafileImage
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.emfplus.paths import AdjustableArrowCap, Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.records import UnknownRecord
from pillow_wmf.emfplus.regions import Region

BLACK = 0xFF000000
GLASS = 0x80000000
FILL = drawing.FillRects(BLACK, ((1, 1, 5, 5),), compressed=True, color_brush=True)
LINE = drawing.DrawLines(Points.compact([(0, 0), (9, 9)]), pen=0)
IMAGE = drawing.DrawImage(0xFFFFFFFF, c.UnitType.PIXEL, (0, 0, 2, 2), (0, 0, 9, 9), image=0)
SMOOTH = fixed.SetAntiAliasMode(mode=c.SmoothingMode.ANTI_ALIAS_8X8)


@pytest.fixture
def script(load_script):
    return SimpleNamespace(**load_script("survey-emfplus.py"))


def define(index, value):
    return system.Object.create(index, value)


def comment(*records):
    return emf.variable.Comment(Payload(records).to_bytes())


def build(*records, dual=True, header=True):
    """An EMF of EMF+ records, with EMF records left as they are."""
    start = [comment(system.Header(dual=dual))] if header else []
    wrapped = [record if isinstance(record, emf.Record) else comment(record) for record in records]
    return emf.Metafile.build([*start, *wrapped]).to_bytes()


def needs(survey):
    return {issue: dict(reasons) for issue, reasons in survey.needs.items()}


def test_every_drawing_needs_playback_and_coordinates(script):
    survey = script.survey_emf(build(FILL))
    assert needs(survey) == {47: {"file: dual": 1}, 48: {"any drawing": 1}, 49: {"fill": 1}}
    assert survey.features["Drawing", "FILLRECTS"] == survey.features["Records", "FILLRECTS"] == 1
    assert survey.features["Coordinates", "rectangles integer"] == 1
    assert survey.exact and not survey.notes


def test_settings_count_only_where_something_is_drawn_with_them(script):
    unused = (SMOOTH, fixed.SetClipRect((0, 0, 5, 5), combine=0), fixed.SetCompositingMode(mode=1))
    assert needs(script.survey_emf(build(*unused))) == {47: {"file: dual": 1}}
    assert {50, 51, 54} <= needs(script.survey_emf(build(*unused, FILL))).keys()
    undone = (fixed.Save(3), *unused, fixed.Restore(3), FILL)
    assert needs(script.survey_emf(build(*undone))).keys() == {47, 48, 49}


def test_containers_reset_modes_and_restore_them(script):
    survey = script.survey_emf(
        build(SMOOTH, fixed.BeginContainerNoParams(1), FILL, fixed.EndContainer(1), drawing.FillRects(**vars_of(FILL)))
    )
    assert survey.needs[51] == {"anti-aliased fill": 1}
    assert survey.needs[48]["container"] == 1
    assert survey.features["Smoothing mode", "DEFAULT"] == 1


def vars_of(record):
    return {"brush": record.brush, "rects": record.rects, "compressed": True, "color_brush": True}


@pytest.mark.parametrize(
    "record, reason",
    [
        (fixed.SetWorldTransform((2.0, 0.0, 0.0, 2.0, 0.0, 0.0)), "world transform: scaled"),
        (fixed.ScaleWorldTransform(1.0, -1.0), "world transform: mirrored"),
        (fixed.RotateWorldTransform(45.0), "world transform: rotated or skewed"),
        (fixed.SetPageTransform(1.0, unit=c.UnitType.INCH), "page unit or scale"),
        (fixed.SetPixelOffsetMode(mode=c.PixelOffsetMode.HALF), "half-pixel offset"),
    ],
)
def test_coordinate_needs_follow_the_state(script, record, reason):
    assert script.survey_emf(build(record, FILL)).needs[48][reason] == 1


def test_unscaled_transforms_need_nothing_special(script):
    moved = fixed.TranslateWorldTransform(3.0, 4.0)
    turned = fixed.SetWorldTransform((0.0, 1.0, 1.0, 0.0, 0.0, 0.0)), fixed.ResetWorldTransform()
    assert dict(script.survey_emf(build(*turned, moved, FILL)).needs[48]) == {"any drawing": 1}


def test_clips_combine_and_reset(script):
    path = Path.create([(0, 0), (9, 0), (9, 9)], [0, 1, 1])
    clip = fixed.SetClipPath(path=1, combine=c.CombineMode.INTERSECT)
    survey = script.survey_emf(build(define(1, path), clip, FILL, fixed.ResetClip(), FILL))
    assert dict(survey.needs[50]) == {"clip: path": 1, "clip: combined by intersect": 1}
    assert survey.features["Clip", "none"] == 1
    infinite = define(1, Region.infinite()), fixed.SetClipRegion(region=1, combine=c.CombineMode.REPLACE)
    assert 50 not in script.survey_emf(build(*infinite, FILL)).needs


@pytest.mark.parametrize(
    "brush, expected",
    [
        (SolidBrush(BLACK), set()),
        (SolidBrush(0x00FFFFFF), set()),
        (SolidBrush(GLASS), {54}),
        (HatchBrush(0, BLACK, GLASS), {52, 54}),
        (LinearGradientBrush.create((0, 0, 9, 9), BLACK, BLACK), {52}),
        (TextureBrush(0, Bitmap.create(1, 1, c.PixelFormat.RGB_32BPP, bytes(4))), {52, 53}),
    ],
)
def test_brushes(script, brush, expected):
    fill = drawing.FillRects(4, ((1, 1, 5, 5),), compressed=True)
    assert script.survey_emf(build(define(4, brush), fill)).needs.keys() - {47, 48, 49} == expected


def test_pens_and_their_caps(script):
    solid = SolidBrush(BLACK)
    plain = script.survey_emf(build(define(0, Pen(3.0, solid, compound=(0.0, 1.0))), LINE))
    assert dict(plain.needs[49]) == {"stroke": 1}
    assert not any("compound" in name for _, name in plain.features)
    arrow = AdjustableArrowCap(3.0, 3.0)
    unused = script.survey_emf(build(define(0, Pen(3.0, solid, custom_end_cap=arrow)), LINE))
    used = script.survey_emf(build(define(0, Pen(3.0, solid, custom_end_cap=arrow, end_cap=c.LineCap.CUSTOM)), LINE))
    assert 56 not in unused.needs
    assert dict(used.needs[56]) == {"arrow cap": 1}


def test_records_without_their_objects_draw_nothing(script):
    survey = script.survey_emf(build(SMOOTH, LINE, IMAGE, drawing.FillRects(BLACK, (), color_brush=True)))
    assert survey.needs.keys() == {47}
    for kind in ("DRAWLINES", "DRAWIMAGE", "FILLRECTS"):
        assert survey.features["Records without effect", kind] == 1


def test_text_needs_its_font(script):
    font = Font(12.0, c.UnitType.PIXEL, int(c.FontStyle.BOLD), "Arial")
    text = drawing.DrawString(BLACK, 0xFFFFFFFF, (0, 0, 9, 9), "a", font=2, color_brush=True)
    survey = script.survey_emf(build(fixed.SetTextRenderingHint(hint=5), define(2, font), text))
    assert dict(survey.needs[55]) == {"DRAWSTRING": 1}
    assert survey.features["Font", "Arial bold"] == 1
    assert survey.features["Text rendering hint", "CLEAR_TYPE_GRID_FIT"] == 1
    assert 55 not in script.survey_emf(build(text)).needs


@pytest.mark.parametrize("alpha", [0xFF, 0x80])
def test_transparent_images_need_compositing(script, alpha):
    stream = io.BytesIO()
    Image.new("RGBA", (2, 2), (1, 2, 3, alpha)).save(stream, "PNG")
    raw = Bitmap.create(1, 1, c.PixelFormat.ARGB_32BPP, bytes((1, 2, 3, alpha)))
    for image in (Bitmap.from_file(stream.getvalue()), raw):
        survey = script.survey_emf(build(define(0, image), IMAGE))
        assert 53 in survey.needs
        assert (54 in survey.needs) is (alpha != 0xFF)


def test_undecodable_images_are_opaque_to_the_survey(script):
    survey = script.survey_emf(build(define(0, Bitmap.from_file(b"\x89PNG broken")), IMAGE))
    assert survey.features["Image", "drawn: PNG"] == 1


def test_nested_metafiles_add_their_own_needs(script):
    inner = build(SMOOTH, FILL, dual=False)
    image = MetafileImage(c.MetafileType.EMF_PLUS_ONLY, inner)
    survey = script.survey_emf(build(define(0, image), IMAGE))
    assert survey.needs.keys() == {47, 48, 49, 51, 53}
    assert survey.features["Nested metafile", "EMF+ only"] == 1
    assert survey.features["File", "dual"] == 1
    plain = MetafileImage(c.MetafileType.EMF, emf.Metafile.build([]).to_bytes())
    survey = script.survey_emf(build(define(0, plain), IMAGE))
    assert survey.needs[47]["nested metafile: EMF without EMF+"] == 1
    broken = MetafileImage(c.MetafileType.EMF, b"none")
    assert "not decoded" in script.survey_emf(build(define(0, broken), IMAGE)).notes[0]


def test_nesting_is_bounded(script):
    data = build(FILL)
    for _ in range(script.MAX_NESTING + 2):
        data = build(define(0, MetafileImage(c.MetafileType.EMF_PLUS_DUAL, data)), IMAGE)
    assert script.survey_emf(data).notes == ["metafiles nested too deeply to follow"]


def test_gdi_records_count_between_getdc_and_the_next_emf_plus_record(script):
    rectangle = emf.fixed.Rectangle(0, 0, 9, 9)
    survey = script.survey_emf(build(rectangle, fixed.GetDC(), rectangle, rectangle, FILL, rectangle))
    assert survey.features["GDI drawing after GetDC", "RECTANGLE"] == 2
    only = script.survey_emf(build(rectangle, dual=False))
    assert only.features["File", "EMF+ only, with GDI drawing outside GetDC"] == 1


def test_files_without_a_leading_header_play_as_plain_ones(script):
    survey = script.survey_emf(build(FILL, header=False))
    assert survey.needs.keys() == {47}
    assert survey.features["Records", "FILLRECTS"] == 1
    assert script.survey_emf(emf.Metafile.build([]).to_bytes()) is None
    assert script.survey_emf(emf.Metafile.build([emf.variable.Comment(b"EMF-EMF+")]).to_bytes()) is None


def test_what_the_record_layer_cannot_read_is_reported(script):
    short = UnknownRecord(c.RecordType.SETPAGETRANSFORM, 2)
    survey = script.survey_emf(build(short, UnknownRecord(0x40FF)))
    assert survey.exact
    assert survey.notes == [
        "opaque record SETPAGETRANSFORM: data does not fit the fields",
        "opaque record 0x40ff: unknown type",
    ]
    odd = fixed.SetAntiAliasMode(mode=0, reserved_flags=0x100, trailing=bytes(4))
    features = script.survey_emf(build(odd)).features
    assert features["Flags without a known meaning", "SETANTIALIASMODE 0x0100"] == 1
    assert features["Bytes after the known fields", "SETANTIALIASMODE"] == 1


def test_playback_stops_at_wrong_sizes_and_missing_ends(script):
    broken = emf.variable.Comment(Payload((), bytes(12)).to_bytes())
    survey = script.survey_emf(build(broken, FILL))
    assert survey.notes == ["a record's sizes are wrong, which ends GDI+'s playback"]
    assert survey.needs.keys() == {47}
    cut = build(FILL)[:-20]  # Without its EOF record.
    assert script.survey_emf(cut).needs.keys() == {47, 48, 49}
    part = define(0, SolidBrush(BLACK)).split(4)[0]
    assert script.survey_emf(build(part)).notes == ["a split object never gets its last part"]


def test_best_order_completes_documents_soonest(script):
    corpus = script.Corpus()
    for index in range(3):
        fill = drawing.FillRects(BLACK + index, ((1, 1, 5, 5),), compressed=True, color_brush=True)
        corpus.add(f"clipped{index}.emf", build(fixed.SetClipRect((0, 0, 5, 5), combine=0), fill))
    corpus.add("smooth.emf", build(SMOOTH, FILL))
    corpus.add("copy.emf", build(SMOOTH, FILL))
    corpus.add("header.emf", build())
    assert len(corpus.surveys) == 5
    order = script.best_order(corpus)
    assert order[:5] == [47, 48, 49, 50, 51]
    assert sorted(order) == sorted(script.ISSUES)
    assert script.complete(corpus, frozenset({47})) == (1, 1)
    assert script.complete(corpus, frozenset({47, 48, 49, 51})) == (2, 3)


def test_report_reads_documents_and_is_deterministic(script, tmp_path, capsys):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "a.emf").write_bytes(build(FILL))
    with ZipFile(corpus / "b.docx", "w") as archive:
        archive.writestr("word/media/image1.emf", build(FILL))
        archive.writestr("word/media/image2.emf", build(SMOOTH, FILL))
    (corpus / "notes.txt").write_text("no metafile")
    arguments = [str(corpus), "--files", "--done", "47,48,#49", "--json", str(tmp_path / "report.json")]
    assert script.main(arguments) == 0
    first = capsys.readouterr().out
    assert script.main(arguments) == 0
    assert capsys.readouterr().out == first
    assert "b.docx!word/media/image2.emf: #47 #48 #49 #51" in first
    report = json.loads((tmp_path / "report.json").read_text())
    assert (report["files_scanned"], report["documents"], report["metafiles"]) == (3, 2, 2)
    assert report["done"] == {
        "order": [
            {"issue": 47, "documents": 0, "metafiles": 0},
            {"issue": 48, "documents": 0, "metafiles": 0},
            {"issue": 49, "documents": 1, "metafiles": 1},
        ],
        "still_needed": [{"issue": 51, "metafiles": 1}],
    }
    with pytest.raises(SystemExit):
        script.main([str(corpus), "--done", "1"])


def test_damage_anywhere_is_survived(script):
    image = MetafileImage(c.MetafileType.EMF_PLUS_DUAL, build(SMOOTH, FILL))
    pen = Pen(3.0, HatchBrush(0, BLACK, GLASS), custom_end_cap=AdjustableArrowCap(3.0, 3.0), end_cap=255)
    path = Path.create([(0, 0), (9, 0), (9, 9)], [0, 1, 1])
    objects = define(0, pen), LINE, define(0, image), IMAGE, define(1, path), define(2, Region.path(path))
    data = build(*objects, fixed.SetClipRegion(region=2, combine=3), fixed.FillPath(GLASS, path=1, color_brush=True))
    assert script.survey_emf(data).needs.keys() == {47, 48, 49, 50, 51, 52, 53, 54, 56}
    for offset in range(108, len(data)):
        for value in (0x00, 0xFF, data[offset] ^ 0x41):
            script.survey_emf(data[:offset] + bytes([value]) + data[offset + 1 :])
    for size in range(0, len(data), 7):
        script.survey_emf(data[:size])
