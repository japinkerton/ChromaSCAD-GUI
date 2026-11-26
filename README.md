# ChromaSCAD

Design multi-color / multi-material models in a single OpenSCAD file, then render
one STL per color plus a combined multi-part **3MF** ready for your slicer.

Requires Python 3.10+ and OpenSCAD. No other dependencies. Supported on macOS and
Windows.

Linux isn't officially supported yet. The code has Linux handling (it looks for
OpenSCAD in `/usr/bin`, `/usr/local/bin`, and `/snap/bin`, keeps GUI settings in
`~/.config/chromascad/`, and needs `python3-tk` or `python3-tkinter` for the GUI),
but it hasn't been tested there.

## The CC_COLOR convention

Declare two variables in a Color Control section, and wrap each color's geometry
in its own `if`. The `if` blocks can go anywhere in the model; in this example they
are grouped in one module:

```openscad
/* [Color Control] */
//This section is used to automatically render colors separately.  You shouldn't need to touch these values.
CC_COLOR_COUNT = 3;

//0 renders all colors.  Individual colors can be rendered separately by setting this to each index up to CC_COLOR_COUNT
CC_COLOR = 0;

module build()
{
    if (CC_COLOR == 0 || CC_COLOR == 1)
    {
        color("red")
        {
            base();
        }
    }
    if (CC_COLOR == 0 || CC_COLOR == 2)
    {
        color("blue")
        {
            inlay();
        }
    }
    if (CC_COLOR == 0 || CC_COLOR == 3)
    {
        color("yellow")
        {
            textLayer();
        }
    }
}

build();
```

Use separate `if` blocks, not `else if`: with `CC_COLOR = 0` every block must run so
the preview shows all colors.

ChromaSCAD runs OpenSCAD once per color with `-D CC_COLOR=n`. See `examples/demo.scad`.

A model with no `CC_COLOR_COUNT` (in the .scad or its parameter set) is rendered
as a single color: one STL with all its geometry, plus a one-part 3MF.

ChromaSCAD reads `CC_COLOR_COUNT` from the file's text rather than running the
model, so write it as a plain number (`CC_COLOR_COUNT = 3;`). A calculated value
such as `CC_COLOR_COUNT = len(COLORS);` stops the render with an error; set the
count in the parameter set or pass `-c N` instead.

## Parameter sets

If `model.json` (an OpenSCAD Customizer file) exists next to `model.scad`, every
parameter set is rendered. A set can override `CC_COLOR_COUNT`. Without a JSON,
the model renders once using its own defaults.

## Usage

```
python3 chromascad.py model.scad              # render everything
python3 chromascad.py model.scad --list       # show what would be produced
python3 chromascad.py model.scad -s large     # one parameter set (repeatable)
python3 chromascad.py model.scad -o out -j 4  # output dir, 4 parallel renders
python3 chromascad.py model.scad --no-stl     # 3MF only
python3 chromascad.py model.scad --no-3mf     # STLs only
python3 chromascad.py model.scad --flat       # no per-set subfolders
python3 chromascad.py model.scad --dry-run    # print OpenSCAD commands
```

Outputs (with subfolders): `out/<set>/<model>_<set>_<n>.stl` and `out/<set>/<model>_<set>.3mf`.

A color that renders no geometry gives a warning and is left out of the 3MF.
Any failed render makes the tool exit with code 1, and that set's 3MF is skipped.

The 3MF holds one object with one part per color, all aligned. PrusaSlicer, Orca,
and Bambu Studio load it as a single object, and you assign a filament to each part.

## config.json

Read from the script's folder. Command-line flags override it.

| key | meaning |
|---|---|
| `openscad_path` | OpenSCAD binary; empty = search PATH (`openscad`, `openscad-nightly`), then the installer's usual place: `/Applications/OpenSCAD.app` on macOS or `Program Files\OpenSCAD\openscad.com` on Windows |
| `separate_subfolders` | default for `--subfolders` / `--flat` |
| `render_combined_colors` | build the 3MF by default |
| `jobs` | parallel renders; `0` = CPU count |

## GUI

```
python3 chromascad_gui.py [model.scad]   # macOS
python chromascad_gui.py [model.scad]    # Windows
```

Or double-click `ChromaSCAD.command` (macOS) or `ChromaSCAD.bat` (Windows).

On Windows, files downloaded from the internet are marked as blocked, so double-clicking
`ChromaSCAD.bat` shows a security warning first. To clear it, open the file's
Properties and tick **Unblock**, or run `Get-ChildItem -Recurse | Unblock-File` in
PowerShell from the ChromaSCAD folder.

Browse to a `.scad` file on the left (the **Sets** column shows how many parameter
sets its JSON has), then press **Render** (⌘R) as often as you like. Every render
re-reads the `.scad` and `.json` from disk, so edits and new sets are picked up.
Untick sets to render only some of them. Options map to the CLI flags above.
⌘. or Esc cancels, stopping every OpenSCAD job.
**Compact view** (⌘\\ or View ▸ Compact View) shrinks the window to the model,
Render, a short log, and a **Full view** button. The app reopens in the last view
used. The GUI runs `chromascad.py`, so its output and files are identical to the
command line. Window size, options, the browse folder, and recent files are saved
in `gui_state.json` under `~/Library/Application Support/ChromaSCAD/` (macOS)
or `%APPDATA%\ChromaSCAD\` (Windows). Shortcuts use ⌘ on macOS and Ctrl on Windows. With Python from the Microsoft Store, Windows redirects
the Windows location to `%LOCALAPPDATA%\Packages\PythonSoftwareFoundation.Python.3.*\LocalCache\Roaming\ChromaSCAD\`;
the app finds it either way, but that's where to look in Explorer.

## Tests

```
python3 -m unittest discover -s tests -v
```

Standard library only. End-to-end tests render with OpenSCAD and are skipped if it
isn't installed; GUI tests are skipped when Tk or a display isn't available.

## License

Copyright (C) 2026 Matt Owens

ChromaSCAD is free software, licensed under the
[GNU General Public License v3.0 or later](LICENSE). You can use, change, and share
it, but anything you distribute that's based on it must also be released under the
GPL, with its source code.
