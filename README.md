# ChromaSCAD
*KROH-muh-scad*

Design a multi-color or multi-material print in a single OpenSCAD file, and let
ChromaSCAD turn it into files your slicer understands: one STL per color, plus a
combined **3MF** that loads as a single object with one part per color.

| Your model in OpenSCAD | ChromaSCAD splits it by color and previews the result |
|---|---|
| ![The demo badge in OpenSCAD: a red base, a blue disc, and yellow "MO" lettering](docs/images/openscad-model.png) | ![ChromaSCAD after rendering the demo, with the log and a preview of the large badge](docs/images/chromascad-preview.png) |

- **One file, many colors.** Mark each color's geometry with a simple `if` block.
  OpenSCAD's preview still shows the whole model in color.
- **Ready to slice.** The 3MF opens in PrusaSlicer, OrcaSlicer, and Bambu Studio as
  one object, with every part already aligned. Just assign a filament to each part.
- **Size variants in one go.** If your model has OpenSCAD Customizer parameter
  sets, ChromaSCAD renders every set, or just the ones you pick. It can also put
  every set in one 3MF, each as its own object, ready to print together.
- **GUI or command line.** Browse to a model and re-render with one click, or
  have it re-render every time you save in OpenSCAD. Or script it from a
  terminal. Both produce identical files.
- **Fast.** Colors and sets render in parallel, one OpenSCAD process per CPU core.
- **Nothing extra to install.** ChromaSCAD needs only Python and OpenSCAD.

## Contents

- [Requirements](#requirements)
- [Installation](#installation)
- [Quick start](#quick-start)
- [Preparing your model](#preparing-your-model)
- [Parameter sets](#parameter-sets)
- [Using the GUI](#using-the-gui)
- [Using the command line](#using-the-command-line)
- [Output files](#output-files)
- [Configuration](#configuration)
- [Troubleshooting](#troubleshooting)
- [Contributing](#contributing)
- [License](#license)

## Requirements

- **macOS or Windows.** Linux isn't officially supported yet (see [Platform notes](#platform-notes)).
- **Python 3.10 or newer**, from [python.org](https://www.python.org/downloads/) or
  the Microsoft Store. Both include Tk, which the GUI needs.
- **[OpenSCAD](https://openscad.org/downloads.html)**, installed in the usual place.
  ChromaSCAD finds it automatically (see [Configuration](#configuration) if it doesn't).

## Installation

Download the repository (**Code ▸ Download ZIP** on GitHub, then unzip it) or clone it:

```
git clone https://github.com/japinkerton/ChromaSCAD-GUI.git
```

There's nothing to build or install. Keep the files together in one folder.

**macOS:** if you downloaded the ZIP, macOS blocks `ChromaSCAD.app` the first
time you open it, because it isn't signed. Right-click it, choose **Open**, then
**Open** again. If it then says it's running from a temporary copy, run this in
Terminal and open it again (drag the ChromaSCAD folder onto the window to fill in
its path):

```
xattr -dr com.apple.quarantine <the ChromaSCAD folder>
```

**Windows:** files downloaded from the internet are marked as blocked, so Windows
shows a security warning the first time you double-click `ChromaSCAD.bat`. To
clear it, right-click the file, choose **Properties**, and tick **Unblock**. To
unblock every file at once, run this in PowerShell from the ChromaSCAD folder:

```
Get-ChildItem -Recurse | Unblock-File
```

## Quick start

1. Start the GUI: double-click `ChromaSCAD.app` (macOS) or `ChromaSCAD.bat` (Windows).
2. Click **Folder…**, choose the ChromaSCAD folder, and select `examples/demo.scad`
   in the file browser.
3. Click **Render**.
4. Click **Show outputs**. The `small` and `large` folders each hold three STLs
   and a 3MF. Open a 3MF in your slicer to see one badge made of three parts.

From a terminal, the same render is:

```
python3 chromascad.py examples/demo.scad     # macOS
python chromascad.py examples\demo.scad      # Windows
```

## Preparing your model

ChromaSCAD uses a small convention, called **CC_COLOR**, that you add to your model:

1. Add two variables near the top of the file:
   - `CC_COLOR_COUNT`: how many colors the model has.
   - `CC_COLOR`: which color to draw. `0` means all of them.
2. Wrap each color's geometry in an `if` block that checks `CC_COLOR`.

```openscad
/* [Color Control] */
// How many colors this model has.
CC_COLOR_COUNT = 3;

// 0 shows every color. ChromaSCAD sets this to 1, 2, 3, ... to render each color on its own.
CC_COLOR = 0;

if (CC_COLOR == 0 || CC_COLOR == 1)
{
    color("red") base();
}

if (CC_COLOR == 0 || CC_COLOR == 2)
{
    color("blue") inlay();
}

if (CC_COLOR == 0 || CC_COLOR == 3)
{
    color("yellow") label();
}
```

ChromaSCAD runs OpenSCAD once per color with `-D CC_COLOR=1`, `-D CC_COLOR=2`, and
so on. In OpenSCAD itself, `CC_COLOR = 0` keeps showing the whole model.
`examples/demo.scad` is a complete working example.

**Rules of thumb:**

- **Use separate `if` blocks, not `else if`.** With `CC_COLOR = 0`, every block has
  to run so the preview shows all the colors.
- **The `if` blocks can go anywhere:** at the top level, inside a module, or in an
  included file.
- **Wrap whole parts, not pieces inside `difference()` or `intersection()`.** When
  ChromaSCAD renders one color, the other colors' blocks disappear, so their cuts
  don't happen. Worse, a cutting shape can end up exported as a solid part.
- **Write `CC_COLOR_COUNT` as a plain number**, like `CC_COLOR_COUNT = 3;`.
  ChromaSCAD reads the number from the file without running the model, so it
  can't work out a calculated value like `len(COLORS)`. If your count has to be
  calculated, set it in a parameter set or pass `-c N` instead.
- **Inlays:** subtract the inlay from the base in the base's color block, and add
  it back in its own block. The parts then fit together without overlapping.
- **No color convention?** A model without `CC_COLOR_COUNT` renders as one color:
  a single STL, plus a 3MF with one part.

## Parameter sets

If an OpenSCAD Customizer parameter-set file (`model.json`) sits next to
`model.scad`, ChromaSCAD renders every set in it. Each set gets its own output
folder. Without a JSON file, the model renders once with its own default values.

Save sets from OpenSCAD's Customizer panel, from ChromaSCAD's own editor (see
[Editing parameter sets](#editing-parameter-sets)), or write the file by hand. All
values are strings:

```json
{
    "fileFormatVersion": "1",
    "parameterSets": {
        "small": { "BADGE_SIZE": "30" },
        "large": { "BADGE_SIZE": "60" }
    }
}
```

To print several sets together, turn on **One 3MF with all sets** in the GUI or
pass `--merge` on the command line. You get `<model>_all_sets.3mf` as well, with
each set as its own object and each color as a part of that object (see
[Output files](#output-files)).

A set can include its own `CC_COLOR_COUNT` if it has a different number of colors
from the file's default. Sets saved from the Customizer list every parameter,
including `CC_COLOR`. That's normal.

## Using the GUI

Start it by double-clicking `ChromaSCAD.app` (macOS) or `ChromaSCAD.bat`
(Windows), or from a terminal:

```
python3 chromascad_gui.py [model.scad]   # macOS
python chromascad_gui.py [model.scad]    # Windows
```

Keep `ChromaSCAD.app` in the ChromaSCAD folder: it runs the code next to it. To
start it from the Dock, drag it there from the folder; don't move the app itself.

**An app you can move anywhere (macOS):** build one that carries its own copy of
ChromaSCAD, then put it in Applications, the Dock, or on another Mac:

```
zsh macos/build_app.sh                 # makes dist/ChromaSCAD.app
zsh macos/build_app.sh /Applications   # or builds it straight into Applications
```

It still needs Python 3.10 or newer with Tk on the Mac. The copy is a snapshot,
so after you update ChromaSCAD, run the script again; it replaces the old app.
Settings you want to keep belong in your own `config.json` (see
[Configuration](#configuration)), not in the app.

`ChromaSCAD.command` starts the GUI in a Terminal window, which is handy when the
app won't start and you want to see why. The app also writes errors to
`~/Library/Logs/ChromaSCAD.log`.

1. **Pick a model** in the file browser on the left. The **Sets** column shows how
   many parameter sets each model has. **Folder…** changes the folder being
   browsed, and **File ▸ Open…** opens a model from anywhere.
2. **Choose parameter sets** to render in the list on the right. They're all
   ticked by default.
3. **Set options** if you want. Click **▸ Output** under the set list to open them;
   when it's closed, a line there sums up where the files go and what's made.
   - **Folder:** where the files go. The default is next to the model.
   - **3MF per set:** a 3MF for each parameter set.
   - **One 3MF with all sets:** a single 3MF holding every set you rendered. It's
     greyed out for models without parameter sets.
   - **Keep STLs:** keep the per-color STLs once the 3MFs are built.
   - **Per-set subfolders**, **Verbose** (OpenSCAD's full output), and **Jobs**
     (how many renders run at once).
4. **Click Render** at the top right. The button shows how many sets are ticked,
   and turns into **Cancel** while the render runs. Edit the model in OpenSCAD and
   click **Render** again as often as you like. Every render re-reads the `.scad`
   and `.json` files, so changes and new sets are picked up automatically. Or tick
   **Auto-render on save** (also in the **Render** menu), and every save in
   OpenSCAD renders the model for you.
5. **Click Show outputs** in the status bar to open the output folder.

**Preview** shows a still picture of what was just rendered, in the middle of the
window, so you can check the output before opening it in a slicer. It draws the
files the render wrote, one part per color, from a fixed view above and to the
front right.
The colors are the ones each part gets in the 3MF (color 1 red, 2 blue, 3 yellow,
and so on), not the colors in your model. A few things to know:

- With more than one parameter set, click a set's name in the list to show it.
  Clicking the name doesn't tick or untick it. A set the last render didn't make
  shows a note saying so instead of a picture.
- Click a color's swatch under the picture to hide that part, and again to show
  it. A crossed-out swatch means that color came out empty.
- If a render fails or you cancel it, the last picture stays up, marked *from
  previous render*.
- Very detailed models are drawn from a simplified copy of the mesh, marked
  *simplified*. The output files themselves are never changed.

The **log** (ChromaSCAD's and OpenSCAD's output) is tucked away under the
preview. Click **Log ▴** in the status bar to slide it up, and **Log ▾** to put it
away; drag its top edge to make it taller or shorter. It opens by itself when a
render fails, so you can see why.

**Auto-render on save** watches the open `.scad` file and its `.json`. When either
is saved, ChromaSCAD waits half a second for the save to finish, then renders.
A save made during a render starts one more render when the current one
finishes. Files the model pulls in with `include` or `use` aren't watched, so
after editing one of those, click **Render** yourself.

### Editing parameter sets

Click **Customize…** in the toolbar (or press ⌘E / Ctrl+E, or choose **File ▸
Customize Parameters…**) to edit the open model's parameter sets without opening
OpenSCAD. The editor works like OpenSCAD's Customizer panel. It reads the
parameters, their help comments, their `/* [Section] */` groups, and their
dropdown and range hints straight from the `.scad`.

- Pick a set at the top, and change its values below. Changed values are shown in
  bold, and **↺** puts one back to the model's default.
- **New** makes a set from the model's defaults. **Duplicate…** copies the selected
  set, and **Rename…** and **Delete** do what they say. A model must keep at least
  one set.
- **Save** (⌘S / Ctrl+S) writes the same `model.json` OpenSCAD uses, so the file
  still opens in OpenSCAD. Values you didn't change are kept exactly as they were.
  The main window picks the save up right away, and **Auto-render on save** renders
  it. You can also press ⌘R / Ctrl+R from the editor. Renders always use what's
  saved.
- The color-control parameters (`CC_COLOR_COUNT`, `CC_COLOR`, and anything else
  named `CC_…`) are locked, because changing them by accident breaks the color
  split. Tick **Unlock color control** when you do need to change one, for example
  after switching a model between one and two colors.
- **Close** (or the window's own close button) puts the editor away. If you have
  unsaved changes when you close the editor, switch models, or quit, ChromaSCAD
  asks first. If the `.json` is saved elsewhere (for example in OpenSCAD)
  while you have unsaved changes, it asks before replacing your edits.

**Compact view** (the **Compact view** button in the status bar, or **View ▸
Compact View**) hides the file browser, the set list and **Customize…**, and keeps
the toolbar, the preview and the status bar, so the log is still a click away.
With auto-render on, it makes a handy companion panel beside OpenSCAD while you
work. Click **Full view** to go back. The GUI reopens in whichever view you used
last.

| Action | macOS | Windows |
|---|---|---|
| Render | ⌘R | Ctrl+R |
| Open a model | ⌘O | Ctrl+O |
| Cancel the render | ⌘. or Esc | Ctrl+. or Esc |
| Toggle compact view | ⌘\\ | Ctrl+\\ |
| Edit parameter sets | ⌘E | Ctrl+E |
| Save parameter sets (in the editor) | ⌘S | Ctrl+S |

The window size, options, whether the log and the Output section are open, browse
folder, and recent files are remembered between sessions, in `gui_state.json`:

- **macOS:** `~/Library/Application Support/ChromaSCAD/`
- **Windows:** `%APPDATA%\ChromaSCAD\`. With Python from the Microsoft Store,
  Windows quietly moves it to
  `%LOCALAPPDATA%\Packages\PythonSoftwareFoundation.Python.3.*\LocalCache\Roaming\ChromaSCAD\`.

## Using the command line

```
python3 chromascad.py MODEL.scad [options]
```

On Windows, use `python` instead of `python3`.

**Common tasks:**

| To do this | Run |
|---|---|
| Render every color of every set | `python3 chromascad.py model.scad` |
| Preview what would be rendered | `python3 chromascad.py model.scad --list` |
| Render only some sets | `python3 chromascad.py model.scad -s small -s large` |
| Write the outputs somewhere else | `python3 chromascad.py model.scad -o ~/prints` |
| Get just the 3MF | `python3 chromascad.py model.scad --no-stl` |
| Get just the STLs | `python3 chromascad.py model.scad --no-3mf` |
| Also put every set in one 3MF | `python3 chromascad.py model.scad --merge` |
| Get only the all-sets 3MF | `python3 chromascad.py model.scad --merge --no-3mf --no-stl` |

**All options:**

| Option | What it does |
|---|---|
| `-s NAME`, `--set NAME` | Render only this parameter set. Repeat it for more sets. Default: all sets. |
| `-o DIR`, `--out DIR` | Output folder. Default: next to the `.scad` file. |
| `-c N`, `--colors N` | Use this color count instead of the one in the model or set. |
| `-j N`, `--jobs N` | How many OpenSCAD renders to run at once. Default: one per CPU core. |
| `--no-3mf` | Skip the 3MF for each parameter set. |
| `--3mf` | Build a 3MF for each parameter set. This is the default unless `config.json` turns it off. |
| `--merge` | Also build `<model>_all_sets.3mf`, with every set as its own object. Needs parameter sets. |
| `--no-merge` | Skip the all-sets 3MF. This is the default unless `config.json` turns it on. |
| `--no-stl` | Delete the per-color STLs once the 3MFs are built. |
| `--subfolders` | Put each parameter set in its own folder (the default). |
| `--flat` | Put every output in one folder. |
| `--openscad PATH` | Use this OpenSCAD program. |
| `--list` | Show the sets, colors, and files that would be produced, and render nothing. |
| `--dry-run` | Print the OpenSCAD commands, and render nothing. |
| `-v`, `--verbose` | Show OpenSCAD's full output for every render. |

**Exit codes:** `0` means everything rendered, `1` means at least one render
failed, and `2` means a problem with the command or the model's setup (for
example, an unknown set name).

## Output files

By default, outputs go next to the model, with one folder per parameter set:

```
examples/
├── demo.scad
├── demo.json
├── small/
│   ├── demo_small_1.stl
│   ├── demo_small_2.stl
│   ├── demo_small_3.stl
│   └── demo_small.3mf
└── large/
    ├── demo_large_1.stl
    ├── demo_large_2.stl
    ├── demo_large_3.stl
    └── demo_large.3mf
```

- The number in each STL's name is its color, matching `CC_COLOR`.
- With `--flat`, the same files go straight into the output folder.
- A model without a JSON file produces `model_1.stl`, `model_2.stl`, and so on, plus `model.3mf`.
- With `--merge`, `demo_all_sets.3mf` goes next to the set folders. It holds one
  object per set (`demo small` and `demo large`), each made of one part per color.
  The sets are laid out in a row, 10 mm apart, so they don't overlap on the plate.
- Set names are adjusted where needed to make safe file names on every system.

**In the slicer:** open a set's 3MF and you'll see one object made of one part per
color, already aligned. The all-sets 3MF has one such object per set. Assign a
filament to each part and slice. The parts are named `color_1`, `color_2`, and so
on, though some slicers show the object's name for every part instead.

**When something goes wrong:**

- A color that comes out empty gives a warning and is left out of the 3MF.
- A render that fails, including a failed `assert()` in the model, is reported with
  OpenSCAD's error message. That set's 3MF isn't built, and the set is left out
  of the all-sets 3MF.
- OpenSCAD warnings are shown even when a render succeeds.

Re-rendering an unchanged model gives a byte-for-byte identical 3MF, so version
control only sees real changes.

## Configuration

`config.json` sets the command-line defaults. Options on the command line
override it. The GUI's own options take priority too, but it still uses
`openscad_path`.

ChromaSCAD reads two `config.json` files, if they exist: the one in the
ChromaSCAD folder, then your own in the settings folder below. A key in your own
file wins. Use your own file for settings that should outlast an update or a
rebuilt app:

- **macOS:** `~/Library/Application Support/ChromaSCAD/config.json`
- **Windows:** `%APPDATA%\ChromaSCAD\config.json`
- **Linux:** `~/.config/chromascad/config.json`

It only needs the keys you want to change, for example
`{ "openscad_path": "/Applications/OpenSCAD-Nightly.app/Contents/MacOS/OpenSCAD" }`.

| Key | Meaning |
|---|---|
| `openscad_path` | The OpenSCAD program to use. Leave it empty to search automatically. |
| `separate_subfolders` | `true` gives each parameter set its own folder, like `--subfolders`. |
| `render_combined_colors` | `true` builds a 3MF for each parameter set by default. |
| `merge_sets` | `true` also builds the all-sets 3MF by default, like `--merge`. |
| `jobs` | Renders to run at once. `0` means one per CPU core. |

When `openscad_path` is empty, ChromaSCAD looks for `openscad` or `openscad-nightly`
on your PATH, then in the standard install locations:

- **macOS:** `/Applications/OpenSCAD.app`, then `/Applications/OpenSCAD-Nightly.app`.
- **Windows:** `OpenSCAD` and `OpenSCAD (Nightly)` under `Program Files`,
  `Program Files (x86)`, and `%LOCALAPPDATA%`, plus `%LOCALAPPDATA%\Programs\OpenSCAD`.
  It uses `openscad.com`, the console version, so OpenSCAD's messages appear in
  the output.

## Troubleshooting

- **"OpenSCAD not found":** set `openscad_path` in `config.json`, or pass
  `--openscad PATH`.
- **Only one color was rendered:** check that `CC_COLOR_COUNT` is a plain number
  at the start of its own line, like `CC_COLOR_COUNT = 3;`.
- **A color produced no geometry:** no `if` block drew anything for that color.
  Check the `CC_COLOR` numbers in your blocks against `CC_COLOR_COUNT`.
- **A part is missing a cut, or a cutting shape shows up as a solid part:** a
  color's `if` block is inside a `difference()` or `intersection()`. Move it
  outside, so it wraps the whole part.
- **The GUI doesn't start:** run `python3 chromascad_gui.py` (or
  `python chromascad_gui.py` on Windows) from a terminal to see the error. If Tk
  is missing, install Python from python.org.

### Platform notes

- **Windows:** Microsoft Store Python has no `py` command, so these instructions
  use `python`. `ChromaSCAD.bat` tries `pyw` first, then `pythonw`, so it works
  either way.
- **Linux:** not officially supported yet. The code includes Linux handling: it
  looks for OpenSCAD in `/usr/bin`, `/usr/local/bin`, and `/snap/bin`, keeps GUI
  settings in `~/.config/chromascad/`, and needs `python3-tk` or `python3-tkinter`
  for the GUI. It hasn't been tested there, though, and Flatpak and AppImage
  installs of OpenSCAD aren't found automatically. With Tk 8.6, the mouse wheel
  doesn't scroll the set list or the editor; use their scrollbars.

## Contributing

Bug reports and pull requests are welcome. Please keep ChromaSCAD standard-library
only, and keep rendering logic in `chromascad.py` (the GUI is a thin wrapper
around it). Run the tests before sending changes:

```
python3 -m unittest discover -s tests -v
```

Tests that need OpenSCAD are skipped if it isn't installed, and GUI tests are
skipped when Tk or a display isn't available.

To change the icon, replace `icons/chromascad.png` with a new 1024×1024 PNG and
run `zsh icons/make_icons.sh` on a Mac. It rebuilds the app's icon and the one
the GUI shows in the Dock while it runs.

## License

Copyright (C) 2026 Matt Owens

ChromaSCAD is free software, licensed under the
[GNU General Public License v3.0 or later](LICENSE). You can use, change, and share
it, but anything you distribute that's based on it must also be released under the
GPL, with its source code.
