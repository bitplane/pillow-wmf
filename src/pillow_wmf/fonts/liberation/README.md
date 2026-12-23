# Liberation Sans

`LiberationSans-Regular.ttf` is the unmodified regular face of the
[Liberation Fonts 2.1.5](https://github.com/liberationfonts/liberation-fonts/releases/tag/2.1.5)
TrueType release, by Google and Red Hat. Its licence is the SIL Open Font
License 1.1; see [LICENSE](LICENSE) for the copyright notices and full terms.
"Liberation" is a Reserved Font Name, so a subset or other modified version
would have to be renamed.

Its metrics are designed to match Arial's, which keeps the layout of text
written for Arial. `SystemFontCollection` draws text with it where no installed face can,
and sans serif text where no installed family matches Arial. It simulates bold and italic,
and reports the substitution.
`FontFace.bundled_sans()` loads it offline; nothing is installed on the host.
