# Main Window Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rearrange ChromaSCAD's main window into the "Preview first" layout: toolbar on top, file tree left, preview in the middle, sets and a collapsed Output section on the right, a status bar with a slide-up log at the bottom.

**Architecture:** All changes are in `chromascad_gui.py`. `PreviewPane` loses its set picker and is told which set to show by the App. `App.build_ui` is rewritten into small builders (toolbar, sidebar, right panel, status bar, log drawer). Behavior code (render, poll, editor integration, options to CLI flags) is unchanged except where a widget it touched moved or merged.

**Tech Stack:** Python 3, Tk/ttk, unittest.

**Spec:** `docs/superpowers/specs/2026-12-18-window-redesign-design.md`

## Global Constraints

- No new dependencies: plain Python + Tk.
- Every menu item, shortcut (⌘O, ⌘R, ⌘., Esc, ⌘E, ⌘\\), saved option and remembered size/state stays working.
- Must fit at the minimum window size 860×560 (full) and 420×220 (compact) with nothing cut off.
- Run tests with `python3 -m unittest discover -s tests` from the repo root (the module form can't import `helpers`). The full suite takes about 30 s.
- Existing behavior tests (status text, log content, args, auto-render, editor prompts) must keep passing; tests that name removed widgets are updated as each task says.

## Review Focus

1. Many parameter sets (20+): the right panel's list must scroll (wheel too, on macOS and Windows) and never push the Output section or the window wider/taller.
2. A long model name or folder path must not widen the toolbar past the window; it elides instead.
3. Clicking a set that wasn't in the last render, before any render, and after switching models: the preview says so and never shows another set's picture under that name.
4. Render ⇄ Cancel: ⌘R during a render does nothing, the button never reads Cancel after the render ends (success, failure, cancel, failure to start).
5. Compact view round trips with the log open and the Output section open, and restores both.

---

### Task 1: PreviewPane shows the set it is told to

**Files:**
- Modify: `chromascad_gui.py` (`PreviewPane`)
- Test: `tests/test_gui.py` (`PreviewPaneTests`)

**Interfaces:**
- Produces:
  - `PreviewPane.current: str` — the set being shown ("" when none).
  - `PreviewPane.select(name: str) -> None` — show that set; if it isn't in the last render's plans, clear the canvas and set `note_var` to `PreviewPane.NOT_RENDERED`.
  - `PreviewPane.NOT_RENDERED = "This set hasn't been rendered yet."`
  - `PreviewPane.show(plans, since)` keeps `current` when it is among the new plans, else picks the first plan's name; as before otherwise.
  - The `picker` Combobox and its header row's left side are removed; `note_var` stays, right-aligned above the canvas.

- [ ] **Step 1: Replace `test_picker_lists_rendered_sets_and_keeps_choice` with these tests**

```python
def test_select_keeps_choice_across_renders(self):
    self.pane.show(self.plans(("a", "b")))
    self.settled()
    self.assertEqual(self.pane.current, "a")
    self.pane.select("b")
    self.settled()
    self.pane.show(self.plans(("a", "b", "c")))
    self.settled()
    self.assertEqual(self.pane.current, "b")
    self.assertIsNotNone(self.pane.picture)
    self.pane.show(self.plans(("a",)))
    self.settled()
    self.assertEqual(self.pane.current, "a")

def test_selecting_an_unrendered_set_says_so(self):
    self.pane.show(self.plans(("a",)))
    self.settled()
    self.pane.select("zzz")
    self.settled()
    self.assertEqual(self.pane.current, "zzz")
    self.assertIsNone(self.pane.picture)
    self.assertEqual(self.pane.canvas.find_all(), ())
    self.assertEqual(self.pane.note_var.get(), g.PreviewPane.NOT_RENDERED)

def test_select_before_any_render(self):
    self.pane.select("a")
    self.settled()
    self.assertEqual(self.pane.note_var.get(), g.PreviewPane.NOT_RENDERED)
```

Also change any other test in the file that reads `pane.picker` / `preview.picker` to use `current` / `select`.

- [ ] **Step 2: Run** `python3 -m unittest discover -s tests -p test_gui.py`
Expected: the three new tests FAIL (`AttributeError: ... 'current'` / `'select'`).

- [ ] **Step 3: Implement** in `PreviewPane`: remove the picker; `current` replaces `picker.get()` everywhere (`redraw`, `toggle`); `clear()` sets `current = ""`; `select()` bumps nothing itself but calls `redraw()`, and `redraw()` handles a `current` not in `plans` by clearing the canvas, `picture`/`image` to None, `shown_generation = generation`, and setting `note_var` to `NOT_RENDERED` (only when `current` is non-empty; empty `current` keeps `NOTHING`). Swatches are cleared for an unrendered set (`build_swatches({})`).

- [ ] **Step 4: Run** `python3 -m unittest discover -s tests -p test_gui.py`
Expected: PASS (the App still builds because nothing in App reads `picker`; if something does, point it at `current`).

- [ ] **Step 5: Commit** `git commit -am "Preview: show the set the window picks, no picker"`

---

### Task 2: The new layout

**Files:**
- Modify: `chromascad_gui.py` (`App.build_ui` split into builders, `reload_model` rows, `render`/`finish`/`open_model` button handling, new helpers)
- Test: `tests/test_gui.py`

**Interfaces:**
- Consumes: Task 1's `PreviewPane.select`, `PreviewPane.current`.
- Produces (attributes later tasks and tests rely on):
  - `toolbar`, `statusbar`, `right_panel`, `body` (ttk.Frame each).
  - `render_btn` (the only Render/Cancel button; `cancel_btn` is removed), `customize_btn`, `reveal_btn`, `view_btn`, `log_btn`, `progress`, `status_label`, `sets_frame` (the scrolling list's inner frame), `out_label`, `merge_chk`, `keep_stl_chk`, `all_btn`, `none_btn` — same meaning as today.
  - `App.render_label() -> str`: `"Render"` with no `.json` or nothing ticked; `"Render 1 set"`; `"Render N sets"`; each followed by `f"   {MOD_LABEL}R"`. While running: `f"Cancel   {MOD_LABEL}."`.
  - `App.primary_action() -> None`: `cancel()` when running, else `render()`. `render_btn` calls it.
  - `App.output_summary() -> str`: folder part `"Next to model"` when `out_var` is empty, else `Path(out).name`; then `" · "`; then `"One 3MF with all sets"` when `merging`, else `"3MF per set"` when `threemf_var`, else `"STLs only"`.
  - `App.output_open: tk.BooleanVar`; `App.toggle_output() -> None` packs/forgets `output_body` and flips the header text between `"▸ Output"` and `"▾ Output"`. Saved as `state["options"]["output_open"]` (default False).
  - `App.set_rows: dict[str, ttk.Label]` — set name → its name label. `App.preview_set(name: str) -> None` calls `preview.select(name)` and makes that label bold, the others normal. After `preview.show(...)` in `finish`, the bold row follows `preview.current`.

Layout (pack order matters: bars before the body so the body gives up space):
- `toolbar` (top, fill x, padding ~(12, 8)): left a frame with `title_var` (bold, `width=1` so it elides) over `path_var` (DIM, `width=1`), fill x expand; right, from the right: `render_btn` (`default="active"`), `customize_btn`, the Auto-render Checkbutton. A ttk.Separator under it.
- `statusbar` (bottom, fill x, padding ~(10, 4)): left `status_label` (fill x expand, `width=1`); right, from the right: `view_btn` ("Compact view" / "Full view"), `log_btn` ("Log ▴"), `reveal_btn`; `progress` (length ~140) packed just left of `reveal_btn` only while running. A ttk.Separator above it.
- `body` (fill both expand): `right_panel` packed side right with a fixed width of 280 (`pack_propagate(False)` on a frame of that width, height follows the body); then the existing horizontal `panes` (sidebar + preview) fill both.
- `right_panel`: header row "Parameter sets" (bold) + `params_var` (DIM) + All / None (small buttons, keep `all_btn`/`none_btn`); a scrolling list (Canvas + inner `sets_frame` + vertical Scrollbar shown only when needed; mouse wheel bound while the pointer is over it, using the same wheel handling as `chromascad_editor.py`); a ttk.Separator; the Output header button (`"▸ Output"`), `output_summary_var` label (DIM, wraplength 250), and `output_body` holding today's option widgets re-laid in one column: Output folder line (`out_label` + Choose… + Next to model), then one checkbox per line (3MF per set, One 3MF with all sets, Keep STLs, Per-set subfolders, Verbose), then Jobs + spinbox + "(0 = all cores)".
- Set rows in `reload_model`: one row per set: Checkbutton with no text (the include tick), the name Label (fill x expand), the count Label (DIM, or ERR for a bad count) on the right. `<Button-1>` on the name and count labels calls `preview_set(name)`; cursor `hand2`. Errors from loading the sets still show as a wrapped ERR label (wraplength 250).
- `render_label()` refreshes on: set tick changes (trace on each BooleanVar), `reload_model`, `render` start and `finish`. `output_summary()` refreshes on writes to `out_var`, `threemf_var`, `merge_var`, and after `reload_model` (has_json changes `merging`).
- `render()` start: `render_btn` text Cancel (state normal), pack `progress`. `finish()`: text from `render_label()`, forget `progress`. A failure to start the process leaves the button as Render.
- `open_model`: enables `render_btn`, `reveal_btn`, `customize_btn` as today; if `preview.current` isn't a set of the new model, `preview_set` the first set (or nothing with no `.json`).
- The old Options/Parameter sets LabelFrames, action row, progress row and `cancel_btn` are deleted. `place_sash` keeps sash 0 (sidebar width), default 240.

- [ ] **Step 1: Write the failing tests** (new class `LayoutTests(GuiCase)` in `tests/test_gui.py`; use the `model()` helper with `sets=` as other tests do)

```python
def test_render_button_counts_ticked_sets(self):
    self.open(self.model(THREE_COLORS, sets={"a": {}, "b": {}, "c": {}}))
    self.assertTrue(self.app.render_btn.cget("text").startswith("Render 3 sets"))
    self.app.set_vars["b"].set(False)
    self.assertTrue(self.app.render_btn.cget("text").startswith("Render 2 sets"))
    self.app.set_vars["c"].set(False)
    self.assertTrue(self.app.render_btn.cget("text").startswith("Render 1 set"))

def test_render_button_without_json(self):
    self.open(self.model(THREE_COLORS))
    self.assertEqual(self.app.render_btn.cget("text"), f"Render   {g.MOD_LABEL}R")

def test_output_summary(self):
    self.open(self.model(THREE_COLORS, sets={"a": {}}))
    a = self.app
    a.out_var.set(""); a.threemf_var.set(True); a.merge_var.set(False)
    self.assertEqual(a.output_summary(), "Next to model · 3MF per set")
    a.merge_var.set(True)
    self.assertEqual(a.output_summary(), "Next to model · One 3MF with all sets")
    a.merge_var.set(False); a.threemf_var.set(False)
    self.assertEqual(a.output_summary(), "Next to model · STLs only")
    a.threemf_var.set(True); a.out_var.set(str(self.tmp / "renders"))
    self.assertEqual(a.output_summary(), "renders · 3MF per set")
    self.assertEqual(a.output_summary_var.get(), "renders · 3MF per set")

def test_output_section_opens_and_is_remembered(self):
    scad = self.model(THREE_COLORS)
    self.open(scad)
    self.root.deiconify(); self.pump(0.2)
    self.assertFalse(self.app.keep_stl_chk.winfo_ismapped())
    self.app.toggle_output(); self.pump(0.2)
    self.assertTrue(self.app.keep_stl_chk.winfo_ismapped())
    self.reopen(scad)
    self.assertTrue(self.app.output_open.get())

def test_clicking_a_set_previews_it(self):
    self.open(self.model(THREE_COLORS, sets={"a": {}, "b": {}}))
    self.app.set_rows["b"].event_generate("<Button-1>")
    self.pump(0.1)
    self.assertEqual(self.app.preview.current, "b")
    self.assertEqual(self.app.preview.note_var.get(), g.PreviewPane.NOT_RENDERED)
    self.assertTrue(self.app.set_vars["a"].get() and self.app.set_vars["b"].get())  # ticks untouched

def test_everything_fits_at_minimum_size(self):
    names = {f"Set number {i}": {} for i in range(25)}
    self.open(self.model(THREE_COLORS, sets=names))
    self.app.title_var.set("a model with a very long name indeed " * 3)
    self.root.deiconify()
    self.root.geometry("860x560"); self.app.toggle_output(); self.pump(0.3)
    for frame in (self.app.toolbar, self.app.statusbar):
        self.assertLessEqual(frame.winfo_reqwidth(), frame.winfo_width(), frame)
    self.assertLessEqual(self.root.winfo_reqheight(), 560)
    self.assertLessEqual(self.root.winfo_reqwidth(), 860)
```

Add to `RenderTests.test_cancel` (it needs OpenSCAD, like its neighbours): while running, `self.assertTrue(self.app.render_btn.cget("text").startswith("Cancel"))`; cancel by `self.app.primary_action()` instead of `cancel()`; after it ends, `self.assertTrue(self.app.render_btn.cget("text").startswith("Render"))` and `self.assertFalse(self.app.progress.winfo_ismapped())`.

In `ViewTests.test_compact_view_round_trip_and_restore`, replace the `cancel_btn` assertion with `self.assertFalse(self.app.customize_btn.winfo_ismapped())` (it passes once Task 3 lands; until then mark nothing — Task 3 rewrites compact view, so run this test there).

- [ ] **Step 2: Run** `python3 -m unittest discover -s tests -p test_gui.py`
Expected: the new LayoutTests FAIL (missing attributes / old text).

- [ ] **Step 3: Implement the layout and helpers** as described above. Compact view (`set_compact`) must keep working well enough not to crash: until Task 3, make it forget/restore `left_pane` and `right_panel` and drop the old `layouts` bookkeeping.

- [ ] **Step 4: Run** `python3 -m unittest discover -s tests`
Expected: all PASS except, at most, `test_compact_view_round_trip_and_restore` (fixed in Task 3). Note any other failure and fix it here.

- [ ] **Step 5: Commit** `git commit -am "Main window: toolbar, set panel with Output section, status bar"`

---

### Task 3: Log drawer, compact view, README

**Files:**
- Modify: `chromascad_gui.py` (log drawer, `set_compact`, `remember_geometry`, `finish`, `quit`, `__init__`)
- Modify: `README.md`
- Test: `tests/test_gui.py`

**Interfaces:**
- Consumes: Task 2's `body`, `statusbar`, `log_btn`, `view_btn`, `right_panel`, `customize_btn`, `output_open`.
- Produces:
  - `App.vpanes`: a vertical ttk.PanedWindow packed where `body` was, holding `body` (weight 1) and, when open, `log_frame` (the existing `log_text` + scrollbar, height 10 lines).
  - `App.log_open: bool`; `App.set_log(open_: bool) -> None` adds/forgets `log_frame` and sets `log_btn` to `"Log ▾"` when open, `"Log ▴"` when closed. `App.toggle_log()`. Saved as `state["log_open"]` (default False).
  - `finish()` calls `set_log(True)` when the render failed (exit code ≠ 0 and not cancelled). Never on success or cancel.
  - `set_compact(compact)`: compact forgets `left_pane` from `panes`, `right_panel` and `customize_btn`; full view puts them back in their places (`customize_btn` before the Auto-render checkbox position, `right_panel` packed `side="right", before=panes`). The log keeps whatever open state it had. Min sizes, saved geometries, `view_btn` text ("Full view" / "Compact view") and `compact_var` as today.

- [ ] **Step 1: Write the failing tests**

```python
# ViewTests
def test_log_toggle_and_remembered(self):
    scad = self.model(THREE_COLORS)
    self.open(scad)
    self.root.deiconify(); self.pump(0.2)
    self.assertFalse(self.app.log_text.winfo_ismapped())
    self.assertEqual(self.app.log_btn.cget("text"), "Log ▴")
    self.app.toggle_log(); self.pump(0.2)
    self.assertTrue(self.app.log_text.winfo_ismapped())
    self.assertEqual(self.app.log_btn.cget("text"), "Log ▾")
    self.reopen(scad)
    self.assertTrue(self.app.log_open)

def test_compact_keeps_log_and_output_state(self):
    scad = self.model(THREE_COLORS)
    self.open(scad)
    self.root.deiconify(); self.pump(0.2)
    self.app.toggle_log(); self.app.toggle_output()
    self.app.set_compact(True); self.pump(0.2)
    self.assertFalse(self.app.right_panel.winfo_ismapped())
    self.assertTrue(self.app.log_text.winfo_ismapped())
    self.app.set_compact(False); self.pump(0.2)
    self.assertTrue(self.app.right_panel.winfo_ismapped())
    self.assertTrue(self.app.keep_stl_chk.winfo_ismapped())
    self.assertTrue(self.app.customize_btn.winfo_ismapped())
```

```python
# RenderTests (needs OpenSCAD, like test_failure_is_reported)
def test_failure_opens_the_log(self):  # same model as test_failure_is_reported
    ...
    self.assertFalse(self.app.log_open)
    self.render()
    self.assertTrue(self.app.log_open)
```

(Build the failing model exactly as `test_failure_is_reported` does; also assert in `test_render_repeatedly` that `self.app.log_open` stays False after a successful render.)

- [ ] **Step 2: Run** `python3 -m unittest discover -s tests -p test_gui.py`
Expected: new tests FAIL (`log_btn` text / `toggle_log` missing).

- [ ] **Step 3: Implement** the drawer and the compact view rewrite as above; save `log_open` and `output_open` in `quit()`; restore both in `__init__` after `build_ui`.

- [ ] **Step 4: Run** `python3 -m unittest discover -s tests`
Expected: all PASS, including `test_compact_view_round_trip_and_restore`, `test_compact_view_keeps_preview`, `test_swatches_fit_in_compact_view`.

- [ ] **Step 5: Update README.md**: the "Using the GUI" steps (Set options → open **Output** in the right panel; Render button shows the set count and becomes Cancel), the Preview paragraph (click a set's name to preview it; log opens with **Log ▴** and by itself when a render fails), the Customize… location (toolbar), and the Compact view paragraph (keeps the toolbar, preview and status bar). Keep the shortcuts table. Don't touch the screenshots; note in the PR that they show the old window.

- [ ] **Step 6: Commit** `git commit -am "Slide-up log, compact view for the new layout, README"`

---

## Final checks

- Run `python3 -m unittest discover -s tests`. Expected: all tests OK.
- Run `python3 chromascad_gui.py` on `tests`' demo or any model, resize to 860×560, and confirm by Tk geometry (no screenshot permission) that nothing is cut off: `toolbar`, `statusbar`, `right_panel` reqwidths ≤ widths.
