# Render Preview Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After each render, show a static shaded picture of the output for one parameter set in a Preview pane in the GUI.

**Architecture:** A new Tk-free module `chromascad_preview.py` finds a set's output files, loads per-color meshes (STL, or the 3MF as a fallback), and rasterises them with a pure-Python z-buffer into PPM bytes. The GUI gets a `PreviewPane` widget beside the log. After a render, the widget runs the rasteriser on a background thread and shows the result in a `tk.PhotoImage`.

**Tech Stack:** Python 3.10+ standard library, Tk (`tkinter`/`ttk`), `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-14-render-preview-design.md`

## Global Constraints

- No new dependencies: standard library + Tk only.
- The GUI must never block: mesh loading and rasterising run off the Tk thread, and only the newest result is shown.
- Part colors come from `cs.PALETTE[(color - 1) % len(cs.PALETTE)]`, the same colors the 3MF uses.
- Fixed view only: no rotate, pan, or zoom.
- The merged all-sets 3MF is never previewed.
- Tests use `unittest`. Run them with `python3 -m unittest discover -s tests -v` from the repo root.

## Review Focus

1. **Flat or tiny parts** (a 0-height plate, a single triangle, one part far smaller than the others): there must be no divide-by-zero, and the picture still fits the whole model. Task 2 test `test_flat_part_renders`.
2. **Back-to-back auto-renders:** a slow preview from render N must not overwrite the picture from render N+1. Task 3 test `test_stale_result_is_dropped`.
3. **The pane resized very small** (compact view, or dragging the window narrow): no exception, and the rasteriser is skipped when the area is under 40×40 px. Task 3 test `test_tiny_pane_skips_render`.
4. **Set names with unsafe characters**, and flat (non-subfolder) output: the GUI must find the same files the CLI wrote, by using `cs.plan`, never by rebuilding paths. Task 4 test `test_preview_finds_flat_output_with_odd_set_name`.
5. **Keep STLs off:** the STLs are deleted, so the preview must read the 3MF. Task 1 test `test_falls_back_to_3mf`.

---

### Task 1: Load a set's output meshes

**Files:**
- Create: `chromascad_preview.py`
- Modify: `tests/helpers.py` (add `cube_stl(path: Path, origin: tuple[float, float, float], size: float) -> Path`, writes a 12-triangle binary STL)
- Test: `tests/test_preview.py`

**Interfaces:**
- Consumes: `cs.read_stl(path) -> cs.Mesh`, `cs.SetPlan` (`name, colors, out_dir, threemf, jobs`), `cs.Job` (`color, stl`), `cs.write_3mf` (tests only).
- Produces:
  - `load_parts(plan: cs.SetPlan) -> dict[int, cs.Mesh | None]`: a key for every color `1..plan.colors`. The value is `None` when that color has no geometry. Returns `{}` when neither STLs nor the 3MF exist.
  - `read_3mf_parts(path: Path) -> dict[int, cs.Mesh]`: color → mesh, parsed from mesh objects named `color_N`.

- [ ] **Step 1: Write failing tests** in `tests/test_preview.py` (import `chromascad_preview as pv` after `helpers`). Add a helper `cube_stl(path, x0, size)` that writes a binary STL of an axis-aligned cube using `struct`.
  - `test_reads_stls_per_color`: build a plan with `cs.plan(scad, "openscad", None, {"default": {}}, tmp, True, 3)`, write STLs for colors 1 and 3 only, and assert `set(parts) == {1, 2, 3}`, `parts[2] is None`, and `len(parts[1][1]) == 12`.
  - `test_falls_back_to_3mf`: write the STLs, call `cs.write_3mf(plan.threemf, [(1, stl1), (3, stl3)], "m")`, delete the STLs, and assert the same results as above.
  - `test_nothing_rendered`: plan only, no files → `{}`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_preview -v`. Expected: FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement** `load_parts` and `read_3mf_parts`. Use STLs when any of the plan's job STLs exist; otherwise use the 3MF. Parse the 3MF with `zipfile` and `xml.etree.ElementTree` using the `http://schemas.microsoft.com/3dmanufacturing/core/2015/02` namespace, and take the color from the object `name` attribute `color_<N>`.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "Load a set's output meshes for preview" -- chromascad_preview.py tests/test_preview.py` (after `git add` of both).

### Task 2: Rasterise parts to an image

**Files:**
- Modify: `chromascad_preview.py`
- Test: `tests/test_preview.py`

**Interfaces:**
- Produces:
  - `MAX_TRIANGLES = 60_000`
  - `BACKGROUND = (0xE6, 0xE6, 0xE6)`
  - `@dataclass class Picture: width: int; height: int; ppm: bytes; simplified: bool`
  - `render(parts: dict[int, cs.Mesh | None], hidden: set[int], width: int, height: int, budget: int = MAX_TRIANGLES) -> Picture`
  - `simplify(mesh: cs.Mesh, budget: int) -> cs.Mesh`
  - `pixel(pic: Picture, x: int, y: int) -> tuple[int, int, int]` (helper for tests and debugging)

- [ ] **Step 1: Write failing tests:**
  - `test_picture_size_and_format`: `render({1: cube}, set(), 120, 80)` gives `ppm.startswith(b"P6\n120 80\n255\n")` and `len(ppm) == header + 120*80*3`.
  - `test_part_uses_palette_hue`: the center pixel isn't `BACKGROUND`, and its dominant channel matches `cs.PALETTE[0]` (red) for color 1 and `PALETTE[1]` (blue) for color 2.
  - `test_hidden_part_is_not_drawn`: hiding the only part gives all pixels `== BACKGROUND`.
  - `test_empty_parts_draw_background`: `render({1: None}, set(), 50, 50)` gives all pixels background.
  - `test_flat_part_renders`: a single triangle at z=0, plus a 0.01 mm-tall box next to a 100 mm cube, renders without exception and with some non-background pixels.
  - `test_simplify_respects_budget`: a 20k-triangle mesh (a subdivided grid) simplified with `budget=2000` gives `≤ 2000` faces, and `render(..., budget=2000).simplified is True`.
  - `test_nearer_part_wins`: two cubes along the view direction; the center pixel takes the nearer cube's hue (the z-buffer works).
- [ ] **Step 2: Run** `python3 -m unittest tests.test_preview -v`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
  - Camera: orthographic, looking from front-right above. Rotate the model −45° about Z, then tilt 35° about X, so +Z points up on screen and the front-right corner faces the viewer.
  - Fit the projected bounding box of the *visible* parts into the image with a 6% margin, centered. Guard the scale against a 0 extent.
  - Shading: per face, `k = 0.35 + 0.65 * max(0, n · L)` with `L` = normalised `(−0.4, −0.6, 1)` in view space. Use `abs` of the dot product with the view axis for back-face lighting, so open or flipped meshes still show. Pixel = palette RGB × k.
  - Rasteriser: z-buffer, bounding-box + edge-function fill per triangle. Write the output as `bytearray` P6.
  - If the total visible faces exceed `budget`, apply `simplify` to each part, with a budget proportional to its share of the faces, and set `simplified=True`.
  - `simplify`: vertex clustering on a uniform grid sized from the mesh bounds so that ≈ budget/2 cells are occupied. Merge vertices per cell (mean), drop degenerate and duplicate faces, and double the cell size until under budget.
- [ ] **Step 4: Run** the same command. Expected: PASS. Also time a 60k-triangle `render` at 480×360 and note it in the commit message (expect a few seconds or less).
- [ ] **Step 5: Commit** `"Rasterise preview parts to an image"`.

### Task 3: `PreviewPane` widget

**Files:**
- Modify: `chromascad_gui.py` (new class `PreviewPane(ttk.Frame)` above `class App`)
- Test: `tests/test_gui.py` (new `PreviewPaneTests(GuiCase)`; these need no OpenSCAD: write STLs with `helpers.cube_stl`)

**Interfaces:**
- Consumes: `pv.load_parts`, `pv.render`, `pv.Picture`, `cs.PALETTE`.
- Produces (used by Task 4):
  - `PreviewPane(master, root: tk.Misc)`
  - `.show(plans: list[cs.SetPlan]) -> None`: a new render's result. The set picker lists `[p.name for p in plans]`, keeps the current selection by name if it is still there (otherwise the first), and hides the picker when `len(plans) == 1`. Clears the stale label.
  - `.mark_stale() -> None`: keeps the picture and shows "from previous render".
  - `.clear() -> None`: shows "Nothing rendered yet." with no picker or swatches.
  - Attributes for tests: `.picture: pv.Picture | None`, `.set_names: list[str]`, `.hidden: set[int]`, `.note_var: tk.StringVar`, `.generation: int`.

- [ ] **Step 1: Write failing tests:**
  - `test_show_draws_a_picture`: after `show([plan])`, wait for `pane.picture is not None`, then check that `pane.picture.width` matches the canvas width.
  - `test_nothing_rendered_message`: `show([plan_with_no_files])` sets `note_var` to `"Nothing rendered yet."`.
  - `test_picker_lists_rendered_sets_and_keeps_choice`: show sets a and b, select b, show a, b, c; b is still selected.
  - `test_swatch_click_hides_part`: generate a click on swatch 1; then `1 in pane.hidden`, and the redrawn picture has no red-dominant pixels.
  - `test_empty_color_swatch_is_crossed_out_and_inert`: when color 2 is `None`, clicking it leaves `hidden` unchanged.
  - `test_stale_result_is_dropped`: patch `pv.render` to sleep 0.3 s on the first call, then call `show` twice quickly. Assert the final `picture` comes from the second call (the second call's parts), using `generation`.
  - `test_tiny_pane_skips_render`: configure the canvas to 20×20 with `show`; no exception, and `pv.render` is not called.
  - `test_mark_stale_and_clear`: check the note text for each.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_gui -v -k Preview`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - Layout from top to bottom: a header row (a `ttk.Combobox` set picker, read-only, plus the note label in `DIM`), a `tk.Canvas` that expands, and a swatch row with one 14 px square `tk.Canvas` per color: filled when shown, outline only when hidden, grey with an ✕ when empty.
  - Loaded parts are cached per set name for the current `show`, so swatch toggles and resizes don't re-read files.
  - Background work: a `threading.Thread` runs `load_parts` and `render`. It bumps `generation` and posts `(generation, picture)` to a `queue.Queue`, which is drained with `root.after(50, …)`. Results whose generation isn't the latest are discarded.
  - Resizes go through `<Configure>` with a 200 ms debounce. Below 40×40 px, nothing is drawn.
  - Set the note to "simplified" when `picture.simplified`, and append " · from previous render" when stale.
- [ ] **Step 4: Run** the same command. Expected: PASS. Then run the full suite: `python3 -m unittest discover -s tests -v`.
- [ ] **Step 5: Commit** `"Add preview pane widget"`.

### Task 4: Wire the preview into the App

**Files:**
- Modify: `chromascad_gui.py` (`build_ui`, `render`, `finish`, `open_model`, `set_compact`)
- Modify: `README.md` ("Using the GUI": a short **Preview** paragraph, plus one line in the compact-view paragraph)
- Test: `tests/test_gui.py`

**Interfaces:**
- Consumes: `PreviewPane.show / mark_stale / clear`, `cs.plan`, `cs.load_param_sets`.
- Produces: `App.preview: PreviewPane`, `App.last_plans: list[cs.SetPlan]`.

- [ ] **Step 1: Write failing tests** (`@needs_openscad` unless noted):
  - `test_preview_after_render`: a two-set `THREE_COLORS` model; render, then wait for `app.preview.picture`; `set_names == ["small", "large"]`, and there are 3 swatches.
  - `test_failed_render_marks_preview_stale`: render OK, then swap in `FAILING_COLOR_2` and render again; the note contains "from previous render" and the picture is still there.
  - `test_opening_another_model_clears_preview` (no OpenSCAD: call `app.preview.show` with a fake plan, then `open_model`): note is "Nothing rendered yet.".
  - `test_preview_finds_flat_output_with_odd_set_name`: set named `a/b`, with Per-set subfolders off; the preview shows a picture.
  - `test_preview_without_kept_stls`: with Keep STLs off, the preview still draws (it reads the 3MF).
  - `test_compact_view_keeps_preview`: after `set_compact(True)`, `app.preview.winfo_manager()` is not empty.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_gui -v`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
  - In `build_ui`, replace the log frame's direct pack with a horizontal `ttk.PanedWindow` holding the log (weight 3) and `self.preview` (weight 2). Keep it out of `full_only`, so compact view keeps it.
  - In `render()`, after `build_args` succeeds, set `self.last_plans = cs.plan(model, "openscad", json_path, chosen_sets, out_root, subfolders, None)`, built from the same choices as `build_args`. Catch `cs.ChromaError` and set `[]`.
  - In `finish()`: if the render wasn't cancelled and the code is 0, call `self.preview.show(self.last_plans)`; otherwise call `self.preview.mark_stale()`.
  - In `open_model`, call `self.preview.clear()`.
  - README: describe what the pane shows, the palette colors, clicking a swatch to hide a part, the set picker, and that it's a fixed view.
- [ ] **Step 4: Run** the full suite, `python3 -m unittest discover -s tests -v`. Expected: all pass (OpenSCAD tests skip if it isn't installed). Then launch `python3 chromascad_gui.py examples/demo.scad`, render, and check that the preview shows the badge in three colors and that clicking a swatch hides a part.
- [ ] **Step 5: Commit** `"Show a preview of the rendered output in the GUI"`.
