"""Calls that set, use and move the current position, for the current position probe and the tests of its results.

Each case is written as in ``state_call_cases.py``. Its last call draws from the current position. ``advance`` stands for
two spaces with the advances given, so that text moves the position and leaves nothing to see, and the first argument
of ``poly_draw`` has the type of each point. The names in ``SHAPED`` draw that text: their arguments are the height, the
position and the options, if any.
"""

import random

ADVANCED = "set_graphics_mode 2"
TURN = "set_world_transform 0.866 0.5 -0.5 0.866 20 0"
PAGE = "set_map_mode 8; set_window_extent 100 100; set_viewport_extent 150 125"
LEAVE = {
    "nothing": "",
    "move": "move_to 10 12",
    "line": "line_to 15 13",
    "arc": "arc_to 20 20 40 34 40 27 20 20",
    "angle-arc": "angle_arc 30 30 8 30 120",
    "lines": "polyline_to 12 30 25 8",
    "curve": "poly_bezier_to 5 5 12 30 25 8",
    "draw": "poly_draw 6223 12 9 12 30 25 8 9 9",
    "text": "set_text_alignment 1; advance 0 0 9 6",
}
USE = {
    "line": "line_to 40 30",
    "arc": "arc_to 22 18 44 36 44 27 22 20",
    "angle-arc": "angle_arc 34 28 7 200 90",
    "lines": "polyline_to 40 30 30 44",
    "curve": "poly_bezier_to 40 30 30 44 52 50",
    "draw": "poly_draw 222 40 30 30 44 52 50",
    "text": "set_text_alignment 1; advance 0 0 9 6; line_to 50 44",
}
OTHER = (
    "rectangle 30 30 40 40",
    "ellipse 30 30 40 40",
    "arc 20 20 40 34 40 27 20 20",
    "polyline 30 30 35 35",
    "polygon 30 30 35 35 30 40",
    "set_pixel 33 30 0",
    "set_text_alignment 0; advance 30 30 5 5",
    "pat_blt 30 30 5 5 15728673",
    "fill_region 30 30 35 35",
    "intersect_clip_rect 0 0 120 120",
    "pen 3",
    "pen 3; rectangle 30 30 40 40",
    "offset_window_origin 0 0",
    "save_dc; move_to 3 4; restore_dc -1",
)
CHANGES = {
    "": ("set_window_origin 3 5", "set_viewport_origin 7 4", "set_layout 1"),
    ADVANCED: (TURN, "set_world_transform 1 0 0 1 7 3", "set_world_transform 2 0 0 1.5 0 0", "set_window_origin 3 5"),
}
CHANGE = {mode: changes[0] for mode, changes in CHANGES.items()}
# Under these a pen is wide one way and not the other, or nearly.
MATRICES = (
    *("1 0 3 1", "1 3 0 1", "0.866 0.5 -1.5 2.598", "2.598 1.5 -0.5 0.866", "1 0.1 -0.5 1.38", "1 0.1 -0.5 1.42"),
    *("0.5 0.2 -1.5 2", "-1 0 3 1", "0 1 -3 0", "0 3 -1 0", "1 0 0 3", "3 0 0 1"),
)
# A page may count upwards, and the layout makes it anisotropic.
UPWARD = (
    *("set_map_mode 4", "set_map_mode 4; set_layout 1", "set_layout 1; set_map_mode 4"),
    *("set_map_mode 4; set_layout 1; set_layout 0", "set_layout 1; set_map_mode 4; set_layout 0"),
    *(f"set_map_mode 4; set_layout 1; set_map_mode {mode}" for mode in (1, 7, 8, 99)),
    *("set_map_mode 4; set_map_mode 8", "set_map_mode 4; set_map_mode 8; set_layout 1"),
    "set_map_mode 4; set_layout 1; set_window_extent 100 100; set_viewport_extent 150 125",
    "set_map_mode 4; set_layout 1; scale_viewport_extent 1 1 -1 1",
    "set_map_mode 8; set_window_extent 100 100; set_viewport_extent 150 -125; set_layout 1",
    "set_map_mode 4; set_layout 1; save_dc; set_map_mode 8; restore_dc -1",
    "set_layout 1; save_dc; set_map_mode 4; restore_dc -1; set_map_mode 8",
)
# Pages that run leftward, upward or both.
REFLECTED = (
    "set_map_mode 4; set_viewport_origin 10 60",
    f"{PAGE}; set_layout 1",
    f"{PAGE}; scale_viewport_extent -1 1 1 1; set_viewport_origin 100 0",
    f"{PAGE}; scale_viewport_extent 1 1 -1 1; set_viewport_origin 0 100",
    f"{PAGE}; scale_viewport_extent -1 1 -1 1; set_viewport_origin 100 100",
)
UNIVERSAL = "Pillow WMF Universal Syllables"
RASTER, VECTOR = "Pillow WMF Bidi Raster", "Pillow WMF Bidi Vector"
CHARSETS = {RASTER: 177, VECTOR: 177}  # The others are asked for by name alone.
# A text or two of each family of scripts, and the face that draws it: letters that join, marks on them, vowels that go
# before their consonant or on both sides of it, ligatures and conjuncts, spaces, digits, and letters above U+FFFF.
SHAPED = {
    "arabic": ("\u0628\u064e\u0628 \u0644\u0627\u0650\u0628", "Pillow WMF Arabic Marks"),
    "arabic_mixed": ("A \u0628\u0628 \u0661\u0662", "Pillow WMF Arabic Marks"),
    "syriac": ("\u0712\u0730\u0720\u0710 \u0715\u0710", "Pillow WMF Syriac"),
    "hebrew": ("\u05e9\u05b8\u05c1\u05d1\u05b9\u05bc \u05d0\u05b7", "Pillow WMF Marks"),
    "hebrew_mixed": ("A \u05d1\u05bc\u05d0)\u05e9\u05c1", "Pillow WMF Marks"),
    "hebrew_plain": ("\u05d0\u05dc\u05d1\u05d2\u05d5\u05d1", "Pillow WMF Hebrew"),
    "thaana": ("\u0780\u07b0\u0787\u07a9 \u0781\u07aa\u0783\u07a8", "Pillow WMF Thaana"),
    "thai": ("\u0e01\u0e48\u0e1b\u0e49\u0e33 \u0e0d\u0e38\u0e01\u0e33", "Pillow WMF Thai"),
    "thai_mixed": ("A\u0e01\u0e483 \u0e1b\u0e33A", "Pillow WMF Thai"),
    "lao": ("\u0e81\u0eb4\u0ec8\u0e82\u0eb8\u0e81\u0ec8\u0eb3", "Pillow WMF Thai"),
    "lao_plain": ("\u0e81\u0eb4\u0ec8\u0e82\u0eb8\u0e81\u0ec8\u0eb3", "Pillow WMF Plain Thai"),
    "devanagari": ("\u0915\u093f\u0930\u094d\u0915\u093f \u0915\u094d\u0937\u0947", "Pillow WMF Devanagari"),
    "devanagari_mixed": ("A\u0915\u093f3\u0915\u0941\u0930\u094d\u0915A", "Pillow WMF Devanagari"),
    "bengali": ("\u0995\u09cb\u0995\u09cd\u09af\u09bf\u0995\u09cd\u09b0\u09c7", "Pillow WMF Indic"),
    "tamil": ("\u0b95\u0bca\u0b95\u0bcd\u0bb7 \u0bc6", "Pillow WMF Indic"),
    "malayalam": ("\u0d15\u0d4a\u0d15\u0d4d\u0d30\u0d46\u0d28\u0d4d\u200d", "Pillow WMF Indic"),
    "gurmukhi": ("\u0a15\u0a3f\u0a15\u0a4d\u0a30\u0a15\u0a71", "Pillow WMF Indic More"),
    "gujarati": ("\u0ab0\u0acd\u0a95\u0abf\u0a95\u0acd\u0ab7", "Pillow WMF Indic More"),
    "oriya": ("\u0b15\u0b4c\u0b30\u0b4d\u0b15\u0b15\u0b4d\u0b2f\u0b47", "Pillow WMF Indic More"),
    "telugu": ("\u0c15\u0c48\u0c15\u0c4d\u0c15\u0c30\u0c4d\u0c15", "Pillow WMF Indic More"),
    "kannada": ("\u0c95\u0cbf\u0c95\u0ccb\u0cb0\u0ccd\u0c95", "Pillow WMF Indic More"),
    "old_devanagari": ("\u0915\u094d\u0930\u093f\u0930\u094d\u0915\u0915\u094d\u0937", "Pillow WMF Old Indic"),
    "sinhala": ("\u0d9a\u0dd9\u0d9a\u0ddc\u0dbb\u0dca\u200d\u0d9a", "Pillow WMF Clusters"),
    "khmer": ("\u178a\u17c1\u178a\u17d2\u179a \u178a\u17be\u1780\u17bb\u17c6", "Pillow WMF Syllables"),
    "myanmar": ("\u101b\u1031\u1004\u103a\u1039\u1000\u102d \u1000\u103c\u1031", "Pillow WMF Syllables"),
    "hangul": ("\uac00\u1100\u1161\uac00\u11a8 \u1113\u1176\u11c3", "Pillow WMF Hangul"),
    "nko": ("\u07ca\u07eb\u07cb\u07cd \u07cb\u07cb", UNIVERSAL),
    "mongolian": ("\u1820\u180b\u1821\u1885\u1823 \u1821\u1821", UNIVERSAL),
    "adlam": ("\U0001e922\U0001e944\U0001e923 \U0001e923\U0001e925", UNIVERSAL),
    "balinese": ("\u1b13\u1b3e\u1b13\u1b44\u1b14\u1b34 \u1b15\u1b40", UNIVERSAL),
    "tibetan": ("\u0f40\u0f8d\u0f71\u0f41\u0f7f\u0f0b\u0f42", UNIVERSAL),
    "chakma": ("\U00011107\U0001112c\U00011107\U00011133\U00011108 \U00011109\U00011127", UNIVERSAL),
    "astral_plain": ("\U0001e922\U0001e944\U0001e923", "Pillow WMF Plain Universal"),
    "raster": ("\u05d1\u05b8\u05d0 \u05d0\u05bc\u05d1", RASTER),
    "raster_mixed": ("1\u05d0\u05bc A\u05d1\u05b7", RASTER),
    "vector": ("\u05d1\u05b8\u05d0 \u05d0\u05bc\u05d1", VECTOR),
    "vector_mixed": ("1\u05d0\u05bc A\u05d1\u05b7", VECTOR),
}
# Texts of several parts, for what a scale does to where each part stands.
MIXED = {
    "thai_first": ("\u0e01\u0e48AA", "Pillow WMF Thai"),
    "thai_last": ("AA\u0e01\u0e33", "Pillow WMF Thai"),
    "thai_between": ("A \u0e01\u0e48 AA \u0e1b\u0e33 A", "Pillow WMF Thai"),
    "arabic_first": ("\u0628\u0628 AAA", "Pillow WMF Arabic Marks"),
    "arabic_last": ("AA \u0628\u064e", "Pillow WMF Arabic Marks"),
    "arabic_between": ("A \u0628 A \u0661 \u0628\u0628", "Pillow WMF Arabic Marks"),
    "devanagari_between": ("AA\u0915\u093fA\u0915\u094d\u0937AA", "Pillow WMF Devanagari"),
    "hebrew_last": ("A \u05d0\u05d1", "Pillow WMF Hebrew"),
    "hebrew_between": ("\u05d0\u05d1 AV \u05d2", "Pillow WMF Hebrew"),
    "hebrew_digits": ("\u05d0 12 \u05d1\u05d2", "Pillow WMF Hebrew"),
}
LAST = tuple(use for name, use in USE.items() if name != "text")
RANDOM = (
    *(use for use in (*LEAVE.values(), *USE.values()) if use),
    *OTHER,
    *(change for changes in CHANGES.values() for change in changes),
    *(
        "set_viewport_extent 90 210",
        "scale_window_extent 1 2 2 3",
        "set_map_mode 2",
        "set_map_mode 8",
        "set_map_mode 1",
    ),
    *("save_dc", "restore_dc -1", "set_graphics_mode 1", ADVANCED, "pen 0", "begin_path", "end_path", "close_figure"),
)


def join(*calls):
    return "; ".join(call for call in calls if call)


def bracketed(calls):
    """The calls with the last one in a path bracket, if they haven't left one open, and the bracket ended."""
    *before, last = calls
    saved, building = [], False
    for name, _ in before:
        if name == "save_dc":
            saved.append(building)
        elif name == "restore_dc":
            building = saved.pop()
        elif name in ("begin_path", "end_path"):
            building = name == "begin_path"
    return [*before, *([] if building else [("begin_path", [])]), last, ("end_path", [])]


def shuffled(seed, length):
    """A case of random calls, saving the DC first so that every restore finds one."""
    choose = random.Random(seed)
    calls = [choose.choice(RANDOM) for _ in range(length)]
    return join(*["save_dc"] * calls.count("restore_dc -1"), choose.choice(("", ADVANCED, PAGE)), *calls)


CASES = list(
    dict.fromkeys(
        [
            # Each call that leaves a position, a change to the transform, and each that draws from it.
            *(
                join(mode, leave, change, use)
                for mode, change in CHANGE.items()
                for leave in LEAVE.values()
                for use in USE.values()
            ),
            *(
                join(mode, LEAVE[leave], change, USE[use])
                for mode, changes in CHANGES.items()
                for change in changes[1:]
                for leave in ("line", "arc", "text")
                for use in ("line", "arc")
            ),
            # Another call before the change, or after it.
            *(
                join(mode, LEAVE[leave], *calls, USE[use])
                for mode, change in CHANGE.items()
                for leave in ("move", "line", "arc", "text")
                for other in OTHER
                for calls in ((other, change), (change, other))
                for use in ("line", "arc")
            ),
            # Changed twice, with a call that uses the transform between.
            *(
                join(mode, "set_viewport_origin 5 9", other, LEAVE[leave], CHANGE[mode], USE["line"])
                for mode in CHANGE
                for leave in ("arc", "text")
                for other in ("", *OTHER[:8])
            ),
            # Pages.
            *(
                join(mode, page, before, LEAVE[leave], between, change, USE[use])
                for mode in ("", ADVANCED)
                for page, change in (
                    (PAGE, "set_viewport_extent 90 210"),
                    (PAGE.replace("mode 8", "mode 7"), "set_window_origin 3 5"),
                    ("set_map_mode 2; set_viewport_origin 0 90", "set_map_mode 1"),
                )
                for leave in ("move", "line", "arc", "text")
                for before, between in (("", ""), ("rectangle 30 30 40 40", ""), ("", "rectangle 30 30 40 40"))
                for use in ("line", "arc")
            ),
            # Saved with the DC, and restored.
            *(
                join(mode, *calls, USE[use])
                for mode, change in CHANGE.items()
                for leave in ("line", "arc", "text")
                for calls in (
                    (LEAVE[leave], "save_dc", change, "line_to 50 9", "restore_dc -1"),
                    (LEAVE[leave], "save_dc", change, "rectangle 30 30 40 40", "restore_dc -1"),
                    ("save_dc", change, LEAVE[leave], "restore_dc -1"),
                    (change, "save_dc", LEAVE[leave], "restore_dc -1", "set_viewport_origin 7 4"),
                    (LEAVE[leave], change, "save_dc", "rectangle 30 30 40 40", "restore_dc -1"),
                )
                for use in ("line", "arc")
            ),
            # In a path, closed and open, and after it.
            *(
                join(mode, *calls, use)
                for mode, change in CHANGE.items()
                for leave in ("move", "line", "arc", "text")
                for calls in (
                    ("begin_path", LEAVE[leave], change, "line_to 50 9"),
                    ("begin_path", LEAVE[leave], "line_to 50 9", "close_figure"),
                    ("begin_path", LEAVE[leave], "line_to 50 9", "close_figure", change),
                    ("begin_path", LEAVE[leave], change, "end_path"),
                    (LEAVE[leave], "begin_path", change, "end_path", "stroke_path"),
                    (LEAVE[leave], change, "begin_path", "rectangle 30 30 40 40"),
                )
                for use in (USE["line"], USE["arc"])
            ),
            *(join(shuffled(seed, 10), LAST[seed % len(LAST)]) for seed in range(300)),
            # Pens under a transform that shears or turns.
            *(
                join(ADVANCED, f"set_viewport_origin 30 10; set_world_transform {matrix} 0 0", mode, pen)
                + "; rectangle 3 5 20 15; polyline 5 18 20 22 8 26"
                for matrix in MATRICES
                for mode in ("", "set_graphics_mode 1")
                for pen in ("pen 1", *(("pen 2",) if matrix == MATRICES[6] else ()))
            ),
            # Text on a page that counts upwards.
            *(
                join(mode, page, "set_viewport_origin 10 60; text 10 20", LEAVE["text"], "line_to 50 30")
                for mode, pages in (
                    (ADVANCED, UPWARD),
                    (join(ADVANCED, TURN), UPWARD[:4]),
                    ("", UPWARD[:4]),
                )
                for page in pages
            ),
            # Text that its alignment moves back from the reference point.
            *(
                join(page, f"set_text_alignment {alignment}; text {x} 20")
                for page in REFLECTED
                for alignment in (2, 6)
                for x in (30, 31)
            ),
            # Text of each script, whose record has the widths that Windows measures. It keeps them for a height, whatever
            # the transform, so that the turned ones have heights of their own.
            *(
                join(before, f"{name} {after}")
                for name, (characters, face) in SHAPED.items()
                for before, after in (
                    ("", "-20 4 40"),
                    ("", "-43 4 60"),
                    ("", "-20 4 40 128"),
                    ("set_text_character_extra 3", "-20 4 40"),
                    *((("set_text_justification 7 1", "-20 4 40"),) if " " in characters else ()),
                    (PAGE, "-23 4 40"),
                    (join(ADVANCED, TURN), "-26 14 40"),
                )
                if TURN not in before or face != RASTER  # Windows takes another font for a turned bitmap one.
            ),
            # The position it leaves, in units of the page or exact.
            *(
                join(mode, "set_text_alignment 1; move_to 5 40", f"{name} {height} 0 0", change, "line_to 50 60")
                for name, (_, face) in SHAPED.items()
                for mode, height, change in (
                    ("", -21, "set_viewport_origin 7 4"),
                    (PAGE, -21, "set_viewport_origin 7 4"),
                    (ADVANCED, -22, TURN),
                    (join(ADVANCED, TURN), -24, "set_world_transform 1 0 0 1 7 3"),
                )
                if TURN not in mode or face != RASTER
            ),
            # Centred, right-aligned and with only the bit that these two don't share.
            *(
                join(page, f"set_text_alignment {alignment}; move_to 64 40; {name} -20 64 40", use)
                for name in tuple(SHAPED)[:7]  # Those that read from right to left.
                for page in ("", PAGE)
                for alignment, use in ((2, ""), (4, ""), (6, ""), (28, ""), (260, ""), (5, "line_to 50 60"))
            ),
        ]
    )
)
# What is played, and drawn, at other scales.
SCALED = [
    *(join(before, f"{name} {after}") for name in SHAPED for before, after in (("", "-20 4 40"), ("", "-43 4 60"))),
    *(
        join(before, f"{name} {height} {x} 60")
        for name in (*MIXED, *(name for name in SHAPED if name.endswith("_mixed")))
        for before, x, heights in (
            ("", 4, (-14, -31, -33, -37)),
            ("set_text_alignment 2", 124, (-29,)),
            ("set_text_alignment 6", 64, (-29,)),
            (join(ADVANCED, "set_world_transform 0.866 0.5 -0.5 0.866 40 -20"), 4, (-26,)),
        )
        for height in heights
        if not (before.startswith(ADVANCED) and SHAPED.get(name, ("", ""))[1] == RASTER)
    ),
]
SCALES = ((90, 77), (64, 64), (100, 140), (200, 170), (128, 128))
