# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for chromascad_params.py: Customizer parsing and the parameter-set editor."""

from __future__ import annotations

import json
import time
import unittest
from unittest import mock

from helpers import TempDirCase, cs

import chromascad_params as cp

SWATCH_FIXTURE = """// Swatch-like model
/* [Swatch Body] */
//Overall diameter
SWATCH_DIAMETER = 50;

/* [Label] */
//Inlay or engrave
LABEL_STYLE = "Inlay"; //["Inlay","Engrave"]

//Front text
LABEL_LINE_1 = "PETG";

/* [Color Control] */
CC_COLOR_COUNT = 2;

/* [Hidden] */
swatchRadius = SWATCH_DIAMETER / 2;

module m() { INNER = 3; }
m();
"""


def by_name(text: str) -> dict[str, cp.Param]:
    return {p.name: p for p in cp.parse_params(text)}


class ParseTests(unittest.TestCase):
    def test_reads_names_defaults_kinds_sections(self):
        params = cp.parse_params(SWATCH_FIXTURE)
        self.assertEqual([p.name for p in params],
                         ["SWATCH_DIAMETER", "LABEL_STYLE", "LABEL_LINE_1", "CC_COLOR_COUNT"])
        d = params[0]
        self.assertEqual((d.default, d.kind, d.section, d.description),
                         ("50", "number", "Swatch Body", "Overall diameter"))
        line = by_name(SWATCH_FIXTURE)["LABEL_LINE_1"]
        self.assertEqual((line.default, line.kind, line.section), ("PETG", "string", "Label"))

    def test_hidden_and_expressions_and_module_bodies_skipped(self):
        names = set(by_name(SWATCH_FIXTURE))
        self.assertNotIn("swatchRadius", names)
        self.assertNotIn("INNER", names)
        self.assertNotIn("X", by_name("A = 1;\nX = A + 1;\n"))

    def test_dropdowns(self):
        self.assertEqual(by_name(SWATCH_FIXTURE)["LABEL_STYLE"].options,
                         (("Inlay", "Inlay"), ("Engrave", "Engrave")))
        self.assertEqual(by_name("N = 10; // [10:Small, 20:Large]\n")["N"].options,
                         (("10", "Small"), ("20", "Large")))
        self.assertEqual(by_name('S = "a"; // [a, b]\n')["S"].options, (("a", "a"), ("b", "b")))

    def test_ranges_and_steps(self):
        p = by_name('A = 5; // [10]\nB = 5; // [1:9]\nC = 5; // [0:0.5:10]\nD = 5; // .5\nT = "ab"; // 8\n')
        self.assertEqual((p["A"].minimum, p["A"].maximum), (0, 10))
        self.assertEqual((p["B"].minimum, p["B"].maximum, p["B"].step), (1, 9, None))
        self.assertEqual((p["C"].minimum, p["C"].step, p["C"].maximum), (0, 0.5, 10))
        self.assertEqual(p["D"].step, 0.5)
        self.assertEqual(p["T"].max_length, 8)
        for name in "ABCD":
            self.assertEqual(p[name].options, ())

    def test_bool_and_vector(self):
        p = by_name("F = true;\nV = [1, 2.5, 3];\n")
        self.assertEqual((p["F"].kind, p["F"].default), ("bool", "true"))
        self.assertEqual((p["V"].kind, p["V"].default), ("vector", "[1, 2.5, 3]"))

    def test_string_with_semicolon_slashes_and_quotes(self):
        p = by_name('L = "a;b // c \\"q\\""; // [x, y]\n')["L"]
        self.assertEqual(p.default, 'a;b // c "q"')
        self.assertEqual(len(p.options), 2)

    def test_description_only_from_line_directly_above(self):
        p = by_name("// far away\n\nA = 1;\n")["A"]
        self.assertEqual(p.description, "")

    def test_locked(self):
        p = by_name(SWATCH_FIXTURE)
        self.assertTrue(p["CC_COLOR_COUNT"].locked)
        self.assertFalse(p["SWATCH_DIAMETER"].locked)

    def test_check_value(self):
        p = by_name('N = 1;\nB = true;\nV = [1, 2];\nS = "s";\n')
        self.assertIsNone(cp.check_value(p["N"], "1.5"))
        self.assertIsNone(cp.check_value(p["N"], "-2"))
        self.assertIsNotNone(cp.check_value(p["N"], "abc"))
        self.assertIsNone(cp.check_value(p["B"], "true"))
        self.assertIsNone(cp.check_value(p["B"], "false"))
        self.assertIsNotNone(cp.check_value(p["B"], "yes"))
        self.assertIsNone(cp.check_value(p["V"], "[1, 2]"))
        self.assertIsNotNone(cp.check_value(p["V"], "[1, x]"))
        self.assertIsNone(cp.check_value(p["S"], "anything ; at all"))


BASIC = {"SWATCH_DIAMETER": "50.000000000000001", "LABEL_STYLE": "Engrave", "LABEL_LINE_1": "Hobby Lobby PLA",
         "CC_COLOR_COUNT": "1"}


class SetEditorTests(TempDirCase):
    def make(self, sets: dict | None = None) -> cp.SetEditor:
        self.scad = self.model(SWATCH_FIXTURE, sets=sets)
        self.json = self.scad.with_suffix(".json")
        return cp.SetEditor(self.scad)

    def saved(self) -> dict:
        return json.loads(self.json.read_text(encoding="utf-8"))

    def test_untouched_values_keep_their_text(self):
        ed = self.make({"Basic": dict(BASIC)})
        ed.set_value("Basic", "LABEL_LINE_1", "PLA")
        ed.save()
        saved = self.saved()["parameterSets"]["Basic"]
        self.assertEqual(saved["SWATCH_DIAMETER"], "50.000000000000001")
        self.assertEqual(saved["LABEL_LINE_1"], "PLA")

    def test_saved_keys_sorted_and_all_params_present(self):
        ed = self.make({"s": {"LABEL_LINE_1": "x"}})
        ed.set_value("s", "LABEL_LINE_1", "y")
        ed.save()
        saved = self.saved()["parameterSets"]["s"]
        self.assertEqual(list(saved), sorted(p.name for p in ed.params))
        self.assertEqual(saved["SWATCH_DIAMETER"], "50")

    def test_unknown_keys_kept(self):
        ed = self.make({"s": {"OLD_PARAM": "1"}})
        ed.set_value("s", "LABEL_LINE_1", "y")
        ed.save()
        self.assertEqual(self.saved()["parameterSets"]["s"]["OLD_PARAM"], "1")

    def test_extra_top_level_keys_kept(self):
        self.scad = self.model(SWATCH_FIXTURE)
        self.json = self.scad.with_suffix(".json")
        self.json.write_text(json.dumps({"fileFormatVersion": "1", "parameterSets": {"s": {}}, "note": "hi"}))
        ed = cp.SetEditor(self.scad)
        ed.set_value("s", "LABEL_LINE_1", "y")
        ed.save()
        self.assertEqual(self.saved()["note"], "hi")
        self.assertEqual(self.saved()["fileFormatVersion"], "1")

    def test_new_set_uses_defaults(self):
        ed = self.make({"Basic": dict(BASIC)})
        self.assertEqual(ed.new_set("Fresh"), "Fresh")
        self.assertEqual(ed.sets["Fresh"], {p.name: p.default for p in ed.params})
        self.assertEqual(ed.sets["Fresh"]["LABEL_LINE_1"], "PETG")

    def test_duplicate_copies_values(self):
        ed = self.make({"Basic": dict(BASIC)})
        ed.duplicate_set("Basic", "Copy")
        self.assertEqual(ed.sets["Copy"], ed.sets["Basic"])
        ed.set_value("Copy", "LABEL_LINE_1", "z")
        self.assertEqual(ed.sets["Basic"]["LABEL_LINE_1"], "Hobby Lobby PLA")  # a real copy

    def test_rename_keeps_position(self):
        ed = self.make({"a": {}, "b": {"LABEL_LINE_1": "B"}, "c": {}})
        self.assertEqual(ed.rename_set("b", "z"), "z")
        self.assertEqual(list(ed.sets), ["a", "z", "c"])
        self.assertEqual(ed.sets["z"]["LABEL_LINE_1"], "B")

    def test_delete_last_set_refused(self):
        ed = self.make({"a": {}, "b": {}})
        ed.delete_set("a")
        with self.assertRaises(ValueError):
            ed.delete_set("b")
        self.assertEqual(list(ed.sets), ["b"])

    def test_name_rules(self):
        ed = self.make({"a": {}})
        for bad in ("", "  "):
            self.assertIsNotNone(ed.name_problem(bad))
            with self.assertRaises(ValueError):
                ed.new_set(bad)
        self.assertIsNotNone(ed.name_problem("a"))
        self.assertIsNotNone(ed.name_problem(" a "))
        with self.assertRaises(ValueError):
            ed.rename_set("a", "a")
        self.assertEqual(ed.new_set("  x "), "x")
        self.assertIn("x", ed.sets)

    def test_dirty_tracking(self):
        ed = self.make({"Basic": dict(BASIC)})
        self.assertFalse(ed.dirty)
        ed.set_value("Basic", "LABEL_LINE_1", "PLA")
        self.assertTrue(ed.dirty)
        ed.set_value("Basic", "LABEL_LINE_1", "Hobby Lobby PLA")
        self.assertFalse(ed.dirty)
        ed.set_value("Basic", "LABEL_LINE_1", "PLA")
        ed.save()
        self.assertFalse(ed.dirty)

    def test_values_fill_defaults_and_differs(self):
        ed = self.make({"s": {"LABEL_LINE_1": "x"}})
        values = ed.values("s")
        self.assertEqual(values["SWATCH_DIAMETER"], "50")
        self.assertTrue(ed.differs("s", "LABEL_LINE_1"))
        self.assertFalse(ed.differs("s", "SWATCH_DIAMETER"))
        ed.reset_value("s", "LABEL_LINE_1")
        self.assertFalse(ed.differs("s", "LABEL_LINE_1"))

    def test_differs_compares_numbers_by_value(self):
        ed = self.make({"Basic": dict(BASIC)})  # SWATCH_DIAMETER "50.000000000000001", as OpenSCAD writes 50
        self.assertFalse(ed.differs("Basic", "SWATCH_DIAMETER"))
        ed.set_value("Basic", "SWATCH_DIAMETER", "50.5")
        self.assertTrue(ed.differs("Basic", "SWATCH_DIAMETER"))

    def test_save_refuses_bad_number(self):
        ed = self.make({"Basic": dict(BASIC)})
        before = self.json.read_bytes()
        ed.set_value("Basic", "SWATCH_DIAMETER", "abc")
        with self.assertRaises(ValueError) as ctx:
            ed.save()
        self.assertIn("SWATCH_DIAMETER", str(ctx.exception))
        self.assertIn("Basic", str(ctx.exception))
        self.assertEqual(self.json.read_bytes(), before)

    def test_no_json_then_save_creates_it(self):
        ed = self.make(None)
        self.assertEqual(ed.sets, {})
        self.assertIsNone(ed.error)
        ed.new_set("First")
        ed.save()
        self.assertEqual(self.saved()["fileFormatVersion"], "1")
        self.assertIn("First", self.saved()["parameterSets"])
        cs.load_param_sets(self.scad)  # and ChromaSCAD can read it

    def test_invalid_json_is_not_overwritten(self):
        for text in ("{bad", '{"fileFormatVersion": "1"}'):
            self.scad = self.model(SWATCH_FIXTURE)
            self.json = self.scad.with_suffix(".json")
            self.json.write_text(text)
            ed = cp.SetEditor(self.scad)
            self.assertIsNotNone(ed.error, text)
            with self.assertRaises(cs.ChromaError):
                ed.save()
            self.assertEqual(self.json.read_text(), text)

    def test_odd_json_shapes_and_encodings_become_errors(self):
        for data in ('{"fileFormatVersion": "1", "parameterSets": {"a": [1]}}'.encode(),
                     '{"fileFormatVersion": "1", "parameterSets": {"a": {"LABEL_LINE_1": "café"}}}'.encode("latin-1")):
            self.scad = self.model(SWATCH_FIXTURE)
            self.json = self.scad.with_suffix(".json")
            self.json.write_bytes(data)
            ed = cp.SetEditor(self.scad)
            self.assertIsNotNone(ed.error, data)
            with self.assertRaises(cs.ChromaError):
                ed.save()
            self.assertEqual(self.json.read_bytes(), data)

    def test_write_error_is_reported_and_cleaned_up(self):
        ed = self.make({"Basic": dict(BASIC)})
        before = self.json.read_bytes()
        ed.set_value("Basic", "LABEL_LINE_1", "PLA")
        with mock.patch.object(cp.os, "replace", side_effect=PermissionError("denied")):
            with self.assertRaises(cs.ChromaError) as ctx:
                ed.save()
        self.assertIn("denied", str(ctx.exception))
        self.assertEqual(self.json.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["model.json", "model.scad"])  # no .tmp left
        self.assertTrue(ed.dirty)

    def test_changed_on_disk(self):
        ed = self.make({"a": {}})
        self.assertFalse(ed.changed_on_disk())
        time.sleep(0.05)
        self.json.write_text(json.dumps({"fileFormatVersion": "1", "parameterSets": {"a": {}, "b": {}}}))
        self.assertTrue(ed.changed_on_disk())
        ed.reload()
        self.assertFalse(ed.changed_on_disk())
        self.assertEqual(list(ed.sets), ["a", "b"])
        ed.set_value("a", "LABEL_LINE_1", "q")
        ed.save()
        self.assertFalse(ed.changed_on_disk())

    def test_reload_params_keeps_working_sets(self):
        ed = self.make({"a": {}})
        ed.set_value("a", "LABEL_LINE_1", "edited")
        self.scad.write_text(SWATCH_FIXTURE.replace("/* [Hidden] */", "EXTRA = 7;\n/* [Hidden] */"))
        ed.reload_params()
        self.assertIn("EXTRA", [p.name for p in ed.params])
        self.assertEqual(ed.values("a")["LABEL_LINE_1"], "edited")

    def test_unreadable_scad_is_reported_and_retried(self):
        # An iCloud Drive file that hasn't downloaded yet can fail to read.
        not_yet = OSError(11, "Resource deadlock avoided")
        self.scad = self.model(SWATCH_FIXTURE)
        with mock.patch.object(cp, "scad_params", side_effect=not_yet):
            ed = cp.SetEditor(self.scad)
            self.assertEqual(ed.params, [])
            self.assertIn("Couldn't read model.scad", ed.scad_error)
            self.assertIn("deadlock", ed.scad_error)
            self.assertTrue(ed.scad_changed())  # keeps trying while it can't be read
            self.assertFalse(ed.reload_params())  # same failure: nothing new to show
        self.assertTrue(ed.reload_params())
        self.assertIsNone(ed.scad_error)
        self.assertIn("LABEL_LINE_1", [p.name for p in ed.params])
        self.assertFalse(ed.scad_changed())
        self.assertFalse(ed.reload_params())

    def test_unreadable_scad_keeps_last_params(self):
        ed = self.make({"a": {}})
        names = [p.name for p in ed.params]
        with mock.patch.object(cp, "scad_params", side_effect=PermissionError(13, "Permission denied")):
            self.assertTrue(ed.reload_params())
        self.assertEqual([p.name for p in ed.params], names)
        self.assertIn("Permission denied", ed.scad_error)


if __name__ == "__main__":
    unittest.main()
