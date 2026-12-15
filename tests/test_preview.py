# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for chromascad_preview.py (no OpenSCAD or Tk needed)."""

from __future__ import annotations

import unittest

from helpers import TempDirCase, cs, cube_stl

import chromascad_preview as pv


class LoadPartsTests(TempDirCase):
    def plan(self) -> cs.SetPlan:
        scad = self.model("cube(1);\n")
        return cs.plan(scad, "openscad", None, {cs.DEFAULT_SET: {}}, self.tmp / "out", True, 3)[0]

    def test_reads_stls_per_color(self):
        plan = self.plan()
        cube_stl(plan.jobs[0].stl, (0, 0, 0), 10)
        cube_stl(plan.jobs[2].stl, (0, 0, 10), 2)
        parts = pv.load_parts(plan)
        self.assertEqual(set(parts), {1, 2, 3})
        self.assertIsNone(parts[2])
        self.assertEqual(len(parts[1][1]), 12)
        self.assertEqual(len(parts[3][1]), 12)

    def test_falls_back_to_3mf(self):
        plan = self.plan()
        s1 = cube_stl(plan.jobs[0].stl, (0, 0, 0), 10)
        s3 = cube_stl(plan.jobs[2].stl, (0, 0, 10), 2)
        cs.write_3mf(plan.threemf, [(1, s1), (3, s3)], "m")
        s1.unlink()
        s3.unlink()
        parts = pv.load_parts(plan)
        self.assertEqual(set(parts), {1, 2, 3})
        self.assertIsNone(parts[2])
        self.assertEqual(len(parts[1][1]), 12)
        self.assertEqual(len(parts[1][0]), 8)

    def test_nothing_rendered(self):
        self.assertEqual(pv.load_parts(self.plan()), {})


if __name__ == "__main__":
    unittest.main()
