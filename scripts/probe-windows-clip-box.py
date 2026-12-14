"""Print the logical clip box GetClipBox reports on fractionally scaled DCs.

Each case sets up the 128x128 reference DC: its layout, the window and
viewport extents and origins, optionally GM_ADVANCED with a world transform,
then selects a device rectangle as the clip region (or none), and prints
the box, the region type and the stored device-to-world transform:

    box INDEX NAME result=TYPE box=L,T,R,B m11=HEX m22=HEX dx=HEX dy=HEX

The cases are data (``CASES``) so a local script can replay them.
"""

import ctypes
from ctypes import wintypes

from windows_wmf_render import bind, check, reference_surface

SIZE = 128
CLIPS = (None, (3, 5, 77, 91), (1, 1, 2, 2), (17, 0, 128, 33), (0, 0, 127, 127))
PAGES = (
    (65, 65),
    (100, 100),
    (127, 127),
    (129, 129),
    (160, 160),
    (176, 176),
    (192, 192),
    (224, 224),
    (300, 77),
    (1000, 1000),
    (-192, 192),
    (192, -160),
    (224, 160),
    (37, 37),
)
ORIGINS = (((0, 0), (0, 0)), ((7, -3), (0, 0)), ((0, 0), (5, 9)), ((-11, 13), (3, -6)))
WORLDS = (
    (2.5, 0.0, 0.0, 2.5, 3.0, 0.0),
    (0.37, 0.0, 0.0, 0.37, 3.3, -7.25),
    (1 / 3, 0.0, 0.0, 1 / 3, 0.5, 0.5),
    (0.5714286, 0.0, 0.0, 1.75, -0.5, 2.5),
    (0.8, 0.0, 0.0, 0.8, 0.0, 0.0),
    (0.66666667, 0.0, 0.0, 0.6, 10.1, -3.9),
    (-0.75, 0.0, 0.0, 0.75, 100.0, 0.0),
    (0.8, 0.6, -0.6, 0.8, 30.0, 0.0),
    (0.0, 0.5, -0.5, 0.0, 64.0, 0.0),
)


def _cases():
    """(name, layout, window extent, viewport extent, window origin, viewport origin, world, clip)."""
    for window in PAGES:
        for clip in CLIPS:
            yield f"page-{window[0]}x{window[1]}-{clip}", 0, window, (128, 128), (0, 0), (0, 0), None, clip
    for window in ((224, 224), (160, 160), (192, 192)):
        for worigin, vorigin in ORIGINS[1:]:
            for clip in CLIPS[:3]:
                yield (
                    f"origin-{window[0]}-{worigin}-{vorigin}-{clip}",
                    0,
                    window,
                    (128, 128),
                    worigin,
                    vorigin,
                    None,
                    clip,
                )
    for world in WORLDS:
        for window in ((128, 128), (192, 192)):
            for clip in CLIPS[:3]:
                yield f"world-{world}-{window[0]}-{clip}", 0, window, (128, 128), (0, 0), (0, 0), world, clip
    for window in ((128, 128), (224, 224), (160, 160), (192, 192), (-192, 192)):
        for worigin, vorigin in ORIGINS[:2]:
            for clip in CLIPS[:3]:
                yield (
                    f"mirrored-{window[0]}-{worigin}-{clip}",
                    1,
                    window,
                    (128, 128),
                    worigin,
                    vorigin,
                    None,
                    clip,
                )
    for world in WORLDS[:3]:
        for clip in CLIPS[:2]:
            yield f"mirrored-world-{world}-{clip}", 1, (128, 128), (128, 128), (0, 0), (0, 0), world, clip


CASES = tuple(_cases())


class XForm(ctypes.Structure):
    _fields_ = [(name, ctypes.c_float) for name in ("m11", "m12", "m21", "m22", "dx", "dy")]


def main():
    ptr, integer, boolean = ctypes.c_void_p, ctypes.c_int, wintypes.BOOL
    for index, (name, layout, window, viewport, worigin, vorigin, world, clip) in enumerate(CASES):
        with reference_surface(SIZE, SIZE) as (gdi, dc, _):
            set_layout = bind(gdi, "SetLayout", wintypes.DWORD, ptr, wintypes.DWORD)
            set_graphics = bind(gdi, "SetGraphicsMode", integer, ptr, integer)
            set_world = bind(gdi, "SetWorldTransform", boolean, ptr, ctypes.POINTER(XForm))
            get_transform = bind(gdi, "GetTransform", boolean, ptr, wintypes.DWORD, ctypes.POINTER(XForm))
            pair = (ptr, integer, integer, ptr)
            set_window_ext = bind(gdi, "SetWindowExtEx", boolean, *pair)
            set_viewport_ext = bind(gdi, "SetViewportExtEx", boolean, *pair)
            set_window_org = bind(gdi, "SetWindowOrgEx", boolean, *pair)
            set_viewport_org = bind(gdi, "SetViewportOrgEx", boolean, *pair)
            create_region = bind(gdi, "CreateRectRgn", ptr, integer, integer, integer, integer)
            select_clip = bind(gdi, "SelectClipRgn", integer, ptr, ptr)
            delete = bind(gdi, "DeleteObject", boolean, ptr)
            clip_box = bind(gdi, "GetClipBox", integer, ptr, ctypes.POINTER(wintypes.RECT))
            if layout:
                set_layout(dc, layout)
            check(set_window_ext(dc, *window, None), "SetWindowExtEx")
            check(set_viewport_ext(dc, *viewport, None), "SetViewportExtEx")
            check(set_window_org(dc, *worigin, None), "SetWindowOrgEx")
            check(set_viewport_org(dc, *vorigin, None), "SetViewportOrgEx")
            if world is not None:
                check(set_graphics(dc, 2), "SetGraphicsMode")
                check(set_world(dc, ctypes.byref(XForm(*world))), "SetWorldTransform")
            if clip is not None:
                region = check(create_region(*clip), "CreateRectRgn")
                select_clip(dc, region)
                delete(region)
            box = wintypes.RECT()
            result = clip_box(dc, ctypes.byref(box))
            form = XForm()
            check(get_transform(dc, 0x402, ctypes.byref(form)), "GetTransform")
            matrix = " ".join(
                f"{field}={getattr(form, field).hex()}" for field in ("m11", "m12", "m21", "m22", "dx", "dy")
            )
            print(
                f"box {index} {name.replace(' ', '')} result={result} box={box.left},{box.top},{box.right},{box.bottom} {matrix}",
                flush=True,
            )


if __name__ == "__main__":
    main()
