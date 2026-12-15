# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared fixtures for the ChromaSCAD tests (standard library only)."""

from __future__ import annotations

import json
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "chromascad.py"
sys.path.insert(0, str(ROOT))

import chromascad as cs  # noqa: E402

NS = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}

# Three stacked cubes, one per color.
THREE_COLORS = """
CC_COLOR_COUNT = 3;
CC_COLOR = 0;
SIZE = 10;
if (CC_COLOR == 0 || CC_COLOR == 1) cube([SIZE, SIZE, 1]);
if (CC_COLOR == 0 || CC_COLOR == 2) translate([0, 0, 1]) cube([SIZE / 2, SIZE / 2, 1]);
if (CC_COLOR == 0 || CC_COLOR == 3) translate([0, 0, 2]) cube([1, 1, 1]);
"""

# Color 2 has no geometry.
EMPTY_COLOR_2 = """
CC_COLOR_COUNT = 3;
CC_COLOR = 0;
if (CC_COLOR == 0 || CC_COLOR == 1) cube(10);
if (CC_COLOR == 0 || CC_COLOR == 3) translate([0, 0, 10]) cube(2);
"""

# Color 2 fails with an assert.
FAILING_COLOR_2 = """
CC_COLOR_COUNT = 2;
CC_COLOR = 0;
if (CC_COLOR == 0 || CC_COLOR == 1) cube(10);
if (CC_COLOR == 2) assert(false, "deliberate failure");
"""

# No color convention at all.
NO_COLORS = "cube([20, 10, 5]);\n"


def openscad_or_none() -> str | None:
    try:
        return cs.find_openscad(None, "")
    except cs.ChromaError:
        return None


OPENSCAD = openscad_or_none()
needs_openscad = unittest.skipUnless(OPENSCAD, "OpenSCAD not installed")


class TempDirCase(unittest.TestCase):
    """Gives each test a fresh temporary folder in self.tmp."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="chromascad-test-")
        self.tmp = Path(self._tmp.name).resolve()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def model(self, source: str, name: str = "model.scad", sets: dict | None = None,
              folder: Path | None = None) -> Path:
        folder = folder or self.tmp
        folder.mkdir(parents=True, exist_ok=True)
        scad = folder / name
        scad.write_text(source, encoding="utf-8")
        if sets is not None:
            scad.with_suffix(".json").write_text(
                json.dumps({"fileFormatVersion": "1", "parameterSets": sets}), encoding="utf-8")
        return scad

    def run_cli(self, *args: str | Path) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(CLI), *map(str, args)],
                              capture_output=True, text=True, encoding="utf-8", timeout=300)

    def files(self, folder: Path | None = None) -> list[str]:
        folder = folder or self.tmp
        return sorted(str(p.relative_to(folder)).replace("\\", "/") for p in folder.rglob("*") if p.is_file())


def read_3mf(path: Path) -> ElementTree.Element:
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        assert {"[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"} <= names, names
        return ElementTree.fromstring(z.read("3D/3dmodel.model"))


def mesh_objects(model: ElementTree.Element) -> list[ElementTree.Element]:
    return [o for o in model.iterfind("m:resources/m:object", NS) if o.find("m:mesh", NS) is not None]


def cube_stl(path: Path, origin: tuple[float, float, float], size: float) -> Path:
    """Write a binary STL of an axis-aligned cube (12 triangles, outward normals)."""
    x, y, z = origin
    s = size
    v = [(x + dx * s, y + dy * s, z + dz * s) for dx in (0, 1) for dy in (0, 1) for dz in (0, 1)]
    # vertex index = dx*4 + dy*2 + dz
    quads = [(0, 2, 6, 4), (1, 5, 7, 3), (0, 4, 5, 1), (2, 3, 7, 6), (0, 1, 3, 2), (4, 6, 7, 5)]
    tris = []
    for a, b, c, d in quads:
        tris += [(a, b, c), (a, c, d)]
    return write_stl(path, [tuple(v[i] for i in t) for t in tris])


def write_stl(path: Path, tris: list) -> Path:
    """Write a binary STL from [((x,y,z), (x,y,z), (x,y,z)), ...]."""
    path.parent.mkdir(parents=True, exist_ok=True)
    out = bytearray(80) + struct.pack("<I", len(tris))
    for tri in tris:
        out += struct.pack("<3f", 0, 0, 0)
        for p in tri:
            out += struct.pack("<3f", *p)
        out += b"\0\0"
    path.write_bytes(bytes(out))
    return path
