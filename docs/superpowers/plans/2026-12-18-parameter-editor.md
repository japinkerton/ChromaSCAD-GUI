# Parameter Editor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Customizer-style editor window in the ChromaSCAD GUI that edits, creates, duplicates, renames and deletes a model's parameter sets and saves them to `<model>.json`.

**Architecture:** A new Tk-free module `chromascad_params.py` parses Customizer parameters from the `.scad` and holds a `SetEditor`, an in-memory working copy of the parameter sets with dirty tracking and save. A new module `chromascad_editor.py` holds `EditorWindow`, a `tk.Toplevel` that draws a `SetEditor`. `chromascad_gui.py` opens the window, keeps it on the open model, and routes file-change and quit/switch prompts to it.

**Tech Stack:** Python 3.10+ standard library, Tk (`tkinter`/`ttk`), `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-18-parameter-editor-design.md`

## Global Constraints

- No new dependencies: standard library + Tk only.
- `.json` format is OpenSCAD's: `{"fileFormatVersion": "1", "parameterSets": {name: {PARAM: "string", ...}}}`. Every value is a string: numbers as text, booleans `"true"`/`"false"`, strings raw (no quotes), vectors `"[1, 2, 3]"`.
- Values the user didn't change are written back with their original text (e.g. `"0.40000000000000002"`).
- Keys inside each saved set are written in sorted order. Set order is kept as in the file (new sets go last, a renamed set keeps its place). Other top-level keys are kept.
- Saved sets list every visible parameter; keys the `.scad` no longer defines are kept as they are.
- Parameters named `CC_…` are locked (greyed out) until "Unlock color control" is ticked; it starts unticked whenever the editor opens or loads a model.
- Hidden: parameters under `/* [Hidden] */` and parameters whose default isn't a literal.
- Deleting the last set is refused. Set names must be non-empty after trimming and unique.
- The main window's set list and renders use only what is saved.
- Shortcuts: ⌘E / Ctrl+E opens the editor (app-wide), ⌘S / Ctrl+S saves (editor window only), ⌘R keeps working from the editor window.
- Tests use `unittest`: `python3 -m unittest discover -s tests -v` from the repo root.

## Review Focus

1. **Awkward string defaults** in the `.scad`, such as `L = "a;b // c \"q\"";`: the value must parse whole, and a trailing `// [x, y]` after it must still be read as the widget hint. Task 1 test `test_string_with_semicolon_slashes_and_quotes`.
2. **A number box holding text that isn't a number** when Save is pressed: nothing is written, and the message names the parameter and the set. Task 2 test `test_save_refuses_bad_number` and Task 3 test `test_save_with_bad_number_shows_error`.
3. **The `.json` saved from OpenSCAD while the editor has unsaved edits:** the user is warned, not silently overwritten. The editor's own saves must never trigger that warning. Task 4 tests `test_external_change_with_edits_asks` and `test_own_save_is_not_external`.
4. **A broken or unexpected `.json`** (invalid JSON, `parameterSets` missing, extra top-level keys): the editor shows the error and never saves over a file it couldn't read. Extra keys survive a save. Task 2 tests `test_invalid_json_is_not_overwritten` and `test_extra_top_level_keys_kept`.
5. **Set names** that are blank, whitespace-only, or already used (including the set's own name on rename): refused with a message. Leading and trailing spaces are trimmed. Task 2 test `test_name_rules`.

---

### Task 1: Parse Customizer parameters

**Files:**
- Create: `chromascad_params.py`
- Test: `tests/test_params.py`

**Interfaces:**
- Produces:
  - `LOCK_PREFIX = "CC_"`
  - `@dataclass(frozen=True) class Param` with fields `name: str`, `default: str` (JSON-style text, as stored in a set), `kind: str` (`"number" | "bool" | "string" | "vector"`), `section: str` (`""` before any section marker), `description: str`, `options: tuple[tuple[str, str], ...] = ()` (value, label), `minimum: float | None = None`, `maximum: float | None = None`, `step: float | None = None`, `max_length: int | None = None`; property `locked -> bool` (`name.startswith(LOCK_PREFIX)`).
  - `parse_params(text: str) -> list[Param]` in file order.
  - `scad_params(scad: Path) -> list[Param]` (reads with `utf-8-sig`, `errors="replace"`).
  - `check_value(param: Param, value: str) -> str | None`: an error message, or `None` if the value is valid for its kind.

- [ ] **Step 1: Write failing tests** in `tests/test_params.py` (import `chromascad_params as cp` after `helpers`). Use a fixture string modelled on the swatch: a `/* [Swatch Body] */` section with `//Overall diameter` above `SWATCH_DIAMETER = 50;`, a `/* [Label] */` section with `LABEL_STYLE = "Inlay"; //["Inlay","Engrave"]` and `LABEL_LINE_1 = "PETG";`, a `/* [Color Control] */` section with `CC_COLOR_COUNT = 2;`, then `/* [Hidden] */` with `swatchRadius = SWATCH_DIAMETER / 2;`, then `module m() { INNER = 3; }`.
  - `test_reads_names_defaults_kinds_sections`: names are `["SWATCH_DIAMETER", "LABEL_STYLE", "LABEL_LINE_1", "CC_COLOR_COUNT"]`; `SWATCH_DIAMETER` has `default == "50"`, `kind == "number"`, `section == "Swatch Body"`, `description == "Overall diameter"`; `LABEL_LINE_1.default == "PETG"` (no quotes), `kind == "string"`.
  - `test_hidden_and_expressions_and_module_bodies_skipped`: `swatchRadius` and `INNER` aren't present; `X = A + 1;` in a visible section isn't present either.
  - `test_dropdowns`: `//["Inlay","Engrave"]` gives `options == (("Inlay", "Inlay"), ("Engrave", "Engrave"))`; `N = 10; // [10:Small, 20:Large]` gives `(("10", "Small"), ("20", "Large"))`; `S = "a"; // [a, b]` gives `(("a", "a"), ("b", "b"))`.
  - `test_ranges_and_steps`: `A = 5; // [10]` gives `maximum == 10` and `minimum == 0`; `B = 5; // [1:9]` gives `1, 9, step None`; `C = 5; // [0:0.5:10]` gives `0, 0.5, 10`; `D = 5; // .5` gives `step == 0.5`; `T = "ab"; // 8` gives `max_length == 8`.
  - `test_bool_and_vector`: `F = true;` gives `kind "bool"`, `default "true"`; `V = [1, 2.5, 3];` gives `kind "vector"`, `default "[1, 2.5, 3]"`.
  - `test_string_with_semicolon_slashes_and_quotes`: `L = "a;b // c \"q\""; // [x, y]` gives `default == 'a;b // c "q"'` and two options.
  - `test_description_only_from_line_directly_above`: a comment separated by a blank line gives `description == ""`.
  - `test_locked`: `CC_COLOR_COUNT.locked` is True and `SWATCH_DIAMETER.locked` is False.
  - `test_check_value`: for a number param, `"1.5"` and `"-2"` give `None` and `"abc"` gives a message; for bool, only `"true"` and `"false"` are valid; for vector, `"[1, 2]"` is valid and `"[1, x]"` isn't; for string, everything is valid.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_params -v`. Expected: FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement.** Scan the text with a small tokenizer that tracks string literals (with `\` escapes), `//` and `/* */` comments, and brace depth. Only depth-0 assignments are considered. Stop at the first top-level `module` or `function` keyword, as OpenSCAD's Customizer does. `/* [Name] */` sets the section, `Hidden` stops collection until the next section marker, and `/* [Global] */` is just a section named `Global`. The description is the text of a `//` comment on the line directly above, stripped. The widget hint is the trailing `//` comment on the assignment's own line: `[...]` is a range when it has no commas and every `:`-separated part is a number (so `[10]` is a max); otherwise `[...]` is a dropdown. A bare number is a step for numbers and a max length for strings. Unescape `\"` and `\\` in string defaults.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `git add chromascad_params.py tests/test_params.py && git commit -m "Parse Customizer parameters" -- chromascad_params.py tests/test_params.py`

### Task 2: Working copy of the parameter sets, with save

**Files:**
- Modify: `chromascad_params.py`
- Test: `tests/test_params.py`

**Interfaces:**
- Consumes: `Param`, `scad_params`, `check_value` (Task 1); `cs.ChromaError`.
- Produces `class SetEditor`:
  - `__init__(self, scad: Path)`, which calls `reload()`.
  - Attributes: `scad: Path`, `json_path: Path` (`scad.with_suffix(".json")`, existing or not), `params: list[Param]` (visible ones), `sets: dict[str, dict[str, str]]` (working copy), `error: str | None` (set when the `.json` couldn't be read; while set, `save()` raises `cs.ChromaError`).
  - `reload(self) -> None`: re-read both files. Sets `sets = {}` when there's no `.json`.
  - `reload_params(self) -> None`: re-read only the `.scad`, keeping the working sets.
  - `dirty -> bool` (property): working sets differ from what was last loaded or saved.
  - `values(self, set_name: str) -> dict[str, str]`: one entry per visible param, from the set or else the default.
  - `set_value(self, set_name: str, name: str, value: str) -> None`, `reset_value(self, set_name: str, name: str) -> None`, `differs(self, set_name: str, name: str) -> bool` (the value differs from the default).
  - `name_problem(self, name: str, renaming: str | None = None) -> str | None`.
  - `new_set(self, name: str) -> str`, `duplicate_set(self, source: str, name: str) -> str`, `rename_set(self, old: str, name: str) -> str`. Each returns the trimmed name, and raises `ValueError(name_problem)` on a bad name.
  - `delete_set(self, name: str) -> None`: raises `ValueError` for the last set.
  - `invalid_values(self) -> list[str]`: messages like `"Set 'Basic Swatch': SWATCH_DIAMETER: not a number"`.
  - `save(self) -> None`: raises `ValueError` (joined `invalid_values`) or `cs.ChromaError`. Writes with `json.dumps(..., indent=4, ensure_ascii=False)` plus a trailing newline, then records the file's `st_mtime_ns`.
  - `changed_on_disk(self) -> bool`: the `.json` mtime (or existence) differs from the last load or save.

- [ ] **Step 1: Write failing tests** in `tests/test_params.py`, class `SetEditorTests(TempDirCase)`, using `self.model(SWATCH_FIXTURE, sets={...})`. The fixture set uses `"SWATCH_DIAMETER": "50.000000000000001"` so text preservation is visible.
  - `test_untouched_values_keep_their_text`: load, change `LABEL_LINE_1` in the set, save. The file has `"SWATCH_DIAMETER": "50.000000000000001"` and `"LABEL_LINE_1": "PLA"`.
  - `test_saved_keys_sorted_and_all_params_present`: a set with only `{"LABEL_LINE_1": "x"}` saves with every visible param, keys in sorted order.
  - `test_unknown_keys_kept`: a set with `"OLD_PARAM": "1"` still has it after a save.
  - `test_extra_top_level_keys_kept`: `{"fileFormatVersion": "1", "parameterSets": {...}, "note": "hi"}` keeps `note`.
  - `test_new_set_uses_defaults` and `test_duplicate_copies_values`.
  - `test_rename_keeps_position`: with sets `a, b, c`, renaming `b` to `z` gives order `a, z, c`.
  - `test_delete_last_set_refused`: raises `ValueError`; the set is still there.
  - `test_name_rules`: `""` and `"  "` are refused; `"a"` is refused when `a` exists; `rename_set("a", "a")` is refused; `new_set("  x ")` returns `"x"`.
  - `test_dirty_tracking`: starts clean; an edit makes it dirty; editing back to the original makes it clean again; a save makes it clean.
  - `test_save_refuses_bad_number`: `set_value(s, "SWATCH_DIAMETER", "abc")`, then `save()` raises `ValueError` mentioning `SWATCH_DIAMETER` and the set name, and the file bytes are unchanged.
  - `test_no_json_then_save_creates_it`: with no `.json`, `sets == {}`; after `new_set("First")` and `save()` the file exists with `fileFormatVersion "1"`.
  - `test_invalid_json_is_not_overwritten`: for `{bad` and for `{"fileFormatVersion": "1"}`, `error` is set and `save()` raises `cs.ChromaError`, with the file unchanged.
  - `test_changed_on_disk`: false after load; true after another write to the file (sleep 0.05 s first); false again after `reload()`; false right after `save()`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_params -v`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement** `SetEditor` as specified. For a `.json` with `parameterSets` missing or empty, set `error` with the same wording as `cs.load_param_sets`. Keep a deep copy of the loaded sets for `dirty`. On save, build each set as `{**set, **{p.name: values[p.name] for p in params}}`, then sort its keys.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "Edit and save parameter sets" -- chromascad_params.py tests/test_params.py`

### Task 3: The editor window

**Files:**
- Create: `chromascad_editor.py`
- Test: `tests/test_editor.py` (skipped without Tk, using the same `HAVE_TK` check as `tests/test_gui.py`)

**Interfaces:**
- Consumes: `SetEditor`, `Param` (Tasks 1–2); `cs.ChromaError`.
- Produces `class EditorWindow(tk.Toplevel)`:
  - `__init__(self, master: tk.Misc, state: dict, on_saved: Callable[[], None])`. `state` is the GUI's state dict; the window reads and writes `state["editor_geometry"]`. `on_saved` runs after each successful save.
  - `load(self, scad: Path | None) -> None`: build a `SetEditor` (`None` clears the window), select the first set, and set `unlock_var` to False.
  - `editor: SetEditor | None`, `set_var: tk.StringVar` (selected set), `unlock_var: tk.BooleanVar`.
  - `rows: dict[str, Row]`, where `@dataclass class Row: param: Param; var: tk.Variable; inputs: list[tk.Widget]`. For vectors, `var` is a `StringVar` holding the joined `"[a, b]"` text, kept in sync with the element boxes.
  - `do_new()`, `do_duplicate()`, `do_rename()`, `do_delete()`, `do_save() -> bool`, `do_revert()`.
  - `confirm_discard(self) -> bool`: if dirty, `messagebox.askyesnocancel` (Yes = Save, No = Discard, Cancel = stay). Returns False on Cancel or a failed save.
  - `file_changed(self) -> None` (wired in Task 4).
  - `close(self) -> None`: `confirm_discard`, store geometry, `withdraw()`. The window is reused, not destroyed. `WM_DELETE_WINDOW` calls it.
- Layout and behavior (from the spec):
  - Title `"Customize — <model stem>"`.
  - Top row: set `ttk.Combobox` (readonly) and New / Duplicate… / Rename… / Delete buttons. Names come from `simpledialog.askstring`. New's prompt is pre-filled `"New set"`, and Duplicate's `"<source> copy"`.
  - Middle: a scrollable frame (canvas + inner frame, mouse-wheel scrolling) with one collapsible header per section (a ▾/▸ toggle button) and one row per param. The name label is bold when `differs`, with a small "↺" button that calls `reset_value`. The description goes in a wrapped, dimmed label under the name.
  - Widgets: dropdown → readonly `ttk.Combobox` of labels, mapped to values; range → `ttk.Spinbox(from_, to, increment)` (step defaults to 1, or 0.1 if the default has a decimal point); bool → `ttk.Checkbutton`; vector → one `ttk.Entry` per element; otherwise `ttk.Entry`. An entry whose text fails `check_value` is shown in the red `ERR` colour.
  - Every edit calls `editor.set_value` straight away, then refreshes the row's bold/reset state and the dirty note ("Unsaved changes" in the bottom row).
  - Locked rows: when `unlock_var` is False, every input of a `param.locked` row is `state="disabled"`. The "Unlock color control" checkbox sits at the top of the section that holds the first locked param. It is shown only if the model has a locked param.
  - No `.json` yet, or no sets: rows show the defaults, all disabled, with the hint "No parameter sets yet. Click New to make one." No Customizer params: "No Customizer parameters found in this model." `editor.error`: the error in red, and every button except Revert (which reloads) disabled.
  - Bottom row: Revert, Save (`Return` doesn't save). `<MOD-s>` and `<MOD-S>` are bound on the Toplevel only.
  - `do_save` shows the `ValueError` or `cs.ChromaError` text in a `messagebox.showerror` and returns False; on success it calls `on_saved()` and returns True.
  - Geometry: restore `state["editor_geometry"]` when it's set, otherwise `"520x640"`. Store it on `close()`.

- [ ] **Step 1: Write failing tests** in `tests/test_editor.py`, with a `tk.Tk()` root that is `withdraw()`n and a swatch-like fixture. Patch `chromascad_editor.simpledialog.askstring` and `chromascad_editor.messagebox`.
  - `test_shows_sections_and_rows`: `set(win.rows) == {"SWATCH_DIAMETER", "LABEL_STYLE", "LABEL_LINE_1", "CC_COLOR_COUNT"}`.
  - `test_editing_a_row_updates_the_set`: `win.rows["LABEL_LINE_1"].var.set("PLA")` → `win.editor.sets[sel]["LABEL_LINE_1"] == "PLA"` and `win.editor.dirty`.
  - `test_color_control_locked_until_unlocked`: the `CC_COLOR_COUNT` inputs are disabled; after `unlock_var.set(True)` they're enabled; after `load(scad)` again they're disabled.
  - `test_dropdown_maps_label_to_value`: with `N = 10; // [10:Small, 20:Large]`, choosing `"Large"` stores `"20"`.
  - `test_new_set_from_defaults`: askstring returns `"Elegoo PETG"` → the set exists with default values and is selected.
  - `test_delete_asks_and_last_is_refused`: with two sets, confirming deletes one. Deleting the remaining one shows an error and keeps it.
  - `test_save_with_bad_number_shows_error`: `"abc"` in `SWATCH_DIAMETER`, then `do_save()` returns False, `showerror` was called, and the file is unchanged.
  - `test_save_calls_on_saved`: an edit plus `do_save()` calls the callback once and writes the file.
  - `test_confirm_discard`: askyesnocancel returning `None` → False with edits kept; `False` → True; `True` → saves and returns True.
  - `test_no_json_shows_hint_and_new_creates_set`.
  - `test_vector_elements_join`: with `V = [1, 2, 3];`, setting the second element box to `5` stores `"[1, 5, 3]"`.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_editor -v`. Expected: FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement** `EditorWindow` as specified. The editor needs `OK, WARN, ERR, DIM, MOD, MOD_LABEL, MAC, WINDOWS`. To avoid a circular import, move those constants unchanged from `chromascad_gui.py` to the top of `chromascad_editor.py`, and have `chromascad_gui.py` import them from there.
- [ ] **Step 4: Run** `python3 -m unittest discover -s tests -v`. Expected: PASS, including the existing GUI tests after the constants move.
- [ ] **Step 5: Commit** `git add chromascad_editor.py tests/test_editor.py && git commit -m "Add the parameter editor window" -- chromascad_editor.py chromascad_gui.py tests/test_editor.py`

### Task 4: Wire the editor into the main window, and document it

**Files:**
- Modify: `chromascad_gui.py`, `README.md`
- Test: `tests/test_gui.py`

**Interfaces:**
- Consumes: `EditorWindow` (Task 3).
- Produces on `App`: `editor_win: EditorWindow | None` (created lazily) and `open_editor(self) -> None`.

- [ ] **Step 1: Write failing tests** in `tests/test_gui.py` (patching `chromascad_editor.messagebox` where a prompt would appear):
  - `test_customize_opens_editor_on_open_model`: `app.open_editor()` → `app.editor_win.editor.scad == scad`, and `<MOD-e>` and `<MOD-E>` are bound app-wide.
  - `test_editor_follows_model_switch`: opening a second model reloads the editor on it.
  - `test_model_switch_with_unsaved_edits_can_be_cancelled`: edits plus askyesnocancel → `None` keeps the first model open in both windows.
  - `test_save_updates_set_list`: a new set made and saved in the editor shows up in `app.set_vars` right away (`on_saved` calls `app.poll_files()`).
  - `test_external_change_without_edits_reloads`: another write to the `.json`, then `app.poll_files()`, leaves the editor showing the new values.
  - `test_external_change_with_edits_asks`: with edits pending, an outside write plus `poll_files()` calls `askyesno` once. Answering "No" (keep editing) keeps the edits, and it doesn't ask again for the same change.
  - `test_own_save_is_not_external`: after `do_save()` and `poll_files()`, no prompt is shown.
  - `test_render_with_unsaved_edits_warns`: with edits pending, starting a render puts "unsaved" in the status text (use the dummy-render path the existing render tests use).
  - `test_quit_with_unsaved_edits_can_be_cancelled`: askyesnocancel → `None` means `quit()` leaves the root alive.
- [ ] **Step 2: Run** `python3 -m unittest tests.test_gui -v`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement:**
  - A "Customize…" button in the Parameter sets bar, on the right before All, enabled once a model is open.
  - In the File menu, "Customize Parameters…" with accelerator `f"{MOD_LABEL}E"`, plus `bind_all` for `e` and `E`.
  - `open_editor`: create the window if needed, `load(self.model)` if it holds a different model, `deiconify()`, `lift()`.
  - `on_saved`: `self.poll_files()`.
  - `open_model`: when the editor is open and the model changes, call `confirm_discard()` first. On False, stop and reselect the old model in the tree. Otherwise `editor_win.load(path)`.
  - `poll_files`: when the `.scad` mtime changed, call `editor_win.editor.reload_params()` and rebuild the rows. When the editor's `changed_on_disk()`, call `editor_win.file_changed()`. That reloads quietly when the editor isn't dirty. Otherwise it asks once, via `messagebox.askyesno` ("The parameter file changed on disk. Reload it and discard your edits?"). Yes reloads. No records the new mtime as seen, so the next Save overwrites it.
  - `render`: after starting, if `editor_win` holds unsaved edits, set the status to "Rendering… (unsaved changes in the editor aren't included)" in `WARN`.
  - `quit`: call `editor_win.confirm_discard()` first, and stop if it returns False. Store `editor_geometry`.
- [ ] **Step 4: Update `README.md`:** under "Using the GUI", add a short "Editing parameter sets" part covering Customize… / ⌘E, the New / Duplicate / Rename / Delete buttons, Save writing the same `.json` OpenSCAD uses, the color control lock, and the fact that auto-render picks up saves. Under "Parameter sets", add one line pointing to it.
- [ ] **Step 5: Run** `python3 -m unittest discover -s tests -v`. Expected: PASS.
- [ ] **Step 6: Manual check:** run `python3 chromascad_gui.py "<path to materialSwatch.scad>"` with a scratch copy of the swatch folder. Make a new set from defaults, set both label lines, Save, then ⌘R. The set renders, and the `.json` still opens in OpenSCAD's Customizer.
- [ ] **Step 7: Commit** `git commit -m "Open the parameter editor from the main window" -- chromascad_gui.py README.md tests/test_gui.py`
