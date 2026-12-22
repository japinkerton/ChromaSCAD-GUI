# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for chromascad_editor.py, the parameter editor window. Skipped without Tk or a display."""

from __future__ import annotations

import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from helpers import TempDirCase

try:
    import tkinter as tk
    # Don't probe by opening and closing a window: on macOS a later Tk window then crashes.
    HAVE_TK = sys.platform in ("darwin", "win32") or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
except ImportError:
    HAVE_TK = False

if HAVE_TK:
    import chromascad_editor as ed

from test_params import SWATCH_FIXTURE

BASIC = {"SWATCH_DIAMETER": "50", "LABEL_STYLE": "Engrave", "LABEL_LINE_1": "Hobby Lobby PLA", "CC_COLOR_COUNT": "1"}


@unittest.skipUnless(HAVE_TK, "Tk or a display is not available")
class EditorCase(TempDirCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = tk.Tk()
        self.root.withdraw()
        self.saved_calls = 0
        self.state: dict = {}
        self.win = ed.EditorWindow(self.root, self.state, self.on_saved)

    def tearDown(self) -> None:
        self.root.destroy()
        super().tearDown()

    def on_saved(self) -> None:
        self.saved_calls += 1

    def load(self, source: str = SWATCH_FIXTURE, sets: dict | None = None):
        self.scad = self.model(source, sets=sets)
        self.json = self.scad.with_suffix(".json")
        self.win.load(self.scad)
        self.root.update()
        return self.win

    def disabled(self, name: str) -> bool:
        return all(w.instate(["disabled"]) for w in self.win.rows[name].inputs)

    def current(self) -> dict:
        return self.win.editor.sets[self.win.set_var.get()]


class EditorTests(EditorCase):
    def test_shows_sections_and_rows(self):
        self.load(sets={"Basic": dict(BASIC)})
        self.assertEqual(set(self.win.rows), {"SWATCH_DIAMETER", "LABEL_STYLE", "LABEL_LINE_1", "CC_COLOR_COUNT"})
        self.assertEqual(self.win.set_var.get(), "Basic")
        self.assertEqual(self.win.rows["LABEL_LINE_1"].var.get(), "Hobby Lobby PLA")

    def test_editing_a_row_updates_the_set(self):
        self.load(sets={"Basic": dict(BASIC)})
        self.win.rows["LABEL_LINE_1"].var.set("PLA")
        self.assertEqual(self.current()["LABEL_LINE_1"], "PLA")
        self.assertTrue(self.win.editor.dirty)

    def test_color_control_locked_until_unlocked(self):
        self.load(sets={"Basic": dict(BASIC)})
        self.assertTrue(self.disabled("CC_COLOR_COUNT"))
        self.assertFalse(self.disabled("SWATCH_DIAMETER"))
        self.win.unlock_var.set(True)
        self.root.update()
        self.assertFalse(self.disabled("CC_COLOR_COUNT"))
        self.win.load(self.scad)
        self.assertFalse(self.win.unlock_var.get())
        self.assertTrue(self.disabled("CC_COLOR_COUNT"))

    def test_dropdown_maps_label_to_value(self):
        self.load("N = 10; // [10:Small, 20:Large]\n", sets={"s": {}})
        row = self.win.rows["N"]
        self.assertEqual(row.var.get(), "Small")
        row.var.set("Large")
        self.assertEqual(self.current()["N"], "20")

    def test_vector_elements_join(self):
        self.load("V = [1, 2, 3];\n", sets={"s": {}})
        box = self.win.rows["V"].inputs[1]
        box.delete(0, "end")
        box.insert(0, "5")
        self.assertEqual(self.current()["V"], "[1, 5, 3]")

    def test_new_set_from_defaults(self):
        self.load(sets={"Basic": dict(BASIC)})
        with mock.patch.object(ed.simpledialog, "askstring", return_value="Elegoo PETG"):
            self.win.do_new()
        self.assertEqual(self.win.set_var.get(), "Elegoo PETG")
        self.assertEqual(self.current()["LABEL_LINE_1"], "PETG")
        self.assertEqual(self.win.rows["LABEL_LINE_1"].var.get(), "PETG")

    def test_duplicate_and_rename(self):
        self.load(sets={"Basic": dict(BASIC)})
        with mock.patch.object(ed.simpledialog, "askstring", return_value="Copy"):
            self.win.do_duplicate()
        self.assertEqual(self.current()["LABEL_LINE_1"], "Hobby Lobby PLA")
        with mock.patch.object(ed.simpledialog, "askstring", return_value="Renamed"):
            self.win.do_rename()
        self.assertEqual(list(self.win.editor.sets), ["Basic", "Renamed"])
        self.assertEqual(self.win.set_var.get(), "Renamed")

    def test_bad_name_shows_error(self):
        self.load(sets={"Basic": dict(BASIC)})
        with mock.patch.object(ed.simpledialog, "askstring", return_value="Basic"), \
                mock.patch.object(ed.messagebox, "showerror") as err:
            self.win.do_new()
        err.assert_called_once()
        self.assertEqual(list(self.win.editor.sets), ["Basic"])

    def test_delete_asks_and_last_is_refused(self):
        self.load(sets={"a": {}, "b": {}})
        with mock.patch.object(ed.messagebox, "askyesno", return_value=True):
            self.win.do_delete()
        self.assertEqual(list(self.win.editor.sets), ["b"])
        self.assertEqual(self.win.set_var.get(), "b")
        with mock.patch.object(ed.messagebox, "askyesno", return_value=True), \
                mock.patch.object(ed.messagebox, "showerror") as err:
            self.win.do_delete()
        err.assert_called_once()
        self.assertEqual(list(self.win.editor.sets), ["b"])

    def test_save_with_bad_number_shows_error(self):
        self.load(sets={"Basic": dict(BASIC)})
        before = self.json.read_bytes()
        self.win.rows["SWATCH_DIAMETER"].var.set("abc")
        with mock.patch.object(ed.messagebox, "showerror") as err:
            self.assertFalse(self.win.do_save())
        err.assert_called_once()
        self.assertEqual(self.json.read_bytes(), before)
        self.assertEqual(self.saved_calls, 0)

    def test_save_calls_on_saved(self):
        self.load(sets={"Basic": dict(BASIC)})
        self.win.rows["LABEL_LINE_1"].var.set("PLA")
        self.assertTrue(self.win.do_save())
        self.assertEqual(self.saved_calls, 1)
        saved = json.loads(self.json.read_text())["parameterSets"]["Basic"]
        self.assertEqual(saved["LABEL_LINE_1"], "PLA")
        self.assertFalse(self.win.editor.dirty)

    def test_confirm_discard(self):
        self.load(sets={"Basic": dict(BASIC)})
        self.assertTrue(self.win.confirm_discard())  # nothing to lose
        self.win.rows["LABEL_LINE_1"].var.set("PLA")
        with mock.patch.object(ed.messagebox, "askyesnocancel", return_value=None):
            self.assertFalse(self.win.confirm_discard())
        self.assertTrue(self.win.editor.dirty)
        with mock.patch.object(ed.messagebox, "askyesnocancel", return_value=True):
            self.assertTrue(self.win.confirm_discard())
        self.assertEqual(json.loads(self.json.read_text())["parameterSets"]["Basic"]["LABEL_LINE_1"], "PLA")
        self.win.rows["LABEL_LINE_1"].var.set("Other")
        with mock.patch.object(ed.messagebox, "askyesnocancel", return_value=False):
            self.assertTrue(self.win.confirm_discard())
        self.assertFalse(self.win.editor.dirty)

    def test_no_json_shows_hint_and_new_creates_set(self):
        self.load(sets=None)
        self.assertIn("Click New", self.win.hint_var.get())
        self.assertTrue(self.disabled("LABEL_LINE_1"))
        with mock.patch.object(ed.simpledialog, "askstring", return_value="First"):
            self.win.do_new()
        self.assertFalse(self.disabled("LABEL_LINE_1"))
        self.assertTrue(self.win.do_save())
        self.assertTrue(self.json.exists())

    def test_no_params_shows_hint(self):
        self.load("cube(10);\n", sets=None)
        self.assertIn("No Customizer parameters", self.win.hint_var.get())

    def test_unreadable_json_shows_error(self):
        self.scad = self.model(SWATCH_FIXTURE)
        self.scad.with_suffix(".json").write_text("{bad")
        self.win.load(self.scad)
        self.assertIn("invalid JSON", self.win.hint_var.get())
        self.assertTrue(self.win.save_btn.instate(["disabled"]))

    def test_unreadable_scad_shows_error_then_params(self):
        self.scad = self.model(SWATCH_FIXTURE)
        with mock.patch.object(ed.cp, "scad_params", side_effect=OSError(11, "Resource deadlock avoided")):
            self.win.load(self.scad)
            self.assertEqual(self.win.rows, {})
            self.assertIn("Couldn't read model.scad", self.win.hint_var.get())
            self.assertIn("iCloud", self.win.hint_var.get())
            self.win.file_changed()
            self.assertIn("Couldn't read", self.win.hint_var.get())
        self.win.file_changed()  # the next check reads it
        self.assertIn("LABEL_LINE_1", self.win.rows)
        self.assertIn("Click New", self.win.hint_var.get())

    def test_everything_fits_the_smallest_window(self):
        long_error = "{" + "x" * 300  # a broken .json gives a long error message
        for setup in ({"Basic": dict(BASIC)}, long_error):
            if isinstance(setup, str):
                self.scad.with_suffix(".json").write_text(setup)
                self.win.load(self.scad)
            else:
                self.load(sets=setup)
            self.win.deiconify()
            for width in (int(ed.DEFAULT_GEOMETRY.split("x")[0]), self.win.minsize()[0]):
                self.win.geometry(f"{width}x640")
                self.root.update()
                self.assertEqual(self.win.winfo_width(), width)
                for child in self.win.pack_slaves():
                    self.assertLessEqual(child.winfo_reqwidth(), width, (str(setup)[:20], width, child))

    def test_one_wheel_notch_scrolls_a_little(self):
        self.load(sets={"Basic": dict(BASIC)})
        self.win.deiconify()
        self.win.geometry("420x320")
        self.root.update()
        first, last = self.win.canvas.yview()
        self.assertEqual(first, 0.0)
        self.assertLess(last, 1.0)  # the rows don't all fit
        self.win.on_wheel(SimpleNamespace(delta=-120))
        moved = self.win.canvas.yview()[0]
        self.assertGreater(moved, 0.0)
        self.assertLess(moved, last / 2)  # well under a page (one page is `last`)
        self.assertLess(self.win.canvas.yview()[1], 1.0)  # and nowhere near the end

    def test_wheel_units_on_each_tk(self):
        with mock.patch.object(ed, "SMALL_WHEEL_DELTAS", False):  # Tk 9, or Tk 8.6 on Windows
            self.assertEqual([ed.wheel_units(d) for d in (-120, 120, -240, -30, 30, 0)], [1, -1, 2, 1, -1, 0])
        with mock.patch.object(ed, "SMALL_WHEEL_DELTAS", True):  # Tk 8.6 on macOS
            self.assertEqual([ed.wheel_units(d) for d in (-1, 1, -3, 0)], [1, -1, 3, 0])

    def test_close_remembers_geometry(self):
        self.load(sets={"Basic": dict(BASIC)})
        self.win.deiconify()
        self.root.update()
        self.win.close()
        self.assertFalse(self.win.winfo_ismapped())
        self.assertIn("editor_geometry", self.state)

    def test_close_button_closes_the_window(self):
        self.load(sets={"Basic": dict(BASIC)})
        self.win.deiconify()
        self.root.update()
        self.win.close_btn.invoke()
        self.assertFalse(self.win.winfo_ismapped())
        self.assertIn("editor_geometry", self.state)

    def test_close_button_asks_about_unsaved_changes(self):
        self.load(sets={"Basic": dict(BASIC)})
        self.win.deiconify()
        self.root.update()
        with mock.patch.object(self.win, "confirm_discard", return_value=False) as ask:
            self.win.close_btn.invoke()
        ask.assert_called_once()
        self.assertTrue(self.win.winfo_ismapped())  # cancelled: still open


if __name__ == "__main__":
    unittest.main()
