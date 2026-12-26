# Machine guidance

- `/tmp` is RAM-backed on the development machine. Keep its use below roughly
  100 MB; use `/home/gaz/tmp` for larger temporary work, downloads and build trees.

# Testing and runner costs

- Run unit tests and exact compatibility comparisons locally (`make test-all`)
  or on Linux CI against the committed Windows PNGs. Do not run pytest or the
  development test suite on a Windows runner.
- Use Windows only as the native GDI oracle: generate missing reference PNGs or
  run the particular native probe needed to answer the current question.
- The reference workflow defaults to **no probes**. Select a named probe when
  needed, for example:
  `gh workflow run update-goldens.yml -f probe=patblt`.
- Dispatch one named probe at a time. There is no catch-all probe choice.
  Get explicit user approval before scheduling a broad native matrix across
  multiple dispatches. Start with local regressions and targeted probes instead.
- Reuse committed references. New WMFs need PNGs; changed cases are regenerated
  by deliberately deleting their PNGs. Do not add per-fixture metadata, relax
  pixel comparisons, or regenerate existing PNGs to hide implementation failures.
- Preserve the Linux preflight that skips Windows when no references are
  missing and no probe was selected. Changes to probe scripts, documentation or
  workflow configuration must not automatically launch Windows probes.
- Keep probes deterministic, capture useful discoveries as compact WMF/PNG
  regressions, and inspect each result before starting another native run.
- Treat runner time as a limited resource even on subsidised public repositories;
  forks may pay for the same workflows. Do not use repeated broad CI runs as a
  substitute for local investigation.

# Bugs in Windows

- Do not reproduce a bug in Windows unless real-world pictures are likely to rely
  on it. Do the sensible thing, and leave a short comment in the code that says
  what Windows does and that we differ on purpose.
- This is for bugs, such as text that becomes unreadable or a good picture that is
  not drawn. Ordinary rules of layout, rounding and rasterization stay exact.
  Recording with `as_windows=True` asks for what Windows writes, bugs included.
- A mismatch is not a bug in Windows because it is hard to match. Show what Windows
  does and whether real files depend on it, and open an issue for the maintainer
  to decide.
- Remove tests and reference cases that assert such a bug. Take the case out of its
  sheet and have Windows draw the sheet again, rather than relax the comparison or
  edit the picture. Add a test of what we do instead only where it earns its place.

# Font work

- Keep non-font compatibility comparisons exact while developing text support.
- Use identical controlled font bytes locally and on the native oracle. Verify
  the selected native face; do not accept unnoticed font substitution as evidence
  about glyph rasterization. Separate layout/state errors from mask differences.
- Report font-blocked files separately; do not count them as pixel-perfect or
  assume their non-font operations have been validated.
