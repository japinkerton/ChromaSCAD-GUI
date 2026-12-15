# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""Preview pictures of rendered ChromaSCAD output, in pure Python (no Tk).

Finds a parameter set's output files, loads one mesh per color, and draws them
shaded from a fixed 3/4 view into a PPM image the GUI can show.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import chromascad as cs

NS = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
PART_NAME = re.compile(r"^color_(\d+)$")


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #

def read_3mf_parts(path: Path) -> dict[int, cs.Mesh]:
    """Color -> mesh, from the mesh objects named color_<N> in a ChromaSCAD 3MF."""
    with zipfile.ZipFile(path) as z:
        root = ElementTree.fromstring(z.read("3D/3dmodel.model"))
    parts: dict[int, cs.Mesh] = {}
    for obj in root.iterfind("m:resources/m:object", NS):
        m = PART_NAME.match(obj.get("name", ""))
        mesh = obj.find("m:mesh", NS)
        if not m or mesh is None:
            continue
        verts = [(float(v.get("x")), float(v.get("y")), float(v.get("z")))
                 for v in mesh.iterfind("m:vertices/m:vertex", NS)]
        faces = [(int(t.get("v1")), int(t.get("v2")), int(t.get("v3")))
                 for t in mesh.iterfind("m:triangles/m:triangle", NS)]
        parts[int(m.group(1))] = (verts, faces)
    return parts


def load_parts(plan: cs.SetPlan) -> dict[int, cs.Mesh | None]:
    """A mesh for every color 1..plan.colors (None where a color has no geometry),
    read from the set's STLs, or from its 3MF when no STLs were kept. {} when
    nothing has been rendered."""
    stls = {job.color: job.stl for job in plan.jobs}
    if any(p.is_file() for p in stls.values()):
        found = {c: cs.read_stl(p) for c, p in stls.items() if p.is_file() and p.stat().st_size}
    elif plan.threemf.is_file():
        found = read_3mf_parts(plan.threemf)
    else:
        return {}
    return {c: found.get(c) for c in range(1, plan.colors + 1)}
