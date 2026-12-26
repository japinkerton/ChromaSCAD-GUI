# Delete Outputs Implementation Plan

**Goal:** Delete a model's rendered files, or optionally every mesh in its output folder.
**Spec:** `docs/superpowers/specs/2026-12-25-clean-outputs-design.md`
**Constraints:** standard library only; Windows, macOS and Linux.

### Task 1: Finder, deletion and CLI (`chromascad.py`, `tests/test_clean.py`)
- `find_outputs(scad: Path, out_root: Path, everything: bool = False) -> Cleanup`
- `Cleanup(root, delete: list[Path], keep: list[tuple[Path, str]])`, with `size` and `describe()`
- `delete_outputs(c: Cleanup) -> tuple[list[Path], list[str]]` (deleted, errors)
- [x] Failing tests for each rule in the spec, then the code

### Task 2: Window (`chromascad_clean.py`, `chromascad_gui.py`, `tests/test_gui.py`)
- `CleanDialog(master, scad, out_root, is_running, on_deleted)`
- [x] Failing tests: default list, ticking the box, delete, cancel, unavailable in a render

### Task 3: README and full test run

## Review Focus
- Similarly named models sharing a folder
- `import("logo (1).stl")`, and names that differ in case
- No terminal to answer the question: nothing is deleted
- A file that can't be deleted: reported, and the rest still go
- Set folders that are symlinks: not followed
