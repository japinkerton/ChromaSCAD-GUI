# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""Preview pictures of rendered ChromaSCAD output, in pure Python (no Tk).

Finds a parameter set's output files, loads one mesh per color, and draws them
shaded from a fixed 3/4 view into a PPM image the GUI can show.
"""

from __future__ import annotations

import math
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

import chromascad as cs

NS = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
PART_NAME = re.compile(r"^color_(\d+)$")
MAX_TRIANGLES = 60_000  # above this, parts are simplified before drawing
BACKGROUND = (0xE6, 0xE6, 0xE6)
MARGIN = 0.06  # of the picture's size, on each side
TILT = math.radians(35)  # how far the camera looks down

# Camera: orthographic, looking from front-right above (from +x, -y, +z), +z up on screen.
_C, _S = math.cos(TILT), math.sin(TILT)
_R2 = 1 / math.sqrt(2)
RIGHT = (_R2, _R2, 0.0)
UP = (-_S * _R2, _S * _R2, _C)
TOWARD = (_C * _R2, -_C * _R2, _S)  # from the model toward the viewer
_L = (-0.4, 0.6, 1.0)  # light from the upper left, slightly in front (view space)
LIGHT = tuple(c / math.sqrt(sum(x * x for x in _L)) for c in _L)


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #

def read_3mf_parts(path: Path, title: str | None = None) -> dict[int, cs.Mesh]:
    """Color -> mesh, from the mesh objects named color_<N> in a ChromaSCAD 3MF.
    With title, only the parts of the object with that name: one set of a merged 3MF."""
    with zipfile.ZipFile(path) as z:
        root = ElementTree.fromstring(z.read("3D/3dmodel.model"))
    wanted = None
    if title is not None:
        wanted = {c.get("objectid") for obj in root.iterfind("m:resources/m:object", NS)
                  if obj.get("name") == title for c in obj.iterfind("m:components/m:component", NS)}
    parts: dict[int, cs.Mesh] = {}
    for obj in root.iterfind("m:resources/m:object", NS):
        m = PART_NAME.match(obj.get("name", ""))
        mesh = obj.find("m:mesh", NS)
        if not m or mesh is None or (wanted is not None and obj.get("id") not in wanted):
            continue
        verts = [(float(v.get("x")), float(v.get("y")), float(v.get("z")))
                 for v in mesh.iterfind("m:vertices/m:vertex", NS)]
        faces = [(int(t.get("v1")), int(t.get("v2")), int(t.get("v3")))
                 for t in mesh.iterfind("m:triangles/m:triangle", NS)]
        parts[int(m.group(1))] = (verts, faces)
    return parts


def load_parts(plan: cs.SetPlan, since: float | None = None) -> dict[int, cs.Mesh | None]:
    """A mesh for every color 1..plan.colors (None where a color has no geometry),
    read from the set's STLs, or from its 3MF when no STLs were kept, or else from
    its part of the merged 3MF. {} when
    nothing has been rendered. With since (a time.time() value), files older than
    that are left over from an earlier render and are ignored."""
    def fresh(path: Path) -> bool:
        return path.is_file() and (since is None or path.stat().st_mtime >= since)

    stls = {job.color: job.stl for job in plan.jobs}
    if any(fresh(p) for p in stls.values()):
        found = {c: cs.read_stl(p) for c, p in stls.items() if fresh(p) and p.stat().st_size}
    elif fresh(plan.threemf):
        found = read_3mf_parts(plan.threemf)
    elif plan.merged and fresh(plan.merged):
        found = read_3mf_parts(plan.merged, plan.title)
        if not found:  # the set was left out: it failed or had no geometry
            return {}
    else:
        return {}
    return {c: found.get(c) for c in range(1, plan.colors + 1)}


# --------------------------------------------------------------------------- #
# Drawing
# --------------------------------------------------------------------------- #

@dataclass
class Picture:
    width: int
    height: int
    ppm: bytes  # a binary PPM (P6), which Tk's PhotoImage reads directly
    simplified: bool


def _header(width: int, height: int) -> bytes:
    return f"P6\n{width} {height}\n255\n".encode("ascii")


def pixel(pic: Picture, x: int, y: int) -> tuple[int, int, int]:
    i = len(_header(pic.width, pic.height)) + 3 * (y * pic.width + x)
    return pic.ppm[i], pic.ppm[i + 1], pic.ppm[i + 2]


def _rgb(color: int) -> tuple[int, int, int]:
    h = cs.PALETTE[(color - 1) % len(cs.PALETTE)].lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def simplify(mesh: cs.Mesh, budget: int) -> cs.Mesh:
    """Fewer triangles by vertex clustering: snap vertices to a grid, merge each
    cell's vertices into their mean, and drop faces that collapse. The grid
    coarsens until the mesh is within budget."""
    verts, faces = mesh
    if len(faces) <= budget or not verts:
        return mesh
    lo = [min(v[i] for v in verts) for i in range(3)]
    extent = max(max(v[i] for v in verts) - lo[i] for i in range(3))
    if extent <= 0:
        return [verts[0]], []
    cell = extent / max(2.0, math.sqrt(budget / 2))
    while True:
        cell_of: dict[tuple[int, int, int], int] = {}
        sums: list[list[float]] = []
        remap = []
        for x, y, z in verts:
            key = (int((x - lo[0]) // cell), int((y - lo[1]) // cell), int((z - lo[2]) // cell))
            i = cell_of.get(key)
            if i is None:
                i = cell_of[key] = len(sums)
                sums.append([0.0, 0.0, 0.0, 0])
            s = sums[i]
            s[0] += x; s[1] += y; s[2] += z; s[3] += 1
            remap.append(i)
        seen = set()
        new_faces = []
        for a, b, c in faces:
            f = (remap[a], remap[b], remap[c])
            if len(set(f)) == 3:
                key = frozenset(f)
                if key not in seen:
                    seen.add(key)
                    new_faces.append(f)
        if len(new_faces) <= budget:
            return [(s[0] / s[3], s[1] / s[3], s[2] / s[3]) for s in sums], new_faces
        cell *= 2


def _share_budget(parts: dict[int, cs.Mesh], budget: int) -> dict[int, cs.Mesh]:
    """Simplify only the parts that need it: smallest first, each part takes an even
    share of what's left, and parts within their share are kept whole. A small
    part beside a huge one is therefore never simplified away."""
    out: dict[int, cs.Mesh] = {}
    left = budget
    order = sorted(parts, key=lambda c: len(parts[c][1]))
    for i, c in enumerate(order):
        share = max(1, left // (len(order) - i))
        mesh = parts[c] if len(parts[c][1]) <= share else simplify(parts[c], share)
        out[c] = mesh
        left = max(0, left - len(mesh[1]))
    return out


def render(parts: dict[int, cs.Mesh | None], hidden: set[int], width: int, height: int,
           budget: int = MAX_TRIANGLES) -> Picture:
    """Draw the visible parts, shaded in their palette colors, from the fixed 3/4 view."""
    visible = {c: m for c, m in parts.items() if m is not None and c not in hidden and m[1]}
    total = sum(len(m[1]) for m in visible.values())
    simplified = total > budget
    if simplified:
        visible = _share_budget(visible, budget)

    rx, ry, rz = RIGHT
    ux, uy, uz = UP
    tx, ty, tz = TOWARD
    projected = {c: [(x * rx + y * ry + z * rz, x * ux + y * uy + z * uz, x * tx + y * ty + z * tz)
                     for x, y, z in m[0]] for c, m in visible.items()}

    image = bytearray(bytes(BACKGROUND) * (width * height))
    if projected and any(projected.values()):
        pts = [p for ps in projected.values() for p in ps]
        lo_x, hi_x = min(p[0] for p in pts), max(p[0] for p in pts)
        lo_y, hi_y = min(p[1] for p in pts), max(p[1] for p in pts)
        span_x, span_y = hi_x - lo_x, hi_y - lo_y
        room_x, room_y = width * (1 - 2 * MARGIN), height * (1 - 2 * MARGIN)
        scales = [r / s for r, s in ((room_x, span_x), (room_y, span_y)) if s > 1e-12]
        scale = min(scales) if scales else 1.0
        mid_x, mid_y = (lo_x + hi_x) / 2, (lo_y + hi_y) / 2
        screen = {c: [(width / 2 + (x - mid_x) * scale, height / 2 - (y - mid_y) * scale, d)
                      for x, y, d in ps] for c, ps in projected.items()}
        depth = [-math.inf] * (width * height)
        for c, (_, faces) in visible.items():
            _draw(image, depth, width, height, screen[c], projected[c], faces, _rgb(c))
    return Picture(width, height, _header(width, height) + bytes(image), simplified)


def _draw(image: bytearray, depth: list[float], width: int, height: int,
          screen: list, view: list, faces: list, rgb: tuple[int, int, int]) -> None:
    lx, ly, lz = LIGHT
    for a, b, c in faces:
        # Shade from the face normal in view space; faces turned away still get lit,
        # so open or inside-out meshes show up.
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
        # Depth is a plane over the triangle: z = za + dzdx * x + dzdy * y.
        dzdx = ((z1 - z0) * (y2 - y0) - (z2 - z0) * (y1 - y0)) / area
        dzdy = ((z2 - z0) * (x1 - x0) - (z1 - z0) * (x2 - x0)) / area
        za = z0 - dzdx * x0 - dzdy * y0
        # Corners top to bottom: the long edge runs top->bottom, the short ones meet at the middle corner.
        (top_x, top_y, _), (mid_x, mid_y, _), (bot_x, bot_y, _) = sorted((screen[a], screen[b], screen[c]), key=lambda p: p[1])
        first = max(0, math.ceil(top_y - 0.5))
        last = min(height - 1, math.floor(bot_y - 0.5))
        for y in range(first, last + 1):
            # The pixels whose centres lie inside the triangle on this row form one run;
            # its ends are where the row's centre line crosses the edges.
            yc = y + 0.5
            x_long = top_x + (bot_x - top_x) * (yc - top_y) / (bot_y - top_y)
            if yc < mid_y:
                x_short = top_x + (mid_x - top_x) * (yc - top_y) / (mid_y - top_y)
            elif bot_y != mid_y:
                x_short = mid_x + (bot_x - mid_x) * (yc - mid_y) / (bot_y - mid_y)
            else:
                x_short = mid_x
            left, right = (x_long, x_short) if x_long < x_short else (x_short, x_long)
            start = max(0, math.ceil(left - 0.5))
            end = min(width - 1, math.floor(right - 0.5))
            if start > end:
                continue
            row = y * width
            i, stop = row + start, row + end + 1
            z = za + dzdx * (start + 0.5) + dzdy * yc
            if min(z, z + dzdx * (end - start)) > max(depth[i:stop]):
                # In front of everything drawn so far: fill the whole run at once.
                depth[i:stop] = [z + dzdx * j for j in range(stop - i)]
                image[3 * i:3 * stop] = shade * (stop - i)
                continue
            while i < stop:
                if z > depth[i]:
                    depth[i] = z
                    image[3 * i:3 * i + 3] = shade
                z += dzdx
                i += 1
