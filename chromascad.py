#!/usr/bin/env python3
# Copyright (C) 2026 Matt Owens
# SPDX-License-Identifier: GPL-3.0-or-later
"""ChromaSCAD: render multi-color / multi-material OpenSCAD models.

A model opts in by declaring two variables:

    CC_COLOR_COUNT = 3;   // how many colors/materials the model has
    CC_COLOR = 0;         // which one to render (set by ChromaSCAD via -D)

and emitting only the geometry for color CC_COLOR (1..CC_COLOR_COUNT).
ChromaSCAD renders each color to its own STL and combines them into one
multi-part 3MF per customizer parameter set. With --merge it also writes one
3MF holding every set, each as its own object with a part per color.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import unicodedata
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG = {
    "openscad_path": "",
    "separate_subfolders": True,
    "render_combined_colors": True,
    "merge_sets": False,
    "jobs": 0,  # 0 = os.cpu_count()
}
WINDOWS = os.name == "nt"
# Hide the console window each OpenSCAD job would otherwise flash on Windows.
NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}
DEFAULT_SET = "default"
PALETTE = [
    "#E53935", "#1E88E5", "#FDD835", "#43A047", "#8E24AA", "#FB8C00",
    "#00ACC1", "#F06292", "#6D4C41", "#9E9E9E", "#212121", "#FAFAFA",
]
MERGED_SUFFIX = "all_sets"  # the merged 3MF is <model>_all_sets.3mf
MERGE_GAP = 10.0  # mm between parameter sets laid out side by side in the merged 3MF
EMPTY_MARKERS = ("top level object is empty", "current top level object is empty")
# OpenSCAD reports errors such as a failed assert() on lines starting with this, but a
# top-level failure can still export geometry and exit 0, so the text is what counts.
ERROR_LINE = re.compile(r"^ERROR:", re.M)
UNSAFE_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


class ChromaError(Exception):
    """A user-facing error; printed without a traceback."""


# --------------------------------------------------------------------------- #
# Configuration & discovery
# --------------------------------------------------------------------------- #

def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    path = SCRIPT_DIR / "config.json"
    if path.exists():
        try:
            cfg.update(json.loads(path.read_text(encoding="utf-8")))
        except json.JSONDecodeError as e:
            raise ChromaError(f"{path}: invalid JSON ({e})")
    return cfg


def find_openscad(cli_path: str | None, cfg_path: str) -> str:
    for candidate in (cli_path, cfg_path):
        if candidate:
            resolved = shutil.which(candidate) or (candidate if Path(candidate).is_file() else None)
            if resolved:
                return resolved
            raise ChromaError(f"OpenSCAD not found at '{candidate}'")
    for name in ("openscad", "openscad-nightly"):
        if found := shutil.which(name):
            return found
    for candidate in standard_openscad_locations():
        if candidate.is_file():
            return str(candidate)
    raise ChromaError("OpenSCAD not found. Install it, or pass --openscad / set openscad_path in config.json.")


def standard_openscad_locations() -> list[Path]:
    """Where the official installers put OpenSCAD when it isn't on PATH."""
    if sys.platform == "darwin":
        return [Path("/Applications/OpenSCAD.app/Contents/MacOS/OpenSCAD"),
                Path("/Applications/OpenSCAD-Nightly.app/Contents/MacOS/OpenSCAD")]
    if WINDOWS:
        roots = [os.environ.get(v) for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        dirs = [Path(r) / sub for r in roots if r
                for sub in ("OpenSCAD", "OpenSCAD (Nightly)", "Programs/OpenSCAD")]
        # openscad.com is the console build: its messages reach a pipe, openscad.exe's may not.
        return [d / exe for d in dirs for exe in ("openscad.com", "openscad.exe")]
    return [Path("/usr/bin/openscad"), Path("/usr/local/bin/openscad"), Path("/snap/bin/openscad")]


def load_param_sets(scad: Path) -> tuple[Path | None, dict[str, dict]]:
    """Return (json_path, {set_name: params}). No JSON -> one implicit default set."""
    json_path = scad.with_suffix(".json")
    if not json_path.exists():
        return None, {DEFAULT_SET: {}}
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ChromaError(f"{json_path}: invalid JSON ({e})")
    sets = data.get("parameterSets") or {}
    if not sets:
        raise ChromaError(f"{json_path}: no parameterSets found")
    return json_path, sets


def scad_default_color_count(scad: Path) -> int | str | None:
    """CC_COLOR_COUNT as written in the .scad: an int for a plain number, the
    expression text for anything else (ChromaSCAD can't evaluate it), or None
    when the model doesn't set it."""
    text = scad.read_text(encoding="utf-8-sig", errors="replace")
    m = re.search(r"^\s*CC_COLOR_COUNT\s*=\s*([^;]*);", text, re.M)
    if not m:
        return None
    value = m.group(1).strip()
    return int(value) if value.isascii() and value.isdigit() else value


def color_count(params: dict, override: int | None, scad_default: int | str | None, set_name: str) -> int:
    if override is not None:
        return override
    if "CC_COLOR_COUNT" in params:
        try:
            return int(params["CC_COLOR_COUNT"])
        except (TypeError, ValueError):
            raise ChromaError(f"set '{set_name}': CC_COLOR_COUNT is not an integer: {params['CC_COLOR_COUNT']!r}")
    if isinstance(scad_default, str):
        raise ChromaError(
            f"CC_COLOR_COUNT = {scad_default}; is not a plain number. ChromaSCAD reads the count "
            f"from the file's text, so it can't work out a calculated value.\n"
            f"Write the count as a number (for example CC_COLOR_COUNT = 3;), set it in the "
            f"parameter set, or pass -c N.")
    if scad_default is not None:
        return scad_default
    return 1  # no color convention: the whole model is one color


# --------------------------------------------------------------------------- #
# Job planning & rendering
# --------------------------------------------------------------------------- #

@dataclass
class Job:
    set_name: str
    color: int
    stl: Path
    cmd: list[str]


@dataclass
class SetPlan:
    name: str
    colors: int
    out_dir: Path
    threemf: Path
    jobs: list[Job]
    title: str  # what the set's object is called in a 3MF
    merged: Path | None  # the 3MF holding every set, if --merge writes one; None without a JSON


def safe_names(names: list[str]) -> dict[str, str]:
    """Map each parameter set name to a unique name that is safe as a file/folder name
    on every OS: no path separators or characters Windows forbids, no reserved device
    names, and no two sets that differ only by letter case (macOS/Windows can't tell)."""
    out: dict[str, str] = {}
    used: set[str] = set()
    for name in names:
        safe = UNSAFE_FILENAME.sub("_", name).strip(" .") or "_"
        if safe.split(".")[0].lower() in WINDOWS_RESERVED:
            safe = f"_{safe}"
        candidate, n = safe, 2
        while candidate.casefold() in used:
            candidate, n = f"{safe}-{n}", n + 1
        used.add(candidate.casefold())
        out[name] = candidate
    return out


def plan(scad: Path, openscad: str, json_path: Path | None, sets: dict[str, dict],
         out_root: Path, subfolders: bool, override: int | None) -> list[SetPlan]:
    scad_default = scad_default_color_count(scad)
    file_names = safe_names(list(sets))
    merged = out_root / f"{scad.stem}_{MERGED_SUFFIX}.3mf" if json_path else None
    plans = []
    for name, params in sets.items():
        n = color_count(params, override, scad_default, name)
        if n < 1:
            raise ChromaError(f"set '{name}': color count must be >= 1 (got {n})")
        safe = file_names[name]  # for paths only; OpenSCAD still gets the real name
        out_dir = out_root / safe if (subfolders and json_path) else out_root
        base = f"{scad.stem}_{safe}" if json_path else scad.stem
        jobs = []
        for c in range(1, n + 1):
            stl = out_dir / f"{base}_{c}.stl"
            cmd = [openscad, "-o", str(stl), "--export-format", "binstl"]
            if json_path:
                cmd += ["-p", str(json_path), "-P", name]
            cmd += ["-D", f"CC_COLOR={c}", str(scad)]
            jobs.append(Job(name, c, stl, cmd))
        title = f"{scad.stem} {name}" if json_path else scad.stem
        plans.append(SetPlan(name, n, out_dir, out_dir / f"{base}.3mf", jobs, title, merged))
    return plans


@dataclass
class Result:
    job: Job
    status: str  # "ok" | "empty" | "failed"
    seconds: float
    output: str  # everything OpenSCAD printed, stdout and stderr together


def run_job(job: Job) -> Result:
    job.stl.parent.mkdir(parents=True, exist_ok=True)
    if job.stl.exists():
        job.stl.unlink()  # never mistake a stale file for fresh output
    t0 = time.monotonic()
    try:
        # OpenSCAD prints its messages to stderr on macOS and Linux, but Windows' openscad.com
        # sends them all (ERROR:, WARNING:, and "top level object is empty") to stdout.
        proc = subprocess.run(job.cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace", **NO_WINDOW)
    except OSError as e:
        return Result(job, "failed", time.monotonic() - t0, str(e))
    dt = time.monotonic() - t0
    err = proc.stdout or ""
    if ERROR_LINE.search(err):
        job.stl.unlink(missing_ok=True)  # an STL from a failed run must not look like output
        return Result(job, "failed", dt, err)
    if any(m in err.lower() for m in EMPTY_MARKERS):
        return Result(job, "empty", dt, err)
    if proc.returncode != 0 or not job.stl.exists():
        return Result(job, "failed", dt, err)
    if job.stl.stat().st_size == 0:
        return Result(job, "empty", dt, err)
    return Result(job, "ok", dt, err)


# --------------------------------------------------------------------------- #
# STL reading & 3MF writing
# --------------------------------------------------------------------------- #

Mesh = tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]


def _read_binary_stl(data: bytes) -> Mesh:
    """read_stl for a binary STL. Points are keyed by their raw 12 bytes first, which
    skips unpacking and rounding a point seen before; a new byte pattern still merges
    with any point equal to it at 5 decimals (0.0 and -0.0, say), as for ASCII STLs."""
    n = struct.unpack_from("<I", data, 80)[0]
    unpack = struct.unpack_from
    verts: list[tuple[float, float, float]] = []
    by_bytes: dict[bytes, int] = {}
    by_point: dict[tuple[float, float, float], int] = {}
    faces: list[tuple[int, int, int]] = []
    for t in range(n):
        o = 84 + 50 * t + 12
        ids = []
        for k in (o, o + 12, o + 24):
            raw = data[k:k + 12]
            i = by_bytes.get(raw)
            if i is None:
                x, y, z = unpack("<3f", data, k)
                key = (round(x, 5), round(y, 5), round(z, 5))
                i = by_point.get(key)
                if i is None:
                    i = by_point[key] = len(verts)
                    verts.append(key)
                by_bytes[raw] = i
            ids.append(i)
        a, b, c = ids
        if a != b and b != c and a != c:  # drop degenerate triangles
            faces.append((a, b, c))
    return verts, faces


def read_stl(path: Path) -> Mesh:
    data = path.read_bytes()
    tris: list[tuple[tuple[float, float, float], ...]] = []
    if len(data) >= 84 and len(data) == 84 + 50 * struct.unpack_from("<I", data, 80)[0]:
        return _read_binary_stl(data)
    else:
        nums = re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)
        if len(nums) % 3:
            raise ChromaError(f"{path}: malformed ASCII STL")
        pts = [tuple(float(x) for x in t) for t in nums]
        tris = [tuple(pts[i:i + 3]) for i in range(0, len(pts), 3)]

    verts: list[tuple[float, float, float]] = []
    index: dict[tuple[float, float, float], int] = {}
    faces: list[tuple[int, int, int]] = []
    for tri in tris:
        ids = []
        for p in tri:
            key = (round(p[0], 5), round(p[1], 5), round(p[2], 5))
            i = index.get(key)
            if i is None:
                i = index[key] = len(verts)
                verts.append(key)
            ids.append(i)
        if len(set(ids)) == 3:  # drop degenerate triangles
            faces.append((ids[0], ids[1], ids[2]))
    return verts, faces


Part = tuple[int, Path]  # (color index, STL path)


def write_3mf(path: Path, parts: list[Part], model_name: str) -> None:
    """One object with a part per color, left where it was modelled."""
    write_3mf_objects(path, [(model_name, parts)], model_name, spread=False)


def write_3mf_objects(path: Path, objects: list[tuple[str, list[Part]]], title: str, spread: bool) -> None:
    """objects: [(name, [(color, stl), ...]), ...] -> one 3MF object per entry, each with
    a component per color. With spread, the objects are laid out in a row along X,
    MERGE_GAP apart, so parameter sets don't land on top of each other in the slicer."""
    colors = sorted({color for _, parts in objects for color, _ in parts})
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">',
        f' <metadata name="Title">{escape(title)}</metadata>',
        ' <metadata name="Application">ChromaSCAD</metadata>',
        ' <resources>',
        '  <basematerials id="1">',
    ]
    for color in colors:
        hexcol = PALETTE[(color - 1) % len(PALETTE)]
        out.append(f'   <base name="color_{color}" displaycolor="{hexcol}FF"/>')
    out.append('  </basematerials>')

    next_id = 2
    items: list[tuple[int, tuple[float, float, float, float]]] = []  # (parent id, bounding box)
    for name, parts in objects:
        part_ids = []
        lo_x = lo_y = float("inf")
        hi_x = float("-inf")
        for color, stl in parts:
            verts, faces = read_stl(stl)
            for x, y, _ in verts:
                lo_x, hi_x, lo_y = min(lo_x, x), max(hi_x, x), min(lo_y, y)
            out.append(f'  <object id="{next_id}" name="color_{color}" type="model" pid="1" '
                       f'pindex="{colors.index(color)}">')
            out.append('   <mesh><vertices>')
            out.extend(f'<vertex x="{x:.6g}" y="{y:.6g}" z="{z:.6g}"/>' for x, y, z in verts)
            out.append('   </vertices><triangles>')
            out.extend(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in faces)
            out.append('   </triangles></mesh>')
            out.append('  </object>')
            part_ids.append(next_id)
            next_id += 1
        out.append(f'  <object id="{next_id}" name={quoteattr(name)} type="model">')
        out.append('   <components>')
        out.extend(f'    <component objectid="{i}"/>' for i in part_ids)
        out.append('   </components>')
        out.append('  </object>')
        items.append((next_id, (lo_x, hi_x, lo_y, 0.0)))
        next_id += 1
    out.append(' </resources>')

    out.append(' <build>')
    cursor = row_y = None
    for parent_id, (lo_x, hi_x, lo_y, _) in items:
        if not spread or lo_x == float("inf"):
            out.append(f'  <item objectid="{parent_id}"/>')
            continue
        if cursor is None:  # the first set stays put; the rest line up to its right
            cursor, row_y = lo_x, lo_y
        tx, ty = cursor - lo_x + 0.0, row_y - lo_y + 0.0  # + 0.0 turns -0.0 into 0
        out.append(f'  <item objectid="{parent_id}" transform="1 0 0 0 1 0 0 0 1 {tx:.6g} {ty:.6g} 0"/>')
        cursor += (hi_x - lo_x) + MERGE_GAP
    out.append(' </build>')
    out.append('</model>')

    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
        '</Relationships>'
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".3mf.tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in (("[Content_Types].xml", content_types), ("_rels/.rels", rels),
                           ("3D/3dmodel.model", "\n".join(out))):
            # A fixed timestamp makes the same model always give a byte-identical 3MF.
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, data)
    tmp.replace(path)


# --------------------------------------------------------------------------- #
# Deleting outputs
# --------------------------------------------------------------------------- #

MESH_SUFFIXES = (".stl", ".3mf")  # the kinds of file ChromaSCAD writes
QUOTED_MESH = re.compile(r'"((?:[^"\\\n]|\\.)*\.(?:stl|3mf))"', re.I)


@dataclass
class Cleanup:
    root: Path  # the output folder
    delete: list[Path]
    keep: list[tuple[Path, str]]  # meshes left alone, and why

    @property
    def size(self) -> int:
        total = 0
        for p in self.delete:
            try:
                total += p.stat().st_size
            except OSError:
                pass  # already gone
        return total

    def describe(self) -> str:
        n = len(self.delete)
        return f"{n} file{'' if n == 1 else 's'}, {file_size(self.size)}"


def file_size(n: int) -> str:
    if n < 1000:
        return f"{n} bytes"
    return f"{n / 1000:.0f} KB" if n < 999_500 else f"{n / 1e6:.1f} MB"


def _path_key(path: Path) -> str:
    """For comparing paths as macOS and Windows do, ignoring case and accent encoding."""
    return unicodedata.normalize("NFC", os.path.normpath(path)).casefold()


def _entries(folder: Path) -> list[Path]:
    try:
        return sorted(folder.iterdir())
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as e:
        raise ChromaError(f"can't read {folder}: {e}")


def imported_meshes(folders: list[Path]) -> dict[str, str]:
    """{path key: file that uses it} for every mesh named in quotes in these folders' .scad
    files, or in the .json beside one (a customizer value can be a filename)."""
    found: dict[str, str] = {}
    for folder in folders:
        for scad in _entries(folder):
            if scad.suffix.lower() != ".scad" or not scad.is_file():
                continue
            for source in (scad, scad.with_suffix(".json")):
                if not source.is_file():
                    continue
                try:
                    text = source.read_text(encoding="utf-8-sig", errors="replace")
                except OSError as e:
                    raise ChromaError(f"can't check {source} for imported meshes: {e}")
                for name in QUOTED_MESH.findall(text):
                    name = re.sub(r"\\(.)", r"\1", name)
                    found.setdefault(_path_key(folder / name), source.name)
    return found


def find_outputs(scad: Path, out_root: Path, everything: bool = False) -> Cleanup:
    """This model's outputs in out_root: every set, in both folder layouts, with any color
    number. With everything, all the STLs and 3MFs there and in the model's set folders.
    Meshes that a .scad file imports are always kept."""
    scad, root = scad.resolve(), out_root.resolve()
    json_path, sets = load_param_sets(scad)
    set_names = {n.casefold() for n in safe_names(list(sets)).values()} if json_path else set()

    def is_output(path: Path, names: set[str]) -> bool:
        """Is this <model>_<name>_<color>.stl or <model>_<name>.3mf, for one of these names?"""
        if path.suffix not in MESH_SUFFIXES or not path.stem.startswith(f"{scad.stem}_"):
            return False
        rest = path.stem[len(scad.stem) + 1:]
        if path.suffix == ".stl":
            rest, _, color = rest.rpartition("_")
            if not re.fullmatch(r"[1-9][0-9]*", color):
                return False
        return rest.casefold() in names

    def is_root_output(path: Path) -> bool:
        return (is_output(path, set_names)
                or path.name in (f"{scad.stem}.3mf", f"{scad.stem}_{MERGED_SUFFIX}.3mf")
                or bool(re.fullmatch(re.escape(scad.stem) + r"_[1-9][0-9]*\.stl", path.name)))

    in_root = _entries(root)
    # box_lid_1.stl beside box_lid.scad is that model's, even if box.scad has a set "lid".
    others = [p.stem for folder in {scad.parent, root} for p in _entries(folder)
              if p.suffix.lower() == ".scad" and p.stem.startswith(f"{scad.stem}_")]

    delete: list[Path] = []
    keep: list[tuple[Path, str]] = []
    folders = [root]
    for path in in_root:
        if path.is_file():
            if everything:
                if path.suffix.lower() in MESH_SUFFIXES:
                    delete.append(path)
            elif is_root_output(path):
                other = next((o for o in others if path.stem == o or path.name.startswith(f"{o}_")), None)
                if other:
                    keep.append((path, f"may belong to {other}.scad"))
                else:
                    delete.append(path)
        elif path.is_dir() and not path.is_symlink():
            # A set's folder has the set's name, so this also finds sets since renamed or deleted.
            inside = [p for p in _entries(path) if p.is_file()]
            ours = [p for p in inside if is_output(p, {path.name.casefold()})]
            if everything and (ours or path.name.casefold() in set_names):
                ours = [p for p in inside if p.suffix.lower() in MESH_SUFFIXES]
            if ours:
                delete += ours
                folders.append(path)

    imports = imported_meshes(list(dict.fromkeys([scad.parent, *folders])))
    for path in delete:
        if user := imports.get(_path_key(path)):
            keep.append((path, f"used by {user}"))
    kept = {p for p, _ in keep}
    return Cleanup(root, [p for p in delete if p not in kept], keep)


def delete_outputs(cleanup: Cleanup) -> tuple[list[Path], list[str]]:
    """Delete the files, then any set folder that leaves empty. Returns (deleted, errors)."""
    deleted: list[Path] = []
    errors: list[str] = []
    for path in cleanup.delete:
        try:
            path.unlink(missing_ok=True)
            deleted.append(path)
        except OSError as e:
            errors.append(f"couldn't delete {path}: {e}")
    for folder in {p.parent for p in deleted} - {cleanup.root}:
        try:
            if [p.name for p in folder.iterdir()] == [".DS_Store"]:  # Finder's view settings
                (folder / ".DS_Store").unlink()
            folder.rmdir()
        except OSError:
            pass  # something else is in there
    return deleted, errors


def clean(scad: Path, out_root: Path, everything: bool, yes: bool, dry_run: bool) -> int:
    """--clean and --clean-all: list the files, ask, then delete them."""
    c = find_outputs(scad, out_root, everything)
    for path, why in c.keep:
        print(f"keeping {path.relative_to(c.root)} ({why})")
    if not c.delete:
        print(f"No outputs to delete in {c.root}")
        return 0
    print(f"{'Every mesh' if everything else f'Outputs of {scad.name}'} in {c.root}:")
    for path in c.delete:
        print(f"  {path.relative_to(c.root)}")
    print(c.describe())
    if dry_run:
        return 0
    if not yes:
        try:
            answer = input("Permanently delete these files? [y/N] ")
        except EOFError:
            print()
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing deleted.")
            return 1
    deleted, errors = delete_outputs(c)
    for e in errors:
        print(e, file=sys.stderr)
    print(f"Deleted {len(deleted)} file{'' if len(deleted) == 1 else 's'}.")
    return 1 if errors else 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def shell_join(cmd: list[str]) -> str:
    """Quote a command so it can be pasted into this platform's shell: cmd.exe-style
    double quotes on Windows, and POSIX quoting elsewhere."""
    if WINDOWS:
        return subprocess.list2cmdline(cmd)
    import shlex
    return shlex.join(cmd)


def parse_args(argv: list[str], cfg: dict) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="chromascad",
        description="Render each CC_COLOR of an OpenSCAD model to STL and combine them into a multi-color 3MF.",
    )
    p.add_argument("scad", type=Path, help="model .scad file (uses <model>.json parameter sets if present)")
    p.add_argument("-s", "--set", action="append", dest="sets", metavar="NAME",
                   help="render only this parameter set (repeatable; default: all)")
    p.add_argument("-c", "--colors", type=int, metavar="N", help="override color count")
    p.add_argument("-o", "--out", type=Path, metavar="DIR", help="output directory (default: next to the .scad)")
    p.add_argument("-j", "--jobs", type=int, metavar="N",
                   default=cfg.get("jobs") or os.cpu_count() or 1, help="parallel OpenSCAD processes")
    p.add_argument("--no-3mf", dest="threemf", action="store_false",
                   default=bool(cfg.get("render_combined_colors", True)), help="skip the 3MF for each parameter set")
    p.add_argument("--3mf", dest="threemf", action="store_true",
                   help="build a 3MF for each parameter set (the default unless config.json turns it off)")
    merge = p.add_mutually_exclusive_group()
    merge.add_argument("--merge", dest="merge", action="store_true",
                       help="also write <model>_all_sets.3mf: every parameter set as its own object, "
                            "with a part per color")
    merge.add_argument("--no-merge", dest="merge", action="store_false",
                       help="don't write the merged 3MF (the default unless config.json turns it on)")
    p.set_defaults(merge=bool(cfg.get("merge_sets", False)))
    p.add_argument("--no-stl", dest="keep_stl", action="store_false",
                   help="delete per-color STLs once the 3MFs are built")
    layout = p.add_mutually_exclusive_group()
    layout.add_argument("--subfolders", dest="subfolders", action="store_true", help="one folder per parameter set")
    layout.add_argument("--flat", dest="subfolders", action="store_false", help="all outputs in one folder")
    p.set_defaults(subfolders=bool(cfg.get("separate_subfolders", True)))
    p.add_argument("--openscad", metavar="PATH", help="OpenSCAD executable")
    p.add_argument("--list", action="store_true", help="show sets, colors, and planned outputs; render nothing")
    p.add_argument("--dry-run", action="store_true",
                   help="print OpenSCAD commands; render nothing (with --clean: list the files; delete nothing)")
    cleaning = p.add_mutually_exclusive_group()
    cleaning.add_argument("--clean", action="store_true",
                          help="delete this model's outputs, for every parameter set, instead of rendering")
    cleaning.add_argument("--clean-all", action="store_true",
                          help="delete every STL and 3MF in the output folder and this model's set folders, "
                               "except ones a .scad file imports")
    p.add_argument("-y", "--yes", action="store_true", help="with --clean or --clean-all: don't ask first")
    p.add_argument("-v", "--verbose", action="store_true", help="show OpenSCAD output for every job")
    a = p.parse_args(argv)
    if a.jobs < 1:
        p.error("--jobs must be >= 1")
    if a.colors is not None and a.colors < 1:
        p.error("--colors must be >= 1")
    if a.clean or a.clean_all:
        if a.sets or a.list:
            p.error("--clean and --clean-all cover every parameter set; they can't be used with --set or --list")
        return a
    if a.yes:
        p.error("--yes only goes with --clean or --clean-all")
    if not a.keep_stl and not a.threemf and not a.merge:
        p.error("--no-stl with --no-3mf would produce nothing")
    return a


def main(argv: list[str] | None = None) -> int:
    # Never crash printing a path or "…" on a console that can't encode it (e.g. Windows cp1252).
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    cfg = load_config()
    args = parse_args(sys.argv[1:] if argv is None else argv, cfg)

    scad = args.scad.expanduser().resolve()
    if not scad.is_file():
        raise ChromaError(f"no such file: {args.scad}")
    out_root = (args.out.expanduser().resolve() if args.out else scad.parent)

    if args.clean or args.clean_all:
        return clean(scad, out_root, args.clean_all, args.yes, args.dry_run)

    json_path, sets = load_param_sets(scad)
    if args.sets:
        unknown = [s for s in args.sets if s not in sets]
        if unknown:
            raise ChromaError(f"unknown parameter set(s): {', '.join(unknown)}\n"
                              f"available: {', '.join(sets)}")
        sets = {s: sets[s] for s in args.sets}

    if args.list:
        openscad = args.openscad or cfg.get("openscad_path") or "openscad"
    else:
        openscad = find_openscad(args.openscad, cfg.get("openscad_path", ""))
    plans = plan(scad, openscad, json_path, sets, out_root, args.subfolders, args.colors)
    merged = None
    if args.merge:
        if json_path is None:
            if not args.threemf and not args.keep_stl:
                raise ChromaError("--merge needs parameter sets (a model.json), so --no-stl with "
                                  "--no-3mf would produce nothing")
            print("note: --merge needs parameter sets (a model.json); no merged 3MF")
        else:
            merged = plans[0].merged
            planned = {p.casefold() for sp in plans for p in (str(sp.threemf), *(str(j.stl) for j in sp.jobs))}
            if str(merged).casefold() in planned:
                raise ChromaError(f"the merged 3MF would overwrite another output: {merged}\n"
                                  f"rename the parameter set, or use --subfolders")
    if args.colors is None and scad_default_color_count(scad) is None \
            and any("CC_COLOR_COUNT" not in p for p in sets.values()):
        print("note: no CC_COLOR_COUNT in the model; rendering it as a single color")

    if args.list:
        print(f"Model:  {scad}")
        print(f"Params: {json_path or '(none — using .scad defaults)'}")
        for sp in plans:
            print(f"\n[{sp.name}] {sp.colors} color(s)")
            if args.keep_stl:
                for j in sp.jobs:
                    print(f"  {j.stl}")
            if args.threemf:
                print(f"  {sp.threemf}")
        if merged:
            print(f"\n[all sets] one object per set\n  {merged}")
        return 0

    all_jobs = [j for sp in plans for j in sp.jobs]
    if args.dry_run:
        for j in all_jobs:
            print(shell_join(j.cmd))
        return 0

    print(f"Rendering {len(all_jobs)} job(s) across {len(plans)} set(s) with {args.jobs} worker(s)…")
    results: dict[tuple[str, int], Result] = {}
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(run_job, j) for j in all_jobs]
        for done, fut in enumerate(as_completed(futures), 1):
            r = fut.result()
            results[(r.job.set_name, r.job.color)] = r
            print(f"[{done}/{len(all_jobs)}] set={r.job.set_name} color={r.job.color} {r.status} ({r.seconds:.1f}s)")
            if r.output.strip() and (args.verbose or r.status == "failed"):
                print("    " + r.output.strip().replace("\n", "\n    "))
            else:  # model warnings matter even when the render worked
                for line in r.output.splitlines():
                    if line.startswith("WARNING:"):
                        print("    " + line)

    failed = [r for r in results.values() if r.status == "failed"]
    for r in results.values():
        if r.status == "empty":
            print(f"warning: set '{r.job.set_name}' color {r.job.color} produced no geometry; skipped")

    packaged: list[Part] = []  # STLs that made it into a 3MF, for --no-stl
    complete: list[tuple[SetPlan, list[Part]]] = []
    for sp in plans:
        rs = [results[(sp.name, j.color)] for j in sp.jobs]
        parts = [(r.job.color, r.job.stl) for r in rs if r.status == "ok"]
        if any(r.status == "failed" for r in rs):
            reason = "some colors failed"
        elif not parts:
            reason = "no geometry"
        else:
            complete.append((sp, parts))
            continue
        if args.threemf:
            print(f"skipping 3MF for '{sp.name}': {reason}")
        if merged:
            print(f"leaving '{sp.name}' out of the merged 3MF: {reason}")

    if args.threemf:
        for sp, parts in complete:
            write_3mf(sp.threemf, parts, sp.title)
            print(f"wrote {sp.threemf}")
            packaged += parts
    if merged:
        if complete:
            write_3mf_objects(merged, [(sp.title, parts) for sp, parts in complete],
                              scad.stem, spread=True)
            print(f"wrote {merged}")
            packaged += [p for _, parts in complete for p in parts]
        else:
            print("skipping the merged 3MF: no set rendered completely")
    if not args.keep_stl:
        for _, stl in packaged:
            stl.unlink(missing_ok=True)

    print(f"Done in {time.monotonic() - t0:.1f}s: "
          f"{sum(r.status == 'ok' for r in results.values())} ok, "
          f"{sum(r.status == 'empty' for r in results.values())} empty, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ChromaError as e:
        print(f"chromascad: error: {e}", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        sys.exit(130)
