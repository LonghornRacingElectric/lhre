# Track Maker — Track Library

A Vinext / React course editor, shared Cloudflare D1 library, and permanent `/?track=<uuid>` links. Shared links always open in view mode. Editing must be selected explicitly; Save updates the record and Save as new creates a different ID. Updates require the loaded revision, preventing silent lost updates.

## Develop

Install with the Sites installation helper, then `npm run dev`. Schema is `db/schema.ts`; Drizzle migrations are under `drizzle/`. Apply local migrations using the starter README commands. Local test data stays in `.wrangler/state` and is never part of deployments. Use the Sites build and source packaging helpers to publish.

## Lot assets and calibration

The three approved image views are in `public/lots/`; no UI can add a lot. The source images retain their attribution footer. Image sizes, map-content height, explicit landmark sets, and crop transforms are in `lib/lots.ts`. Do not use image footer pixels as map coordinates.

Scale: original screenshot `../outputs/pickle-imagery/captures/r-1c0.jpg` has a labeled 20 ft bar, whose tick centers are x=322 and x=417. 95 px / 6.096 m = 15.584 px/m. The aligned exports use a rigid rotation at scale 1.0, so this distance scale transfers to all three images. Approximate one-pixel reading uncertainty and underlying aerial/map accuracy apply. This is map-calibrated, not surveyed. Current physical striping is not verified. Existing saved tracks preserve their own scale.

Landmarks are individually named painted line endpoints / T intersections. They form an initial annotated set, not guaranteed exhaustive coverage. Coordinates are approximate visual annotations and should receive a full-resolution review before use on site. The combined view translates left coordinates by (0,68) and right coordinates by (1825,84), from the supplied crop metadata. Future changes should refine these code-owned data, preserving stable IDs. Do not replace them with a synthetic uniform grid.

## Editor controls

Left, Center, Right chooses cursor anchor. Default gate width is 11.5 ft (3.5052 m); the feet input converts to meters before applying the pixel scale. Existing saved cone coordinates remain unchanged. New gates are perpendicular to the previous anchor-to-cursor segment. Arrow keys / W / D rotate, Shift gives 1 degree steps. Snap moves a cone to a nearby landmark while translating the gate to preserve width; both cones can snap when the span agrees within one native pixel. Cyan rings retain per-cone landmark IDs. Free dragging clears the moved cone's reference; snapped dragging changes it. Stop drawing enables direct cone editing. Selected gates can rotate and be deleted. Undo/redo cover gate geometry; notes and title remain independently editable. Escape stops drawing.

## Verification

`node --experimental-strip-types lib/geometry.test.mjs`: anchor invariance, rotation, fixed width, single/double snapping.
`npx tsc --noEmit`; Sites production build.
Browser checks: create, draw, stop, drag, undo/redo, save, reload exact URL in view mode, edit, save as a separate track, reference selection, loop persistence, mobile and desktop layouts. API checks: persisted read/update, revision conflict 409, invalid empty-course 400. These used the local database, not production.

## Preview, outline, and navigation revision

Thumbnails use thin 1px boundary paths and separate cone dots, fitted to course extents. Lot and track thumbnails open a separate zoomable image viewer; the rest of a lot row opens its track list, which always has Create Track. Track row text opens the saved view. Straight/Curved is stored in the device browser as `drive-day-outline` and applied to every outline renderer, including thumbnails, reference overlays, and enlarged previews. Storage events synchronize open tabs on the same origin. Curved paths interpolate every cone with limited cubic handles; this is a display preference and never changes cone coordinates.

The loop checkbox has been removed. Both start cones are snap targets even when landmark snapping is off. Placing the final gate on the start gate closes the course and stops drawing. Final points carry `start:left` / `start:right` node links; moving or rotating the first gate propagates linked positions. Old checkbox-based closed tracks normalize into an explicit linked closing gate on load, preserving their geometry. A loop's repeated finish gate is excluded from physical gate/cone counts.

Main maps and picture previews support button, wheel, and pinch zoom; wheel zoom preserves the cursor's map position. Read-only maps and pictures support drag panning; editor maps use Alt-drag or middle-drag so cone editing remains direct. Main map keyboard + / - zooms and 0 fits. Reference colors use purple/gold/pink/lime/blue, reserving cyan for snapping.

## Cross-lot references

Reference source can be filtered by Both Lots, Left Lot, Right Lot, or all usable lots. Shared image crop origins are declared in lib/references.ts: Left=(0,68), Right=(1825,84), Both=(0,0). No scale conversion is applied: the three source images retain identical native pixels per meter. References are projected before display and clipped to map content (excluding attribution). Unrelated non-overlapping single-lot courses are not listed as usable.

Overlay is visual only. Place copies projected visible gates/slalom cones into the editor; nonempty drawings offer Replace drawing or Add to drawing. Both are geometry-undoable and require Save Track to persist. Source names, notes, records, and IDs are not overwritten. The destination's current title/notes are retained. A gate straddling a crop edge keeps its real second cone coordinate outside the visible crop; rendering clips that cone, and validation requires at least one cone of each stored gate inside the destination. Completely outside gates are omitted. breakBefore records omitted sections, preventing false connections when a course exits and re-enters a single-lot view. Appended sections are separate and imported start aliases cannot attach to the destination start. Slalom side flags and source gate geometry are preserved. Tests: node --experimental-strip-types lib/references.test.mjs.

## Zoom focal point

Pinch gestures capture an image-space anchor when the second touch starts and preserve it at the moving finger midpoint. Shared helpers in lib/zoom.ts also support cursor-focused wheel zoom. Virtual viewport gutters allow the same behavior when the fitted map is shorter or narrower than the visible area, preventing scroll clamping from forcing zoom toward the center. Fit restores the existing centered-X, top-inset view. Regression checks: node --experimental-strip-types lib/zoom.test.mjs.

Sidebar revision: Slalom uses the same switch style as Snap grid, directly below it; each feature group has a gray divider. Independent movement is now a live Shift-drag modifier, not a persistent sidebar option. Stopping drawing displays a canvas editing hint until the next cone interaction; reopening editing also shows it.

## Formula SAE course rules

The [course-design reference](docs/rules/track-design-reference.md) summarizes the 2027 V1 acceleration, skidpad, autocross, and endurance layout rules, with section/page references. The [complete official PDF](docs/rules/FSAE_Rules_2027_V1.pdf) and download provenance (`docs/rules/source.json`) are saved alongside it.

## Track length and skidpad preset

The editor header and Full view show estimated total length in meters (the header also shows feet). Length follows a sampled smooth gate-center path, respects closed loops, and sums disconnected sections without joining them. It remains a map estimate, rather than a surveyed racing line.

Below Reference Tracks, Paste skidpad starts full-size placement. Click the map to place it; W / D rotate the preview, Shift gives 1 degree steps, and Escape cancels. Drag the center handle to move the complete layout; select it and use the orientation buttons or W / D to rotate. Dimensions are rigid and the map boundary is enforced. Undo/redo, saved tracks, references, thumbnails, Full view, and image export retain the preset.

The 2027 V1 D.10.1 preset has 18.25 m center spacing, 15.25 / 21.25 m inner/outer diameters, 16 inner and 13 outer cones per circle, crossover openings, 3 m entry/exit gates, and chalk-line guides. Entry/exit gates are placed 13 m from the crossover (an implementation choice, not a prescribed rule dimension). It uses 62 physical cones. Its length contribution is four centerline laps plus the two 13 m entry/exit legs: approximately 255.3 m. Physical course approval still requires the site, scale, chalk marking, and current event instructions to be checked.

Geometry verification: `node --experimental-strip-types lib/skidpad.test.mjs`, plus the existing geometry, references, and zoom suites. Local browser verification covers paste, movement, rotation, undo/redo, save/reload, Full view, and mobile/desktop sizing. Local-only test tracks are not deployed.

## Autocross and Endurance presets

The top Autocross / Endurance buttons select the Formula SAE 2027 V1 D.11.1 / D.12.2 defaults. Presets set new-gate minimum width (3.5 / 4.5 m), slalom spacing range (7.62–12.19 / 9–15 m), and the initial turn-diameter guide (23 / 30 m). Constant-turn ranges are 23–45 / 30–54 m; hairpin outside diameter is at least 9 m. The rules panel lists maximum straights for wide-turn ends (45 / 61 m) or hairpin ends (60 / 77 m), with a saved end-turn selection. Speed targets, autocross run-length targets, and passing-zone requirements are intentionally excluded from the presets.

Switching presets changes tool defaults and rechecks existing geometry without resizing it. Gate-width and slalom checks report measurable issues. Approximate straight-run checks combine gate-center segments within a 5-degree directional tolerance; the selected end-turn type applies to that check. Constant-turn and hairpin violations are estimated automatically from sustained circular gate-center arcs. A stable fit needs at least four gates, consistent curvature, and gate cross-sections aligned with the fitted radial direction. Sparse corners and changing-radius bends are not classified as constant turns. Physical clear width and site exceptions still require review.

Slalom creates a straight row of 3–12 cones with alternating passing sides. Spacing, cone count, and first passing side are editable. Preview with W / D rotation, then click to place the full row. Row placement ignores landmark snapping. Drag any row cone to translate the whole row, or select it and use W / D / orientation buttons to rotate; spacing is retained. Apply to selected slalom updates a saved row with the displayed measurements. Delete removes a row and Undo/Redo restores it. Legacy individual slalom cones still load and are checked. Appended references get fresh row IDs so editing one copy cannot move another.

Endurance displays `ceil(22000 / estimated lap length)` for a single closed circuit, alongside exact fractional laps and resulting whole-lap distance. Open, disconnected, or skidpad-containing courses do not produce a misleading lap count. Full view includes the lap result. Event mode and straight-end selection are stored with each track; the additive migration leaves existing records in free-draw mode.

Validation: `node --experimental-strip-types lib/event-rules.test.mjs` covers preset values, widths, straight limits, slalom limits/alignment, rotation and translation, copied-row isolation, and 22 km rounding. Existing geometry, reference, skidpad, and zoom tests also pass. Local browser/API checks cover preset switching, typed decimal measurements, slalom creation/updates/movement/rotation, save/reload, guide defaults, and open/closed Endurance lap readouts.

## Automatic violation flags and rule breaker

Normal drawing no longer displays white live distance labels or manual turn-guide annotations. Violations show numbered carmine flags at the affected geometry; click a flag or the toolbar flag count for its measured value and applicable limit. Sidebar rules list violations rather than always-on pass summaries. Markers work in edit and saved view, and do not interfere with map panning. Flags update after edits and Undo/Redo. The main header and lap readout retain their layout.

`lib/rule-violations.ts` checks gate widths, whole straight runs, circular-turn minimum/maximum diameters, hairpin outside diameter, and slalom minimum/maximum gaps, alignment, and lane width. Endurance additionally flags an unclosed circuit. Hairpin outside diameter includes the lane width. Turn fits require four or more gates, consistent fitted radii/centers and radial gate cross-sections; they deliberately avoid labeling every polygon corner or decreasing-radius feature as a circular turn. These are map-based estimates. Previously excluded speed, autocross run-length, and passing-zone rules remain excluded.

The user-requested saved track **rule breaker** is generated from `lib/rule-breaker.ts`. It has separate illustrative features: an 82 m straight, one 2 m gate, a 12 m constant turn, a 60 m constant turn, an 8 m outside-diameter hairpin, and a bent 2 m-wide slalom with 4.12 m / 16.03 m gaps. It produces nine Autocross flags, with no demo-specific behavior in the checker. Its notes identify it as intentionally invalid and unsuitable for driving.

Verification: `node --experimental-strip-types lib/rule-violations.test.mjs` covers all nine violations, valid arcs/hairpins, rectangle rejection, rotation/translation, clearing flags after fixes, and preserving section breaks during deletion. Browser checks cover saved-view marker clicks, the flag list, editing/Undo, desktop and mobile displays, and absence of the old measurement labels.
