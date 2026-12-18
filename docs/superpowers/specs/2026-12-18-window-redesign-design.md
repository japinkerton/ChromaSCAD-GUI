# Main window redesign — design

## Intent
The main window works but feels busy: the file tree, set checkboxes, nine output
options, six action buttons, a progress bar, a status line, the log and the preview are
all on screen at once. The user wants a calmer window that puts the things used on every
render (pick a model, tick sets, Render, look at the result) in front and tucks the rest
away, without losing any feature.

Mockups: the "ChromaSCAD redesign mockups" canvas (claude.ai artifact
AZ3JxHHSBNVAKEZmmFpNXb), artboard "A — Preview first", which the user picked.

## Approaches
- **A — Preview first (chosen).** Same three columns as today (files, model, preview)
  but rearranged: toolbar on top, preview in the middle, sets and a collapsed Output
  section on the right, a status bar with a slide-up log at the bottom. Smallest change
  to the code; keeps every widget kind the app already uses.
- B — Set cards: one card per set with its own thumbnail and progress. Most visual, but
  needs a preview per set and a new layout engine for cards; biggest change.
- C — Three steps: a single left column (model, sets, output) with a big Render button,
  preview on the right. Easiest to learn, but drops the file tree to a dropdown.
The user picked A.

## Goals
The window, top to bottom:
- **Toolbar**: the model's name (bold) and its folder (dim) on the left; on the right
  "Auto-render on save", **Customize…**, and the **Render** button (the default/accent
  button). Render's label counts the ticked sets ("Render 3 sets"; "Render" for a model
  with no .json). While a render runs the same button reads **Cancel** and cancels.
- **Left sidebar**: the file tree as today, with Folder… and ↻ in its header.
- **Middle**: the preview, taking all the space left over, with its color swatches and
  note ("simplified", "from previous render") as today. No set picker above it.
- **Right panel** (fixed width, about 280 px):
  - "Parameter sets" header with All · None.
  - One row per set: checkbox (include in render), the set's name, its color count.
    Clicking a row's name or count shows that set in the preview and highlights the row;
    the checkbox only ticks. A set that hasn't been rendered yet shows "Not rendered yet"
    in the preview note. The list scrolls when there are more sets than fit.
  - A collapsed **Output** section below a divider, with a one-line summary
    ("Next to model · 3MF per set"). Clicking it opens every current option in place:
    output folder (Choose… / Next to model), 3MF per set, One 3MF with all sets, Keep
    STLs, Per-set subfolders, Verbose, Jobs. The summary updates as options change.
- **Status bar**: the status text (✓ / ⚠ / ✗ as today); a progress bar while a render
  runs; **Show outputs**; **Log ▴/▾**, which opens and closes the log as a panel that
  slides up between the body and the status bar (resizable). A failed render opens it.
- **Compact view** (⌘\, View menu): hides the sidebar, the right panel and Customize…;
  keeps the toolbar, the preview and the status bar. Its own remembered size as today.

Everything else stays: every menu item, shortcut (⌘O, ⌘R, ⌘., Esc, ⌘E, ⌘\), saved
option, the remembered window size, sash and compact state, the file polling and
auto-render, the editor integration and its prompts.

## Non-goals
- No new features: no per-set thumbnails, no new options.
- No theming or custom colors beyond what ttk gives on each platform.
- The Customize window is unchanged.

## Anti-goals
- No new dependencies: plain Python + Tk.
- No feature becomes unreachable, and nothing needs more clicks for the common path
  (open, tick, Render, look).
- Must fit at the current minimum window size (860×560) with nothing cut off.

## Constraints
- Tk/ttk only; runs on macOS, Windows and Linux (clam theme on Linux).
- The existing tests drive the window through attributes (`render_btn`, `cancel_btn`,
  `status_label`, `log_text`, `sets_frame`, `view_btn`, `preview.picker`, …). Tests
  change with the layout; behavior they pin (status text, log content, compact round
  trip, editor prompts) must still pass.

## My calls (the user can overrule)
- Set rows: the checkbox ticks; clicking the name previews. Ticking and previewing are
  different things, and a row click that also unticked would surprise.
- Render and Cancel share one button; `cancel_btn` goes away. Esc and ⌘. still cancel.
- The Compact view toggle moves from a button to the status bar's right end (small
  "Compact" / "Full view" button) and the View menu.
- The log's open/closed state and the Output section's open/closed state are
  remembered between runs, like the other options.
- The log opens by itself when a render fails, never when it succeeds.

## Left to the builder
Exact paddings, fonts and widths; how the scrolling set list is built; how the
"not rendered yet" note is worded beyond the meaning above.
