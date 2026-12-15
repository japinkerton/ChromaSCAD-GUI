# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for chromascad_preview.py (no OpenSCAD or Tk needed)."""

from __future__ import annotations

import os
import time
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

    def test_files_older_than_the_render_are_ignored(self):
        plan = self.plan()
        s1 = cube_stl(plan.jobs[0].stl, (0, 0, 0), 10)
        cs.write_3mf(plan.threemf, [(1, s1)], "m")
        old = time.time() - 60
        for f in (s1, plan.threemf):
            os.utime(f, (old, old))
        self.assertEqual(pv.load_parts(plan, since=time.time() - 5), {})
        s1.unlink()  # only the old 3MF left
        self.assertEqual(pv.load_parts(plan, since=time.time() - 5), {})
        self.assertEqual(set(pv.load_parts(plan)), {1, 2, 3})  # no cut-off: anything goes

    def test_nothing_rendered(self):
        self.assertEqual(pv.load_parts(self.plan()), {})


def cube(origin=(0.0, 0.0, 0.0), size=10.0, dz=None) -> cs.Mesh:
    """An axis-aligned box mesh (size x size x dz)."""
    x, y, z = origin
    h = size if dz is None else dz
    verts = [(x + i * size, y + j * size, z + k * h) for i in (0, 1) for j in (0, 1) for k in (0, 1)]
    quads = [(0, 2, 6, 4), (1, 5, 7, 3), (0, 4, 5, 1), (2, 3, 7, 6), (0, 1, 3, 2), (4, 6, 7, 5)]
    faces = [f for a, b, c, d in quads for f in ((a, b, c), (a, c, d))]
    return verts, faces


def grid(n: int) -> cs.Mesh:
    """A flat n x n grid of squares (2*n*n triangles)."""
    verts = [(float(i), float(j), 0.0) for i in range(n + 1) for j in range(n + 1)]
    at = lambda i, j: i * (n + 1) + j
    faces = []
    for i in range(n):
        for j in range(n):
            faces += [(at(i, j), at(i + 1, j), at(i + 1, j + 1)), (at(i, j), at(i + 1, j + 1), at(i, j + 1))]
    return verts, faces


def hue(rgb) -> int:
    """Index of the dominant channel."""
    return max(range(3), key=lambda i: rgb[i])


def all_pixels(pic):
    return {pv.pixel(pic, x, y) for y in range(pic.height) for x in range(pic.width)}


class RenderTests(unittest.TestCase):
    def test_picture_size_and_format(self):
        pic = pv.render({1: cube()}, set(), 120, 80)
        header = b"P6\n120 80\n255\n"
        self.assertTrue(pic.ppm.startswith(header))
        self.assertEqual(len(pic.ppm), len(header) + 120 * 80 * 3)
        self.assertEqual((pic.width, pic.height, pic.simplified), (120, 80, False))

    def test_part_uses_palette_hue(self):
        for color, channel in ((1, 0), (2, 2)):
            pic = pv.render({color: cube()}, set(), 60, 60)
            px = pv.pixel(pic, 30, 30)
            self.assertNotEqual(px, pv.BACKGROUND)
            self.assertEqual(hue(px), channel)

    def test_hidden_part_is_not_drawn(self):
        pic = pv.render({1: cube()}, {1}, 40, 40)
        self.assertEqual(all_pixels(pic), {pv.BACKGROUND})

    def test_empty_parts_draw_background(self):
        pic = pv.render({1: None}, set(), 50, 50)
        self.assertEqual(all_pixels(pic), {pv.BACKGROUND})

    def test_flat_part_renders(self):
        tri = ([(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 10.0, 0.0)], [(0, 1, 2)])
        pic = pv.render({1: tri}, set(), 50, 50)
        self.assertGreater(len(all_pixels(pic) - {pv.BACKGROUND}), 0)
        pic = pv.render({1: cube(size=100), 2: cube((120, 0, 0), 5, dz=0.01)}, set(), 80, 80)
        self.assertGreater(len(all_pixels(pic) - {pv.BACKGROUND}), 0)
        point = ([(1.0, 1.0, 1.0)] * 3, [(0, 1, 2)])
        pv.render({1: point}, set(), 30, 30)  # a degenerate part must not raise

    def test_simplify_respects_budget(self):
        mesh = grid(100)
        self.assertEqual(len(mesh[1]), 20000)
        small = pv.simplify(mesh, 2000)
        self.assertLessEqual(len(small[1]), 2000)
        self.assertGreater(len(small[1]), 0)
        self.assertTrue(pv.render({1: mesh}, set(), 60, 60, budget=2000).simplified)

    def test_small_part_survives_simplification(self):
        big, small = grid(100), cube((45, 45, 0), 10)
        pic = pv.render({1: big, 2: small}, set(), 120, 120, budget=2000)
        self.assertTrue(pic.simplified)
        pixels = [pv.pixel(pic, x, y) for y in range(pic.height) for x in range(pic.width)]
        self.assertTrue(any(hue(p) == 2 and p != pv.BACKGROUND for p in pixels))

    def test_nearer_part_wins(self):
        # The camera looks from front-right above, i.e. from (+x, -y, +z).
        far, near = cube((0, 0, 0)), cube((30, -30, 30))
        for parts in ({1: far, 2: near}, {2: near, 1: far}):  # draw order must not matter
            pic = pv.render(parts, set(), 80, 80)
            self.assertEqual(hue(pv.pixel(pic, 40, 40)), 2)


if __name__ == "__main__":
    unittest.main()
