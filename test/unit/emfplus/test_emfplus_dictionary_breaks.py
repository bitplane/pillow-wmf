"""Where words of Thai and Lao end, by ICU's dictionaries and ICU's algorithm.

The sentences and their words are test cases of ICU itself, from
``icu4c/source/test/testdata/rbbitst.txt`` of release 79.1. The made-up
dictionaries show its rules one at a time.
"""

from importlib.resources import files

import pytest

from pillow_wmf.emfplus.dictionary_breaks import LAO, THAI, Dictionary, dictionary, word_breaks


def words(text, found=None):
    """The text cut where its words end."""
    ends = [0, *sorted(word_breaks(text, found)), len(text)]
    return [text[start:end] for start, end in zip(ends, ends[1:], strict=False)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("สวัสดีครับสบายดีไหม ครับ", ["สวัสดี", "ครับ", "สบาย", "ดี", "ไหม ครับ"]),
        # A doubled tone mark stays with its word.
        ("กู กินกุ้ง ปิ้่งอยู่ในถ้ำ", ["กู กิน", "กุ้ง ปิ้่", "งอ", "ยู่", "ใน", "ถ้ำ"]),
        ("ไปที่ซานฟรานซิสโก", ["ไป", "ที่", "ซานฟรานซิสโก"]),
        ("เล่นผ่านทางบลูทูธบนอุปกรณ์", ["เล่น", "ผ่าน", "ทาง", "บลูทูธ", "บน", "อุปกรณ์"]),
        ("ເຈົ້າເວົ້າພາສາອັງກິດໄດ້ບໍ່", ["ເຈົ້າ", "ເວົ້າ", "ພາສາ", "ອັງກິດ", "ໄດ້", "ບໍ່"]),
        # Lao has no rule for a sign of repetition after a word.
        ("ກະລຸນາເວົ້າຊ້າໆ", ["ກະລຸນາ", "ເວົ້າ", "ຊ້າ", "ໆ"]),
        ("ກວາກຊວາກກະເຈາະກະຈອກ", ["ກວາກຊວາກ", "ກະເຈາະກະຈອກ"]),
        ("ກະຊວງປ້ອງກັນຄວາມສະຫງົບ", ["ກະຊວງປ້ອງກັນຄວາມສະຫງົບ"]),
        ("ໄຮໄຮ່ໄຮ້", ["ໄຮ", "ໄຮ່", "ໄຮ້"]),
    ],
)
def test_icus_own_cases(text, expected):
    assert words(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Only inside runs of either language, each by itself. Where runs meet is for the classes of characters.
        ("ABCภาษาไทยxyz", ["ABCภาษา", "ไทยxyz"]),
        ("ภาษาไทยພາສາລາວ", ["ภาษา", "ไทยພາສາ", "ລາວ"]),
        # Runs of four characters in Thai, or three in Lao, stay whole.
        ("ภาษา", ["ภาษา"]),
        ("ไปมา", ["ไปมา"]),
        ("ໄຮໄຮ", ["ໄຮ", "ໄຮ"]),
        # A maiyamok stays with the word before it.
        ("ไปๆมาๆ", ["ไปๆ", "มาๆ"]),
        # Text that begins no word goes with a short word before it, up to where a word begins.
        ("ฟหกดเาสว", ["ฟ", "หกดเาสว"]),
    ],
)
def test_breaks(text, expected):
    assert words(text) == expected


def test_lookahead_prefers_a_word_that_another_follows():
    found = {THAI: Dictionary(["กข", "กขค", "คงจ"])}
    assert words("กขคงจ", found) == ["กข", "คงจ"]
    found = {THAI: Dictionary(["กข", "กขค", "คงจ", "งจ"])}
    assert words("กขคงจ", found) == ["กขค", "งจ"]


def test_unknown_text_joins_only_a_short_word():
    assert words("กขฅฆง", {THAI: Dictionary(["กข"])}) == ["กขฅฆง"]
    assert words("กขฅฆง", {THAI: Dictionary(["กขฅ"])}) == ["กขฅ", "ฆง"]


def test_a_long_word_keeps_one_paiyannoi_and_then_one_maiyamok():
    found = {THAI: Dictionary(["กขค", "งจ"])}
    assert words("กขคฯๆงจ", found) == ["กขคฯๆ", "งจ"]
    assert words("กขคฯฯงจ", found) == ["กขคฯ", "ฯ", "งจ"]
    assert words("กขคๆๆงจ", found) == ["กขคๆ", "ๆ", "งจ"]


def test_matches_count_the_character_that_begins_no_word():
    found = Dictionary(["ab", "abc", "abd", "b"])
    assert found.matches("abcx", 0, 4) == ([2, 3], 3)
    assert found.matches("abx", 0, 3) == ([2], 3)
    assert found.matches("axy", 0, 3) == ([], 2)
    assert found.matches("abc", 0, 2) == ([2], 2)
    assert found.matches("xab", 1, 3) == ([2], 2)


def test_icus_word_lists_and_licence_are_packaged():
    resources = files("pillow_wmf.emfplus").joinpath("dictionaries")
    for language, count in ((THAI, 26383), (LAO, 30550)):
        found = dictionary(language).words
        assert len(found) == count and found == sorted(set(found))
        assert resources.joinpath(f"{language.name}.zlib").stat().st_size < 100_000
    assert "ประเทศไทย" in dictionary(THAI).words and "ພາສາ" in dictionary(LAO).words
    licence = resources.joinpath("LICENSE").read_text(encoding="utf-8")
    assert licence.startswith("UNICODE LICENSE V3") and "Lao Word Break Dictionary Data (laodict.txt)" in licence
