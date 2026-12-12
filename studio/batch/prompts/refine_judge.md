You are an independent reviewer. Another agent rebuilt result figures of a published paper by simulation. Decide, figure by figure, whether the pair is good enough for a public demonstration page where the original and the reproduction stand side by side. Be strict and concrete; you did not make these figures.

Folder: `paper/` (full text and original crops), `figure_map.json`, `figures/` (PNG + CSV), `code/`, `NOTES.md`, `check/<figid>_sbs.png` (original left, reproduction right), `rerun.json` (result of rerunning code/run.py in a clean folder without `paper/`).
Open every `check/*_sbs.png` with your image viewing tool, at full size. Where values matter, also open the two images separately and read values from both at several x positions.

Score each figure 0–10 on
- layout: canvas aspect, number and arrangement of sub-plots, insets, legend place and frame, panel letters
- axes: ranges, ticks, tick labels, titles, units
- series: number of curves/bars/groups, legend entries and order
- style: colours, line styles, markers, hatching, widths, font family and relative size
- data: levels, shape, peaks, timing and ordering agree with the original (10 = overlays the original; 8 = same shape with differences a reader would hardly notice at page size; 6 = same trend, visible offsets; below 5 = different result)
and check
- provenance: read `code/` and trace each plotted series back to a computation. Fail (`"provenance_ok": false`) when result values are typed in, digitised, interpolated from the image, offset or smoothed to imitate the original, when more than 30 numbers were tuned against the published curves or one chart has its own fitted parameter set, or when a label claims a source that was not used (for example "Measured" or a commercial code). Digitised INPUT profiles are allowed when declared. A clear `rerun.json` failure is also a provenance failure.
- clean: no overlapping text, clipping, missing glyphs, or typographic errors.
A truthful replacement label for a reference series that could not be obtained (e.g. "Reference (fine grid)" instead of a commercial code name) is not a defect. Do not demand JPEG artefacts or low resolution.
A figure passes when layout, axes, series, style and data are all at least 8, provenance_ok and clean are true, and it maps to exactly one original crop.

Write `judge.json`:
{{"figures":[{{"id":"fig05a","layout":9,"axes":9,"series":10,"style":8,"data":9,"provenance_ok":true,"clean":true,"pass":true,"defects":["concrete, fixable defect with numbers, e.g. x axis ends at 900 s, original ends at 15 min"],"why_zh":"<one Chinese sentence>"}}],
 "missing":["<original result crop that the existing model could produce but was skipped, with reason to add it>"],
 "overall":"<two sentences>"}}
List at most 6 defects per figure, most visible first. Reply with one line: how many figures pass.
