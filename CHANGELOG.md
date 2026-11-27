# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-11-27

### Added

- Repository conventions: line-ending and binary attributes, ignore rules,
  contribution guide, CI workflow and pull-request checklist.
- Versioned JSON schemas for drawing evidence, 2D drawing markup, 3D part
  design and validation reports.
- DWG extraction adapter for AutoCAD Core Console. Records are written by
  AutoLISP to an ANSI file and decoded with the drawing code page, preserving
  Chinese labels that the console stream replaces with U+FFFD.
- 2D markup builder with callout normalization for quantities, diameters,
  radius, angle, reference dimensions, symmetric/stacked tolerances and
  thread designations, plus configured view attribution.
- 3D part-design checker binding every driving dimension to a drawing handle,
  validating feature graphs, expressions, reference checks and acceptance
  criteria.
- FreeCAD compiler producing an editable native document, STEP exchange file
  and a machine-readable validation report with parameter-edit and round-trip
  checks. GUI mode is the default so `GuiDocument.xml` keeps the result
  visible; `--headless` is available for environments without a display.
- CLI: `extract`, `markup`, `check`, `build`, `doctor`, `archive-check`.
- FH 8277-01 view attribution (32/7/6/4 dimensions across four views) and a
  nominal design with 12 sourced driving dimensions and the two side holes.
- Archived FH 8277-01 evidence snapshot with a SHA-256 manifest, plus tests
  for the manifest, extraction decoding, callout parsing, markup, design
  validation and CLI behavior.
- GitHub Actions workflow running the archive check and
  `pytest -m "not integration"` on Python 3.12.

### Verified

- FH 8277-01 nominal prototype built from the design markup with FreeCAD 1.0
  and re-imported from STEP as one valid solid.
- Markup covers all 49 dimensions, 23 texts and 4 views; the archived evidence
  keeps its Chinese labels.
- FreeCAD measurements: Ø42.000 mm body, 83.000 mm height, 2×Ø26.50 mm side
  holes at 90.000°, axes intersection Z=28.500 mm, volume 17611.77 mm³.
  Changing the side-hole diameter to 26.6 mm and the included angle to 92°
  recomputes synchronously; the native file reopens visible in the GUI.
- STEP re-import yields one valid solid; the model is still a nominal
  prototype. Teeth, both thread forms, fillets and chamfers remain in the
  archived `fh8277_details.py` and have not been migrated to the 3D markup.
- Blind reconstruction from only the DWG and a fresh 2D markup has not been
  run yet.