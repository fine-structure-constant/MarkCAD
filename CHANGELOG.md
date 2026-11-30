# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Guided modeling

- `markcad work next`, `lint`, `accept` and `finish` support dependency-aware
  modeling stages, scoped evidence packets, predeclared CAD checks, and
  recoverable checkpoints. The FH 8496-01A pilot includes the body, main bore,
  side ports and the visible sections of three Ø12 bores across a wall.
  The remaining stage records the evidence needed to validate fluid connectivity.

### Drawing interpretation

- Use dimension consensus to resolve a local scale label between views when
  exactly one nearby alternative corroborates it. Recognize partial direction
  titles such as `C向 局部`.
- Preserve auxiliary double-chain geometry and associate multileader arrow
  targets with it. Check for separate perpendicular edges when both points
  of a linear dimension coincide with a single straight outline.
- Expose explicit diameter-callout depths as `normalized.depth_mm`. Design
  parameters can bind to `source_field: "depth"`, and the coverage ledger
  reports unbound depth even when the diameter is already in use.

### Added

- Arbitrary placement for `cylinder` and `revolve`: `origin` and `rotation`
  use the same expression-backed Placement as other features, with
  `placement.Base.x/y/z` and `Placement.Rotation.Angle` kept editable in the
  native file. Mixing `origin` with `z` or `rotation` with `rotation_y` is
  rejected as `conflicting_placement`, and a zero rotation axis as
  `invalid_placement`.
- `extrude` builds a solid from a closed local-XY profile of lines and arcs,
  with `start`, positive `length`, `origin` and optional `rotation`.
  `common` intersects two earlier features. The capability manifest, schema
  and validator declare the executable fields, and unsupported fields are
  rejected before FreeCAD starts.
- Build-time geometry checks: closed profiles must produce a valid face, a
  `cut` must reduce the base volume, and a `common` intersection must not be
  empty. A synthetic FreeCAD regression covers an arbitrary-axis cylinder,
  clamping extrusion, trimmed intersection, cross hole, probes, native reopen
  and STEP readback.
- Partial Z-axis revolution with validated `start_angle_deg` and `sweep_angle_deg`.
- `hex_socket` builds a placed, regular six-flat pocket. FH 7128-04 verifies
  all three 7 mm flat pairs and the 5 mm cut depth in reopened FCStd and STEP.
- Drawing markup recognizes standalone `S` across-flats dimensions in mm
  and preserves calibrated vertices and dimension links for straight, closed
  lightweight polylines.
- Live DWG extraction and automatic views in `markcad trial`, with stage artifacts,
  native reopen assertions and optional GUI builds.
- FH 7128-06 sleeve case with a revolved profile and 15 local probes.
- Optional view geometry with source handles, calibrated local coordinates
  and explicit annotation-to-contour links. Dimension definition points retain
  their original group-code values.
- Root `AGENTS.md` as the single agent entry point, `docs/` for plans,
  contracts, reading rules, case lessons and field tests, and
  `archive/fh8277-01/` for the byte snapshot. The hash manifest stays valid
  because its paths are relative to the archive root.
- Reading rules in `docs/reading-rules.md`: each rule pairs a real drawing
  callout with the MarkCAD field and a concrete misread, covering the
  authority order of displayed text, DWG group-42 measurement and standard
  defaults; scale proof `[drawn, actual]`; section/end-view agreement;
  compound callouts; threads; detail views; apparent gaps and phantom
  features; coverage; backend capability; and stage attribution.
- Field-test record for FH 7128-03/05/06/07 in `docs/field-tests.md`.
  FH 7128-07 ran end to end without code changes: one valid solid, 76 faces,
  19/19 probes on the native shape and the STEP re-import, STEP volume delta
  0.0007416 mm³ against a 2.0 mm³ tolerance and 0.0 mm envelope delta. Its
  remaining cost was reading, not extraction or compilation.
- Backend capability manifest (`.capabilities`) checked by `markcad check`:
  geometry-affecting fields the FreeCAD backend does not execute are rejected
  as `unsupported_feature_field` before FreeCAD starts, naming the feature,
  field and backend support. The report embeds the manifest. This covers the
  FH 7128-05 regression where a design declared `start_angle_deg` and
  `sweep_angle_deg` for a partial revolve, the old check passed, and FreeCAD
  silently produced a closed ring.
- Callout residue diagnostics: each 2D dimension and dimensional-looking text
  reports content the normalized fields do not explain. Pipe-thread
  designations (`G1/2`), depth text (`深10`), non-integer multipliers
  (`1.5×Ø14.8`), dash quantities (`4-Ø6.6`) and unparsed leftovers become a
  `callout_residue` warning keyed to the drawing handle and set the markup
  status to `needs_review`.
- Per-handle 2D coverage ledger in the check report: `used` (referenced by a
  design dimension, reference check or feature evidence), `redundant`,
  `waived` or `unresolved` (unexplained residue). Designs can record explicit
  `waivers` with a source and reason; unreferenced dimensions are visible in
  the ledger instead of disappearing.
- `markcad trial` and a `trial-manifest` schema: one sample manifest drives
  extraction checks, markup reading, design binding, acceptance values and an
  optional FreeCAD build, and attributes the first failure to `extraction`,
  `reading`, `design` or `compilation`. Manifests can pre-register geometry
  tolerances and negative feature/probe assertions; offline mode needs no CAD
  installation.
- FH 8496-02 shell case in `designs/fh-8496-02.design.json`: a 103-feature
  boolean chain builds the cross-section shell (R1500 outer dish, R8/R5.5
  end fillets, R24 back-bottom blend), the independent cavity, the pad with
  three lobes and D lands, and the port, M4, M6, Ø38/Ø42, Ø17 and Ø13 hole
  groups. 52 driving dimensions cite DWG handles, 7 reference checks replay
  the drawing math, and 44 probes pass on the native shape, the reopened
  FCStd and the STEP re-import; recomputing `M4DrillDepth` removes 32.17 mm³.

### Changed

- Trial design failures preserve the underlying schema diagnostic and check report.
- A waiver with a reason now resolves `residue` on a dimension the design also
  cites, so process-state callouts such as `2.7(机加工)抛光后` can drive the
  final geometry and still close the coverage ledger; `waiver_not_needed` is
  reported only for used sources without residue.
- Side-hole measurements run only when the design configures the required
  pair of tools and its diameter parameter.
- Documentation no longer has two competing entry points: the nested
  `CAD重建与设计语言/` entry documents were moved to `docs/` and the case
  snapshot to `archive/fh8277-01/`. README and CONTRIBUTING now point at the
  new locations, and the CI archive check uses the new manifest path.
- `markcad check` validates feature fields against the backend capability
  manifest; the previous silent treatment of unused cylinder fields is
  replaced by explicit `unused_feature_field` warnings.
- FreeCAD expression binding is unit-aware: literals in additive position
  carry the property unit (`PadTopZ - 0.5` binds as `PadTopZ - 0.5 mm`),
  while multiplication factors and divisors stay dimensionless. Cylinder
  fields can mix length parameters with plain numbers without FreeCAD
  raising `Unit mismatch in minus operation`.

### Verified

- The capability lint rejects an FH 7128-05-style partial revolve at
  `features/.../BodyProfile/sweep_angle_deg` and
  `.../start_angle_deg` before any FreeCAD process starts.
- The byte archive still passes `markcad archive-check` after moving
  `archive/fh8277-01/`; all 19 manifest entries match their SHA-256 hashes.

## [0.2.0] - 2026-11-27

### Added

- Part-design contract v2 with dimension roles (`driving`, `reference`,
  `assumption`, `derived`), `count` units, source fields for quantity and
  thread pitch, numeric drawing-text sources and derived expressions.
- Feature operations `revolve` (radial line/arc profile), `serrate` (closed
  tooth envelope) and `thread_cut` (helical 60° nominal thread with optional
  pilot and entry chamfer).
- Declarative detail probes: material/void points, tooth-valley alternation
  and helix periodicity; probes run on the native shape, the saved document
  and the STEP re-import.
- Detailed FH 8277-01 design: 28 driving, 2 reference, 3 derived and 3
  assumption dimensions covering 180 teeth, M38×1, M4×0.7, bottom chamfer
  and top corner radius.
- Validation report detail section for serration/thread parameters and probe
  results; per-field expected tolerances for measurements.

### Changed

- The nominal design now uses contract v2; v1 documents are rejected.
- STEP acceptance compares volume change against the design tolerance plus
  envelope delta (≤0.001 mm) and the shared local probes; the earlier
  boolean symmetric-difference check was removed because it is prohibitively
  slow on 1000-face threaded solids and adds no local-shape information.
- `markcad build` default timeout is 1800 s and timeouts are reported as
  compile errors instead of tracebacks.

### Verified

- Detailed FH 8277-01 build with FreeCAD 1.0: Ø42.700 mm envelope, 83.000 mm
  height, 2×Ø26.50 mm side holes at 90.000°, axes intersection Z=28.500 mm,
  root Ø42.1933 mm, volume 18427.3728 mm³ and 1,099 faces.
- STEP re-import yields one valid solid with 1,099 faces; volume difference
  0.93565 mm³, envelope difference 3.6e-15 mm, and all nine local probes pass
  on both the native result and the re-imported solid.
- Editing the side-hole diameter from 26.5 to 26.6 mm reduces the volume to
  18398.65 mm³; editing the included angle from 90° to 92° recomputes to
  92.000°.
- GUI build reopens from disk with the housing visible
  (`native_reopen.visible: true`, screenshot archived under `build/`).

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
