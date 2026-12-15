# FOGRA39L Coated

`FOGRA39L_coated.icc` is the "FOGRA39L Coated" CMYK printing profile of
[colord](https://github.com/hughsie/colord/blob/1.4.8/data/profiles/FOGRA39L_coated.iccprofile.xml),
unmodified. It is licensed CC0: its metadata says `License CC0`, and its
copyright tag "This profile is free of known copyright restrictions". The
person who generated it waived any rights in it.

colord keeps the profile as XML, which `cd-create-profile` turns into ICC. This
file is the one built from that XML with colord 1.4.3, as CTAN distributes it in
[`support/colorprofiles`](https://ctan.org/pkg/colorprofiles); builds with
other versions of the tools differ from it slightly. CTAN also lists the
profile under the zlib/libpng licence below, which this package honours as
well.

SHA-256: `b35713ef7eff09349d4c3249e5f377736d06d8a2671c54712971a3546bf17c57`

GDI+ mode converts CMYK and YCCK images with it to sRGB, with relative
colorimetric intent: JPEG files, and TIFF files of 8 or 16 bits per sample in
any compression (Windows draws none with extra samples). Windows uses a profile
of its own, so the colours are close to Windows' but not the same, and without
Pillow's `ImageCms` these images and CIELab ones are refused.

## zlib/libpng licence

Copyright: Kai-Uwe Behrmann <www.behrmann.name>,
Marti Maria <www.littlecms.com>, Photogamut <www.photogamut.org>,
Graeme Gill <www.argyllcms.com>, ColorSolutions <www.basICColor.com>

This software is provided 'as-is', without any express or implied
warranty. In no event will the authors be held liable for any damages
arising from the use of this software.

Permission is granted to anyone to use this software for any purpose,
including commercial applications, and to alter it and redistribute it
freely, subject to the following restrictions:

1. The origin of this software must not be misrepresented; you must not
   claim that you wrote the original software. If you use this software
   in a product, an acknowledgment in the product documentation would be
   appreciated but is not required.

2. Altered source versions must be plainly marked as such, and must not be
   misrepresented as being the original software.

3. This notice may not be removed or altered from any source
   distribution.
