# Parameter editor — design

## Intent
A Customizer built into ChromaSCAD, so the user can change a model's parameter sets
without opening the model in OpenSCAD. The motivating case is the material swatch: a new
spool arrives, the user makes a new set, types the brand/material and color into the two
label lines, saves, and renders, all inside ChromaSCAD. More generally it is for any
model whose variants live in Customizer parameter sets.

## Goals
- Read the model's Customizer parameters from the `.scad`: name, default, description
  comment, section, and widget hints (dropdown, slider/range, step).
- Edit any existing parameter set's values.
- Create a new set, starting from the `.scad` defaults.
- Duplicate, rename and delete sets.
- Save to the model's `<model>.json` in the format OpenSCAD's Customizer reads and writes,
  so the file still opens in OpenSCAD and the CLI renders it unchanged.

## Non-goals
- No editing of the `.scad` itself.
- No live 3D preview inside the editor (the main window's render preview covers that).
- No undo history beyond "revert unsaved changes".
- No evaluation of OpenSCAD expressions; parameters whose default is an expression are
  not editable (OpenSCAD's Customizer doesn't show them either).

## Anti-goals
- No new dependencies: plain Python + Tk only, like the rest of ChromaSCAD.
- Must never corrupt or silently overwrite the `.json`: values the user didn't touch keep
  their exact text (e.g. `"0.40000000000000002"` stays as written), and changes made to the
  file elsewhere (OpenSCAD's Customizer) are never lost without asking.
- Must not make the main window busier: one button and one menu item, nothing more.

## Constraints
- The `.json` format is OpenSCAD's: `{"fileFormatVersion": "1", "parameterSets": {name:
  {PARAM: "value-as-string", ...}}}`. Every value is a string: numbers as text, booleans
  as `"true"`/`"false"`, strings raw (no quotes), vectors as `"[1, 2, 3]"`.
- The main window already polls the `.scad`/`.json` for changes every couple of seconds
  and reloads its set list (and re-renders when "Auto-render on save" is on). Saving from
  the editor must flow through that path, not a separate one.
- ChromaSCAD sets `CC_COLOR` itself for every render, and `CC_COLOR_COUNT` is normally
  set once per model, so both are easy to break by accident. But `CC_COLOR_COUNT`
  sometimes does need changing: the swatch needs it set to 2 when `LABEL_STYLE` goes to
  Inlay, and to 1 for Engrave.

## Approaches considered
- **A. Its own window (chosen).** A "Customize…" button / ⌘E opens a separate editor window
  beside the main one. Plenty of room for long parameter lists, the main window and its
  preview stay visible. Trade-off: one more window to place (it remembers its geometry).
- B. A tab in the lower area beside the log and preview. One window, but that area is
  already shared, and editing would hide the preview and render output.
- C. Replace the "Parameter sets" checkbox box with a full editor panel. Puts choosing
  and editing in one place, but pushes everything else down and mixes two jobs.

The user picked A because the main UI is already getting busy.

## Design (as agreed)
- **Opening it:** a "Customize…" button in the main window's "Parameter sets" box, a
  menu item, and ⌘E (Ctrl+E on Windows). It edits whichever model the main window has
  open, and follows it when the main window switches models.
- **Layout (OpenSCAD Customizer-like):**
  - Top: a set picker (dropdown of the `.json`'s sets) with **New**, **Duplicate…**,
    **Rename…**, **Delete** buttons.
  - Middle: a scrolling list of parameters grouped under their `/* [Section] */`
    headings, each section collapsible. Each row: parameter name, its widget, and its
    description comment (shown under or beside the name, wrapped).
  - Bottom: **Save** (⌘S) and **Revert**, plus a note when there are unsaved changes.
- **New** makes a set from the `.scad` defaults and asks for its name. **Duplicate…**
  copies the selected set under a new name. Names must be unique and non-empty.
- **Delete** asks for confirmation. Deleting the last set is allowed only if the result
  is still valid for ChromaSCAD (a `.json` with no sets is an error in
  `cs.load_param_sets`), so deleting the last set is refused with a message.
- **Models without a `.json`:** the editor shows the `.scad` defaults; New creates the set,
  and Save creates `<model>.json`.
- **Widgets**, from OpenSCAD's Customizer conventions:
  - `// [a, b, c]` or `// [10:Small, 20:Large]` → dropdown (with labels when given).
  - `// [max]`, `// [min:max]`, `// [min:step:max]` on a number → slider or spinbox
    limited to that range and step.
  - A bare number in the trailing comment → step for a number, max length for a string.
  - `true`/`false` defaults → checkbox.
  - Vectors of numbers → one number box per element.
  - Anything else → text box.
- **Hidden / not editable:** parameters under `/* [Hidden] */`, and parameters whose
  default is an expression rather than a literal.
- **Color control parameters are locked:** `CC_COLOR` and `CC_COLOR_COUNT` (every
  parameter named `CC_…`, wherever it sits in the file) are shown with their values but
  greyed out and not editable. An **"Unlock color control"** checkbox, shown with them,
  makes them editable. It starts unchecked every time the editor opens or switches
  models, so they're never left unlocked by accident.
- **Differences from defaults** are marked on each row (e.g. bold name), with a per-row
  "reset to default" action.
- **Unsaved changes:** switching sets keeps edits per set until Save or Revert. Closing the
  editor, switching models, or quitting with unsaved edits asks Save / Discard / Cancel.
- **External changes:** if the `.json` changes on disk while the editor is open, an editor
  with no unsaved edits reloads quietly; one with unsaved edits warns and offers Reload
  (discarding edits) or Keep editing (Save then overwrites).
- **Saving** writes the whole `.json` (keeping `fileFormatVersion` and any other top-level
  keys), after which the main window's existing file polling picks it up and, with
  auto-render on, renders it.

## Calls made by Claude (user may correct)
- Saved sets list every visible parameter, as OpenSCAD's Customizer does. Keys in a set
  that the `.scad` no longer defines are kept as they are, not deleted.
- Values the user didn't change are written back with their original text.
- A new set's name defaults to something like "New set" and is asked for up front.
- Keys inside each saved set are written in sorted order, as OpenSCAD writes them, so
  diffs between OpenSCAD-saved and ChromaSCAD-saved files stay small.
- The main window's set checkboxes show only what is saved; unsaved editor edits don't
  appear there. Rendering always uses the saved file. If the editor has unsaved edits when
  a render starts, the main window's status says so.
- ⌘R / Ctrl+R renders from the editor window too (the existing shortcuts are bound
  app-wide), so the swatch flow is: edit → ⌘S → ⌘R without leaving the editor.
- Parameter parsing lives in `chromascad.py` (or a new `chromascad_params.py`) as plain
  functions with tests, separate from the Tk window, following how `chromascad_preview.py`
  is split out.

## Left to the builder
- Exact Customizer parsing rules (which comment counts as the description, where
  parameter declarations stop, `/* [Global] */`), matched to OpenSCAD's behavior.
- How values are formatted when written (number formatting of edited values).
- Exact widget styling, sizes, and how descriptions wrap.
- How the editor window and main window share the "model changed / file changed" signal.
