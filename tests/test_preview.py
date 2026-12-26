# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for chromascad_preview.py (no OpenSCAD or Tk needed)."""

from __future__ import annotations

import math
import os
import random
import time
import unittest
from unittest import mock

from helpers import THREE_COLORS, TempDirCase, cs, cube_stl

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

    def test_falls_back_to_its_own_part_of_the_merged_3mf(self):
        scad = self.model(THREE_COLORS, sets={"a": {}, "b & <c>": {}, "gone": {}})
        json_path, sets = cs.load_param_sets(scad)
        a, b, gone = cs.plan(scad, "openscad", json_path, sets, self.tmp, True, None)
        small = cube_stl(self.tmp / "s.stl", (0, 0, 0), 1)
        big = cube_stl(self.tmp / "b.stl", (0, 0, 0), 5)
        cs.write_3mf_objects(a.merged, [(a.title, [(1, small), (3, small)]), (b.title, [(2, big)])],
                             "model", spread=True)
        parts = pv.load_parts(a)
        self.assertEqual([c for c in parts if parts[c]], [1, 3])
        self.assertEqual(max(v[0] for v in parts[1][0]), 1)
        parts = pv.load_parts(b)
        self.assertEqual([c for c in parts if parts[c]], [2])
        self.assertEqual(max(v[0] for v in parts[2][0]), 5)
        self.assertEqual(pv.load_parts(gone), {})  # left out of the merged file
        self.assertEqual(pv.load_parts(a, a.merged.stat().st_mtime + 10), {})  # from an earlier render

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


def per_pixel_draw(image, depth, width, height, screen, view, faces, rgb) -> None:
    """The preview's original rasterizer, kept as the reference: it tests every pixel
    of each triangle's bounding box. The fast one must produce exactly its pictures."""
    lx, ly, lz = pv.LIGHT
    for a, b, c in faces:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = view[a], view[b], view[c]
        nx = (by - ay) * (cz - az) - (bz - az) * (cy - ay)
        ny = (bz - az) * (cx - ax) - (bx - ax) * (cz - az)
        nz = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
        n = math.sqrt(nx * nx + ny * ny + nz * nz)
        if n == 0:
            continue
        if nz < 0:
            nx, ny, nz = -nx, -ny, -nz
        k = 0.35 + 0.65 * max(0.0, (nx * lx + ny * ly + nz * lz) / n)
        shade = bytes((min(255, int(rgb[0] * k)), min(255, int(rgb[1] * k)), min(255, int(rgb[2] * k))))
        (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) = screen[a], screen[b], screen[c]
        area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        if area == 0:
            continue
        min_x = max(0, int(math.floor(min(x0, x1, x2))))
        max_x = min(width - 1, int(math.ceil(max(x0, x1, x2))))
        min_y = max(0, int(math.floor(min(y0, y1, y2))))
        max_y = min(height - 1, int(math.ceil(max(y0, y1, y2))))
        if min_x > max_x or min_y > max_y:
            continue
        inv = 1.0 / area
        e0x, e0y = (y1 - y2), (x2 - x1)
        e1x, e1y = (y2 - y0), (x0 - x2)
        e2x, e2y = (y0 - y1), (x1 - x0)
        px0, py0 = min_x + 0.5, min_y + 0.5
        w0r = (x2 - x1) * (py0 - y1) - (y2 - y1) * (px0 - x1)
        w1r = (x0 - x2) * (py0 - y2) - (y0 - y2) * (px0 - x2)
        w2r = (x1 - x0) * (py0 - y0) - (y1 - y0) * (px0 - x0)
        for y in range(min_y, max_y + 1):
            w0, w1, w2 = w0r, w1r, w2r
            row = y * width
            for x in range(min_x, max_x + 1):
                if (w0 >= 0 and w1 >= 0 and w2 >= 0) if area > 0 else (w0 <= 0 and w1 <= 0 and w2 <= 0):
                    z = (w0 * z0 + w1 * z1 + w2 * z2) * inv
                    i = row + x
                    if z > depth[i]:
                        depth[i] = z
                        image[3 * i:3 * i + 3] = shade
                w0 += e0x
                w1 += e1x
                w2 += e2x
            w0r += e0y
            w1r += e1y
            w2r += e2y


def soup(seed: int, count: int, spread: float) -> cs.Mesh:
    """Random triangles of all sizes and shapes, many overlapping and crossing."""
    rnd = random.Random(seed)
    verts, faces = [], []
    for _ in range(count):
        cx, cy, cz = (rnd.uniform(-spread, spread) for _ in range(3))
        size = rnd.choice((0.05, 0.5, 3.0, 15.0))
        for _ in range(3):
            verts.append((cx + rnd.uniform(-size, size), cy + rnd.uniform(-size, size), cz + rnd.uniform(-size, size)))
        faces.append((len(verts) - 3, len(verts) - 2, len(verts) - 1))
    return verts, faces


class SameAsPerPixelTests(unittest.TestCase):
    """The fast drawing must give the pictures the per-pixel drawing gave. A pixel centre
    lying exactly on an edge two triangles share is a tie either may win, by rounding;
    so a pixel may differ only by taking the colour of a pixel right next to it, and
    only a handful may."""

    def assertSamePicture(self, fast, reference):
        w, h = reference.width, reference.height
        differ = 0
        for y in range(h):
            for x in range(w):
                got = pv.pixel(fast, x, y)
                if got != pv.pixel(reference, x, y):
                    differ += 1
                    around = {pv.pixel(reference, i, j)
                              for i in range(max(0, x - 1), min(w, x + 2)) for j in range(max(0, y - 1), min(h, y + 2))}
                    self.assertIn(got, around, f"pixel {x},{y} has a colour not next to it in the reference")
        if w >= 64:
            self.assertLessEqual(differ, 0.005 * w * h)

    SCENES = {
        "cube": {1: cube()},
        "near and far": {1: cube((0, 0, 0)), 2: cube((30, -30, 30))},
        "part on a plate": {1: cube((-50, -50, 0), 100, dz=2), 2: cube((0, 0, 2), 8), 3: cube((20, 20, 2), 3, dz=20)},
        "grid": {1: grid(12)},
        "soup": {1: soup(1, 150, 20), 2: soup(2, 150, 20), 3: soup(3, 40, 5)},
        "slivers": {1: ([(0, 0, 0), (40, 0.01, 0), (40, 0, 0.02), (0, 30, 0), (0.01, -30, 1)],
                        [(0, 1, 2), (0, 3, 4), (1, 3, 4)])},
    }

    def test_pictures_match_pixel_for_pixel(self):
        for name, parts in self.SCENES.items():
            for width, height in ((7, 5), (64, 48), (157, 93), (200, 260)):
                fast = pv.render(parts, set(), width, height)
                with mock.patch.object(pv, "_draw", per_pixel_draw):
                    reference = pv.render(parts, set(), width, height)
                with self.subTest(scene=name, size=(width, height)):
                    self.assertEqual(len(fast.ppm), len(reference.ppm))
                    self.assertSamePicture(fast, reference)

    def test_hidden_parts_match_too(self):
        parts = self.SCENES["part on a plate"]
        fast = pv.render(parts, {1}, 120, 90)
        with mock.patch.object(pv, "_draw", per_pixel_draw):
            reference = pv.render(parts, {1}, 120, 90)
        self.assertSamePicture(fast, reference)


if __name__ == "__main__":
    unittest.main()
