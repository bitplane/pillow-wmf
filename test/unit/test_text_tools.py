import pytest


def test_cached_font_bytes_are_verified_before_use(tmp_path, load_script):
    fetch = load_script("real_text_cases.py")["fetch_fonts"]
    (tmp_path / "NotoSans-Regular.ttf").write_bytes(b"wrong version")
    with pytest.raises(ValueError, match="checksum mismatch"):
        fetch(tmp_path)


def test_encoding_fonts_are_reproducible(load_script):
    factory = load_script("text_encoding_cases.py")
    for symbol, filename in ((False, "encoding.ttf"), (True, "symbols.ttf")):
        assert factory["font_bytes"](symbol=symbol) == (factory["FONT_ROOT"] / filename).read_bytes()
