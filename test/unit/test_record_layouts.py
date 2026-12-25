"""Records of fixed fields say their layout, which has to have a value for each of them."""

import pytest

from pillow_wmf import emf, emfplus, wmf
from pillow_wmf.emfplus import effects

DECLARED = {
    "wmf": (wmf.records.fixed_record(wmf.RecordType.LINETO, "hI"), wmf.records.FixedRecord),
    "emf": (emf.records.fixed_record(emf.RecordType.LINETO, "2i"), emf.records.FixedRecord),
    "emfplus": (emfplus.records.fixed_record(emfplus.RecordType.OFFSETCLIP, "i I"), emfplus.records.FixedRecord),
    "effect": (effects.fixed_effect(effects.Tint.guid, "i i"), effects.Effect),
}
FIELDS = {
    "missing": {"x": int},
    "of another type": {"x": int, "y": float},
    "too many": {"x": int, "y": int, "z": int},
}


def refused(declare, base, fields):
    with pytest.raises(TypeError, match="The fields of Broken do not fit its layout"):
        declare(type("Broken", (base,), {"__annotations__": fields, "__module__": __name__}))


@pytest.mark.parametrize("fields", FIELDS.values(), ids=FIELDS)
@pytest.mark.parametrize("declared", DECLARED.values(), ids=DECLARED)
def test_fields_that_do_not_fit_the_layout_are_refused(declared, fields):
    refused(*declared, fields)


def test_data_follows_the_fixed_fields():
    declare = emf.records.fixed_record(emf.RecordType.BITBLT, "i")
    refused(declare, emf.records.OffsetRecord, {"x": int})
    refused(declare, emf.records.OffsetRecord, {"data": bytes, "x": int})


@pytest.mark.parametrize("fields", ({"y": int}, {"x": int, "y": int, "width": bool}, {"y": int, "x": bool}))
def test_flags_follow_the_data_in_their_order(fields):
    records = emfplus.records
    declare = records.fixed_record(emfplus.RecordType.FILLPATH, "I", x=records.OBJECT_ID, width=records.Bits(9))
    refused(declare, records.FixedRecord, fields)


def test_several_values_make_a_tuple_of_that_many():
    declare = emfplus.records.fixed_record(emfplus.RecordType.SETCLIPRECT, "4f")
    refused(declare, emfplus.records.FixedRecord, {"rect": tuple[float, float]})
    refused(declare, emfplus.records.FixedRecord, {"rect": tuple[int, int, int, int]})
