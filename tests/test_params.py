# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for chromascad_params.py: Customizer parsing and the parameter-set editor."""

from __future__ import annotations

import json
import time
import unittest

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


if __name__ == "__main__":
    unittest.main()
