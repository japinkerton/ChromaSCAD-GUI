# Render preview — design

## Intent
After a render, show a quick still picture of what was produced inside the GUI, so the
user can check the output before opening the 3MF/STLs in a slicer. It is for the
save → glance → fix loop (often with auto-render on, in compact view beside OpenSCAD).

## Goals
- A static, shaded image of the rendered output for one parameter set, every color drawn.
- Shows the *output files* (the per-color split), not the model as OpenSCAD sees it, so
  split mistakes (missing cuts, cutters exported as solids) are visible.
- Colors match the palette ChromaSCAD already writes into the 3MF (`cs.PALETTE`).

## Non-goals
- No rotate, pan, or zoom. Fixed view only.
- No preview of the merged all-sets 3MF.
- No use of the model's own `color()` values.

## Anti-goals
- No new dependencies: plain Python + Tk only.
- Must never block or slow the GUI; drawing runs off the UI thread.

## Approaches considered
- **A. Draw the output STLs ourselves (chosen).** Reads the files the render produced and
  draws them in Tk. Checks real output, nothing to install. Trade-off: palette colors.
- B. OpenSCAD PNG export of the model. Real colors, but an extra render per set and it
  shows the model rather than the split output, which OpenSCAD already shows.
- C. OpenSCAD PNG of the output STLs via a temporary import file. Checks output but slower
  and more moving parts for about the same picture as A.

## Design (as agreed)
- **Placement:** Preview pane beside the log, under progress/status. Also present (smaller)
  in compact view, beside the short log.
- **When it updates:** after every finished render (manual or auto) for the set selected
  in the picker. Failed/cancelled render: keep the last picture, labelled
  "from previous render". Opening a different model clears it.
- **Source:** the set's per-color STLs; if absent (Keep STLs off), the set's 3MF. If
  neither exists: "Nothing rendered yet."
- **Set picker:** dropdown listing only the sets that were rendered (hidden for models
  without parameter sets).
- **Color swatches:** one per color under the image, in palette colors. Click toggles that
  part's visibility and redraws. Empty colors show a crossed-out swatch.
- **View:** fixed 3/4 view (from above, front-right), fitted to the pane, simple
  directional shading.
- **Large meshes:** drawn in the background; above a triangle budget, a simplified mesh is
  drawn and a small "simplified" note is shown.

## Left to the builder
- Rasterising approach (canvas polygons vs. rendering to a `PhotoImage`), triangle budget,
  and simplification method.
- How the GUI learns output paths (e.g. reuse `cs.plan` / `cs.safe_names`) and how it reads
  meshes from a 3MF.
- Exact sizes, padding, and the camera angle within "3/4 from above".
