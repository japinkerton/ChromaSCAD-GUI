# Delete outputs: design

## Intent
Clear out a model's old renders, including ones ChromaSCAD no longer knows about, without
risking anything a re-render can't bring back. Approved by the user on 2026-12-25.

## Approaches
- **One shared finder in chromascad.py, used by the CLI and the window (chosen).** Both
  always pick the same files, and the window can show the list before anything goes.
- Window runs the CLI: matches how renders work, but the list would have to be parsed back.
- A manifest of written files: exact, but knows nothing about outputs that already exist.

Which meshes the "everything" option may delete was the user's choice: spare imports
(chosen), delete them all, or move files to the Trash.

## Behavior
- **CLI:** `--clean` (this model's outputs) and `--clean-all` (every mesh). Both list the
  files and ask; `--yes` skips the question, `--dry-run` only lists.
- **Window:** File > Delete Outputs… lists files and total size, with an unticked "Also
  delete every other STL and 3MF in this folder". Cancel is the default. Unavailable
  during a render.
- **Model's outputs:** every set (ticked or not), both layouts, any color number, the merged
  3MF, and outputs of renamed sets still in their own subfolder. Flat leftovers of renamed
  sets are ambiguous, so only "everything" removes them.
- **Everything:** `.stl` and `.3mf` in the output folder and this model's set folders, no deeper.
- **Kept and listed:** meshes imported by a `.scad` in the folders involved. Calculated
  filenames can't be detected.
- Deletion is permanent. Set folders go only if they end up empty. `.scad` and `.json`
  files are never touched.

## Calls made while building
- An import is any quoted `.stl`/`.3mf` name in a `.scad` or its `.json`, so
  `file = "logo.stl"; import(file);` and customizer values count. Imports are spared by
  both options.
- With `box.scad` and `box_lid.scad` in one folder, `box_lid_1.stl` is taken as `box_lid`'s:
  cleaning `box` keeps and lists it.
- A `.DS_Store` doesn't stop an otherwise empty set folder from being removed.
- `--clean` with `--set` is refused, since cleanup covers every set.
